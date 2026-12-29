"""Offline stand-in for every chat model, used ONLY by the Playwright E2E suite (tests/e2e).

It lets the browser tests ask real questions (chat, VaaniSetu, ResumeGrill, AI Interviewer) and watch real answers
render and STREAM word by word (true token streaming through st.write_stream), with no network call and no API quota.
Conversation memory compression (src/memory.py) is deterministic and needs no fake. AI Interviewer turns get a
question in the chosen language and script, a JSON score steered by the answer's length (`interview_score`, so the
difficulty ladder can be tested) and a closing JSON report; the camera monitor reports "not recorded" in a headless
browser and TTS returns no audio, so no real camera, microphone or speaker is needed. It switches on only when BOTH
hold:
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
GRILL_DELAY_S = 0.4    # per ResumeGrill question batch (E2E server only), so the batched progress is visible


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


# Distinct question stems per section, so batch after batch stays clear of the griller's near-duplicate filter.
_STEMS = {
    "Skills": ["what are the core ideas behind {t}", "which mistakes do beginners make with {t}",
               "when would you not choose {t}", "how did you learn {t} and keep it current",
               "explain one advanced feature of {t}", "compare {t} with an alternative you know"],
    "Projects": ["walk me through the architecture you built with {t}", "what was the hardest bug involving {t}",
                 "how would your {t} design hold up at ten times the load", "how did you test the {t} parts",
                 "which trade-off around {t} would you revisit", "how did you deploy and monitor the {t} pieces"],
    "Experience": ["what problem did your team solve using {t}", "describe a decision you owned involving {t}",
                   "how did you handle feedback on your {t} work", "what did shipping {t} code teach you",
                   "describe a production issue you chased in {t}"],
    "Technical": ["design a small service around {t} on a whiteboard", "which data structure fits a {t} lookup best",
                  "write the query or algorithm behind a {t} report", "how does {t} handle concurrency",
                  "find the bottleneck in a slow {t} endpoint", "secure a {t} deployment end to end"],
    "HR & Behavioral": ["tell me about a time {t} work went wrong", "why do you want a role using {t}",
                        "describe a teammate conflict during {t} work", "what is your biggest weakness with {t}",
                        "where do you want to be in three years beyond {t}", "how do you prioritise when {t} "
                        "deadlines clash"],
}


def _grill_chat_reply(system: str, messages: List[BaseMessage]) -> str:
    """The Grill Assistant (src/resume_grill/assistant.py): a short coach reply in the language the system prompt
    asks for, quoting a real term from the redacted resume (so tests can see it is grounded). A quiz request gets
    one mock question; the answer after a mock question gets a score."""
    last = next((str(m.content) for m in reversed(messages) if getattr(m, "type", "") == "human"), "")
    before = [str(m.content) for m in messages if getattr(m, "type", "") == "ai"]
    term = _resume_terms(system.split(">>>", 1)[0])[0]
    lang = re.search(r"LANGUAGE: (.+)", system)
    lang = lang.group(1) if lang else ""
    asked = re.findall(r"\bQ(\d{1,3}) full ideal answer", system)
    if "quiz" in last.lower() or "interview me" in last.lower():
        return f"Mock question 1 (E2E fake): How did you use {term} in your project, and why did you choose it?"
    if before and before[-1].startswith("Mock question"):
        return (f"Score: 6/10\n\nWhat worked: you named {term}.\n\nWhat to improve: say what you built and why.\n\n"
                f"Stronger answer: I used {term} to build the core of my project because it fit the problem.\n\n"
                f"Mock question 2 (E2E fake): What would you change in your {term} work today?")
    if "Hinglish" in lang:   # checked first: the Hinglish instruction also says "do not use Devanagari"
        return f"E2E fake coach: Aapke resume mein {term} hai, toh interview mein uska real use clearly batao."
    if "Devanagari" in lang:
        return f"E2E नकली कोच: आपके रिज़्यूमे में {term} है। इंटरव्यू में इसका असली उपयोग साफ़ बताइए।"
    about = f" about Q{asked[0]}" if asked else ""
    return (f"E2E fake coach reply{about}: your resume lists {term}, so explain what you built with it, why you "
            "chose it and what you would improve. This reply comes from the offline test model.")


def resume_grill_reply(messages: List[BaseMessage]) -> Optional[str]:
    """Deterministic JSON for ResumeGrill calls (src/resume_grill/griller.py), recognised by the RESUMEGRILL_*
    markers in their system prompts; None for any other call. The question set follows the QUESTION_PLAN line
    (one section per batch) and numbers on from the ALREADY_ASKED count, so batch after batch is new: zero repeats.
    Replies come wrapped in ```json fences, like real models often do, so the JSON repair path is exercised too."""
    system = next((str(m.content) for m in messages if getattr(m, "type", "") == "system"), "")
    user = _first_human(messages)
    if "RESUMEGRILL_CHAT" in system:
        return _grill_chat_reply(system, messages)
    if "RESUMEGRILL_QA" in system:
        if enabled():  # in the browser suite, take a moment like a real model so the live progress can be seen
            time.sleep(GRILL_DELAY_S)
        plan_line = re.search(r"QUESTION_PLAN:\s*(.+)", user)
        plan = re.findall(r"([A-Za-z &]+?)=(\d+)", plan_line.group(1)) if plan_line else []
        asked = re.search(r"ALREADY_ASKED in .*?\((\d+)\)", user)
        start = int(asked.group(1)) if asked else 0
        terms = _resume_terms(user)
        questions = []
        levels = ["Easy", "Medium", "Hard"]
        for section, n in plan:
            section = section.strip()
            stems = _STEMS.get(section, _STEMS["Skills"])
            for i in range(int(n)):
                k = start + i
                term = terms[(k // len(stems)) % len(terms)]
                stem = stems[k % len(stems)].format(t=term)
                questions.append({
                    "section": section,
                    "difficulty": levels[k % 3],
                    "question": f"E2E fake #{k + 1:03d}: {stem}?",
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


def _field(text: str, name: str, default: str = "") -> str:
    found = re.search(rf"^{name}:\s*(.+)$", text, flags=re.M)
    return found.group(1).strip() if found else default


def interview_score(answer: str) -> float:
    """The fake evaluator's score, so tests can steer the difficulty ladder: a detailed answer (35+ words, or one
    that talks about a trade-off) scores 8.6 (level up), a medium one (10+ words) 6.0 (hold), a short one 3.0 (down)."""
    words = len(re.findall(r"\w+", answer))
    if words >= 35 or "trade-off" in answer.lower():
        return 8.6
    if words >= 10:
        return 6.0
    return 3.0


def interviewer_reply(messages: List[BaseMessage]) -> Optional[str]:
    """AI Interviewer calls (src/ai_interviewer/engine.py), recognised by the AIINTERVIEWER_* markers: a question in
    the requested language and script that names a real resume term, a JSON evaluation, or the closing JSON report.
    None for any other call."""
    system = next((str(m.content) for m in messages if getattr(m, "type", "") == "system"), "")
    user = _first_human(messages)
    if "AIINTERVIEWER_QUESTION" in system:
        level, section = _field(user, "LEVEL", "1"), _field(user, "SECTION", "Skills")
        number, language = _field(user, "QUESTION_NUMBER", "1"), _field(user, "LANGUAGE_NAME", "English")
        term = _resume_terms(user.split("Resume (redacted):", 1)[-1])[0]
        if language == "Hinglish":
            return f"E2E fake L{level} {section} sawal {number}: Aapne {term} ka use kaise kiya, aur kyun chuna?"
        if language == "Bengali":
            return f"প্রশ্ন {number}, স্তর {level}: আপনি {term} কীভাবে ব্যবহার করেছেন এবং কেন বেছে নিয়েছেন?"
        if language in ("Hindi", "Marathi", "Bhojpuri", "Maithili"):
            return f"प्रश्न {number}, स्तर {level}: आपने अपने प्रोजेक्ट में {term} का उपयोग कैसे किया और इसे क्यों चुना?"
        return (f"E2E fake L{level} {section} question {number}: how did you use {term} in your work, and why did "
                "you choose it?")
    if "AIINTERVIEWER_EVAL" in system:
        answer = user.split("CANDIDATE ANSWER", 1)[-1].split("<<<", 1)[-1].rsplit(">>>", 1)[0]
        score = interview_score(answer)
        term = _resume_terms(user.split("Resume (redacted):", 1)[-1])[0]
        return json.dumps({
            "score": score, "correctness": score, "depth": max(0.0, score - 0.5), "relevance": score,
            "clarity": min(10.0, score + 0.4), "problem_solving": score,
            "well": f"E2E fake: you named {term} and stayed on the question." if score >= 4.5 else "",
            "missing": "E2E fake: add the concrete steps and the result.",
            "ideal_answer": f"I used {term} to build the core of my project. First I explain the problem, then my "
                            "approach and why I chose it, and finally the result and what I would improve."})
    if "AIINTERVIEWER_REPORT" in system:
        return json.dumps({
            "summary": "E2E fake summary: solid basics with room to add specifics from your own projects.",
            "strengths": ["E2E fake strength 1: clear project walkthrough.", "E2E fake strength 2: honest answers.",
                          "E2E fake strength 3: stayed calm on harder follow-ups."],
            "improvements": ["E2E fake improvement 1: add your real results.",
                             "E2E fake improvement 2: structure answers as context, approach, result.",
                             "E2E fake improvement 3: practise the weakest section again."]})
    return None


def reply_text(messages: List[BaseMessage]) -> str:
    """A deterministic reply to the last user message: one line if it asks for "short", else several paragraphs
    (long enough to run past the fold on a laptop and a phone). ResumeGrill and AI Interviewer calls get their own
    replies."""
    grill = resume_grill_reply(messages)
    if grill is not None:
        return grill
    interview = interviewer_reply(messages)
    if interview is not None:
        return interview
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
