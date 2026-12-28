"""Offline stand-in for every chat model, used ONLY by the Playwright E2E suite (tests/e2e).

It lets the browser tests ask real questions (chat, VaaniSetu) and watch real answers render and stream, with
no network call and no API quota. It switches on only when BOTH hold:
  * SATYASETU_E2E_FAKE_LLM=1, and
  * DATABASE_URL is a temp E2E SQLite file (sqlite:///...satyasetu_e2e_...), the same guard as tests/e2e/seed_db.py,
so a deployed app (Supabase / Postgres, or the normal library/satyasetu.db) can never use it, even by mistake.
While it is on, web search (src/agents/nodes.py: _web_documents) also returns nothing instead of calling DuckDuckGo.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Iterator, List, Optional

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

ENV = "SATYASETU_E2E_FAKE_LLM"
STREAM_DELAY_S = 0.01  # per word: the answer streams in over about a second, like a real model


def enabled() -> bool:
    url = os.getenv("DATABASE_URL", "")
    return os.getenv(ENV) == "1" and url.startswith("sqlite:///") and "satyasetu_e2e_" in url


def _first_human(messages: List[BaseMessage]) -> str:
    return next((str(m.content) for m in messages if getattr(m, "type", "") == "human"), "")


def _resume_terms(text: str) -> List[str]:
    """Concrete words from the resume to quote in fake questions (skills and project names)."""
    body = text.split("<<<", 1)[-1]
    terms = re.findall(r"\b(?:Python|Java|SQL|React|Django|FastAPI|Docker|AWS|PostgreSQL|Redis|Git|Linux|"
                       r"JavaScript|TypeScript|Kubernetes|PyTorch|TensorFlow|Excel|Tableau|C\+\+|Node\.js|MongoDB)\b",
                       body)
    seen: List[str] = []
    for t in terms:
        if t not in seen:
            seen.append(t)
    return seen or ["your main skill"]


def resume_grill_reply(messages: List[BaseMessage]) -> Optional[str]:
    """Deterministic JSON for ResumeGrill calls (src/resume_grill/griller.py), recognised by the RESUMEGRILL_*
    markers in their system prompts; None for any other call. The question set follows the QUESTION_PLAN line, so a
    resume with no internships gets no Experience questions. Replies come wrapped in ```json fences, like real
    models often do, so the JSON repair path is exercised too."""
    system = next((str(m.content) for m in messages if getattr(m, "type", "") == "system"), "")
    user = _first_human(messages)
    if "RESUMEGRILL_QA" in system:
        plan_line = re.search(r"QUESTION_PLAN:\s*(.+)", user)
        plan = re.findall(r"([A-Za-z &]+?)=(\d+)", plan_line.group(1)) if plan_line else []
        terms = _resume_terms(user)
        questions = []
        levels = ["Easy", "Medium", "Hard"]
        for section, n in plan:
            section = section.strip()
            for i in range(int(n)):
                term = terms[(len(questions) + i) % len(terms)]
                questions.append({
                    "section": section,
                    "difficulty": levels[(len(questions)) % 3],
                    "question": f"E2E fake {section} question {i + 1}: walk me through how you used {term}.",
                    "best_answer": (f"I used {term} in my own work. First I set the context: what the problem was and "
                                    "why it mattered. Then I explained my approach step by step, the options I "
                                    "compared and why I chose this one. Finally I described the result honestly and "
                                    "what I would improve next time. This fake answer comes from the offline test "
                                    "model and never calls a real provider."),
                    "what_they_test": f"Depth of understanding of {term}.",
                    "follow_up": f"What would break first if the load on your {term} work doubled?",
                    "tip": "",
                })
        return "```json\n" + json.dumps({"questions": questions}) + "\n```"
    if "RESUMEGRILL_POLISH" in system:
        bullets = re.findall(r"^- (.+)$", user.split("Bullets:", 1)[-1], flags=re.M)
        return json.dumps({"bullets": [f"Delivered: {b.rstrip('.')}" for b in bullets]})
    if "RESUMEGRILL_SUMMARY" in system:
        skills = re.search(r"Skills: (.+)", user)
        return json.dumps({"summary": "E2E fake summary: engineer focused on "
                                      + (skills.group(1)[:80] if skills else "building reliable software") + "."})
    return None


def reply_text(messages: List[BaseMessage]) -> str:
    """A deterministic reply to the last user message: one line if it asks for "short", else several paragraphs
    (long enough to run past the fold on a laptop and a phone). ResumeGrill calls get their own JSON."""
    grill = resume_grill_reply(messages)
    if grill is not None:
        return grill
    question = next((str(m.content) for m in reversed(messages) if getattr(m, "type", "") == "human"), "")
    # The question is the message's first line; context the app adds (sources, files) follows it.
    question = " ".join(next((line for line in question.splitlines() if line.strip()), "").split())[:80]
    if "short" in question.lower():
        return f"E2E fake reply: a short answer to {question}."
    body = ("This paragraph is filler text from the offline test model. It exists so the answer is long enough "
            "to scroll, and it never calls a real provider or uses any quota.")
    return "\n\n".join([f"E2E fake reply to {question}."] + [f"{n}. {body}" for n in range(1, 9)]
                       + ["E2E fake reply ends here."])


class FakeChatModel(BaseChatModel):
    """Answers with `reply_text`; `stream` yields it word by word."""

    model: str = "e2e-fake"

    @property
    def _llm_type(self) -> str:
        return "satyasetu-e2e-fake"

    def _generate(self, messages: List[BaseMessage], stop: Optional[List[str]] = None, run_manager: Any = None,
                  **kwargs: Any) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=reply_text(messages)))])

    def _stream(self, messages: List[BaseMessage], stop: Optional[List[str]] = None, run_manager: Any = None,
                **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        for part in re.split(r"(\s+)", reply_text(messages)):
            if part:
                if part.strip():
                    time.sleep(STREAM_DELAY_S)
                yield ChatGenerationChunk(message=AIMessageChunk(content=part))
