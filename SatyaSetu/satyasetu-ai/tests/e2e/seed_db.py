"""Seed the throwaway E2E database: the admin account (plus an ordinary member) and one usage row with a model fallback.

Run by conftest.py in a subprocess whose environment points DATABASE_URL and SATYASETU_LIBRARY_DIR at a temp
folder, so it can never write to the real library/satyasetu.db. The account name and password come from the
environment (E2E_USERNAME / E2E_PASSWORD), generated fresh for every test run.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
sys.path.insert(0, str(ROOT))

url = os.environ.get("DATABASE_URL", "")
if not url.startswith("sqlite:///") or "satyasetu_e2e_" not in url:
    sys.exit(f"refusing to seed: DATABASE_URL is not a temp E2E SQLite file ({url[:12]}...)")

import accounts  # noqa: E402  (needs ui/ on sys.path)
import library  # noqa: E402

user = accounts.create_user(os.environ["E2E_USERNAME"], os.environ["E2E_PASSWORD"], display_name="E2E Tester")
# A second, ordinary member (the first account is the admin), for the personal Knowledge Base isolation tests.
if os.environ.get("E2E_MEMBER_USERNAME"):
    accounts.create_user(os.environ["E2E_MEMBER_USERNAME"], os.environ["E2E_MEMBER_PASSWORD"],
                         display_name="E2E Member")
library.UserLibrary(user["id"]).log_usage({
    "kind": "search", "mode": "quick", "model": "default", "latency_ms": 1234, "grounded": True,
    "input_tokens": 120, "output_tokens": 80, "llm_calls": 3, "fallbacks": 1,
    "routing": "Auto → gemini-helium (long context / deep analysis) · Fallback → gpt-oss-120b (overloaded)",
})
# One saved Assistant session, so tests can open the in-session view (ask bar pinned to the bottom) without
# calling an LLM. Same shape the scheduler writes.
thread = library.new_thread()
question = "E2E saved question"
thread["messages"] = [
    {"id": library.new_id(), "role": "user", "content": question},
    {"id": library.new_id(), "role": "assistant", "kind": "assistant", "content": "E2E saved answer.",
     "documents": [], "seconds": 0.5, "usage": {},
     "result": {"question": question, "documents": [], "citations": [], "mode": "assistant", "model": None}},
]
library.UserLibrary(user["id"]).save_thread(thread)


# One saved Search session with an answer of every tier (no LLM call), for the trust-badge test.
def search_answer(question: str, content: str, **result) -> list:
    base = {"question": question, "standalone_question": question, "mode": "quick", "model": None,
            "documents": [], "citations": [], "related_questions": [], "sub_queries": [], "retry_count": 0,
            "is_grounded": False, "web_searched": False, "answer_type": "general", "general_reason": "",
            "route": "direct_answer", "latency_ms": 900, "usage": {}, "trace": []}
    return [{"id": library.new_id(), "role": "user", "content": question},
            {"id": library.new_id(), "role": "assistant", "kind": "search", "content": content,
             "result": {**base, **result}, "steps": [], "seconds": 0.9}]


leave_doc = {"id": "hr-1", "content": "Full-time employees get 24 days of paid annual leave per year.",
             "metadata": {"source": "hr_leave_policy.pdf", "page": 2}, "scores": {"rerank": 6.1, "rrf": 0.03}}
web_doc = {"id": "web-0", "content": "The repo rate was kept unchanged at the latest policy meeting.",
           "metadata": {"type": "web", "source": "rbi.org.in", "domain": "rbi.org.in", "url": "https://rbi.org.in/",
                        "title": "RBI policy", "page": None}, "scores": {}}
cite = lambda doc, kind: {"index": 1, "type": kind, "source": doc["metadata"]["source"],  # noqa: E731
                          "page": doc["metadata"]["page"], "url": doc["metadata"].get("url"), "trust": "Web",
                          "snippet": doc["content"]}
tiers = library.new_thread()
tiers["messages"] = (
    search_answer("E2E tiers: annual leave policy", "E2E verified: employees get **24 days** of leave [1].",
                  route="vectorstore", answer_type="verified", is_grounded=True, documents=[leave_doc],
                  citations=[cite(leave_doc, "document")])
    + search_answer("E2E tiers: repo rate today", "E2E web: the repo rate is unchanged [1].",
                    route="web_search", answer_type="web", is_grounded=True, web_searched=True,
                    documents=[web_doc], citations=[cite(web_doc, "web")])
    + search_answer("E2E tiers: explain RAG simply", "E2E general: RAG = retrieval + generation.")
    + search_answer("E2E tiers: Mars travel policy",
                    "> **Not in your documents:** the uploaded documents don't mention this specific policy or "
                    "topic.\n\n**General guidance**\n\nE2E gap: travel policies usually cover approvals.",
                    route="vectorstore", general_reason="kb_gap")
    + search_answer("E2E tiers: news today",
                    "> Live web search was unavailable; answering from general AI knowledge — please "
                    "double-check time-sensitive facts.\n\nE2E web down: general answer.",
                    route="web_search", general_reason="web_unavailable")
    # Knowledge Base only (web search off) and nothing in the documents: the honest fixed reply, 0 sources.
    + search_answer("E2E tiers: weather today, knowledge base only",
                    "I could not find this information in your Knowledge Base. Try uploading the relevant "
                    "document or turning on Web search.", route="vectorstore", answer_type="kb_miss")
)
tiers["title"] = "E2E answer tiers"
library.UserLibrary(user["id"]).save_thread(tiers)

# A long Assistant session (6 turns, far taller than any screen) for the smart auto-scroll tests.
long_answer = "\n\n".join(f"Paragraph {n} of a long saved answer, written so that the session overflows the "
                          "screen on a laptop and on a phone." for n in range(1, 7))
long_thread = library.new_thread()
long_thread["messages"] = []
for n in range(1, 7):
    long_thread["messages"] += [
        {"id": library.new_id(), "role": "user", "content": f"E2E long question {n}", "kind": "assistant"},
        {"id": library.new_id(), "role": "assistant", "kind": "assistant", "content": long_answer, "seconds": 0.5,
         "usage": {}, "result": {"question": f"E2E long question {n}", "documents": [], "citations": [],
                                 "mode": "assistant", "model": None}},
    ]
long_thread["title"] = "E2E long session"
library.UserLibrary(user["id"]).save_thread(long_thread)
print("seeded", user["username"])
