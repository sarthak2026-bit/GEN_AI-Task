"""The adaptive AI Interviewer engine: section plan, difficulty ladder, questions, silent scoring, closing feedback.

    text, has_exp, name = prepare_resume(raw_text)           # redacted BEFORE any LLM call
    session = new_session(InterviewConfig(resume_text=text, role="Data Analyst", ...), name=name)
    turn = begin_turn(session)                               # next section + level
    question = "".join(question_stream(session, turn))       # streamed by the page (st.write_stream)
    finish_question(session, turn, question)
    submit_answer(session, "I built ...", mode="typed")      # silent 0-10 score -> ladder moves the level
    ...
    card = metrics.scorecard(session)                         # weighted /100 (src/ai_interviewer/metrics.py)
    feedback = final_feedback(session, card)                 # summary, 3 strengths, 3 improvements

Ladder (`next_level`): score >= 7.5 -> level up (+1, max 5); 4.5-7.4 -> hold and probe the missed point;
< 4.5 -> level down (-1, min 1). It always opens at level 1-2. The Experience section is skipped when the resume
lists no internship or job (never invented).

Custom plan (`InterviewConfig.section_counts`, "Custom counts per section"): exactly the chosen number of questions
per section, in the order Skills → Projects → Experience → Technical → HR & Behavioral, sections with 0 skipped, no
Warm-up; `total` is their sum, so the interview finishes after the last one (`custom_plan`, `normalize_counts`,
`progress` for the HUD). The ladder runs across the section boundaries unchanged.

Models: questions go through the free router (`get_llm`, streaming, with automatic fallback): the standard chain in
English, the translation / regional chain for the other six languages. Scoring and the closing feedback use the fast
JSON chain. If the evaluator is unavailable or returns bad JSON, a transparent heuristic scores the answer (marked
`estimated`), so the interview never stalls. Every prompt is in src/agents/prompts.py.

Privacy: the resume is redacted (name, email, phone, links) by `prepare_resume`; every answer is redacted the same
way before it is sent. Nothing is written to disk.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from src.agents import prompts as P
from src.ai_interviewer.schema import (CUSTOM_SECTIONS, EXPERIENCE, HOLD_AT, HR, LEVEL_GUIDE, LEVEL_UP_AT,
                                       MAX_LEVEL, MAX_SECTION_COUNT, MIN_LEVEL, PROJECTS, SHORT_LABELS, SKILLS,
                                       TECHNICAL, WARM_UP, InterviewConfig, Session, Turn)

logger = logging.getLogger("satyasetu.interviewer")

MAX_RESUME_CHARS = 7_000
MAX_JD_CHARS = 2_500
MAX_ANSWER_CHARS = 3_000
MAX_QUESTION_CHARS = 700
OPEN_ENDED_PER_SECTION = 3   # open-ended interviews: questions per section before moving on

# Full interview order; weights decide how the questions are shared out (Warm-up always gets exactly one).
FULL_ORDER = (WARM_UP, SKILLS, PROJECTS, EXPERIENCE, TECHNICAL, HR)
_WEIGHTS = {SKILLS: 2.0, PROJECTS: 2.5, EXPERIENCE: 2.0, TECHNICAL: 2.5, HR: 1.5}
# When there are fewer questions than sections, these come first.
_PRIORITY = (PROJECTS, TECHNICAL, SKILLS, HR, EXPERIENCE)


# --------------------------------------------------------------------------------------------------------------
# Resume, plan, ladder
# --------------------------------------------------------------------------------------------------------------

def prepare_resume(raw_text: str) -> Tuple[str, bool, str]:
    """(redacted resume text, has internship / work experience, detected name). Email, phone, links and the
    candidate's name are removed here, before the text can reach any provider."""
    from src.resume_grill.parser import detect_name, parse_resume, redact

    text = str(raw_text or "").strip()
    parsed = parse_resume(text)
    name = parsed.name or detect_name(text)
    return redact(text, name), parsed.has("experience"), name


def start_level(candidate_level: str) -> int:
    """Always a simple, welcoming start: level 1 for students and freshers, level 2 for experienced candidates."""
    low = (candidate_level or "").lower()
    return 2 if ("experienced" in low or "senior" in low) else 1


def next_level(level: int, score: float) -> Tuple[int, str]:
    """The ladder: (new level, "up" | "hold" | "down") after an answer scored `score` (0-10)."""
    if score >= LEVEL_UP_AT:
        return min(MAX_LEVEL, level + 1), "up"
    if score >= HOLD_AT:
        return level, "hold"
    return max(MIN_LEVEL, level - 1), "down"


def _sections(config: InterviewConfig) -> List[str]:
    """The sections this interview covers, in interview order (Experience dropped when the resume has none)."""
    if config.full:
        wanted = list(FULL_ORDER)
    else:
        wanted = [s for s in FULL_ORDER if s in config.focus]
    if not config.has_experience:
        wanted = [s for s in wanted if s != EXPERIENCE]
    if not wanted:  # e.g. only "Internship / Experience" picked for a resume without any: practise projects
        wanted = [PROJECTS]
    return wanted


class PlanError(ValueError):
    """A custom plan with no question at all."""


def normalize_counts(counts: Dict[str, Any], has_experience: bool = True) -> Dict[str, int]:
    """Exact questions per section for "Custom counts per section": every CUSTOM_SECTIONS key, each 0 (skipped) or
    1-MAX_SECTION_COUNT, unknown keys dropped. Experience is always 0 when the resume lists no internship or job,
    whatever was ticked before (never invented)."""
    out: Dict[str, int] = {}
    for section in CUSTOM_SECTIONS:
        try:
            n = int((counts or {}).get(section) or 0)
        except (TypeError, ValueError):
            n = 0
        out[section] = max(0, min(MAX_SECTION_COUNT, n))
    if not has_experience:
        out[EXPERIENCE] = 0
    return out


def custom_plan(counts: Dict[str, Any], has_experience: bool = True) -> List[str]:
    """The section of every question of a custom plan, in interview order (Skills → Projects → Experience →
    Technical → HR & Behavioral), sections with 0 skipped. Raises PlanError when the total is 0."""
    counts = normalize_counts(counts, has_experience)
    plan = [s for s in CUSTOM_SECTIONS for _ in range(counts[s])]
    if not plan:
        raise PlanError("Pick at least one section with 1 or more questions.")
    return plan


def plan_summary(counts: Dict[str, Any], has_experience: bool = True) -> str:
    """'Total: 11 questions — Skills 2 · Projects 4 · Technical 3 · HR 2' (sections with 0 left out)."""
    counts = normalize_counts(counts, has_experience)
    total = sum(counts.values())
    parts = " · ".join(f"{SHORT_LABELS[s]} {n}" for s, n in counts.items() if n)
    noun = "question" if total == 1 else "questions"
    return f"Total: {total} {noun}" + (f" — {parts}" if parts else "")


def build_plan(config: InterviewConfig) -> List[str]:
    """The section of every question, in order. Open-ended interviews get a first block and grow on demand; a custom
    plan asks exactly the chosen number per section."""
    if config.custom:
        return custom_plan(config.section_counts, config.has_experience)
    sections = _sections(config)
    if config.total is None:
        return _open_block(sections, 0)
    total = max(1, int(config.total))
    has_warm_up = sections[0] == WARM_UP
    body = [s for s in sections if s != WARM_UP]
    slots = total - (1 if has_warm_up else 0)
    counts = {s: 0 for s in body}
    if body and slots > 0:
        if slots < len(body):
            for s in sorted(body, key=_PRIORITY.index)[:slots]:
                counts[s] = 1
        else:
            for s in body:  # one each, then share the rest by weight (largest remainder)
                counts[s] = 1
            rest = slots - len(body)
            weight = sum(_WEIGHTS[s] for s in body)
            exact = {s: rest * _WEIGHTS[s] / weight for s in body}
            for s in body:
                counts[s] += int(exact[s])
            left = rest - sum(int(exact[s]) for s in body)
            for s in sorted(body, key=lambda s: (-(exact[s] - int(exact[s])), _PRIORITY.index(s)))[:left]:
                counts[s] += 1
    plan = [WARM_UP] if has_warm_up else []
    for s in body:
        plan += [s] * counts[s]
    if not plan:
        plan = [sections[0]]
    return plan[:total]


def _open_block(sections: Sequence[str], done: int) -> List[str]:
    """Open-ended: Warm-up once, then OPEN_ENDED_PER_SECTION questions per section, round after round."""
    body = [s for s in sections if s != WARM_UP] or list(sections)
    block = [s for s in body for _ in range(OPEN_ENDED_PER_SECTION)]
    return ([WARM_UP] if done == 0 and sections and sections[0] == WARM_UP else []) + block


def new_session(config: InterviewConfig, name: str = "") -> Session:
    """A fresh interview. A custom plan is normalized first and fixes the length: `total` = its sum (PlanError for 0)."""
    if config.custom:
        config.section_counts = normalize_counts(config.section_counts, config.has_experience)
        config.total = sum(config.section_counts.values())
    return Session(config=config, plan=build_plan(config), level=start_level(config.candidate_level), name=name)


def total_questions(session: Session) -> Optional[int]:
    return session.config.total


def progress(session: Session) -> Dict[str, Any]:
    """Where the interview is, for the HUD: the section of the current (or last) question, its place in that
    section's block, the overall number and the total ({"section": None, ...} before the first question).

        {"section": "Projects", "section_pos": 2, "section_total": 4, "number": 4, "total": 11}

    `section_total` is None in an open-ended interview (its plan grows)."""
    turn = session.current or (session.turns[-1] if session.turns else None)
    if turn is None:
        return {"section": None, "section_pos": 0, "section_total": None, "number": 1, "total": session.config.total}
    i = turn.index - 1
    planned = session.plan[: i + 1]
    fixed = session.config.total is not None
    return {"section": turn.section, "section_pos": sum(s == turn.section for s in planned) if fixed else None,
            "section_total": session.plan.count(turn.section) if fixed else None,
            "number": turn.index, "total": session.config.total}


def is_complete(session: Session) -> bool:
    """True when every planned question of a fixed-length interview was answered (or skipped)."""
    total = session.config.total
    return session.ended or (total is not None and len(session.answered) >= total and session.current is None)


def begin_turn(session: Session) -> Turn:
    """Open the next question's turn (its section and the current level); the question text comes next."""
    index = len(session.turns)
    if index >= len(session.plan) and session.config.total is None:
        session.plan += _open_block(_sections(session.config), index)
    section = session.plan[min(index, len(session.plan) - 1)]
    turn = Turn(index=index + 1, section=section, level=session.level, question="")
    session.turns.append(turn)
    return turn


# --------------------------------------------------------------------------------------------------------------
# Questions
# --------------------------------------------------------------------------------------------------------------

def _redact(session: Session, text: str) -> str:
    from src.resume_grill.parser import redact

    return redact(str(text or ""), session.name)


def _signal(session: Session) -> Tuple[str, str]:
    """(signal, detail) about the previous answer for the next question's prompt."""
    previous = [t for t in session.turns[:-1] if t.answered]
    if not previous:
        return "start", ""
    last = previous[-1]
    if last.skipped:
        return "down", "The candidate skipped the previous question."
    detail = f"Previous question: {last.question}\nWhat the previous answer missed: {last.missing or 'n/a'}"
    return last.decision or "hold", detail


def _memory(session: Session) -> str:
    """Earlier turns for the prompt: recent ones verbatim (trimmed), older ones compressed (src/memory.py)."""
    from src.memory import compress_turns

    pairs = [{"question": t.question, "answer": _redact(session, t.answer if not t.skipped else "(skipped)")}
             for t in session.turns[:-1] if t.answered]
    if not pairs:
        return ""
    summary, recent = compress_turns(pairs, compress_after=6, keep_recent=4)
    lines = [summary] if summary else []
    lines.append("Recent turns:")
    for p in recent:
        lines.append(f"Q: {p['question'][:400]}\nA: {p['answer'][:600]}")
    return "\nConversation so far:\n" + "\n".join(lines) + "\n"


def question_messages(session: Session, turn: Turn) -> list:
    from langchain_core.messages import HumanMessage, SystemMessage

    c = session.config
    signal, detail = _signal(session)
    asked = [t.question for t in session.turns[:-1] if t.question]
    system = P.INTERVIEWER_QUESTION_SYSTEM.format(language_rule=c.language_rule, language_name=c.language_name,
                                                  script=c.script)
    user = P.INTERVIEWER_QUESTION_USER.format(
        section=turn.section, level=turn.level, level_guide=LEVEL_GUIDE[turn.level], number=turn.index,
        signal=signal, signal_detail=detail, role=c.role or "(not given)", candidate_level=c.candidate_level,
        language_name=c.language_name, jd=(c.jd or "")[:MAX_JD_CHARS], resume=c.resume_text[:MAX_RESUME_CHARS],
        memory=_memory(session), asked="\n".join(f"- {q[:200]}" for q in asked[-12:]) or "(none yet)")
    return [SystemMessage(content=system), HumanMessage(content=user)]


def _text(chunk: Any) -> str:
    content = getattr(chunk, "content", chunk)
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def question_task(config: InterviewConfig) -> str:
    from src.config import TASK_RAG, TASK_TRANSLATE

    return TASK_RAG if config.language == "en" else TASK_TRANSLATE


def question_stream(session: Session, turn: Turn, *, llm: Any = None,
                    usage: Optional[Dict[str, Any]] = None) -> Iterator[str]:
    """Stream the next question token by token through the free router (fallback before the first token; a
    streaming-only failure retries once without streaming)."""
    from src.config import LLMConfigError, failure_kind, get_llm

    messages = question_messages(session, turn)
    model = llm if llm is not None else get_llm(task=question_task(session.config), temperature=0.6)
    produced: List[str] = []
    try:
        try:
            for chunk in model.stream(messages):
                text = _text(chunk)
                if text:
                    produced.append(text)
                    yield text
        except Exception as exc:
            if produced or isinstance(exc, LLMConfigError) or failure_kind(exc) is not None:
                raise
            text = _text(model.invoke(messages))
            if text:
                produced.append(text)
                yield text
    finally:
        if usage is not None:
            usage["llm_calls"] = usage.get("llm_calls", 0) + 1
            usage["input_tokens"] = usage.get("input_tokens", 0) + sum(len(_text(m)) for m in messages) // 4
            usage["output_tokens"] = usage.get("output_tokens", 0) + len("".join(produced)) // 4
            events = list(getattr(model, "events", None) or [])
            if events:
                usage["routing"] = list(usage.get("routing") or []) + events
                usage["fallbacks"] = int(usage.get("fallbacks") or 0) + int(getattr(model, "fallbacks", 0) or 0)


_LABEL = re.compile(r"^\s*(?:\*\*)?(?:question|q)\s*\d*\s*[:.)-]\s*(?:\*\*)?", re.I)


def clean_question(text: str) -> str:
    """One clean spoken question: no thinking blocks, markdown, labels or surrounding quotes."""
    out = re.sub(r"<(think|thinking|reasoning)>.*?(</\1>|$)", " ", str(text or ""), flags=re.S | re.I)
    out = re.sub(r"[*_#`>|]+", "", out)
    out = _LABEL.sub("", out)
    out = " ".join(out.split()).strip().strip('"“”').strip()
    if len(out) > MAX_QUESTION_CHARS:
        out = out[:MAX_QUESTION_CHARS].rsplit(" ", 1)[0] + "…"
    return out


def _script_of(ch: str) -> str:
    import unicodedata

    name = unicodedata.name(ch, "")
    for script in ("DEVANAGARI", "BENGALI", "LATIN"):
        if name.startswith(script):
            return script.capitalize()
    return "Other"


def script_share(text: str, script: str) -> float:
    """Share of the letters written in `script` (1.0 when there are no letters)."""
    letters = [ch for ch in text or "" if ch.isalpha()]
    if not letters:
        return 1.0
    return sum(_script_of(ch) == script for ch in letters) / len(letters)


SCRIPT_OK = 0.6


def ensure_script(config: InterviewConfig, text: str) -> str:
    """The question in the chosen language's script. A drifted question (English for a Hindi interview, Devanagari
    for Hinglish) is rewritten once by the translation chain; if that fails the original is kept."""
    if not text or script_share(text, config.script) >= SCRIPT_OK:
        return text
    try:
        from langchain_core.messages import HumanMessage, SystemMessage

        from src.config import TASK_TRANSLATE, get_llm

        rewritten = _text(get_llm(task=TASK_TRANSLATE).invoke([
            SystemMessage(content=f"Rewrite this interview question in {config.language_name}, written in "
                                  f"{config.script} script, keeping its meaning. {config.language_rule} Output only "
                                  "the rewritten question."),
            HumanMessage(content=text)]))
    except Exception:  # offline or quota: a question in the wrong script beats no question
        return text
    rewritten = clean_question(rewritten)
    return rewritten if rewritten and script_share(rewritten, config.script) >= SCRIPT_OK else text


def finish_question(session: Session, turn: Turn, raw: str) -> str:
    """Store the cleaned question (in the right script) on the turn and return it."""
    text = ensure_script(session.config, clean_question(raw))
    turn.question = text or fallback_question(turn)
    return turn.question


def fallback_question(turn: Turn) -> str:
    """Used only if every free model failed to produce a question (English, generic but on-section)."""
    return {
        WARM_UP: "Welcome! To start, could you walk me through your background and what draws you to this role?",
        SKILLS: "Which skill on your resume are you strongest in, and how have you used it in practice?",
        PROJECTS: "Pick one project from your resume and explain what you built, your role and one key decision.",
        EXPERIENCE: "Tell me about your internship or work experience: what you owned and what you learned.",
        TECHNICAL: "Explain one technical concept from your resume as if to a new teammate, with an example.",
        HR: "Tell me about a time you faced a challenge in a team and how you handled it.",
    }.get(turn.section, "Tell me about one thing on your resume you are proud of.")


# --------------------------------------------------------------------------------------------------------------
# Silent scoring
# --------------------------------------------------------------------------------------------------------------

SUBSCORES = ("correctness", "depth", "relevance", "clarity", "problem_solving")
_STRUCTURE = re.compile(r"\b(because|first|then|finally|result|so that|trade-?off|for example|impact|learned|"
                        r"situation|task|action|approach|measured|improved|chose|instead)\b", re.I)


def _clamp(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return max(0.0, min(10.0, number))


def heuristic_eval(question: str, answer: str, resume: str) -> Dict[str, Any]:
    """A transparent estimate used only when the AI evaluator is unavailable: length, structure words, overlap with
    the resume and fillers. Marked as estimated in the report."""
    from src.ai_interviewer.metrics import filler_stats

    words = re.findall(r"\w+", answer or "")
    n = len(words)
    if n == 0:
        return {"score": 0.0, **{k: 0.0 for k in SUBSCORES}, "well": "", "missing": "No answer was given.",
                "ideal_answer": ""}
    terms = {w.lower() for w in re.findall(r"[A-Za-z][A-Za-z+#.]{2,}", resume or "")}
    overlap = len({w.lower() for w in words} & terms)
    length = min(1.0, n / 70)
    relevance = min(1.0, overlap / 8)
    structure = min(1.0, len(_STRUCTURE.findall(answer)) / 4)
    fillers = filler_stats([answer])["per_100_words"]
    penalty = min(2.0, fillers / 5)
    sub = {
        "correctness": 10 * (0.6 * length + 0.4 * relevance),
        "depth": 10 * (0.5 * length + 0.5 * structure),
        "relevance": 10 * relevance,
        "clarity": max(0.0, 10 * (0.5 * structure + 0.5 * length) - penalty),
        "problem_solving": 10 * (0.4 * length + 0.6 * structure),
    }
    sub = {k: round(_clamp(v), 1) for k, v in sub.items()}
    score = round(_clamp(sum(sub.values()) / len(sub)), 1)
    return {"score": score, **sub, "well": "", "missing": "", "ideal_answer": ""}


def evaluate(session: Session, turn: Turn) -> Dict[str, Any]:
    """The silent 0-10 evaluation of the turn's answer (AI evaluator on the fast JSON chain, else the heuristic)."""
    c = session.config
    if turn.skipped or not turn.answer.strip():
        return {"score": 0.0, **{k: 0.0 for k in SUBSCORES}, "well": "",
                "missing": "The question was skipped." if turn.skipped else "No answer was given.",
                "ideal_answer": "", "estimated": False}
    try:
        from src.agents.nodes import call_llm_json
        from src.config import TASK_FAST

        parsed, _ = call_llm_json(
            P.INTERVIEWER_EVAL_SYSTEM.format(language_name=c.language_name, script=c.script),
            P.INTERVIEWER_EVAL_USER.format(
                section=turn.section, level=turn.level, role=c.role or "(not given)",
                candidate_level=c.candidate_level, jd=(c.jd or "")[:MAX_JD_CHARS],
                resume=c.resume_text[:MAX_RESUME_CHARS], question=turn.question, mode=turn.mode,
                answer=_redact(session, turn.answer)[:MAX_ANSWER_CHARS]),
            task=TASK_FAST)
    except Exception as exc:  # every model failed: keep the interview going
        logger.warning("Interview evaluator unavailable (%s); using the heuristic.", exc.__class__.__name__)
        parsed = None
    if not parsed or "score" not in parsed:
        return {**heuristic_eval(turn.question, turn.answer, c.resume_text), "estimated": True}
    out: Dict[str, Any] = {"score": round(_clamp(parsed.get("score")), 1), "estimated": False}
    for key in SUBSCORES:
        out[key] = round(_clamp(parsed.get(key), out["score"]), 1)
    for key in ("well", "missing", "ideal_answer"):
        out[key] = " ".join(str(parsed.get(key) or "").split())[:1_200]
    return out


def submit_answer(session: Session, answer: str, *, mode: str = "typed", seconds: Optional[float] = None,
                  evaluation: Optional[Dict[str, Any]] = None) -> Turn:
    """Record the answer to the current question, score it silently and move the difficulty ladder."""
    turn = session.current
    if turn is None:
        raise ValueError("There is no open question to answer.")
    turn.answer = str(answer or "").strip()
    turn.mode = "skipped" if mode == "skipped" else (mode or "typed")
    turn.seconds = seconds
    result = evaluation if evaluation is not None else evaluate(session, turn)
    turn.score = float(result.get("score") or 0.0)
    turn.subscores = {k: float(result.get(k, turn.score) or 0.0) for k in SUBSCORES}
    turn.well, turn.missing = str(result.get("well") or ""), str(result.get("missing") or "")
    turn.ideal_answer = str(result.get("ideal_answer") or "")
    turn.estimated = bool(result.get("estimated"))
    session.level, turn.decision = next_level(session.level, turn.score)
    return turn


def skip(session: Session) -> Turn:
    """Skip the current question: it scores 0 and the next one is gentler."""
    return submit_answer(session, "", mode="skipped")


# --------------------------------------------------------------------------------------------------------------
# Closing feedback
# --------------------------------------------------------------------------------------------------------------

def _turn_lines(session: Session) -> str:
    lines = []
    for t in session.answered:
        answer = "(skipped)" if t.skipped else _redact(session, t.answer)[:500]
        lines.append(f"Q{t.index} [{t.section}, L{t.level}, {t.score if t.score is not None else 0:.1f}/10] "
                     f"{t.question[:300]}\nAnswer: {answer}\nWent well: {t.well or '-'}\nMissing: {t.missing or '-'}")
    return "\n\n".join(lines) or "(no answers)"


def fallback_feedback(session: Session, card: Dict[str, Any]) -> Dict[str, Any]:
    """Closing feedback built from the turns themselves (no model call)."""
    answered = [t for t in session.answered if not t.skipped]
    best = sorted(answered, key=lambda t: -(t.score or 0))
    worst = sorted(session.answered, key=lambda t: (t.score or 0))
    strengths = [t.well or f"Answered the {t.section} question (Q{t.index}) at level {t.level} with "
                            f"{t.score or 0:.1f}/10." for t in best[:3]]
    improvements = [t.missing or f"Revisit the {t.section} question (Q{t.index}): add specifics from your own "
                                 "work and explain why you made each choice." for t in worst[:3]]
    defaults_s = ["You completed the interview and kept going through every question.",
                  "You can build on the topics from your resume that you already know well.",
                  "You practised answering out loud, which is the fastest way to improve."]
    defaults_i = ["Structure answers as context, approach, result (STAR for behavioural questions).",
                  "Name one concrete project detail or decision in every answer.",
                  "Practise the weakest section again with a short 5-question session."]
    strengths = (strengths + defaults_s)[:3]
    improvements = (improvements + defaults_i)[:3]
    summary = (f"Overall score {card['total']}/100 ({card['verdict']}) across {len(session.answered)} questions, "
               f"difficulty trail {card['trail']}.")
    return {"summary": summary, "strengths": strengths, "improvements": improvements, "estimated": True}


def final_feedback(session: Session, card: Dict[str, Any]) -> Dict[str, Any]:
    """Summary, exactly 3 strengths and 3 improvements, grounded in the turns (fast JSON chain, else built from
    the turns)."""
    c = session.config
    if not session.answered:
        return fallback_feedback(session, card)
    try:
        from src.agents.nodes import call_llm_json
        from src.config import TASK_FAST

        parsed, _ = call_llm_json(
            P.INTERVIEWER_REPORT_SYSTEM.format(language_name=c.language_name, script=c.script),
            P.INTERVIEWER_REPORT_USER.format(role=c.role or "(not given)", candidate_level=c.candidate_level,
                                             total=card["total"], verdict=card["verdict"], trail=card["trail"],
                                             turns=_turn_lines(session)[:9_000]),
            task=TASK_FAST)
    except Exception as exc:
        logger.warning("Interview report model unavailable (%s); building it from the turns.", exc.__class__.__name__)
        parsed = None
    base = fallback_feedback(session, card)
    if not parsed:
        return base

    def three(key: str) -> List[str]:
        items = [" ".join(str(x).split())[:300] for x in (parsed.get(key) or []) if str(x).strip()]
        return (items + base[key])[:3]

    summary = " ".join(str(parsed.get("summary") or "").split())[:900] or base["summary"]
    return {"summary": summary, "strengths": three("strengths"), "improvements": three("improvements"),
            "estimated": False}


def practice_config(session: Session) -> Optional[InterviewConfig]:
    """"Practice weak section again": the same resume, role, language and voice, 5 questions on the weakest section
    (a custom plan is not carried over). None when nothing was answered."""
    weak = weakest_section(session)
    if not weak:
        return None
    return InterviewConfig(**{**session.config.to_dict(), "focus": [weak], "total": 5, "section_counts": {}})


def weakest_section(session: Session) -> Optional[str]:
    """The section with the lowest average score (for "Practice Weak Section Again"); never Warm-up."""
    scores: Dict[str, List[float]] = {}
    for t in session.answered:
        if t.section != WARM_UP:
            scores.setdefault(t.section, []).append(t.score or 0.0)
    if not scores:
        return None
    return min(scores, key=lambda s: (sum(scores[s]) / len(scores[s]), s))
