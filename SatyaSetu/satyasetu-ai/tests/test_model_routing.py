"""Unit tests for Auto model routing and automatic fallback (src/config.py: get_llm, RoutedLLM).

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network: every provider model is replaced by a fake, so these tests use no API quota.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

import httpx  # noqa: E402
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage, SystemMessage  # noqa: E402

from src import config as C  # noqa: E402

G120, G20, QWEN = "openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"
LITE, HELIUM = "gemini-3.5-flash-lite", "gemini-helium"

BASE_ENV = {
    "GROQ_API_KEY": "test-groq", "GOOGLE_API_KEY": "test-google", "GEMINI_API_KEY": "",
    "LLM_PROVIDER": "groq", "GROQ_MODEL": G120, "FAST_MODEL": G20, "GEMINI_MODEL": LITE,
    "GEMINI_LONG_MODEL": HELIUM, "QWEN_MODEL": QWEN, "LONG_CONTEXT_CHARS": "12000",
}


# ---------------------------------------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------------------------------------

def groq_429(message: str = "Rate limit reached for model on tokens per day (TPD)") -> Exception:
    import groq

    response = httpx.Response(429, request=httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions"))
    return groq.RateLimitError(message, response=response, body=None)


def gemini_503() -> Exception:
    from google.genai import errors

    return errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE",
                                              "message": "This model is currently experiencing high demand."}})


class StatusError(Exception):
    def __init__(self, status_code: int, message: str = "") -> None:
        super().__init__(message or f"HTTP {status_code}")
        self.status_code = status_code


class FakeModel:
    """Stands in for ChatGroq / ChatGoogleGenerativeAI."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.error: Optional[Exception] = None
        self.fail_after: Optional[int] = None  # stream: raise after this many chunks
        self.calls = 0

    def invoke(self, input, config=None, **kwargs):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return AIMessage(content=f"answer from {self.name}")

    def stream(self, input, config=None, **kwargs):
        self.calls += 1
        if self.error is not None and self.fail_after is None:
            raise self.error
        for i, word in enumerate(("answer ", "from ", self.name)):
            if self.fail_after is not None and i == self.fail_after:
                raise self.error
            yield AIMessageChunk(content=word)


class RoutingTestCase(unittest.TestCase):
    env: Dict[str, str] = {}

    def setUp(self) -> None:
        self.models: Dict[str, FakeModel] = {}
        self.built: List[tuple] = []
        env = {**BASE_ENV, **self.env}
        patches = [
            mock.patch.dict(os.environ, env),
            mock.patch.object(C, "_build_groq", side_effect=lambda m, k, t: self._fake("groq", m, k)),
            mock.patch.object(C, "_build_gemini", side_effect=lambda m, k, t: self._fake("gemini", m, k)),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def _fake(self, provider: str, model: str, key: str) -> FakeModel:
        self.assertTrue(key, f"{model} was built without an API key")
        self.built.append((provider, model))
        return self.model(model)

    def model(self, name: str) -> FakeModel:
        return self.models.setdefault(name, FakeModel(name))

    def answered_by(self, result) -> str:
        return str(result.content).replace("answer from ", "")

    def planned(self, llm, text="question") -> List[str]:
        return [m for m, _ in llm.plan(text)[2]]


# ---------------------------------------------------------------------------------------------------------
# (a) The four Auto routing branches
# ---------------------------------------------------------------------------------------------------------

class TestAutoRouting(RoutingTestCase):
    def test_chains_match_the_policy(self):
        self.assertEqual(C.task_chain(C.TASK_FAST), [G20, LITE, HELIUM])
        self.assertEqual(C.task_chain(C.TASK_TRANSLATE), [LITE, QWEN, HELIUM, G120])
        self.assertEqual(C.task_chain(C.TASK_RAG), [G120, HELIUM, LITE])
        self.assertEqual(C.task_chain(C.TASK_LONG), [HELIUM, G120, LITE])

    def test_fast_control_task(self):
        llm = C.get_llm(fast=True)
        self.assertEqual(self.answered_by(llm.invoke("route this question")), G20)
        self.assertEqual(llm.events, ["Auto → gpt-oss-20b (fast/control task)"])

    def test_translation_task(self):
        llm = C.get_llm(task=C.TASK_TRANSLATE)
        self.assertEqual(self.answered_by(llm.invoke("नमस्ते, आप कैसे हैं?")), LITE)
        self.assertEqual(llm.events, ["Auto → gemini-3.5-flash-lite (translation / regional-language reply)"])

    def test_standard_rag(self):
        llm = C.get_llm()
        out = llm.invoke([SystemMessage(content="Answer from the sources."),
                          HumanMessage(content="How many days of paid leave do employees get?")])
        self.assertEqual(self.answered_by(out), G120)
        self.assertEqual(llm.events, ["Auto → gpt-oss-120b (standard RAG / Q&A)"])

    def test_long_context_by_size(self):
        llm = C.get_llm()
        out = llm.invoke([HumanMessage(content="x" * 13_000)])
        self.assertEqual(self.answered_by(out), HELIUM)
        self.assertEqual(llm.events, ["Auto → gemini-helium (long context, 13,000 chars)"])

    def test_long_context_for_coding(self):
        for text in ("Please debug this python function for me", "```python\nprint(1)\n```",
                     "Traceback (most recent call last):\n  File x"):
            llm = C.get_llm()
            self.assertEqual(self.answered_by(llm.invoke(text)), HELIUM, text)
            self.assertIn("coding task", llm.events[0])

    def test_long_context_for_several_documents(self):
        text = "Compare these.\n\n--- Attached file: a.pdf ---\nA\n\n--- Attached file: b.pdf ---\nB"
        llm = C.get_llm()
        self.assertEqual(self.answered_by(llm.invoke(text)), HELIUM)
        self.assertIn("multi-document input", llm.events[0])

    def test_explicit_long_task_for_deep_research(self):
        llm = C.get_llm(task=C.TASK_LONG)
        self.assertEqual(self.answered_by(llm.invoke("short")), HELIUM)
        self.assertEqual(llm.events, ["Auto → gemini-helium (long context / deep analysis)"])

    def test_everyday_words_are_not_mistaken_for_code(self):
        llm = C.get_llm()
        llm.invoke("Which class of employees can import unused leave into next year?")
        self.assertEqual(llm.last_model, G120)

    def test_fast_task_is_not_promoted_to_long_context(self):
        llm = C.get_llm(fast=True)
        llm.invoke("x" * 20_000)
        self.assertEqual(llm.last_model, G20)

    def test_gemini_preferred_provider_keeps_its_meaning(self):
        with mock.patch.dict(os.environ, {"LLM_PROVIDER": "gemini"}):
            self.assertEqual(C.task_chain(C.TASK_RAG), [HELIUM, LITE, G120])
            self.assertEqual(C.task_chain(C.TASK_FAST), [LITE, HELIUM, G20])

    def test_qwen_left_out_when_not_configured(self):
        with mock.patch.dict(os.environ, {"QWEN_MODEL": ""}):
            self.assertEqual(C.task_chain(C.TASK_TRANSLATE), [LITE, HELIUM, G120])

    def test_unknown_task_is_rejected(self):
        with self.assertRaises(ValueError):
            C.get_llm(task="poetry")


# ---------------------------------------------------------------------------------------------------------
# (b) Manual model choice
# ---------------------------------------------------------------------------------------------------------

class TestManualOverride(RoutingTestCase):
    def test_picked_model_goes_first(self):
        with C.use_model(QWEN):
            llm = C.get_llm()
        self.assertEqual(self.planned(llm), [QWEN, G120, HELIUM, LITE])
        self.assertEqual(self.answered_by(llm.invoke("hello")), QWEN)
        self.assertEqual(llm.events, ["Manual → qwen3.8-27b"])

    def test_model_override_argument(self):
        llm = C.get_llm(model_override=LITE)
        self.assertEqual(self.answered_by(llm.invoke("hello")), LITE)
        self.assertEqual(llm.events, ["Manual → gemini-3.5-flash-lite"])

    def test_picked_model_falls_back_on_rate_limit(self):
        self.model(QWEN).error = groq_429("Rate limit reached for model qwen: requests per minute")
        llm = C.get_llm(model_override=QWEN)
        self.assertEqual(self.answered_by(llm.invoke("hello")), G120)
        self.assertEqual(llm.events, ["Fallback → gpt-oss-120b (qwen3.8-27b rate-limited)"])

    def test_picked_model_falls_back_on_503(self):
        self.model(LITE).error = gemini_503()
        llm = C.get_llm(model_override=LITE)
        self.assertEqual(self.answered_by(llm.invoke("hello")), G120)
        self.assertIn("gemini-3.5-flash-lite overloaded", llm.events[0])

    def test_picked_model_does_not_fall_back_on_a_bad_request(self):
        self.model(QWEN).error = StatusError(400, "invalid request: messages must not be empty")
        llm = C.get_llm(model_override=QWEN)
        with self.assertRaises(StatusError):
            llm.invoke("hello")
        self.assertEqual(self.model(QWEN).calls, 1)
        self.assertNotIn(G120, self.models)  # the next model was never built
        self.assertTrue(llm.events[0].startswith("Stopped, not a quota or outage error"))

    def test_stale_saved_pick_is_treated_as_auto(self):
        llm = C.get_llm(model_override="gemini-3.5-flash")
        self.assertIsNone(llm.chosen)
        llm.invoke("hello")
        self.assertEqual(llm.last_model, G120)
        self.assertIn("saved model gemini-3.5-flash is no longer offered", llm.events[0])

    def test_default_means_auto(self):
        for value in (None, "", "default"):
            self.assertIsNone(C.get_llm(model_override=value).chosen)


# ---------------------------------------------------------------------------------------------------------
# (c) Automatic fallback on 429 / token limits / 503 / timeouts
# ---------------------------------------------------------------------------------------------------------

class TestAutomaticFallback(RoutingTestCase):
    def test_429_token_quota_moves_to_next_model(self):
        self.model(G120).error = groq_429()
        with C.usage_meter() as meter, C.route_notes() as notes:
            out = C.get_llm().invoke("question")
        self.assertEqual(self.answered_by(out), HELIUM)
        event = "Fallback → gemini-helium (gpt-oss-120b token quota used up)"
        self.assertEqual(meter["routing"], [event])
        self.assertEqual(meter["fallbacks"], 1)
        self.assertEqual(notes, [event])

    def test_413_token_limit_moves_to_next_model(self):
        self.model(G20).error = StatusError(413, "Request too large: tokens per minute limit")
        llm = C.get_llm(fast=True)
        self.assertEqual(self.answered_by(llm.invoke("grade")), LITE)
        self.assertIn("gpt-oss-20b token limit", llm.events[0])

    def test_503_moves_to_next_model(self):
        self.model(HELIUM).error = gemini_503()
        llm = C.get_llm(task=C.TASK_LONG)
        self.assertEqual(self.answered_by(llm.invoke("report")), G120)
        self.assertEqual(llm.events, ["Fallback → gpt-oss-120b (gemini-helium overloaded)"])

    def test_timeout_moves_to_next_model(self):
        import groq

        self.model(G120).error = groq.APITimeoutError(request=httpx.Request("POST", "https://api.groq.com"))
        llm = C.get_llm()
        self.assertEqual(self.answered_by(llm.invoke("question")), HELIUM)
        self.assertIn("gpt-oss-120b timed out", llm.events[0])

    def test_two_failures_in_a_row(self):
        self.model(LITE).error = gemini_503()
        self.model(QWEN).error = groq_429("rate limit exceeded")
        llm = C.get_llm(task=C.TASK_TRANSLATE)
        self.assertEqual(self.answered_by(llm.invoke("translate")), HELIUM)
        self.assertEqual(llm.fallbacks, 2)
        self.assertEqual(llm.events, ["Fallback → gemini-helium (gemini-3.5-flash-lite overloaded, "
                                      "qwen3.8-27b rate-limited)"])

    def test_auto_falls_back_on_any_provider_error(self):
        self.model(G120).error = RuntimeError("provider returned garbage")
        llm = C.get_llm()
        self.assertEqual(self.answered_by(llm.invoke("question")), HELIUM)
        self.assertIn("gpt-oss-120b error: RuntimeError", llm.events[0])

    def test_every_model_failing_raises_the_last_error(self):
        for name in (G120, HELIUM, LITE):
            self.model(name).error = gemini_503() if name.startswith("gemini") else groq_429()
        llm = C.get_llm()
        with self.assertRaises(Exception) as caught:
            llm.invoke("question")
        self.assertEqual(type(caught.exception).__name__, "ServerError")
        self.assertTrue(llm.events[-1].startswith("All models failed"))

    def test_stream_falls_back_before_the_first_chunk(self):
        self.model(G120).error = groq_429()
        llm = C.get_llm()
        text = "".join(str(c.content) for c in llm.stream("question"))
        self.assertEqual(text, "answer from gemini-helium")
        self.assertEqual(llm.fallbacks, 1)

    def test_stream_does_not_switch_models_mid_answer(self):
        self.model(G120).error = gemini_503()
        self.model(G120).fail_after = 1
        llm = C.get_llm()
        seen: List[str] = []
        with self.assertRaises(Exception):
            for chunk in llm.stream("question"):
                seen.append(str(chunk.content))
        self.assertEqual(seen, ["answer "])
        self.assertNotIn(HELIUM, self.models)

    def test_failure_kind(self):
        self.assertEqual(C.failure_kind(groq_429("Rate limit reached: requests per minute")), "rate-limited")
        self.assertEqual(C.failure_kind(groq_429()), "token quota used up")
        self.assertEqual(C.failure_kind(gemini_503()), "overloaded")
        self.assertEqual(C.failure_kind(StatusError(413)), "token limit")
        self.assertEqual(C.failure_kind(StatusError(404, "model_not_found")), "model unavailable")
        self.assertEqual(C.failure_kind(TimeoutError("read timed out")), "timed out")
        self.assertIsNone(C.failure_kind(StatusError(400, "invalid request")))
        self.assertIsNone(C.failure_kind(StatusError(401, "Invalid API Key")))


# ---------------------------------------------------------------------------------------------------------
# (d) Providers without a key are skipped
# ---------------------------------------------------------------------------------------------------------

class TestNoGoogleKey(RoutingTestCase):
    env = {"GOOGLE_API_KEY": ""}

    def test_only_groq_models_are_tried(self):
        self.assertEqual(self.planned(C.get_llm()), [G120])
        self.assertEqual(self.planned(C.get_llm(task=C.TASK_TRANSLATE)), [QWEN, G120])
        self.assertEqual(self.planned(C.get_llm(fast=True)), [G20])
        C.get_llm(task=C.TASK_LONG).invoke("report")
        self.assertTrue(all(p == "groq" for p, _ in self.built))

    def test_picked_gemini_model_without_key_uses_auto(self):
        llm = C.get_llm(model_override=HELIUM)
        llm.invoke("hello")
        self.assertEqual(llm.last_model, G120)
        self.assertIn("picked gemini-helium has no API key", llm.events[0])


class TestNoGroqKey(RoutingTestCase):
    env = {"GROQ_API_KEY": ""}

    def test_only_gemini_models_are_tried(self):
        self.assertEqual(self.planned(C.get_llm()), [HELIUM, LITE])
        self.assertEqual(self.planned(C.get_llm(fast=True)), [LITE, HELIUM])
        self.model(HELIUM).error = gemini_503()
        llm = C.get_llm()
        self.assertEqual(self.answered_by(llm.invoke("question")), LITE)
        self.assertTrue(all(p == "gemini" for p, _ in self.built))


class TestNoKeys(RoutingTestCase):
    env = {"GROQ_API_KEY": "", "GOOGLE_API_KEY": ""}

    def test_no_key_raises_a_config_error(self):
        with self.assertRaises(C.LLMConfigError):
            C.get_llm()


# ---------------------------------------------------------------------------------------------------------
# Transparency: agent trace, usage rows, Assistant chat
# ---------------------------------------------------------------------------------------------------------

class TestObservability(RoutingTestCase):
    def test_agent_trace_shows_the_model_of_each_step(self):
        from src.agents import nodes as N

        self.model(G20).invoke = lambda *a, **k: AIMessage(content='{"datasource": "vectorstore"}')
        with C.route_notes():
            parsed, _ = N.call_llm_json("system", "user", fast=True)
            entry = N._trace("router", "Routed")
            later = N._trace("retrieve", "No LLM here")
        self.assertEqual(parsed, {"datasource": "vectorstore"})
        self.assertEqual(entry["details"]["model_routing"], ["Auto → gpt-oss-20b (fast/control task)"])
        self.assertNotIn("model_routing", later["details"])

    def test_usage_fields_are_storable(self):
        fields = C.usage_fields({"llm_calls": 3, "input_tokens": 10.0, "fallbacks": 1,
                                 "routing": ["Auto → gpt-oss-20b (fast/control task)",
                                             "Fallback → gemini-helium (gpt-oss-120b rate-limited)"]})
        self.assertEqual(fields["llm_calls"], 3)
        self.assertEqual(fields["input_tokens"], 10)
        self.assertEqual(fields["routing"], "Auto → gpt-oss-20b (fast/control task); "
                                            "Fallback → gemini-helium (gpt-oss-120b rate-limited)")

    def test_assistant_chat_records_routing_in_usage(self):
        import chat_engine

        self.model(G120).error = groq_429("Rate limit reached: requests per minute")
        usage: Dict[str, object] = {}
        text = "".join(chat_engine.stream_reply([HumanMessage(content="hi")], model=None, usage=usage))
        self.assertEqual(text, "answer from gemini-helium")
        self.assertEqual(usage["routing"], ["Fallback → gemini-helium (gpt-oss-120b rate-limited)"])
        self.assertEqual(usage["fallbacks"], 1)
        self.assertEqual(usage["llm_calls"], 1)

    def test_voice_routes_regional_languages_to_translation_chain(self):
        import voice_engine as ve

        self.assertEqual(ve.reply_task("hi"), C.TASK_TRANSLATE)
        self.assertEqual(ve.reply_task("bho"), C.TASK_TRANSLATE)
        self.assertIsNone(ve.reply_task("en"))
        usage: Dict[str, object] = {}
        out = ve.translate("How are you?", "en", "hi", model=None, usage=usage)
        self.assertTrue(out)
        self.assertEqual(usage["routing"][0], "Auto → gemini-3.5-flash-lite (translation / regional-language reply)")


if __name__ == "__main__":
    unittest.main()
