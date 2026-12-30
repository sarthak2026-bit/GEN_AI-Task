"""Page-run speed guards (no network): the Groq model-list check behind every Ask / VaaniSetu rerun
(src/config.py: _groq_live_ids) must almost never wait on the network.

Before: a failed check (offline, rate-limited, bad key) was retried on EVERY rerun, each waiting on Groq (up to
10 s); profiling showed ~700 ms of a ~900 ms Ask rerun spent there.

    python -m unittest tests.test_startup_speed -v
"""

from __future__ import annotations

import os
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src import config as C  # noqa: E402


def models(*ids):
    return SimpleNamespace(data=[SimpleNamespace(id=i) for i in ids])


class GroqModelList(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ, {"SATYASETU_E2E_FAKE_LLM": ""})
        env.start()
        self.addCleanup(env.stop)
        self.saved = dict(C._live_groq)
        C._live_groq.update(at=0.0, ids=None, checked=0.0, busy=False)
        self.addCleanup(lambda: (C._live_groq.clear(), C._live_groq.update(self.saved)))
        self.calls = 0
        self.reply = lambda: models("openai/gpt-oss-120b")
        test = self

        class FakeGroq:
            def __init__(self, **kwargs):
                test.kwargs = kwargs
                self.models = self

            def list(self):
                test.calls += 1
                return test.reply()

        patcher = mock.patch("groq.Groq", FakeGroq)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.now = 1_000_000.0
        clock = mock.patch("time.time", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def test_a_good_list_is_reused_for_an_hour(self):
        self.assertEqual(C._groq_live_ids("k"), {"openai/gpt-oss-120b"})
        self.now += C.LIVE_MODELS_TTL - 1
        C._groq_live_ids("k")
        self.assertEqual(self.calls, 1)
        self.assertLessEqual(self.kwargs["timeout"], 5, "a page run never waits long")
        self.assertEqual(self.kwargs["max_retries"], 0)

    def test_a_failed_check_is_not_repeated_on_every_rerun(self):
        def boom():
            raise ConnectionError("offline")

        self.reply = boom
        for _ in range(20):  # twenty reruns in a row
            self.assertIsNone(C._groq_live_ids("k"), "unknown: the whole catalog is shown")
        self.assertEqual(self.calls, 1)
        self.now += C.LIVE_MODELS_RETRY + 1
        self.reply = lambda: models("qwen/qwen3.8-27b")
        self.assertEqual(C._groq_live_ids("k"), {"qwen/qwen3.8-27b"})
        self.assertEqual(self.calls, 2)

    def test_a_stale_list_is_shown_at_once_and_refreshed_in_the_background(self):
        C._groq_live_ids("k")
        self.now += C.LIVE_MODELS_TTL + 1
        gate = threading.Event()
        self.reply = lambda: (gate.wait(5), models("new-model"))[1]
        started = threading.active_count()
        self.assertEqual(C._groq_live_ids("k"), {"openai/gpt-oss-120b"}, "the run does not wait for the refresh")
        self.assertEqual(C._groq_live_ids("k"), {"openai/gpt-oss-120b"}, "only one refresh at a time")
        gate.set()
        for t in threading.enumerate():
            if t.name == "groq-models":
                t.join(5)
        self.assertEqual(C._groq_live_ids("k"), {"new-model"})
        self.assertEqual(self.calls, 2)
        self.assertLessEqual(threading.active_count(), started)

    def test_the_offline_e2e_server_never_asks_groq(self):
        with mock.patch("src.e2e_fake.enabled", lambda: True):
            self.assertIsNone(C._groq_live_ids("k"))
        self.assertEqual(self.calls, 0)


if __name__ == "__main__":
    unittest.main()
