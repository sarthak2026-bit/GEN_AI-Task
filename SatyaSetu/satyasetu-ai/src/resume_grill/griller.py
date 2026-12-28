"""Free-LLM features of ResumeGrill: bullet polish, summary writing and the per-section interview grill.

Every call goes through `src.config.get_llm()` (Auto routing + automatic fallback across the free Groq / Gemini
models, see AGENTS.md section 3a). Tests and the E2E suite pass the offline fake (`src.e2e_fake.FakeChatModel`) or run
with the E2E fake switched on, so they never use quota.

The grill works per section ("Skills", "Projects", "Experience", "Technical", "HR & Behavioral"):

  * `analyse(text)` finds the sections actually in the resume and recommends a question count for each from a
    transparent weightage score (number of skills; number and length of projects; number and depth of internships /
    jobs): 15 for a light section, up to 25 for a heavy one. With no internships or jobs, Experience is 0.
  * `new_job(...)` turns the user's choice (which sections, how many each, 5-30) into a job: a plain dict kept in
    st.session_state, so a long grill survives reruns, filters and page switches and never touches the disk.
  * `run_round(job)` makes one round of calls: up to CONCURRENCY batches in parallel, each asking ONE section for at
    most BATCH_SIZE (8) questions, with the questions already asked in that section listed so they are not repeated,
    and a rotating focus angle per batch. Replies are deduplicated (exact and near-duplicate wording) against every
    question in the job, so there are zero repeats. A failing batch is retried with a short backoff after the model
    chain itself has fallen back; a section that keeps failing stops after a bounded number of calls.
  * `add_more(job, section, 10)` is the "+10 more" button: it raises that section's target and the next rounds fill it.
  * `start_worker(job)` runs the rounds on a background thread (the page polls the job and shows questions as they
    arrive, so filters and toggles stay instant while a slow free-tier call is in flight). The worker pauses by
    itself when the page has not looked at the job for IDLE_STOP_S, and the page restarts it when it does again.
  * `grill(...)` runs a whole job synchronously (tests, scripts).

Grounding and honesty guards (applied to whatever the model returns):
  * Contact details and the candidate's name are redacted before anything is sent (parser.redact).
  * Polished bullets / summaries that introduce a number not in the user's own text are rejected (originals kept).
  * With no internships / jobs, Experience gets 0 questions and any Experience question the model still returns is
    dropped, so no internship is ever invented.
  * Placeholders like "[add your real metric]" are moved out of the spoken answer into the `tip` field, and any
    number in an answer that is not in the resume gets a "check before you say it" tip.
"""

from __future__ import annotations

import contextlib
import contextvars
import difflib
import json
import logging
import math
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.agents import prompts as P
from src.resume_grill.parser import ParsedResume, parse_resume, redact
from src.resume_grill.schema import (DIFFICULTIES, QA_SECTIONS, GrillResult, InterviewQA, Resume, SKILL_GROUPS,
                                     build_blocks, clean, clean_lines, split_items)

logger = logging.getLogger("satyasetu.resume_grill")

LEVELS = ["Balanced", "Fresher", "Experienced"]
MAX_RESUME_CHARS = 12_000
LEVEL_HINTS = {
    "Balanced": "mix of Easy, Medium and Hard (roughly a third each)",
    "Fresher": "campus / entry level: mostly Easy and Medium, few Hard",
    "Experienced": "experienced hire: mostly Medium and Hard, depth on decisions and trade-offs",
}
MIN_PER_SECTION, MAX_PER_SECTION = 5, 30       # the per-section picker's range
LIGHT, HEAVY = 15, 25                          # recommended count for a light / a heavy section
MAX_TARGET = 60                                # cap per section, "+10 more" included
BATCH_SIZE = 8                                 # questions per call: small JSON replies fit free-tier limits
CONCURRENCY = 2                                # parallel calls per round (gentle on free-tier RPM)
RETRY_BACKOFF_S: Tuple[float, ...] = (3.0, 8.0)  # waits before retrying a batch whose whole model chain failed
EXTRA_CALLS = 2                                # calls allowed per section beyond ceil(target / BATCH_SIZE)
SECONDS_PER_ROUND = (12, 30)                   # rough free-tier latency of one round (low, high), for the ETA
IDLE_STOP_S = 180                              # the worker pauses when the page has not polled the job this long
SLUG = {"Skills": "skills", "Projects": "projects", "Experience": "experience", "Technical": "technical",
        "HR & Behavioral": "hr"}

# A rotating angle per batch, so consecutive batches of one section cover new ground instead of rephrasing.
FOCUS = {
    "Skills": ["core concepts of each listed language and framework", "how the listed tools work under the hood",
               "comparing the listed technologies and when to pick each", "pitfalls, debugging and best practice",
               "the soft skills listed, shown through real situations", "fundamentals an interviewer checks first"],
    "Projects": ["architecture and design choices", "the hardest challenges, bugs and edge cases",
                 "scaling, performance and reliability trade-offs", "testing, deployment and what you would improve",
                 "data model, APIs and integration decisions", "ownership, teamwork and outcomes"],
    "Experience": ["the problem, your role and your contribution", "technical decisions and trade-offs on the job",
                   "debugging and production-issue stories", "collaboration, feedback and stakeholders",
                   "what you learned and would do differently"],
    "Technical": ["data structures and algorithms tied to the stack", "SQL and databases",
                  "system design scenarios", "language internals, memory and concurrency",
                  "ML / data / cloud concepts from the resume", "scenario and troubleshooting questions"],
    "HR & Behavioral": ["introduction, motivation and career goals", "strengths, weaknesses and growth",
                        "conflict, teamwork and leadership (STAR)", "failure, pressure and deadlines",
                        "why this role and company, culture fit", "learning, feedback and ethics"],
}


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
# Section weightage: which sections exist and how many questions each deserves
# --------------------------------------------------------------------------------------------------------

_BULLET = re.compile(r"^\s*(?:[-•*▪◦‣●■–>]|\d{1,2}[.)])\s+")
_YEAR = re.compile(r"\b(?:19|20)\d{2}\b|\bpresent\b", re.I)


@dataclass
class SectionInfo:
    section: str
    present: bool
    recommended: int        # 0 when the section is absent
    basis: str              # why, in words ("3 projects, 9 bullet points, 240 words")
    score: float = 0.0


def _bullet_lines(text: str) -> List[str]:
    return [line for line in text.splitlines() if _BULLET.match(line)]


def _entries(text: str) -> int:
    """Entries in a section: one per run of bullet points (each project / role has its own list); without bullets,
    one per line that carries a year."""
    runs, in_run = 0, False
    for line in text.splitlines():
        if _BULLET.match(line):
            if not in_run:
                runs += 1
            in_run = True
        elif line.strip():
            in_run = False
    if runs:
        return runs
    return max(1 if text.strip() else 0, sum(1 for line in text.splitlines() if _YEAR.search(line)))


def _skill_items(text: str) -> int:
    items = set()
    for line in text.splitlines():
        line = _BULLET.sub("", line)
        if ":" in line[:40]:
            line = line.split(":", 1)[1]
        for item in split_items(line):
            if 1 < len(item) <= 40:
                items.add(item.lower())
    return len(items)


def _words(text: str) -> int:
    return len(re.findall(r"\w+", text))


def _scale(score: float, base: float, step: float) -> int:
    """15 at `base`, +1 per `step` of score above it, capped at 25."""
    return max(LIGHT, min(HEAVY, LIGHT + round(max(0.0, score - base) / step)))


@dataclass
class Analysis:
    parsed: ParsedResume
    sections: Dict[str, SectionInfo]
    notes: List[str]

    def recommended(self) -> Dict[str, int]:
        return {s: i.recommended for s, i in self.sections.items() if i.present}


def analyse(text: str) -> Analysis:
    """The sections present in a resume and a recommended question count for each (weightage rule):

    * Skills      score = distinct skills listed;              15 at <= 10 skills, +1 per 3 more
    * Projects    score = 2.5 x projects + bullets + words/60;  15 at <= 9, +1 per 1.7 more
    * Experience  score = 3 x roles + bullets + words/60;       15 at <= 7, +1 per 1.7 more
    * Technical   score = skills/2 + 2 x (projects + roles);    15 at <= 8, +1 per 2 more
    * HR & Behavioral: always 15
    All capped at 25. A section the resume does not have gets 0 (Experience is never invented)."""
    parsed = parse_resume(text or "")
    secs = parsed.sections
    free_form = not parsed.found
    notes: List[str] = []

    skills_text = secs.get("skills", "")
    n_skills = _skill_items(skills_text)
    proj_text = "\n".join(secs.get(k, "") for k in ("projects", "publications")).strip()
    exp_text = secs.get("experience", "")
    if free_form:  # no headings: estimate from the whole text, and only claim what the words support
        proj_text = text if re.search(r"\bproject", text or "", re.I) else ""
        exp_text = text if re.search(r"\b(intern(ship)?|experience|employ|worked at)\b", text or "", re.I) else ""
        n_skills = n_skills or _skill_items(text)
    info: Dict[str, SectionInfo] = {}

    has_skills = bool(skills_text.strip()) or (free_form and n_skills > 0)
    info["Skills"] = SectionInfo("Skills", has_skills, _scale(n_skills, 10, 3) if has_skills else 0,
                                 f"{n_skills} skills listed" if has_skills else "No skills section found",
                                 float(n_skills))

    p_entries, p_bullets, p_words = _entries(proj_text), len(_bullet_lines(proj_text)), _words(proj_text)
    p_score = 2.5 * p_entries + p_bullets + p_words / 60
    has_projects = bool(proj_text.strip())
    info["Projects"] = SectionInfo(
        "Projects", has_projects, _scale(p_score, 9, 1.7) if has_projects else 0,
        (f"{p_entries} project{'s' * (p_entries != 1)}, {p_bullets} bullet points, {p_words} words"
         if has_projects else "No projects section found"), round(p_score, 1))

    e_entries, e_bullets, e_words = _entries(exp_text), len(_bullet_lines(exp_text)), _words(exp_text)
    e_score = 3 * e_entries + e_bullets + e_words / 60
    has_exp = bool(exp_text.strip())
    info["Experience"] = SectionInfo(
        "Experience", has_exp, _scale(e_score, 7, 1.7) if has_exp else 0,
        (f"{e_entries} role{'s' * (e_entries != 1)} / internship{'s' * (e_entries != 1)}, {e_bullets} bullet "
         f"points, {e_words} words" if has_exp else
         "No internships or work experience found: 0 questions, nothing is invented"), round(e_score, 1))
    if not has_exp:
        notes.append("No internships or work experience found, so Experience gets 0 questions. Nothing was "
                     "invented; your projects, skills and coursework are covered instead.")

    has_tech = has_skills or has_projects or has_exp or _words(text or "") > 120
    t_score = n_skills / 2 + 2 * ((p_entries if has_projects else 0) + (e_entries if has_exp else 0))
    info["Technical"] = SectionInfo("Technical", has_tech, _scale(t_score, 8, 2) if has_tech else 0,
                                    "Stack-specific DSA, SQL, system design and scenario questions",
                                    round(t_score, 1))
    info["HR & Behavioral"] = SectionInfo("HR & Behavioral", True, LIGHT, "Standard behavioural round", 0.0)
    if free_form:
        notes.append("No clear section headings were found, so the sections were estimated from the text.")
    return Analysis(parsed=parsed, sections=info, notes=notes)


def estimate_seconds(counts: Dict[str, int]) -> Tuple[int, int]:
    """Rough (low, high) seconds for a grill on the free tier: batches of 8, CONCURRENCY at a time."""
    batches = sum(math.ceil(n / BATCH_SIZE) for n in counts.values() if n > 0)
    rounds = math.ceil(batches / CONCURRENCY) if batches else 0
    return rounds * SECONDS_PER_ROUND[0], rounds * SECONDS_PER_ROUND[1]


# --------------------------------------------------------------------------------------------------------
# Deduplication
# --------------------------------------------------------------------------------------------------------

_STOP = {"the", "a", "an", "you", "your", "did", "do", "how", "what", "why", "in", "on", "of", "to", "for", "and",
         "with", "me", "about", "tell", "walk", "through", "can", "would", "is", "are", "was", "this", "that", "it"}


def _qkey(question: str) -> str:
    return re.sub(r"\W+", " ", question.lower()).strip()


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def _tokens(question: str) -> set:
    """Content words (stop words, one-letter bits like the "s" of "Python's", and endings removed)."""
    return {_stem(w) for w in _qkey(question).split() if len(w) > 1 and w not in _STOP}


def is_duplicate(question: str, existing: List[str]) -> bool:
    """The same question again: identical wording, or the same content words (>= 75% overlap), e.g. "How does
    Python's GIL work?" vs "How does the Python GIL work?". Questions that differ in what they ask about ("the
    architecture of DocQuery" vs "of CampusCart") are kept."""
    key, toks = _qkey(question), _tokens(question)
    for other in existing:
        if key == _qkey(other):
            return True
        otoks = _tokens(other)
        if toks and otoks and len(toks & otoks) / len(toks | otoks) >= 0.75:
            return True
        if len(key) > 24 and difflib.SequenceMatcher(None, key, _qkey(other)).ratio() >= 0.97:
            return True  # a typo-level variant
    return False


# --------------------------------------------------------------------------------------------------------
# The grill job (a plain dict in st.session_state)
# --------------------------------------------------------------------------------------------------------

def new_job(text: str, counts: Dict[str, int], *, level: str = "Balanced", target_role: str = "",
            job_description: str = "") -> Dict[str, Any]:
    """A grill job for the chosen sections and counts. Experience is dropped when the resume has none."""
    text = (text or "").strip()
    if len(text) < 80:
        raise GrillError("The resume text is too short to grill. Upload the full resume or paste more of it.")
    analysis = analyse(text)
    targets: Dict[str, int] = {}
    for section in QA_SECTIONS:
        n = int(counts.get(section, 0) or 0)
        if n <= 0:
            continue
        if not analysis.sections[section].present:
            continue  # never ask about a section the resume does not have (no invented internships)
        targets[section] = max(1, min(MAX_TARGET, n))
    if not targets:
        raise GrillError("Pick at least one section to generate questions for.")
    parsed = analysis.parsed
    return {
        "id": uuid.uuid4().hex[:10],
        "text": text,
        "safe": redact(text, parsed.name)[:MAX_RESUME_CHARS],
        "name": parsed.name,
        "found": parsed.found,
        "level": level if level in LEVELS else "Balanced",
        "role": clean(target_role),
        "jd": clean(job_description)[:3000],
        "targets": targets,
        "experience_present": analysis.sections["Experience"].present,
        "questions": {s: [] for s in targets},
        "calls": {s: 0 for s in targets},
        "notes": list(analysis.notes),
        "stopped": False,
        "error": "",
        "started": time.time(),
    }


def max_calls(job: Dict[str, Any], section: str) -> int:
    return math.ceil(job["targets"][section] / BATCH_SIZE) + EXTRA_CALLS


def remaining(job: Dict[str, Any]) -> Dict[str, int]:
    return {s: job["targets"][s] - len(job["questions"].get(s, [])) for s in job["targets"]
            if job["targets"][s] > len(job["questions"].get(s, []))}


def next_batches(job: Dict[str, Any], limit: int = CONCURRENCY) -> List[Tuple[str, int]]:
    """The next (section, n) batches to ask for: sections in order, one batch per section per round."""
    if job.get("stopped") or job.get("error"):
        return []
    out = []
    for section, need in remaining(job).items():
        if job["calls"].get(section, 0) >= max_calls(job, section):
            continue
        out.append((section, min(BATCH_SIZE, need)))
        if len(out) >= limit:
            break
    return out


def is_done(job: Optional[Dict[str, Any]]) -> bool:
    return not job or not next_batches(job)


def progress(job: Dict[str, Any]) -> Tuple[int, int]:
    """(questions written, questions wanted)."""
    have = sum(len(v) for v in job["questions"].values())
    return have, sum(job["targets"].values())


def add_more(job: Dict[str, Any], section: str, n: int = 10) -> int:
    """'Generate more for this section': raise its target by n (capped) and let the next rounds fill it."""
    if section not in QA_SECTIONS:
        return 0
    if section == "Experience" and not job.get("experience_present"):
        return 0
    current = job["targets"].get(section, 0)
    new = min(MAX_TARGET, max(current, len(job["questions"].get(section, []))) + n)
    job["targets"][section] = new
    job["questions"].setdefault(section, [])
    job["calls"][section] = 0
    job["stopped"] = False
    job["error"] = ""
    return new - current


def _avoid_block(section: str, asked: List[str]) -> str:
    if not asked:
        return ""
    shown = asked[-40:]
    lines = "\n".join(f"- {q[:150]}" for q in shown)
    return (f"ALREADY_ASKED in {section} ({len(asked)}) - never repeat or reword these; cover new ground:\n"
            f"{lines}\n")


def _ask_batch(job: Dict[str, Any], section: str, n: int, llm: Any, sleep: Callable[[float], None]
               ) -> List[InterviewQA]:
    """One call for n questions of one section (with a backoff retry if the whole model chain failed)."""
    asked = [q["question"] for q in job["questions"].get(section, [])]
    focus_list = FOCUS[section]
    focus = focus_list[job["calls"].get(section, 0) % len(focus_list)]
    jd = f"Job description (tailor the questions to it):\n{job['jd']}\n" if job.get("jd") else ""
    user = P.RESUMEGRILL_QA_USER.format(
        plan=f"{section}={n}", level=f"{job['level']}: {LEVEL_HINTS[job['level']]}",
        role=job.get("role") or "not given (infer from the resume)", jd=jd, focus=focus,
        avoid=_avoid_block(section, asked), found=", ".join(job.get("found") or []) or
        "no clear headings (free-form resume)", resume=job["safe"])
    data = None
    waits = list(RETRY_BACKOFF_S)
    while True:
        try:
            data, _ = ask_json(P.RESUMEGRILL_QA_SYSTEM, user, task="rag", llm=llm, temperature=0.5)
            break
        except Exception as exc:  # the router already fell back across every free model
            if llm is None and _is_config_error(exc):
                raise
            if not waits:
                logger.warning("ResumeGrill %s batch failed after retries: %s", section, exc)
                return []
            wait = waits.pop(0)
            logger.info("ResumeGrill %s batch failed (%s); retrying in %.0fs", section, exc.__class__.__name__, wait)
            sleep(wait)
    out = []
    for item in _items(data):
        qa = normalize_question(item, section, job["text"])
        if not qa:
            continue
        if qa.section == "Experience" and section != "Experience" and not job.get("experience_present"):
            continue  # a question about an internship the resume does not have
        qa.section = section
        out.append(qa)
    return out


def run_round(job: Dict[str, Any], *, llm: Any = None, sleep: Callable[[float], None] = time.sleep,
              on_batch: Optional[Callable[[str, int], None]] = None, lock: Any = None) -> int:
    """One round: up to CONCURRENCY batches in parallel, results deduplicated and stored in the job (in place,
    as soon as the calls return). Returns how many new questions were kept. `lock` guards the job's bookkeeping
    when the page may change it at the same time (Stop, "+10 more"); the slow LLM calls run outside it."""
    guard = lock if lock is not None else contextlib.nullcontext()
    with guard:
        batches = next_batches(job)
        for section, _ in batches:
            job["calls"][section] = job["calls"].get(section, 0) + 1
    if not batches:
        return 0
    ctx = contextvars.copy_context()
    with ThreadPoolExecutor(max_workers=len(batches)) as pool:
        futures = [(section, n, pool.submit(ctx.copy().run, _ask_batch, job, section, n, llm, sleep))
                   for section, n in batches]
        results = [(section, n, fut.result()) for section, n, fut in futures]
    kept = 0
    with guard:
        everything = [q["question"] for qs in list(job["questions"].values()) for q in qs]
        for section, n, qas in results:
            bucket = job["questions"].setdefault(section, [])
            room = job["targets"].get(section, 0) - len(bucket)
            for qa in qas:
                if room <= 0:
                    break
                if is_duplicate(qa.question, everything):
                    continue
                qa.id = uuid.uuid4().hex[:10]
                bucket.append(qa.to_dict())
                everything.append(qa.question)
                room -= 1
                kept += 1
            if on_batch:
                on_batch(section, len(bucket))
    return kept


# --------------------------------------------------------------------------------------------------------
# Background worker (the page polls the job; nothing here touches Streamlit or the disk)
# --------------------------------------------------------------------------------------------------------

_LOCKS: Dict[str, threading.Lock] = {}
_THREADS: Dict[str, threading.Thread] = {}
_REGISTRY_LOCK = threading.Lock()


def lock_for(job: Dict[str, Any]) -> threading.Lock:
    with _REGISTRY_LOCK:
        return _LOCKS.setdefault(job["id"], threading.Lock())


def touch(job: Dict[str, Any]) -> None:
    """The page is looking at this job (keeps the worker going)."""
    job["seen"] = time.time()


def is_running(job: Optional[Dict[str, Any]]) -> bool:
    thread = _THREADS.get(job["id"]) if job else None
    return bool(thread and thread.is_alive())


def stop(job: Dict[str, Any]) -> None:
    with lock_for(job):
        job["stopped"] = True


def more(job: Dict[str, Any], section: str, n: int = 10) -> int:
    """`add_more` under the job's lock (safe while the worker runs)."""
    with lock_for(job):
        return add_more(job, section, n)


def retry(job: Dict[str, Any]) -> None:
    """Try the unfinished sections again after an error or a stop (their call budget starts over)."""
    with lock_for(job):
        job["error"] = ""
        job["stopped"] = False
        for section in remaining(job):
            job["calls"][section] = 0


def take_usage(job: Dict[str, Any]) -> Optional[Tuple[Dict[str, Any], int]]:
    """(usage, busy ms) of the rounds since the last call, or None when no call was made; the counters start over.
    The page logs it once a run of rounds has ended (logging needs the script thread)."""
    with lock_for(job):
        meter = job.pop("usage", None)
        notes = job.pop("routing", None) or []
        busy = int(job.pop("busy_ms", 0))
    if not meter or not meter.get("llm_calls"):
        return None
    usage = dict(meter)
    usage["routing"] = list(dict.fromkeys(str(n) for n in notes))
    usage["fallbacks"] = sum(1 for n in notes if str(n).startswith("Fallback"))
    return usage, busy


def _describe(exc: Exception) -> str:
    if _is_config_error(exc):
        return "No free AI key is set up, so questions cannot be written. Add a free GROQ_API_KEY or GOOGLE_API_KEY."
    return (f"The free AI models could not write more questions right now ({exc.__class__.__name__}). "
            "The questions so far are kept; wait a minute and try again.")


def _work(job: Dict[str, Any], llm: Any, sleep: Callable[[float], None]) -> None:
    from src.config import route_notes, usage_meter

    lock = lock_for(job)
    try:
        while True:
            with lock:
                done = is_done(job)
            if done or time.time() - job.get("seen", 0) > IDLE_STOP_S:
                break
            started = time.perf_counter()
            with lock:  # counters add up across rounds until the page takes them (take_usage)
                meter = job.setdefault("usage", {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0})
                notes = job.setdefault("routing", [])
            with usage_meter(meter), route_notes(notes):
                try:
                    run_round(job, llm=llm, sleep=sleep, lock=lock)
                except Exception as exc:  # config error, or a bug: keep what is there and say so
                    logger.warning("ResumeGrill round failed: %s", exc)
                    with lock:
                        job["error"] = _describe(exc)
            with lock:
                job["busy_ms"] = int(job.get("busy_ms", 0)) + int((time.perf_counter() - started) * 1000)
                job["model_notes"] = list(dict.fromkeys([*(job.get("model_notes") or []), *map(str, notes)]))
    finally:
        with _REGISTRY_LOCK:
            if _THREADS.get(job["id"]) is threading.current_thread():
                del _THREADS[job["id"]]


def start_worker(job: Dict[str, Any], *, llm: Any = None, sleep: Callable[[float], None] = time.sleep) -> bool:
    """Run the job's remaining rounds on a background thread (one per job). False when it is done or running.
    The thread starts in a copy of the caller's context, so the user's model pick and the E2E settings carry over."""
    touch(job)
    with _REGISTRY_LOCK:
        thread = _THREADS.get(job["id"])
        if thread and thread.is_alive():
            return False
        with _LOCKS.setdefault(job["id"], threading.Lock()):  # lock_for() without re-taking _REGISTRY_LOCK
            if is_done(job):
                return False
        ctx = contextvars.copy_context()
        thread = threading.Thread(target=ctx.run, args=(_work, job, llm, sleep), daemon=True,
                                  name=f"resumegrill-{job['id']}")
        _THREADS[job["id"]] = thread
    thread.start()
    return True


def wait(job: Dict[str, Any], timeout: float = 30.0) -> bool:
    """Block until the worker ends (tests). True when it ended in time."""
    thread = _THREADS.get(job["id"])
    if thread:
        thread.join(timeout)
        return not thread.is_alive()
    return True


def finish_notes(job: Dict[str, Any]) -> List[str]:
    """Notes for sections that ended short (only once the job has nothing left to try)."""
    notes = list(job.get("notes") or [])
    if is_done(job) and not job.get("stopped"):
        for section, need in remaining(job).items():
            have = len(job["questions"].get(section, []))
            notes.append(f"Only {have} of {job['targets'][section]} {section} questions could be written this time "
                         "(the free models were busy or ran out of new angles). Use \"Generate more\" to try again.")
    return notes


def to_result(job: Dict[str, Any], model_notes: Optional[List[str]] = None) -> GrillResult:
    from src.resume_grill.schema import _from

    questions = [_from(InterviewQA, q) for s in QA_SECTIONS for q in job["questions"].get(s, [])]
    return GrillResult(candidate_name=job.get("name", ""), sections_found=list(job.get("found") or []),
                       questions=questions, target_role=job.get("role", ""), difficulty=job.get("level", "Balanced"),
                       notes=finish_notes(job), model_notes=list(model_notes or job.get("model_notes") or []),
                       targets=dict(job["targets"]))


def grill(resume_text: str, *, counts: Optional[Dict[str, int]] = None, target_role: str = "",
          job_description: str = "", level: str = "Balanced", llm: Any = None,
          sleep: Callable[[float], None] = time.sleep,
          progress_cb: Optional[Callable[[str, int, int], None]] = None) -> GrillResult:
    """Run a whole grill synchronously. `counts` = {section: n}; None = the recommended count for every section
    present in the resume."""
    if counts is None:
        counts = analyse(resume_text).recommended()
    job = new_job(resume_text, counts, level=level, target_role=target_role, job_description=job_description)
    while not is_done(job):
        run_round(job, llm=llm, sleep=sleep)
        if progress_cb:
            have, want = progress(job)
            progress_cb("", have, want)
    result = to_result(job)
    if not result.questions:
        raise GrillError("The free AI models could not write questions right now (they may be busy). "
                         "Wait a minute and try again.")
    return result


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
