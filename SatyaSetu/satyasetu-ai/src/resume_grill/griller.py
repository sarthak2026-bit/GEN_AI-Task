"""Free-LLM features of ResumeGrill: bullet polish, summary writing and the 15-20 question interview grill.

Every call goes through `src.config.get_llm()` (Auto routing + automatic fallback across the free Groq / Gemini
models, see AGENTS.md section 3a). Tests and the E2E suite pass the offline fake (`src.e2e_fake.FakeChatModel`) or run
with the E2E fake switched on, so they never use quota.

Grounding and honesty guards (applied to whatever the model returns):
  * Contact details and the candidate's name are redacted before anything is sent (parser.redact).
  * Polished bullets / summaries that introduce a number not in the user's own text are rejected (originals kept).
  * Questions are generated against a per-section plan built from the sections actually in the resume; with no
    internships / jobs, Experience gets 0 questions (moved to Projects or Technical) and any Experience question the
    model still returns is dropped, so no internship is ever invented.
  * Placeholders like "[add your real metric]" are moved out of the spoken answer into the `tip` field, and any
    number in an answer that is not in the resume gets a "check before you say it" tip.
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.agents import prompts as P
from src.resume_grill.parser import ParsedResume, parse_resume, redact
from src.resume_grill.schema import (DIFFICULTIES, QA_SECTIONS, GrillResult, InterviewQA, Resume, SKILL_GROUPS,
                                     build_blocks, clean, clean_lines, split_items)

logger = logging.getLogger("satyasetu.resume_grill")

LEVELS = ["Balanced", "Fresher", "Experienced"]
COUNTS = [15, 18, 20]
MAX_RESUME_CHARS = 12_000
LEVEL_HINTS = {
    "Balanced": "mix of Easy, Medium and Hard (roughly a third each)",
    "Fresher": "campus / entry level: mostly Easy and Medium, at most 3 Hard",
    "Experienced": "experienced hire: mostly Medium and Hard, depth on decisions and trade-offs",
}
# Base share of each section in an 18-question grill.
BASE_WEIGHTS = {"Skills": 3, "Projects": 4, "Experience": 4, "Technical": 4, "HR & Behavioral": 3}
# Generated in parallel batches: smaller JSON replies are faster, fit free-tier token limits and fail less often.
BATCHES = [("Skills", "Technical"), ("Projects", "Experience"), ("HR & Behavioral",)]


class GrillError(RuntimeError):
    """The grill could not produce questions (message is safe to show)."""


# --------------------------------------------------------------------------------------------------------
# LLM plumbing
# --------------------------------------------------------------------------------------------------------

def _text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, list):  # Gemini content parts
        return "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(content or "")


def extract_json(text: str) -> Optional[Any]:
    """The first JSON object or array in a model reply: tolerates ```json fences, prose around it, trailing
    commas and raw newlines inside strings. None when nothing parses."""
    if not text:
        return None
    cleaned = re.sub(r"```(?:json|JSON)?", "", text).strip()
    candidates = [cleaned]
    starts = sorted(i for i, ch in enumerate(cleaned) if ch in "{[")[:20]
    for start in starts:
        opener = cleaned[start]
        closer = "}" if opener == "{" else "]"
        depth, in_str, esc = 0, False, False
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == opener:
                depth += 1
            elif ch == closer:
                depth -= 1
                if depth == 0:
                    candidates.append(cleaned[start:i + 1])
                    break
    for cand in candidates:
        for variant in (cand, re.sub(r",\s*([}\]])", r"\1", cand)):
            for strict in (True, False):
                try:
                    return json.loads(variant, strict=strict)
                except (json.JSONDecodeError, ValueError):
                    continue
    return None


def _get_llm(llm: Any, task: str, temperature: float):
    if llm is not None:
        return llm
    from src.config import get_llm

    return get_llm(task=task, temperature=temperature)


def ask_json(system: str, user: str, *, task: str = "rag", llm: Any = None, temperature: float = 0.3,
             retries: int = 1) -> Tuple[Optional[Any], str]:
    """Invoke the model and parse JSON, retrying once with a repair instruction if the reply is not JSON."""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    from src.config import record_usage

    model = _get_llm(llm, task, temperature)
    messages = [SystemMessage(content=system), HumanMessage(content=user)]
    raw = ""
    for attempt in range(retries + 1):
        response = model.invoke(messages)
        record_usage(response)
        raw = _text(response)
        parsed = extract_json(raw)
        if parsed is not None:
            return parsed, raw
        logger.warning("ResumeGrill: non-JSON reply (attempt %d): %s", attempt + 1, raw[:160])
        messages = messages + [AIMessage(content=raw[:1500]),
                               HumanMessage(content="Your previous reply was not valid JSON. " + P.JSON_RULES)]
    return None, raw


# --------------------------------------------------------------------------------------------------------
# Honesty guards
# --------------------------------------------------------------------------------------------------------

_NUM = re.compile(r"(?<![\w.])(\d+(?:[.,]\d+)?\s?(?:%|x\b|k\b|\+)?)", re.I)


def numbers(text: str) -> set:
    """Numbers that would count as a claim: anything with 2+ digits, a decimal, %, x or k (lone digits are
    everyday words like "2 approaches")."""
    out = set()
    for m in _NUM.finditer(text or ""):
        token = m.group(1).replace(" ", "").lower().rstrip("+")
        digits = re.sub(r"\D", "", token)
        if len(digits) >= 2 or "%" in token or "." in token or token.endswith(("x", "k")):
            out.add(re.sub(r"[%xk]$", "", token).replace(",", ""))
    return out


def new_numbers(source: str, text: str) -> set:
    return numbers(text) - numbers(source)


# --------------------------------------------------------------------------------------------------------
# Bullet polish and summary
# --------------------------------------------------------------------------------------------------------

def polish_bullets(bullets: List[str], context: str = "", *, llm: Any = None) -> Tuple[List[str], int]:
    """Stronger bullets in the same order. Returns (bullets, n_kept_original): a polished bullet that adds a number
    not in the original bullets or the context is rejected and the original kept."""
    originals = clean_lines(bullets)
    if not originals:
        return [], 0
    user = P.RESUMEGRILL_POLISH_USER.format(context=clean(context) or "(none)",
                                            bullets="\n".join(f"- {b}" for b in originals))
    parsed, _ = ask_json(P.RESUMEGRILL_POLISH_SYSTEM, user, task="fast", llm=llm, temperature=0.2)
    new = parsed.get("bullets") if isinstance(parsed, dict) else parsed if isinstance(parsed, list) else None
    if not isinstance(new, list):
        raise GrillError("The AI could not polish these bullets right now. Your text is unchanged; try again.")
    source = " ".join(originals) + " " + (context or "")
    out, kept = [], 0
    for i, original in enumerate(originals):
        candidate = clean(new[i]) if i < len(new) and isinstance(new[i], str) else ""
        if not candidate or new_numbers(source, candidate) or len(candidate) > 320:
            out.append(original)
            kept += 1
        else:
            out.append(candidate)
    return out, kept


def summary_facts(resume: Resume) -> str:
    """Facts for the summary writer: no name, no contacts."""
    blocks = build_blocks(resume)
    facts = []
    if clean(resume.personal.title):
        facts.append(f"Target title: {clean(resume.personal.title)}")
    for e in blocks.get("education").entries if "education" in blocks else []:
        facts.append("Education: " + ", ".join(x for x in (e.title, e.org, e.date, e.detail) if x))
    if "skills" in blocks:
        facts.append("Skills: " + "; ".join(f"{lbl}: {', '.join(items)}" for lbl, items in blocks["skills"].groups))
    for e in blocks.get("experience").entries if "experience" in blocks else []:
        facts.append("Experience: " + ", ".join(x for x in (e.title, e.org, e.date) if x)
                     + (" - " + "; ".join(e.bullets[:3]) if e.bullets else ""))
    for e in blocks.get("projects").entries if "projects" in blocks else []:
        facts.append("Project: " + e.title + (f" ({e.detail})" if e.detail else "")
                     + (" - " + "; ".join(e.bullets[:2]) if e.bullets else ""))
    for e in blocks.get("achievements").entries if "achievements" in blocks else []:
        facts.append("Achievement: " + e.title)
    for e in blocks.get("certifications").entries if "certifications" in blocks else []:
        facts.append("Certification: " + e.title)
    return "\n".join(facts)


def write_summary(resume: Resume, *, llm: Any = None) -> str:
    facts = summary_facts(resume)
    current = clean(resume.summary)
    if not facts and not current:
        raise GrillError("Add a target title, skills, education or a project first, so the AI has facts to use.")
    parsed, _ = ask_json(P.RESUMEGRILL_SUMMARY_SYSTEM,
                         P.RESUMEGRILL_SUMMARY_USER.format(facts=facts or "(none)", current=current or "(empty)"),
                         task="fast", llm=llm, temperature=0.3)
    text = clean(parsed.get("summary")) if isinstance(parsed, dict) else ""
    if not text:
        raise GrillError("The AI could not write a summary right now. Try again in a moment.")
    source = facts + " " + current
    sentences = re.split(r"(?<=[.!?])\s+", text)
    kept = [s for s in sentences if not new_numbers(source, s)]  # drop sentences with invented numbers
    return " ".join(kept) or current


# --------------------------------------------------------------------------------------------------------
# Question plan
# --------------------------------------------------------------------------------------------------------

def plan_questions(parsed: ParsedResume, count: int) -> Tuple[Dict[str, int], List[str]]:
    """How many questions each section gets, from the sections actually present. Returns (plan, notes)."""
    count = max(15, min(20, int(count)))
    weights = dict(BASE_WEIGHTS)
    notes: List[str] = []
    has_projects = parsed.has("projects") or parsed.has("publications")
    if not parsed.has("experience"):
        moved = weights.pop("Experience")
        if has_projects:
            weights["Projects"] += moved - 2
            weights["Technical"] += 1
            weights["Skills"] += 1
            notes.append("No internships or work experience found, so those questions cover your projects and "
                         "coursework instead. Nothing was invented.")
        else:
            weights["Technical"] += moved
            notes.append("No internships or work experience found, so those questions cover your skills and "
                         "coursework instead. Nothing was invented.")
    if not has_projects:
        moved = weights.pop("Projects")
        weights["Technical"] += moved // 2
        weights["Skills"] += moved - moved // 2
        notes.append("No projects section found, so project questions moved to Skills and Technical.")
    total = sum(weights.values())
    raw = {s: count * w / total for s, w in weights.items()}
    plan = {s: int(v) for s, v in raw.items()}
    for s in sorted(raw, key=lambda k: raw[k] - plan[k], reverse=True)[: count - sum(plan.values())]:
        plan[s] += 1
    return {s: plan[s] for s in QA_SECTIONS if plan.get(s)}, notes


def format_plan(plan: Dict[str, int]) -> str:
    return "; ".join(f"{s}={n}" for s, n in plan.items())


# --------------------------------------------------------------------------------------------------------
# Normalising the model's questions
# --------------------------------------------------------------------------------------------------------

def _section(value: Any, default: str) -> str:
    v = str(value or "").lower()
    if "hr" in v.split() or "behav" in v or v.startswith("hr"):
        return "HR & Behavioral"
    if "skill" in v or "fundamental" in v:
        return "Skills"
    if "project" in v:
        return "Projects"
    if "experience" in v or "intern" in v or "work" in v:
        return "Experience"
    if "tech" in v or "dsa" in v or "system" in v or "sql" in v or "coding" in v:
        return "Technical"
    return default


def _difficulty(value: Any) -> str:
    v = str(value or "").strip().lower()
    for d in DIFFICULTIES:
        if v.startswith(d.lower()):
            return d
    return {"easy-medium": "Easy", "intermediate": "Medium", "advanced": "Hard", "difficult": "Hard"}.get(v, "Medium")


_PLACEHOLDER = re.compile(r"\s*\[(?:[^\]]{0,80})\]")


def normalize_question(item: Any, default_section: str, resume_text: str) -> Optional[InterviewQA]:
    if not isinstance(item, dict):
        return None
    question = clean(item.get("question"))
    answer = str(item.get("best_answer") or item.get("answer") or "").strip()
    if not question or not answer:
        return None
    tips: List[str] = []
    tip = clean(item.get("tip"))
    if tip:
        tips.append(tip)
    answer = answer.replace("[Candidate]'s", "my").replace("[Candidate]", "I")  # the redacted name
    placeholders = [p.strip(" []") for p in _PLACEHOLDER.findall(answer)]
    if placeholders:
        answer = _PLACEHOLDER.sub("", answer)
        hint = next((p for p in placeholders if "metric" in p.lower() or "number" in p.lower()), "")
        if hint and not any("metric" in t.lower() for t in tips):
            tips.append("Add your real metric where it fits (" + hint + "), only if you can back it up.")
    answer = re.sub(r"[ \t]+", " ", answer)
    answer = re.sub(r" +([.,;:!?])", r"\1", answer).strip()
    invented = sorted(new_numbers(resume_text, answer))
    if invented:
        tips.append("Check before you say it: " + ", ".join(invented[:4]) + (" is" if len(invented) == 1 else
                    " are") + " not in your resume. Use your real figure or leave it out.")
    return InterviewQA(section=_section(item.get("section"), default_section), difficulty=_difficulty(
        item.get("difficulty")), question=question, best_answer=answer,
        what_they_test=clean(item.get("what_they_test") or item.get("tests")),
        follow_up=clean(item.get("follow_up") or item.get("followup")), tip=" ".join(tips))


def _items(parsed: Any) -> List[Any]:
    if isinstance(parsed, dict):
        for key in ("questions", "items", "qa", "interview_questions"):
            if isinstance(parsed.get(key), list):
                return parsed[key]
        return []
    return parsed if isinstance(parsed, list) else []


# --------------------------------------------------------------------------------------------------------
# The grill
# --------------------------------------------------------------------------------------------------------

def grill(resume_text: str, *, target_role: str = "", job_description: str = "", count: int = 18,
          level: str = "Balanced", llm: Any = None,
          progress: Optional[Callable[[str], None]] = None) -> GrillResult:
    """Generate `count` (15-20) section-wise interview questions with spoken answers for a resume's text."""
    text = (resume_text or "").strip()
    if len(text) < 80:
        raise GrillError("The resume text is too short to grill. Upload the full resume or paste more of it.")
    level = level if level in LEVELS else "Balanced"
    parsed = parse_resume(text)
    plan, notes = plan_questions(parsed, count)
    total = sum(plan.values())
    safe_text = redact(text, parsed.name)[:MAX_RESUME_CHARS]
    found = ", ".join(parsed.found) or "no clear headings (free-form resume)"
    jd = f"Job description (tailor the questions to it):\n{clean(job_description)[:3000]}\n" \
        if clean(job_description) else ""
    role = clean(target_role) or "not given (infer from the resume)"

    def ask(sections: Tuple[str, ...], want: Dict[str, int], avoid: List[str]) -> List[InterviewQA]:
        sub_plan = {s: want[s] for s in sections if want.get(s)}
        if not sub_plan:
            return []
        avoid_txt = ("Do not repeat these questions:\n" + "\n".join(f"- {q}" for q in avoid[:30]) + "\n") \
            if avoid else ""
        user = P.RESUMEGRILL_QA_USER.format(plan=format_plan(sub_plan), level=f"{level}: {LEVEL_HINTS[level]}",
                                            role=role, jd=jd, avoid=avoid_txt, found=found, resume=safe_text)
        try:
            data, _ = ask_json(P.RESUMEGRILL_QA_SYSTEM, user, task="rag", llm=llm, temperature=0.4)
        except Exception as exc:  # one batch failing must not lose the others
            logger.warning("ResumeGrill batch %s failed: %s", sections, exc)
            if llm is None and _is_config_error(exc):
                raise
            return []
        out = []
        for item in _items(data):
            qa = normalize_question(item, sections[0], text)
            if qa:
                # A section outside the plan is relabelled to this batch's, except Experience: with no jobs in the
                # resume an Experience question may describe an invented internship, so it keeps its label and
                # accept() drops it.
                if qa.section not in plan and qa.section != "Experience":
                    qa.section = sections[0]
                out.append(qa)
        return out

    batches = [b for b in BATCHES if any(plan.get(s) for s in b)]
    if progress:
        progress(f"Writing {total} questions across {len(plan)} sections...")
    ctx = contextvars.copy_context()
    results: List[InterviewQA] = []
    with ThreadPoolExecutor(max_workers=len(batches)) as pool:
        futures = [pool.submit(ctx.copy().run, ask, b, plan, []) for b in batches]
        for fut in futures:
            results += fut.result()

    def accept(pool_: List[InterviewQA]) -> Dict[str, List[InterviewQA]]:
        seen, by_sec = set(), {s: [] for s in plan}
        for qa in pool_:
            key = re.sub(r"\W+", " ", qa.question.lower()).strip()
            if qa.section not in plan or key in seen:  # e.g. an invented Experience question with no jobs
                continue
            seen.add(key)
            if len(by_sec[qa.section]) < plan[qa.section]:
                by_sec[qa.section].append(qa)
        return by_sec

    by_section = accept(results)
    missing = {s: plan[s] - len(by_section[s]) for s in plan if len(by_section[s]) < plan[s]}
    if missing:  # top up once, all missing sections in one call
        if progress:
            progress(f"Topping up {sum(missing.values())} more questions...")
        have = [q.question for qs in by_section.values() for q in qs]
        extra = ctx.copy().run(ask, tuple(missing), missing, have)
        by_section = accept([q for qs in by_section.values() for q in qs] + extra)
    questions = [q for s in QA_SECTIONS for q in by_section.get(s, [])]
    if not questions:
        raise GrillError("The free AI models could not write questions right now (they may be busy). "
                         "Wait a minute and try again.")
    if len(questions) < total:
        notes.append(f"Only {len(questions)} of {total} questions could be written this time; run it again for a "
                     "full set.")
    return GrillResult(candidate_name=parsed.name, sections_found=parsed.found, questions=questions,
                       target_role=clean(target_role), difficulty=level, notes=notes)


def _is_config_error(exc: Exception) -> bool:
    try:
        from src.config import LLMConfigError
    except Exception:  # pragma: no cover
        return False
    return isinstance(exc, LLMConfigError)


def skills_text(resume: Resume) -> str:
    """Skills as one line (used in prompts and tests)."""
    return "; ".join(f"{label}: {', '.join(split_items(resume.skills.get(key, '')))}"
                     for key, label in SKILL_GROUPS if split_items(resume.skills.get(key, "")))
