"""Unit tests for 3-tier answer routing with no dead ends (src/graph.py, src/agents/nodes.py).

Tier 1 vectorstore (verified, cited), Tier 2 web_search (cited web), Tier 3 direct_answer (General AI), plus the
Knowledge base / Web search toggles (use_kb / use_web: strict Knowledge Base only, web only, both off). Every
test runs the real compiled LangGraph; the LLM, the retriever and DuckDuckGo are fakes, so there is no network
and no API quota. Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

from langchain_core.messages import AIMessage, HumanMessage  # noqa: E402

from src import config as C  # noqa: E402
from src.agents import nodes as N  # noqa: E402
from src.agents import prompts as P  # noqa: E402
from src.cache import answer_cache  # noqa: E402
from src.graph import run_query  # noqa: E402

REFUSAL = "could not find sufficient verified evidence"

LEAVE_DOC = {
    "id": "hr-1",
    "content": "Full-time employees get 24 days of paid annual leave per calendar year.",
    "metadata": {"source": "hr_leave_policy.pdf", "page": 2},
    "scores": {"rerank": 6.1, "rrf": 0.03},
}
TRAVEL_DOC = {  # off-topic for a "Mars travel" question: the grader rejects it
    "id": "travel-1",
    "content": "Domestic business travel is booked through the travel desk.",
    "metadata": {"source": "travel_sop.pdf", "page": 1},
    "scores": {"rerank": -3.0, "rrf": 0.01},
}
WEB_DOC = {
    "id": "web-0",
    "content": "The RBI kept the repo rate at 5.5% in its latest policy meeting.",
    "metadata": {"type": "web", "source": "rbi.org.in", "domain": "rbi.org.in", "url": "https://rbi.org.in/x",
                 "title": "RBI policy", "page": None},
    "scores": {},
}


class FakeLLM:
    """Stands in for get_llm(): plain-text General AI answers; records the task and the messages it got."""

    def __init__(self, owner: "Harness", task: Optional[str]) -> None:
        self.owner, self.task = owner, task

    def invoke(self, messages, config=None, **kwargs):
        self.owner.general_calls.append({"task": self.task, "messages": list(messages)})
        if self.owner.general_error:
            raise self.owner.general_error
        return AIMessage(content=self.owner.general_text)


class Harness:
    """Fakes for one pipeline run. `route` is what the LLM router answers; `grades` what the grader says."""

    def __init__(self, route: str, *, docs: Optional[List[Dict[str, Any]]] = None, relevant: bool = True,
                 grounded: bool = True, web: Any = None, router_error: bool = False) -> None:
        self.route, self.docs, self.relevant, self.grounded = route, docs or [], relevant, grounded
        self.web, self.router_error = web, router_error
        self.general_text = "## Rich answer\n\nA complete, structured explanation with an example."
        self.general_error: Optional[Exception] = None
        self.general_calls: List[Dict[str, Any]] = []
        self.retrievals = 0
        self.web_calls = 0
        self.router_calls = 0
        self.owner_scopes: List[Any] = []  # the owner scope of every retrieval (personal Knowledge Bases)

    # --- fakes -----------------------------------------------------------------------------------------
    def call_llm_json(self, system: str, user: str, temperature: float = 0.0, fast: bool = False,
                      task: Optional[str] = None):
        if system == P.CONTEXTUALIZE_SYSTEM:
            return {"standalone_question": user.rsplit("Follow-up message: ", 1)[-1]}, ""
        if system == P.ROUTER_SYSTEM:
            self.router_calls += 1
            if self.router_error:
                raise RuntimeError("router model down")
            return {"datasource": self.route, "reasoning": "test"}, ""
        if system == P.GRADER_SYSTEM:
            ids = [int(n) for n in re.findall(r"^\[(\d+)\] \(", user, re.MULTILINE)]
            return {"grades": [{"id": i, "relevant": "yes" if self.relevant else "no"} for i in ids]}, ""
        if system == P.REWRITER_SYSTEM:
            return {"rewritten_query": f"rewritten {self.retrievals}"}, ""
        if system.startswith(P.GENERATOR_SYSTEM):
            return {"answer": "Full-time employees get **24 days** of paid annual leave [1]."}, ""
        if system == P.HALLUCINATION_SYSTEM:
            return {"grounded": "yes" if self.grounded else "no", "answers_question": "yes",
                    "unsupported_claims": [] if self.grounded else ["made up"]}, ""
        if system == P.RELATED_SYSTEM:
            return {"questions": ["Can leave be carried forward?"]}, ""
        raise AssertionError(f"unexpected prompt: {system[:60]}")

    def get_llm(self, temperature: float = 0.0, model_override=None, fast: bool = False, task=None):
        return FakeLLM(self, task)

    def retriever(self):
        harness = self

        class _Retriever:
            def retrieve(self, query, final_k=None, sub_queries=None, sources=None, owners=None):
                harness.retrievals += 1
                harness.owner_scopes.append(owners)
                return [dict(d) for d in harness.docs]

        return _Retriever()

    def web_documents(self, query: str, start_index: int = 0):
        self.web_calls += 1
        if isinstance(self.web, Exception):
            raise self.web
        return list(self.web or [])

    # --- run -------------------------------------------------------------------------------------------
    def run(self, question: str, **kwargs) -> Dict[str, Any]:
        with mock.patch.object(N, "call_llm_json", self.call_llm_json), \
                mock.patch.object(N, "get_llm", self.get_llm), \
                mock.patch.object(N, "record_usage", lambda response: None), \
                mock.patch.object(N, "get_retriever", self.retriever), \
                mock.patch.object(N, "_web_documents", self.web_documents):
            return run_query(question, **kwargs)


class AnswerChecks(unittest.TestCase):
    def assert_no_dead_end(self, result: Dict[str, Any]) -> None:
        self.assertTrue(result["answer"].strip())
        self.assertNotIn(REFUSAL, result["answer"].lower())
        self.assertNotIn("fallback", [t["node"] for t in result["trace"]])

    def assert_general_ai(self, result: Dict[str, Any], reason: str = "") -> None:
        self.assert_no_dead_end(result)
        self.assertEqual(result["answer_type"], "general")
        self.assertEqual(result["general_reason"], reason)
        self.assertFalse(result["is_grounded"], "a General AI answer must never be labelled grounded")
        self.assertEqual(result["citations"], [], "no fake citations on General AI answers")
        self.assertEqual(result["documents"], [])
        self.assertFalse(answer_cache.cacheable(result, None), "General AI answers must not be cached")


# ---------------------------------------------------------------------------------------------------------
# Tier 1: enterprise documents
# ---------------------------------------------------------------------------------------------------------

class Tier1KnowledgeBase(AnswerChecks):
    def test_annual_leave_policy_is_verified_grounded_with_citation(self):
        h = Harness("vectorstore", docs=[LEAVE_DOC])
        result = h.run("What is the annual leave policy for full-time employees?")
        self.assertEqual(result["route"], "vectorstore")
        self.assertEqual(result["answer_type"], "verified")
        self.assertTrue(result["is_grounded"])
        self.assertEqual([c["source"] for c in result["citations"]], ["hr_leave_policy.pdf"])
        self.assertIn("[1]", result["answer"])
        self.assertTrue(answer_cache.cacheable(result, None), "verified KB answers stay cacheable")
        self.assertEqual(h.general_calls, [], "Tier 1 must not fall through to General AI")
        self.assertIn("hallucination_check", [t["node"] for t in result["trace"]])

    def test_uncovered_policy_gets_one_line_notice_plus_general_guidance(self):
        h = Harness("vectorstore", docs=[TRAVEL_DOC], relevant=False)
        result = h.run("What is the company's Mars travel policy?")
        self.assert_general_ai(result, "kb_gap")
        self.assertEqual(result["route"], "vectorstore")
        self.assertEqual(h.retrievals, 1 + C.get_settings().max_retries, "kept the 2 query rewrites")
        first_line = result["answer"].split("\n\n")[0]
        self.assertEqual(first_line, P.KB_GAP_NOTE)
        self.assertNotIn("\n", first_line, "the notice is one short line")
        self.assertIn(P.GENERAL_GUIDANCE_HEADING, result["answer"])
        self.assertIn("Rich answer", result["answer"])
        self.assertEqual(h.web_calls, 0, "a company-specific gap is not sent to the public web")
        system = h.general_calls[0]["messages"][0].content
        self.assertIn("Never state or guess this specific company's actual rule", system)

    def test_persistent_hallucination_hands_over_to_general_ai_not_a_refusal(self):
        h = Harness("vectorstore", docs=[LEAVE_DOC], grounded=False)
        result = h.run("How many days of paid annual leave do I get?")
        self.assert_general_ai(result, "kb_unverified")
        self.assertTrue(result["answer"].startswith(P.KB_UNVERIFIED_NOTE))
        checks = [t for t in result["trace"] if t["node"] == "hallucination_check"]
        self.assertEqual(len(checks), 1 + C.get_settings().max_retries, "strict regeneration still runs first")


# ---------------------------------------------------------------------------------------------------------
# Tier 2: web search
# ---------------------------------------------------------------------------------------------------------

class Tier2WebSearch(AnswerChecks):
    def test_web_results_give_a_cited_web_search_answer(self):
        h = Harness("web_search", web=[WEB_DOC])
        result = h.run("What is the RBI repo rate today?")
        self.assertEqual(result["answer_type"], "web")
        self.assertTrue(result["is_grounded"])
        self.assertTrue(result["web_searched"])
        self.assertEqual(result["citations"][0]["type"], "web")
        self.assertFalse(answer_cache.cacheable(result, None), "live web answers go stale: never cached")

    def test_duckduckgo_failure_falls_back_to_general_ai_with_honest_note(self):
        for label, web in (("rate-limited", RuntimeError("202 Ratelimit")), ("empty", [])):
            with self.subTest(label):
                h = Harness("web_search", web=web)
                result = h.run("Latest news on the Indian stock market today?")
                self.assert_general_ai(result, "web_unavailable")
                self.assertEqual(h.web_calls, 1)
                self.assertTrue(result["answer"].startswith(P.WEB_UNAVAILABLE_NOTE))
                self.assertIn("Live web search was unavailable; answering from general AI knowledge",
                              result["answer"])
                self.assertIn("Rich answer", result["answer"])
                self.assertNotIn("generate", [t["node"] for t in result["trace"]])


# ---------------------------------------------------------------------------------------------------------
# Tier 3: General AI
# ---------------------------------------------------------------------------------------------------------

class Tier3GeneralAI(AnswerChecks):
    def test_general_questions_skip_retrieval_and_get_a_rich_answer(self):
        for question in ("Explain RAG simply",
                         "Write a Python binary search",
                         "Bhai placement ki taiyari kaise karu? Career advice chahiye",
                         "Compare SQL vs NoSQL"):
            with self.subTest(question):
                h = Harness("direct_answer", docs=[LEAVE_DOC])
                result = h.run(question)
                self.assert_general_ai(result)
                self.assertEqual(result["route"], "direct_answer")
                self.assertEqual(result["answer"], h.general_text, "no notice on a plain General AI answer")
                self.assertEqual(h.retrievals, 0, "the PDF retriever is skipped")
                self.assertNotIn("hallucination_check", [t["node"] for t in result["trace"]])
                messages = h.general_calls[0]["messages"]
                self.assertEqual(messages[-1].content, question, "answers the question as typed")
                self.assertIn("SAME language AND SCRIPT", messages[0].content)
                self.assertIn("Latin letters only, never in Devanagari", messages[0].content)

    def test_model_routing_per_kind_of_general_question(self):
        cases = {
            "Explain machine learning": (C.TASK_RAG, C.TASK_RAG),          # gpt-oss-120b first
            "Write a Python binary search": (C.TASK_RAG, C.TASK_LONG),     # RoutedLLM moves code to gemini-helium
            "Translate 'good morning' into Bengali": (C.TASK_TRANSLATE, C.TASK_TRANSLATE),  # flash-lite first
            "मशीन लर्निंग क्या है?": (C.TASK_TRANSLATE, C.TASK_TRANSLATE),
        }
        for question, (task, effective) in cases.items():
            with self.subTest(question):
                h = Harness("direct_answer")
                h.run(question)
                call = h.general_calls[0]
                self.assertEqual(call["task"], task)
                self.assertEqual(C.classify_task(call["messages"], call["task"])[0], effective)
        h = Harness("direct_answer")
        h.run("Explain transformers in depth", mode="deep")
        self.assertEqual(h.general_calls[0]["task"], C.TASK_LONG)

    def test_follow_up_keeps_conversation_context(self):
        h = Harness("direct_answer")
        history = [{"question": "Explain RAG simply", "answer": "RAG = retrieval + generation."}]
        result = h.run("Now give me a Python example of it", chat_history=history)
        self.assert_general_ai(result)
        messages = h.general_calls[0]["messages"]
        self.assertEqual([type(m) for m in messages[1:]], [HumanMessage, AIMessage, HumanMessage])
        self.assertEqual(messages[1].content, "Explain RAG simply")
        self.assertIn("contextualize", [t["node"] for t in result["trace"]])

    def test_all_models_down_gives_an_honest_busy_message(self):
        h = Harness("direct_answer")
        h.general_error = RuntimeError("all models failed")
        result = h.run("Explain RAG simply")
        self.assertEqual(result["answer"], P.MODELS_BUSY_ANSWER)
        self.assertNotIn(REFUSAL, result["answer"].lower())
        self.assertFalse(answer_cache.cacheable(result, None))


# ---------------------------------------------------------------------------------------------------------
# Router robustness
# ---------------------------------------------------------------------------------------------------------

class RouterFallback(unittest.TestCase):
    def test_keyword_router_when_the_llm_router_fails(self):
        cases = {
            "What is the annual leave policy?": "vectorstore",
            "What is the company's Mars travel policy?": "vectorstore",
            "Latest cricket score today": "web_search",
            "Explain RAG simply": "direct_answer",
            "Write a Python binary search": "direct_answer",
            "Placement ki taiyari kaise karu?": "direct_answer",
            "hi": "direct_answer",
        }
        for question, route in cases.items():
            with self.subTest(question):
                self.assertEqual(N.heuristic_route(question), route)
                result = Harness("ignored", docs=[LEAVE_DOC], router_error=True,
                                 web=[WEB_DOC]).run(question)
                self.assertEqual(result["route"], route)
                self.assertNotIn(REFUSAL, result["answer"].lower())

    def test_attached_documents_send_document_questions_to_the_knowledge_base(self):
        self.assertEqual(N.heuristic_route("Summarise this", has_documents=True), "vectorstore")
        self.assertEqual(N.heuristic_route("Summarise this", has_documents=False), "direct_answer")

    def test_router_aliases(self):
        h = Harness("general_ai")
        self.assertEqual(h.run("Explain RAG simply")["route"], "direct_answer")


class CacheRules(unittest.TestCase):
    def test_only_verified_knowledge_base_answers_are_cacheable(self):
        base = {"is_grounded": True, "web_searched": False, "route": "vectorstore", "answer": "x"}
        self.assertTrue(answer_cache.cacheable(dict(base, answer_type="verified"), None))
        self.assertTrue(answer_cache.cacheable(base, None), "results saved before answer types existed")
        self.assertFalse(answer_cache.cacheable(dict(base, answer_type="general"), None))
        self.assertFalse(answer_cache.cacheable(dict(base, answer_type="web"), None))
        self.assertFalse(answer_cache.cacheable(dict(base, answer_type="verified"), [{"question": "q"}]))


LIVE_QUESTIONS = ("What is today's weather in Delhi?", "What is the latest Python version?")


class KnowledgeBaseOnly(AnswerChecks):
    """use_kb=True, use_web=False: documents only. Never DuckDuckGo, never General AI."""

    def assert_kb_miss(self, result: Dict[str, Any], harness: Harness) -> None:
        self.assertEqual(result["answer"], P.KB_ONLY_MISS_ANSWER)
        self.assertIn("could not find this information in your knowledge base", result["answer"].lower())
        self.assertEqual(result["answer_type"], "kb_miss")
        self.assertFalse(result["is_grounded"], "a miss must never be labelled Verified grounded")
        self.assertFalse(result["web_searched"])
        self.assertEqual(result["documents"], [], "0 sources")
        self.assertEqual(result["citations"], [])
        self.assertEqual(harness.web_calls, 0, "DuckDuckGo must never be called with web search off")
        self.assertEqual(harness.general_calls, [], "no General AI fallback in Knowledge Base only mode")
        nodes = [t["node"] for t in result["trace"]]
        self.assertIn("kb_not_found", nodes)
        self.assertNotIn("direct_answer", nodes)
        self.assertNotIn("web_search", nodes)

    def test_live_questions_never_call_duckduckgo(self):
        for question in LIVE_QUESTIONS:
            for mode in ("quick", "pro", "deep"):
                with self.subTest(question=question, mode=mode):
                    # The LLM router would send these to the web, and DuckDuckGo would answer: both must be ignored.
                    h = Harness("web_search", docs=[], web=[WEB_DOC])
                    result = h.run(question, mode=mode, use_kb=True, use_web=False)
                    self.assertEqual(h.router_calls, 0, "the toggles decide the route: no router call")
                    self.assertEqual(result["route"], "vectorstore")
                    self.assertGreaterEqual(h.retrievals, 1, "the knowledge base is searched")
                    self.assert_kb_miss(result, h)

    def test_question_not_in_the_knowledge_base_gets_the_honest_message(self):
        # The router would pick General AI for this one: Knowledge Base only must not.
        h = Harness("direct_answer", docs=[TRAVEL_DOC], relevant=False, web=[WEB_DOC])
        result = h.run("What is the leave policy for Mars travel?", use_kb=True, use_web=False)
        self.assertEqual(h.retrievals, 3, "full RAG: the first search plus 2 query-rewrite retries")
        self.assertEqual(result["retry_count"], 2)
        self.assert_kb_miss(result, h)

    def test_matching_evidence_gives_a_cited_verified_grounded_answer(self):
        for mode in ("quick", "deep"):
            with self.subTest(mode=mode):
                h = Harness("web_search", docs=[LEAVE_DOC], web=[WEB_DOC])
                result = h.run("How many days of paid annual leave do full-time employees get?", mode=mode,
                               use_kb=True, use_web=False)
                self.assertEqual(result["answer_type"], "verified")
                self.assertTrue(result["is_grounded"])
                self.assertIn("[1]", result["answer"])
                self.assertEqual(result["citations"][0]["index"], 1)
                self.assertEqual(result["citations"][0]["source"], "hr_leave_policy.pdf")
                self.assertFalse(result["web_searched"])
                self.assertTrue(all(d["metadata"].get("type") != "web" for d in result["documents"]))
                self.assertEqual(h.web_calls, 0, "Deep Research adds no web sources with web search off")
                self.assertEqual(h.general_calls, [])
                self.assertTrue(answer_cache.cacheable(result, []), "a verified KB answer stays cacheable")

    def test_unverifiable_answer_gets_an_honest_message_not_general_ai(self):
        h = Harness("vectorstore", docs=[LEAVE_DOC], grounded=False)
        result = h.run("How many days of paid annual leave do full-time employees get?", use_kb=True,
                       use_web=False)
        self.assertEqual(result["answer"], P.KB_ONLY_UNVERIFIED_ANSWER)
        self.assertEqual(result["answer_type"], "kb_miss")
        self.assertFalse(result["is_grounded"])
        self.assertEqual(result["documents"], [])
        self.assertEqual(result["citations"], [])
        self.assertEqual(h.web_calls, 0)
        self.assertEqual(h.general_calls, [])
        self.assertFalse(answer_cache.cacheable(result, []), "a miss is never cached")

    def test_writer_failure_is_not_reported_as_missing_from_the_documents(self):
        h = Harness("vectorstore", docs=[LEAVE_DOC])
        original = h.call_llm_json

        def failing_writer(system, user, **kwargs):
            if system.startswith(P.GENERATOR_SYSTEM):
                raise RuntimeError("every model rate-limited")
            return original(system, user, **kwargs)

        h.call_llm_json = failing_writer
        result = h.run("How many days of paid annual leave do full-time employees get?", use_kb=True,
                       use_web=False)
        self.assertEqual(result["answer"], P.MODELS_BUSY_ANSWER)
        self.assertNotEqual(result["answer_type"], "verified")
        self.assertEqual(h.web_calls, 0)
        self.assertEqual(h.general_calls, [])

    def test_follow_up_in_knowledge_base_only_mode(self):
        h = Harness("web_search", docs=[])
        result = h.run("And what about today's weather?", use_kb=True, use_web=False,
                       chat_history=[{"question": "Leave days?", "answer": "24 days [1]."}])
        self.assert_kb_miss(result, h)


class WebOnly(AnswerChecks):
    """use_kb=False, use_web=True: never the knowledge base; web search, then General AI as the fallback."""

    def test_knowledge_base_is_never_searched(self):
        for route in ("vectorstore", "web_search"):
            with self.subTest(router_says=route):
                h = Harness(route, docs=[LEAVE_DOC], web=[WEB_DOC])
                result = h.run("What is the RBI repo rate?", use_kb=False, use_web=True)
                self.assertEqual(h.retrievals, 0, "retriever must not be called with the knowledge base off")
                self.assertEqual(result["route"], "web_search")
                self.assertEqual(h.web_calls, 1)
                self.assertEqual(result["answer_type"], "web")

    def test_web_failure_falls_back_to_general_ai(self):
        h = Harness("vectorstore", docs=[LEAVE_DOC], web=RuntimeError("ddg rate limit"))
        result = h.run("How many leave days do I get?", use_kb=False, use_web=True)
        self.assertEqual(h.retrievals, 0)
        self.assert_general_ai(result, "web_unavailable")

    def test_pro_and_deep_never_search_the_knowledge_base(self):
        for mode in ("pro", "deep"):
            with self.subTest(mode=mode):
                h = Harness("vectorstore", docs=[LEAVE_DOC], web=[WEB_DOC])
                result = h.run("How many leave days do I get?", mode=mode, use_kb=False, use_web=True)
                self.assertEqual(h.retrievals, 0)
                self.assertNotIn("plan", [t["node"] for t in result["trace"]])
                self.assertNotIn("retrieve", [t["node"] for t in result["trace"]])


class BothOff(AnswerChecks):
    """use_kb=False, use_web=False: straight to General AI."""

    def test_no_retrieval_and_no_web_search(self):
        for question in (*LIVE_QUESTIONS, "How many days of paid annual leave do full-time employees get?"):
            with self.subTest(question=question):
                h = Harness("vectorstore", docs=[LEAVE_DOC], web=[WEB_DOC])
                result = h.run(question, use_kb=False, use_web=False)
                self.assertEqual(h.retrievals, 0)
                self.assertEqual(h.web_calls, 0)
                self.assertEqual(h.router_calls, 0)
                self.assertEqual(result["route"], "direct_answer")
                self.assertEqual(len(h.general_calls), 1)
                self.assert_general_ai(result, "")


class BothOnUnchanged(AnswerChecks):
    """The default (both on) keeps the 3-tier routing, router call included."""

    def test_default_flags_match_explicit_both_on(self):
        for route, kwargs in (("vectorstore", {"docs": [LEAVE_DOC]}), ("web_search", {"web": [WEB_DOC]}),
                              ("direct_answer", {})):
            with self.subTest(route=route):
                a, b = Harness(route, **kwargs), Harness(route, **kwargs)
                default = a.run("Some question?")
                explicit = b.run("Some question?", use_kb=True, use_web=True)
                self.assertEqual(a.router_calls, 1)
                for key in ("answer", "answer_type", "route", "general_reason", "is_grounded"):
                    self.assertEqual(default[key], explicit[key], key)
                self.assertEqual((a.retrievals, a.web_calls), (b.retrievals, b.web_calls))

    def test_kb_gap_still_gets_general_guidance_when_both_are_on(self):
        h = Harness("vectorstore", docs=[TRAVEL_DOC], relevant=False)
        result = h.run("What is the leave policy for Mars travel?")
        self.assert_general_ai(result, "kb_gap")


if __name__ == "__main__":
    unittest.main()
