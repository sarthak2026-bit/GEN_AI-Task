"""FastAPI service (api/main.py): /healthz, CORS, X-Request-Id / timing headers, /ask toggles and fair use, /ingest
protection. No network, no LLM, no index: the pipeline and indexer are replaced by fakes, Redis is off (memory).

    python -m unittest tests.test_api -v
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

import api.main as api_main  # noqa: E402
from src import quota_governor  # noqa: E402
from src.cache import redis_layer  # noqa: E402

SECRET = "gsk_test_SECRET_value_never_in_any_response"
READY = {"provider": "groq", "groq_ready": True, "gemini_ready": False, "groq_model": "m", "gemini_model": "g",
         "optional_ready": []}
RESULT = {"question": "q", "standalone_question": "q", "mode": "quick", "answer": "a", "citations": [],
          "related_questions": [], "sub_queries": [], "route": "vectorstore", "rewritten_question": "",
          "retry_count": 0, "is_grounded": True, "web_searched": False, "answer_type": "verified",
          "general_reason": "", "latency_ms": 5, "trace": [], "documents": []}
BASE_ENV = {"REDIS_URL": "", "CORS_ORIGINS": "", "API_ADMIN_KEY": "", "API_TRUST_PROXY": "",
            "API_RATE_LIMIT_PER_MINUTE": "", "QUOTA_DAILY_REQUESTS": "300", "QUOTA_FORCE_MODE": "",
            "GROQ_API_KEY": SECRET}


class ApiCase(unittest.TestCase):
    env: dict = {}

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {**BASE_ENV, **self.env})
        patcher.start()
        self.addCleanup(patcher.stop)
        redis_layer._reset_for_tests()
        quota_governor._reset_for_tests()
        self.addCleanup(redis_layer._reset_for_tests)
        self.addCleanup(quota_governor._reset_for_tests)
        self.run_query = mock.MagicMock(return_value=dict(RESULT))
        for target, value in (("run_query", self.run_query), ("llm_status", lambda: dict(READY))):
            p = mock.patch.object(api_main, target, value)
            p.start()
            self.addCleanup(p.stop)
        self.client = TestClient(api_main.create_app())

    def ask(self, headers=None, **body):
        return self.client.post("/ask", json={"question": "How many leave days?", **body}, headers=headers or {})


class Healthz(ApiCase):
    def test_healthz_reports_status_version_uptime_and_readiness_without_secrets(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["status"], "ok")
        self.assertEqual(data["version"], api_main.APP_VERSION)
        self.assertIsInstance(data["uptime_s"], int)
        self.assertTrue(data["ready"])
        self.assertEqual(set(data["checks"]), {"llm_configured", "index_present"})
        self.assertNotIn(SECRET, r.text)
        self.assertNotIn("gsk_", r.text)

    def test_healthz_is_cheap_it_never_loads_the_index(self):
        with mock.patch.object(api_main, "index_stats", side_effect=AssertionError("index loaded")):
            self.assertEqual(self.client.get("/healthz").status_code, 200)

    def test_not_ready_without_a_provider_key(self):
        with mock.patch.object(api_main, "llm_status", lambda: {**READY, "groq_ready": False}):
            self.assertFalse(self.client.get("/healthz").json()["ready"])


class RequestIdAndTiming(ApiCase):
    def test_a_safe_request_id_is_echoed_and_timing_is_added(self):
        r = self.client.get("/healthz", headers={"X-Request-Id": "web-42.abc"})
        self.assertEqual(r.headers["X-Request-Id"], "web-42.abc")
        self.assertGreaterEqual(float(r.headers["X-Response-Time-Ms"]), 0.0)
        self.assertTrue(r.headers["Server-Timing"].startswith("app;dur="))

    def test_a_missing_or_unsafe_request_id_is_replaced(self):
        generated = self.client.get("/healthz").headers["X-Request-Id"]
        self.assertRegex(generated, r"^[0-9a-f]{32}$")
        unsafe = self.client.get("/healthz", headers={"X-Request-Id": "<script>alert(1)</script>"})
        self.assertNotIn("<", unsafe.headers["X-Request-Id"])

    def test_errors_carry_the_request_id_too(self):
        r = self.client.post("/ask", json={"question": ""}, headers={"X-Request-Id": "bad-body-1"})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(r.headers["X-Request-Id"], "bad-body-1")


class CorsDefault(ApiCase):
    def test_no_cross_origin_access_by_default(self):
        r = self.client.options("/ask", headers={"Origin": "https://evil.example",
                                                 "Access-Control-Request-Method": "POST"})
        self.assertNotIn("access-control-allow-origin", r.headers)
        r = self.client.get("/healthz", headers={"Origin": "https://evil.example"})
        self.assertNotIn("access-control-allow-origin", r.headers)


class CorsAllowlist(ApiCase):
    env = {"CORS_ORIGINS": "https://satyasetu.pages.dev, https://sarthak2026-bit.github.io/"}

    def preflight(self, origin):
        return self.client.options("/ask", headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                                    "Access-Control-Request-Headers": "content-type,x-request-id"})

    def test_listed_origins_are_allowed_without_credentials(self):
        r = self.preflight("https://satyasetu.pages.dev")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["access-control-allow-origin"], "https://satyasetu.pages.dev")
        self.assertNotIn("access-control-allow-credentials", r.headers)
        # a trailing slash in the setting is ignored
        self.assertEqual(self.preflight("https://sarthak2026-bit.github.io").headers["access-control-allow-origin"],
                         "https://sarthak2026-bit.github.io")

    def test_other_origins_are_refused(self):
        r = self.preflight("https://evil.example")
        self.assertNotIn("access-control-allow-origin", r.headers)

    def test_simple_requests_expose_the_request_id(self):
        r = self.client.get("/healthz", headers={"Origin": "https://satyasetu.pages.dev"})
        self.assertEqual(r.headers["access-control-allow-origin"], "https://satyasetu.pages.dev")
        self.assertIn("x-request-id", r.headers["access-control-expose-headers"].lower())


class CorsWildcard(ApiCase):
    env = {"CORS_ORIGINS": "*"}

    def test_wildcard_never_comes_with_credentials(self):
        r = self.client.get("/healthz", headers={"Origin": "https://anyone.example"})
        self.assertEqual(r.headers["access-control-allow-origin"], "*")
        self.assertNotIn("access-control-allow-credentials", r.headers)


class AskToggles(ApiCase):
    def test_use_kb_and_use_web_reach_the_pipeline(self):
        for use_kb, use_web in ((True, True), (True, False), (False, True), (False, False)):
            r = self.ask(use_kb=use_kb, use_web=use_web)
            self.assertEqual(r.status_code, 200, r.text)
            kwargs = self.run_query.call_args.kwargs
            self.assertEqual((kwargs["use_kb"], kwargs["use_web"]), (use_kb, use_web))
            self.assertNotIn("kb_owner", kwargs, "the API reads the shared documents only")

    def test_defaults_are_both_on(self):
        self.ask()
        kwargs = self.run_query.call_args.kwargs
        self.assertEqual((kwargs["use_kb"], kwargs["use_web"]), (True, True))

    def test_no_provider_key_is_a_503(self):
        with mock.patch.object(api_main, "llm_status", lambda: {**READY, "groq_ready": False}):
            self.assertEqual(self.ask().status_code, 503)
        self.run_query.assert_not_called()


class AskFairUse(ApiCase):
    env = {"API_RATE_LIMIT_PER_MINUTE": "2", "API_ADMIN_KEY": "admin-key-for-tests"}

    def test_per_minute_limit_gives_429_with_retry_after(self):
        self.assertEqual(self.ask().status_code, 200)
        self.assertEqual(self.ask().status_code, 200)
        r = self.ask()
        self.assertEqual(r.status_code, 429)
        self.assertGreater(int(r.headers["Retry-After"]), 0)
        self.assertEqual(self.run_query.call_count, 2, "a refused question never reaches the pipeline")

    def test_the_admin_key_is_unlimited(self):
        for _ in range(4):
            self.assertEqual(self.ask(headers={"X-API-Key": "admin-key-for-tests"}).status_code, 200)

    def test_a_wrong_key_counts_as_anonymous(self):
        codes = [self.ask(headers={"X-API-Key": "nope"}).status_code for _ in range(3)]
        self.assertEqual(codes, [200, 200, 429])

    def test_the_daily_pool_reserve_refuses_anonymous_callers(self):
        with mock.patch.dict(os.environ, {"QUOTA_FORCE_MODE": "red"}):
            r = self.ask()
        self.assertEqual(r.status_code, 429)
        self.assertIn("reserve", r.json()["detail"])
        self.run_query.assert_not_called()

    def test_clients_are_counted_by_a_hash_never_the_raw_ip(self):
        seen = []
        real = redis_layer.hit
        with mock.patch.object(redis_layer, "hit", lambda bucket, *a: seen.append(bucket) or real(bucket, *a)):
            self.ask()
        self.assertTrue(seen and seen[0].startswith("api:api-"))
        self.assertNotIn("testclient", seen[0])


class TrustedProxy(ApiCase):
    env = {"API_RATE_LIMIT_PER_MINUTE": "1"}

    def test_forwarded_for_is_ignored_unless_the_proxy_is_trusted(self):
        self.assertEqual(self.ask(headers={"X-Forwarded-For": "1.1.1.1"}).status_code, 200)
        # spoofing another address does not reset the limit
        self.assertEqual(self.ask(headers={"X-Forwarded-For": "2.2.2.2"}).status_code, 429)

    def test_behind_a_trusted_proxy_each_client_has_its_own_limit(self):
        with mock.patch.dict(os.environ, {"API_TRUST_PROXY": "1"}):
            self.assertEqual(self.ask(headers={"X-Forwarded-For": "1.1.1.1, 10.0.0.1"}).status_code, 200)
            self.assertEqual(self.ask(headers={"X-Forwarded-For": "2.2.2.2"}).status_code, 200)
            self.assertEqual(self.ask(headers={"X-Forwarded-For": "1.1.1.1"}).status_code, 429)


class IngestProtection(ApiCase):
    def test_without_an_admin_key_only_this_machine_may_index(self):
        index = mock.MagicMock(return_value={"chunks": 1, "files": []})
        with mock.patch.object(api_main, "index_directory", index):
            r = self.client.post("/ingest")  # TestClient's peer is "testclient", not loopback
        self.assertEqual(r.status_code, 403)
        index.assert_not_called()

    def test_with_an_admin_key_the_header_is_required(self):
        index = mock.MagicMock(return_value={"chunks": 3, "files": ["a.pdf"]})
        reset = mock.MagicMock()
        with mock.patch.dict(os.environ, {"API_ADMIN_KEY": "k-123"}), \
                mock.patch.object(api_main, "index_directory", index), \
                mock.patch.object(api_main, "reset_index", reset), \
                mock.patch.object(api_main, "index_stats", lambda: {"chunks": 3}):
            self.assertEqual(self.client.post("/ingest", data={"reset": "true"}).status_code, 401)
            self.assertEqual(self.client.post("/ingest", data={"reset": "true"},
                                              headers={"X-API-Key": "wrong"}).status_code, 401)
            reset.assert_not_called()
            ok = self.client.post("/ingest", headers={"X-API-Key": "k-123"})
        self.assertEqual(ok.status_code, 200, ok.text)
        index.assert_called_once()


if __name__ == "__main__":
    unittest.main()
