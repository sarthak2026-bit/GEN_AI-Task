"""Conversation memory compression: keep long chats fast and inside the free tiers' token-per-minute limits.

When a conversation grows past `COMPRESS_AFTER_TURNS` (question, answer) pairs, the older turns are folded into one
short factual summary that goes to the model in place of the full text; the newest `KEEP_RECENT_TURNS` stay
verbatim. The user still sees the whole history on screen: only what is SENT shrinks.

The summary is extractive and deterministic (the first sentence of every older question and answer, cut to a fixed
size), so compressing costs no extra LLM call, no latency and no quota, and it never invents anything: every word in
it was said in the conversation. Used by the Assistant chat (ui/chat_engine.py), the Grill Assistant
(src/resume_grill/assistant.py) and the AI Interviewer (src/ai_interviewer/engine.py).

    summary, recent = compress_turns(turns)           # turns: [{"question": ..., "answer": ...}, ...]
    summary, recent = compress_turns(turns, user_key="user", ai_key="assistant")
"""

from __future__ import annotations

import re
from typing import Dict, List, Sequence, Tuple

COMPRESS_AFTER_TURNS = 8   # compress once the conversation has more pairs than this
KEEP_RECENT_TURNS = 6      # newest pairs always sent verbatim
MAX_SUMMARY_CHARS = 1_800  # the whole summary (a few hundred tokens at most)
QUESTION_CHARS = 160
ANSWER_CHARS = 220

SUMMARY_HEADER = "Summary of the earlier conversation (older turns, compressed; the newest turns follow in full):"

_SENTENCE = re.compile(r"(?<=[.!?।])\s+")
_MARKDOWN = re.compile(r"[*_#>`|]+|\[(\d+)\]")


def _first_sentence(text: str, limit: int) -> str:
    """The first sentence of `text` (markdown and citation markers stripped), at most `limit` characters."""
    flat = " ".join(_MARKDOWN.sub("", str(text or "")).split())
    if not flat:
        return ""
    first = _SENTENCE.split(flat, 1)[0]
    if len(first) > limit:
        first = first[: limit - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return first


def summarize_turns(turns: Sequence[Dict[str, str]], *, user_key: str = "question", ai_key: str = "answer",
                    max_chars: int = MAX_SUMMARY_CHARS) -> str:
    """A bullet list with one line per older turn: what the user asked and the gist of the reply. When it would
    run past `max_chars` the OLDEST lines are dropped first (and counted), never the newer ones."""
    lines: List[str] = []
    for turn in turns:
        asked = _first_sentence(turn.get(user_key, ""), QUESTION_CHARS)
        said = _first_sentence(turn.get(ai_key, ""), ANSWER_CHARS)
        if not asked and not said:
            continue
        lines.append(f"- User: {asked or '(no text)'} → Reply: {said or '(no text)'}")
    dropped = 0
    while lines and len("\n".join(lines)) > max_chars:
        lines.pop(0)
        dropped += 1
    if dropped:
        lines.insert(0, f"- ({dropped} even older turn{'s' if dropped != 1 else ''} left out)")
    return "\n".join(lines)


def compress_turns(turns: Sequence[Dict[str, str]], *, user_key: str = "question", ai_key: str = "answer",
                   compress_after: int = COMPRESS_AFTER_TURNS, keep_recent: int = KEEP_RECENT_TURNS
                   ) -> Tuple[str, List[Dict[str, str]]]:
    """(summary text, recent turns). Short conversations come back unchanged with an empty summary."""
    turns = list(turns or [])
    if len(turns) <= compress_after:
        return "", turns
    keep = max(1, min(keep_recent, len(turns)))
    older, recent = turns[:-keep], turns[-keep:]
    body = summarize_turns(older, user_key=user_key, ai_key=ai_key)
    return (f"{SUMMARY_HEADER}\n{body}" if body else ""), recent


def sent_chars(summary: str, turns: Sequence[Dict[str, str]], *, user_key: str = "question",
               ai_key: str = "answer") -> int:
    """Characters that will be sent for this history (for tests and the usage meter)."""
    return len(summary) + sum(len(str(t.get(user_key, ""))) + len(str(t.get(ai_key, ""))) for t in turns)
