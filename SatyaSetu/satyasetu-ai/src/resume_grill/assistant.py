"""The Grill Assistant: a chat coach inside Resume Grill, grounded in ONE resume and the questions generated for it.

It works the same for a resume built in the editor and an uploaded one: both arrive as the grill job's text, which
is redacted here (no name, email, phone or profile links; see PRIVACY.md) before any call. The user's own messages
are redacted the same way. What it can do (all in the system prompt `prompts.RESUMEGRILL_CHAT_SYSTEM`): write new
cross-questions, rewrite or shorten an answer ("make Q3's answer shorter"), run a mock interview one question at a
time with an honest score, explain concepts and give strategy advice.

Language: the reply follows the user's latest message - Devanagari in, Hindi (Devanagari) out; Hindi in Latin letters
(or an explicit "in Hinglish"), Hinglish out; otherwise English. Hindi / Hinglish use the translation chain
(TASK_TRANSLATE, multilingual models first), English the standard RAG chain; both fall back automatically
(src/config.py: get_llm).

Honesty: the prompt forbids invented numbers, companies, internships and implementation details;
`unsupported_numbers` additionally flags any number in a reply that is not in the resume, the questions or the
user's own messages, and the page shows it as a warning under the reply.

History lives only in st.session_state (the page passes it in); nothing here writes to disk.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple

from src.agents import prompts as P
from src.resume_grill.griller import numbers
from src.resume_grill.parser import redact
from src.resume_grill.schema import GrillResult, InterviewQA

MAX_RESUME_CHARS = 9_000         # the resume part of the prompt (free-tier token limits)
MAX_QUESTION_LIST_CHARS = 5_000  # the numbered question list
MAX_FULL_ANSWERS = 3             # full answers included for the questions a message names (Q3, Q12)
MAX_HISTORY_TURNS = 6            # earlier (user, assistant) pairs sent with each message
MAX_TURN_CHARS = 1_500
MAX_MESSAGE_CHARS = 2_000

CHIPS: List[Tuple[str, str]] = [   # (label on the chip, message sent)
    ("5 tough cross-questions on my projects",
     "Give me 5 tough cross-questions on my projects, each with a short ideal answer based only on my resume."),
    ("60-sec Tell me about yourself",
     "Write a 60-second \"Tell me about yourself\" answer from my resume, natural to say out loud."),
    ("Quiz me 1 question at a time",
     "Quiz me: ask me one interview question from my resume at a time, then score my answer honestly."),
    ("Explain my weakest area simply",
     "From my resume and the questions, which area looks weakest for interviews? Explain it simply and tell me "
     "what to revise first."),
]

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_LATIN = re.compile(r"[A-Za-z]")
_HINGLISH_WORDS = {
    "hai", "hain", "kya", "kaise", "kaisa", "kaun", "kyun", "kyon", "mera", "meri", "mere", "mujhe", "muje", "karo",
    "kar", "karna", "karke", "batao", "bataiye", "bata", "nahi", "nahin", "aur", "ke", "ki", "ko", "se", "hoon", "hu",
    "tum", "aap", "aapka", "apna", "apne", "chahiye", "matlab", "accha", "acha", "thoda", "zyada", "jaldi", "sawal",
    "jawab", "samjhao", "samjha", "likho", "bolo", "wala", "wali", "abhi", "kuch", "bhi", "yeh", "ye", "woh", "toh",
    "agar", "lekin", "kyunki", "dijiye", "do", "dena", "mein", "main", "hoga", "hogi", "raha", "rahi", "gaya",
}
# Words that are also common English (or code) and alone must not flip a message to Hinglish.
_AMBIGUOUS = {"do", "main", "to", "me", "ye", "ko", "se", "ki", "hu", "bata"}


def detect_language(message: str) -> str:
    """"hindi", "hinglish" or "english" for the reply, from the user's latest message."""
    text = message or ""
    low = text.lower()
    if re.search(r"\bhinglish\b", low):
        return "hinglish"
    if re.search(r"\b(?:in|into)\s+hindi\b", low) or "हिंदी में" in text or "हिन्दी में" in text:
        return "hindi"
    deva, latin = len(_DEVANAGARI.findall(text)), len(_LATIN.findall(text))
    if deva and deva >= latin * 0.3:
        return "hindi"
    words = re.findall(r"[a-z]+", low)
    strong = sum(1 for w in words if w in _HINGLISH_WORDS and w not in _AMBIGUOUS)
    weak = sum(1 for w in words if w in _AMBIGUOUS)
    if strong >= 2 or (strong == 1 and weak >= 1):
        return "hinglish"
    return "english"


def referenced_questions(message: str, count: int) -> List[int]:
    """Question numbers the message names ("Q3", "q 12", "question 4"), in order, without duplicates."""
    out: List[int] = []
    for m in re.finditer(r"\b(?:q|question|sawal)\s*#?\s*(\d{1,3})\b", message or "", re.I):
        n = int(m.group(1))
        if n not in out:
            out.append(n)
    return out


def question_list(questions: Sequence[InterviewQA], limit: int = MAX_QUESTION_LIST_CHARS) -> str:
    """'Q1 [Skills · Easy] ...' lines, numbered exactly as the page and the Prep Kit number them."""
    lines, used = [], 0
    for n, q in enumerate(questions, 1):
        line = f"Q{n} [{q.section} · {q.difficulty}] {q.question}"
        if used + len(line) > limit:
            lines.append(f"... and {len(questions) - n + 1} more (ask about them by number).")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines) if lines else "(none generated yet)"


def full_answers(questions: Sequence[InterviewQA], wanted: Sequence[int]) -> str:
    out = []
    for n in list(wanted)[:MAX_FULL_ANSWERS]:
        if 1 <= n <= len(questions):
            q = questions[n - 1]
            out.append(f"Q{n} full ideal answer: {q.best_answer}\nWhat it tests: {q.what_they_test}\n"
                       f"Likely follow-up: {q.follow_up}")
        else:
            out.append(f"Q{n} does not exist (there are {len(questions)} questions).")
    return ("\nReferenced questions:\n" + "\n\n".join(out)) if out else ""


def build_messages(resume_text: str, name: str, result: Optional[GrillResult], history: Sequence[Dict[str, str]],
                   message: str) -> Tuple[list, str]:
    """(LangChain messages, language) for one chat turn. Everything sent is redacted: the resume, the questions,
    the history and the new message (the candidate's name and contacts never leave the app)."""
    from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

    questions = list(result.questions) if result else []
    language = detect_language(message)
    safe = lambda text, limit: redact(str(text or ""), name)[:limit]  # noqa: E731
    system = P.RESUMEGRILL_CHAT_SYSTEM.format(
        language=P.RESUMEGRILL_CHAT_LANGUAGES[language],
        resume=safe(resume_text, MAX_RESUME_CHARS) or "(empty)",
        count=len(questions),
        questions=safe(question_list(questions), MAX_QUESTION_LIST_CHARS + 200),
        answers=safe(full_answers(questions, referenced_questions(message, len(questions))), 6_000),
    )
    from src.memory import compress_turns

    # Long chats: the older turns go as one short extractive summary (redacted like everything else).
    summary, recent = compress_turns(history, user_key="user", ai_key="assistant", keep_recent=MAX_HISTORY_TURNS)
    if summary:
        system += "\n\n" + safe(summary, 2_000)
    out: list = [SystemMessage(content=system)]
    for turn in list(recent)[-MAX_HISTORY_TURNS:]:
        out.append(HumanMessage(content=safe(turn.get("user"), MAX_TURN_CHARS)))
        out.append(AIMessage(content=safe(turn.get("assistant"), MAX_TURN_CHARS)))
    out.append(HumanMessage(content=safe(message, MAX_MESSAGE_CHARS)))
    return out, language


def _text(chunk: Any) -> str:
    content = getattr(chunk, "content", chunk)
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def stream_reply(messages: list, language: str, *, llm: Any = None, usage: Optional[Dict[str, Any]] = None
                 ) -> Iterator[str]:
    """Stream the reply through the free Auto router (fallback across models before the first chunk). Token usage
    and routing notes are added to `usage` at the end."""
    from src.config import TASK_RAG, TASK_TRANSLATE, get_llm

    model = llm if llm is not None else get_llm(task=TASK_TRANSLATE if language != "english" else TASK_RAG,
                                                temperature=0.5)
    from src.config import LLMConfigError, failure_kind

    total, produced = None, []
    try:
        try:
            for chunk in model.stream(messages):
                total = chunk if total is None else total + chunk
                text = _text(chunk)
                if text:
                    produced.append(text)
                    yield text
        except Exception as exc:
            # Graceful non-streaming fallback, only before the first token and only for a streaming-specific error
            # (a quota / outage error already went through the whole chain).
            if produced or isinstance(exc, LLMConfigError) or failure_kind(exc) is not None:
                raise
            total = model.invoke(messages)
            text = _text(total)
            if text:
                produced.append(text)
                yield text
    finally:
        if usage is not None:
            meta = getattr(total, "usage_metadata", None) or {}
            usage["llm_calls"] = usage.get("llm_calls", 0) + 1
            usage["input_tokens"] = usage.get("input_tokens", 0) + int(
                meta.get("input_tokens") or sum(len(_text(m)) for m in messages) // 4)
            usage["output_tokens"] = usage.get("output_tokens", 0) + int(
                meta.get("output_tokens") or len("".join(produced)) // 4)
            events = list(getattr(model, "events", None) or [])
            if events:
                usage["routing"] = list(usage.get("routing") or []) + events
                usage["fallbacks"] = int(usage.get("fallbacks") or 0) + int(getattr(model, "fallbacks", 0) or 0)


def unsupported_numbers(reply: str, resume_text: str, result: Optional[GrillResult],
                        history: Sequence[Dict[str, str]], message: str) -> List[str]:
    """Numbers in a reply that appear nowhere in the resume, the generated Q&A or the user's own messages: shown
    as a warning under the reply so the user never repeats an invented metric in an interview."""
    source = [resume_text, message] + [t.get("user", "") for t in history]
    if result:
        source += [f"{q.question} {q.best_answer} {q.what_they_test} {q.follow_up} {q.tip}" for q in result.questions]
    found = numbers(reply) - numbers(" ".join(source))
    # "Score: 7/10", "Q3", list numbering and durations like "60-second" are the coach's own, not claims.
    found -= {"10", "60", "90", "30", "45", "120"}
    return sorted(found, key=lambda n: (len(n), n))
