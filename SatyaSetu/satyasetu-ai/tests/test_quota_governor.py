"""Unit tests for the Smart Dynamic Pool Quota Governor (src/quota_governor.py), admin unlimited access and the
session-only BYOK key (src/config.py: use_user_keys, conserving).

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network: Redis is either off (in-memory store), a fake in-process Redis, or a Redis that always fails.
"""

from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402

from src import config as C  # noqa: E402
from src import quota_governor as qg  # noqa: E402
from src.cache import answer_cache, redis_layer  # noqa: E402

NOON = datetime(2026, 12, 30, 12, 0, 0, tzinfo=timezone.utc)

BASE_ENV = {
    "REDIS_URL": "",  # never a real Redis from a developer's .env
    "QUOTA_DAILY_REQUESTS": "10", "QUOTA_DAILY_TOKENS": "0", "QUOTA_HEAVY_WEIGHT": "3",
    "QUOTA_AMBER_AT": "50", "QUOTA_RED_AT": "80",
    "QUOTA_MEMBER_DAILY": "60,25,0", "QUOTA_GUEST_DAILY": "20,8,0", "QUOTA_HEAVY_DAILY": "10,3,0",
    "QUOTA_FORCE_MODE": "", "ADMIN_EMAILS": "", "ANSWER_CACHE_TTL": "3600",
    "GROQ_API_KEY": "app-groq-key", "GOOGLE_API_KEY": "app-google-key", "GEMINI_API_KEY": "",
    "LLM_PROVIDER": "groq", "GROQ_MODEL": "openai/gpt-oss-120b", "FAST_MODEL": "openai/gpt-oss-20b",
    "GEMINI_MODEL": "gemini-3.5-flash-lite", "GEMINI_LONG_MODEL": "gemini-helium", "QWEN_MODEL": "qwen/qwen3.8-27b",
    "GEMINI_SPARE_MODEL": "gemini-4-hydrogen", "LONG_CONTEXT_CHARS": "12000",
    "CLOUDFLARE_ACCOUNT_ID": "", "CLOUDFLARE_API_TOKEN": "", "OPENROUTER_API_KEY": "", "SAMBANOVA_API_KEY": "",
    "COHERE_API_KEY": "",
}
USER_GROQ = "gsk_" + "u" * 40          # a fake user key (BYOK); never a real one
USER_GEMINI = "AIza" + "g" * 35


# ---------------------------------------------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------------------------------------------

class FakeRedis:
    """An in-process stand-in for the few Redis commands the cache layer uses."""

    def __init__(self) -> None:
        self.data: Dict[str, object] = {}
        self.ttl: Dict[str, int] = {}
        self.lock = threading.Lock()

    def pipeline(self, transaction: bool = True) -> "FakePipe":
        return FakePipe(self)

    def ping(self) -> bool:
        return True

    def get(self, key):
        value = self.data.get(key)
        return None if value is None or isinstance(value, set) else str(value)


class FakePipe:
    def __init__(self, redis: FakeRedis) -> None:
        self.r = redis
        self.ops: List[tuple] = []

    def __getattr__(self, name):
        def queue(*args):
            self.ops.append((name, args))
            return self
        return queue

    def execute(self):
        out = []
        with self.r.lock:
            for name, args in self.ops:
                d = self.r.data
                if name in ("incr", "incrby"):
                    d[args[0]] = int(d.get(args[0], 0)) + (int(args[1]) if name == "incrby" else 1)
                    out.append(d[args[0]])
                elif name == "expire":
                    self.r.ttl[args[0]] = int(args[1])
                    out.append(True)
                elif name == "sadd":
                    d.setdefault(args[0], set()).add(args[1])  # type: ignore[union-attr]
                    out.append(1)
                elif name == "scard":
                    out.append(len(d.get(args[0], set())))  # type: ignore[arg-type]
                elif name == "mget":
                    out.append([None if k not in d else str(d[k]) for k in args[0]])
                else:
                    raise AssertionError(f"unexpected Redis command {name}")
        return out


class BrokenRedis(FakeRedis):
    """A configured Redis that is unreachable: every command fails."""

    def pipeline(self, transaction: bool = True):
        raise ConnectionError("Error 10061 connecting to redis host: connection refused")

    def ping(self):
        raise ConnectionError("connection refused")


class GovernorTestCase(unittest.TestCase):
    env: Dict[str, str] = {}

    def setUp(self) -> None:
        patcher = mock.patch.dict(os.environ, {**BASE_ENV, **self.env})
        patcher.start()
        self.addCleanup(patcher.stop)
        redis_layer._reset_for_tests()
        qg._reset_for_tests()
        self.addCleanup(redis_layer._reset_for_tests)
        self.addCleanup(qg._reset_for_tests)

    def fill(self, n: int, *, heavy: int = 0, now: datetime = NOON, who: str = "admin-1") -> None:
        """Use the pool: n admin requests (admins are always allowed, so this fills it to any level)."""
        for i in range(n):
            qg.admit(who, qg.ROLE_ADMIN, heavy=i < heavy, now=now)

    def counters(self, now: datetime = NOON) -> qg.PoolStatus:
        return qg.pool_status(now)


# ---------------------------------------------------------------------------------------------------------------
# Modes, thresholds and the daily reset
# ---------------------------------------------------------------------------------------------------------------

class TestModesAndReset(GovernorTestCase):
    def test_thresholds(self):
        b = qg.budget()
        self.assertEqual((b.requests, b.amber_at, b.red_at), (10, 50.0, 80.0))
        self.assertEqual(qg.mode_for(0, b), qg.GREEN)
        self.assertEqual(qg.mode_for(49.9, b), qg.GREEN)
        self.assertEqual(qg.mode_for(50.0, b), qg.AMBER)
        self.assertEqual(qg.mode_for(79.9, b), qg.AMBER)
        self.assertEqual(qg.mode_for(80.0, b), qg.RED)
        self.assertEqual(qg.mode_for(150.0, b), qg.RED)

    def test_defaults_without_any_setting(self):
        with mock.patch.dict(os.environ, {k: "" for k in qg.ENV_VARS}):
            b = qg.budget()
        self.assertEqual((b.requests, b.tokens, b.heavy_weight, b.amber_at, b.red_at), (300, 1_000_000, 3, 50.0, 80.0))
        self.assertEqual(b.member_daily, {"green": 60, "amber": 25, "red": 0})
        self.assertEqual(b.guest_daily, {"green": 20, "amber": 8, "red": 0})
        self.assertEqual(b.heavy_daily, {"green": 10, "amber": 3, "red": 0})

    def test_bad_values_fall_back_to_defaults(self):
        with mock.patch.dict(os.environ, {"QUOTA_DAILY_REQUESTS": "lots", "QUOTA_MEMBER_DAILY": "x,7",
                                          "QUOTA_RED_AT": "30", "QUOTA_FORCE_MODE": "purple"}):
            b = qg.budget()
        self.assertEqual(b.requests, 300)
        self.assertEqual(b.member_daily, {"green": 60, "amber": 7, "red": 0})
        self.assertEqual(b.red_at, 50.0)  # RED never starts before AMBER
        self.assertEqual(b.force_mode, "")

    def test_used_share_counts_heavy_jobs_and_tokens(self):
        b = qg.budget()
        self.assertEqual(qg.used_pct(4, 0, 0, b), 40.0)
        self.assertEqual(qg.used_pct(4, 1, 0, b), 60.0)  # one heavy job = 3 request units
        with mock.patch.dict(os.environ, {"QUOTA_DAILY_TOKENS": "1000"}):
            b = qg.budget()
            self.assertEqual(qg.used_pct(1, 0, 900, b), 90.0)  # the larger share decides

    def test_green_amber_red_transitions(self):
        seen = []
        for _ in range(10):
            seen.append(self.counters().mode)
            self.fill(1)
        self.assertEqual(seen, [qg.GREEN] * 5 + [qg.AMBER] * 3 + [qg.RED] * 2)
        status = self.counters()
        self.assertEqual((status.requests, status.used_pct, status.mode, status.active_users), (10, 100.0, qg.RED, 1))

    def test_heavy_jobs_move_the_pool_faster(self):
        self.fill(2, heavy=2)  # 2 heavy = 6 units of 10
        status = self.counters()
        self.assertEqual((status.requests, status.heavy, status.used_pct, status.mode), (2, 2, 60.0, qg.AMBER))

    def test_exact_reset_time(self):
        self.assertEqual(qg.seconds_to_reset(datetime(2026, 12, 30, 18, 30, tzinfo=timezone.utc)), 5 * 3600 + 1800)
        self.assertEqual(qg.seconds_to_reset(datetime(2026, 12, 30, 23, 59, 59, tzinfo=timezone.utc)), 1)
        self.assertEqual(qg.seconds_to_reset(datetime(2026, 12, 30, 0, 0, 0, tzinfo=timezone.utc)), 86400)
        self.assertEqual(qg.next_reset(NOON), datetime(2026, 12, 31, tzinfo=timezone.utc))
        # A time in IST (05:00 on the 31st = 23:30 UTC on the 30th) resets at the same UTC midnight.
        ist = datetime(2026, 12, 31, 5, 0, tzinfo=qg.IST)
        self.assertEqual(qg.day_key(ist), "20261230")
        self.assertEqual(qg.seconds_to_reset(ist), 1800)
        self.assertEqual(qg.reset_text(datetime(2026, 12, 30, 18, 30, tzinfo=timezone.utc)),
                         "00:00 UTC (05:30 IST), in 5 h 30 min")
        self.assertEqual(qg.reset_text(datetime(2026, 12, 30, 23, 59, 30, tzinfo=timezone.utc)),
                         "00:00 UTC (05:30 IST), in 1 min")
        self.assertEqual(qg.seconds_to_reset(datetime(2026, 12, 31, 12, 0)), 43200)  # naive = UTC

    def test_counters_start_again_at_utc_midnight(self):
        late = datetime(2026, 12, 30, 23, 59, 50, tzinfo=timezone.utc)
        self.fill(9, now=late)
        self.assertEqual(qg.pool_status(late).mode, qg.RED)
        refused = qg.admit("member-1", qg.ROLE_MEMBER, now=late)
        self.assertFalse(refused.allowed)
        after = late + timedelta(seconds=11)
        self.assertEqual(qg.day_key(after), "20261231")
        self.assertEqual(qg.pool_status(after).requests, 0)
        self.assertEqual(qg.pool_status(after).mode, qg.GREEN)
        self.assertTrue(qg.admit("member-1", qg.ROLE_MEMBER, now=after).allowed)

    def test_governor_off(self):
        with mock.patch.dict(os.environ, {"QUOTA_DAILY_REQUESTS": "0", "QUOTA_MEMBER_DAILY": "1,1,0"}):
            for _ in range(5):
                d = qg.admit("member-1", qg.ROLE_MEMBER, now=NOON)
                self.assertTrue(d.allowed)
                self.assertEqual((d.reason, d.mode), ("off", qg.GREEN))
            self.assertEqual(qg.pool_status(NOON).mode, qg.GREEN)

    def test_force_mode_pins_everyone(self):
        with mock.patch.dict(os.environ, {"QUOTA_FORCE_MODE": "red"}):
            status = qg.pool_status(NOON)
            self.assertEqual((status.mode, status.forced, status.used_pct), (qg.RED, True, 0.0))
            self.assertFalse(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)
        self.assertEqual(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON, force="amber").mode, qg.AMBER)

    def test_unknown_role_is_an_error(self):
        with self.assertRaises(ValueError):
            qg.admit("x", "owner", now=NOON)


# ---------------------------------------------------------------------------------------------------------------
# Admin unlimited access
# ---------------------------------------------------------------------------------------------------------------

class TestAdminBypass(GovernorTestCase):
    env = {"QUOTA_MEMBER_DAILY": "2,1,0", "QUOTA_HEAVY_DAILY": "1,0,0"}

    def test_admin_is_never_refused_in_any_mode(self):
        for mode in qg.MODES:
            for heavy in (False, True):
                d = qg.admit("admin-1", qg.ROLE_ADMIN, heavy=heavy, now=NOON, force=mode)
                self.assertTrue(d.allowed, (mode, heavy))
                self.assertEqual((d.reason, d.unlimited, d.conserve, d.remaining), ("admin", True, False, None))

    def test_admin_ignores_daily_and_heavy_caps_and_the_real_reserve(self):
        for i in range(40):  # 4x the whole pool, with heavy jobs, far past every allowance
            self.assertTrue(qg.admit("admin-1", qg.ROLE_ADMIN, heavy=i % 2 == 0, now=NOON).allowed)
        status = self.counters()
        self.assertEqual(status.mode, qg.RED)
        self.assertEqual((status.requests, status.heavy), (40, 20))  # admins still count: they use the pool
        self.assertEqual(qg.allowance(qg.ROLE_ADMIN, qg.RED), (None, None))
        self.assertFalse(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)

    def test_admin_from_admin_emails_only(self):
        import accounts

        sso_admin = {"id": "u1", "role": "admin", "auth": "google", "email": "Owner@Example.com"}
        with mock.patch.dict(os.environ, {"ADMIN_EMAILS": "owner@example.com, second@example.com"}):
            self.assertTrue(accounts.unlimited_quota(sso_admin))  # case-insensitive
            self.assertFalse(accounts.unlimited_quota({**sso_admin, "email": "other@example.com"}))
            # A local account can type any email on its Profile: a listed address there does not count.
            self.assertFalse(accounts.unlimited_quota({**sso_admin, "auth": "local"}))
            self.assertFalse(accounts.unlimited_quota({**sso_admin, "role": "member"}))
        # Without ADMIN_EMAILS (the classic rule: the first account is the admin): any admin, never a guest.
        self.assertTrue(accounts.unlimited_quota({"id": "u2", "role": "admin", "auth": "local", "email": ""}))
        self.assertFalse(accounts.unlimited_quota({"id": "u3", "role": "member", "auth": "local"}))
        self.assertFalse(accounts.unlimited_quota({"id": "guest-1", "role": "admin", "is_guest": True}))
        self.assertFalse(accounts.unlimited_quota(None))


# ---------------------------------------------------------------------------------------------------------------
# Non-admin allowances, conservation and the RED reserve (cache first)
# ---------------------------------------------------------------------------------------------------------------

class TestNonAdminLimits(GovernorTestCase):
    env = {"QUOTA_DAILY_REQUESTS": "100", "QUOTA_MEMBER_DAILY": "3,2,0", "QUOTA_GUEST_DAILY": "2,1,0",
           "QUOTA_HEAVY_DAILY": "2,1,0"}

    def test_member_daily_allowance_in_green(self):
        results = [qg.admit("member-1", qg.ROLE_MEMBER, now=NOON) for _ in range(4)]
        self.assertEqual([d.allowed for d in results], [True, True, True, False])
        self.assertEqual([d.remaining for d in results], [2, 1, 0, 0])
        refused = results[-1]
        self.assertEqual((refused.reason, refused.mode), ("daily_cap", qg.GREEN))
        self.assertIn("today's 3 free questions", refused.message)
        self.assertIn("00:00 UTC (05:30 IST), in 12 h 0 min", refused.message)
        self.assertIn("your own free API key", refused.message)
        self.assertEqual(refused.resets_in, 12 * 3600)
        # A refused request is not counted, and other users keep their own allowance.
        self.assertEqual(qg.user_usage("member-1", NOON), (3, 0))
        self.assertEqual(self.counters().requests, 3)
        self.assertTrue(qg.admit("member-2", qg.ROLE_MEMBER, now=NOON).allowed)

    def test_guests_get_a_smaller_allowance(self):
        allowed = [qg.admit("guest-1", qg.ROLE_GUEST, now=NOON).allowed for _ in range(3)]
        self.assertEqual(allowed, [True, True, False])

    def test_heavy_job_allowance(self):
        heavy = [qg.admit("member-1", qg.ROLE_MEMBER, heavy=True, now=NOON) for _ in range(3)]
        self.assertEqual([d.allowed for d in heavy], [True, True, False])
        self.assertEqual(heavy[-1].reason, "heavy_cap")
        self.assertIn("ResumeGrill / AI Interviewer", heavy[-1].message)
        self.assertTrue(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)  # a normal question still works

    def test_amber_conserves_and_shrinks_allowances(self):
        self.fill(50)  # 50 % of 100
        self.assertEqual(self.counters().mode, qg.AMBER)
        first = qg.admit("member-1", qg.ROLE_MEMBER, now=NOON)
        self.assertTrue(first.allowed)
        self.assertTrue(first.conserve)
        self.assertEqual(first.mode, qg.AMBER)
        self.assertTrue(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)
        third = qg.admit("member-1", qg.ROLE_MEMBER, now=NOON)
        self.assertFalse(third.allowed)
        self.assertIn("running low", third.message)
        self.assertEqual(qg.allowance(qg.ROLE_MEMBER, qg.AMBER), (2, 1))

    def test_red_reserve_refuses_non_admins_and_keeps_the_rest_for_admins(self):
        self.fill(80)
        status = self.counters()
        self.assertEqual(status.mode, qg.RED)
        for role in (qg.ROLE_MEMBER, qg.ROLE_GUEST):
            d = qg.admit(f"{role}-9", role, now=NOON)
            self.assertFalse(d.allowed)
            self.assertEqual((d.reason, d.remaining, d.mode), ("reserve", 0, qg.RED))
            self.assertIn("held in reserve", d.message)
            self.assertIn("Saved (cached) answers still work", d.message)
        self.assertEqual(self.counters().requests, 80)  # refusals use nothing
        self.assertTrue(qg.admit("admin-1", qg.ROLE_ADMIN, now=NOON).allowed)

    def test_red_still_serves_cached_answers(self):
        """Cache first: a verified answer is reused for 0 tokens even in RED; only a new question is refused."""
        self.fill(80)
        key = answer_cache.make_key("How many leave days?", mode="quick", model="default", version="idx-1")
        result = {"answer": "24 days [1].", "is_grounded": True, "web_searched": False, "route": "vectorstore",
                  "answer_type": "verified"}
        self.assertTrue(answer_cache.put(key, result, [], 1.5))

        def ask(question: str) -> str:  # the Ask page's order: the cache, then the governor, then the model
            entry = answer_cache.get(answer_cache.make_key(question, mode="quick", model="default", version="idx-1"))
            if entry:
                qg.record_cache_hit(NOON)
                return entry["result"]["answer"]
            decision = qg.admit("member-1", qg.ROLE_MEMBER, now=NOON)
            return "model answer" if decision.allowed else decision.reason

        self.assertEqual(ask("how many leave days"), "24 days [1].")
        self.assertEqual(ask("A brand new question?"), "reserve")
        status = self.counters()
        self.assertEqual((status.cache_hits, status.requests), (1, 80))

    def test_a_red_allowance_can_be_configured(self):
        with mock.patch.dict(os.environ, {"QUOTA_MEMBER_DAILY": "3,2,1"}):
            self.fill(90)
            self.assertTrue(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)
            self.assertFalse(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)

    def test_check_does_not_count(self):
        for _ in range(5):
            self.assertTrue(qg.check("member-1", qg.ROLE_MEMBER, now=NOON).allowed)
        self.assertEqual(self.counters().requests, 0)

    def test_users_are_stored_only_as_a_hash(self):
        qg.admit("user-id-123", qg.ROLE_MEMBER, now=NOON)
        stored = " ".join(redis_layer._memory._data.keys()) + " ".join(v for v, _ in redis_layer._memory._data.values())
        self.assertNotIn("user-id-123", stored)
        self.assertIn(qg.user_hash("user-id-123"), stored)
        self.assertEqual(len(qg.user_hash("user-id-123")), 16)


# ---------------------------------------------------------------------------------------------------------------
# Tokens and cache hits
# ---------------------------------------------------------------------------------------------------------------

class TestTokensAndCacheHits(GovernorTestCase):
    env = {"QUOTA_DAILY_TOKENS": "1000"}

    def test_tokens_are_counted_in_memory_then_written_with_the_next_admission(self):
        writes: List[dict] = []
        real = redis_layer.write_counters
        with mock.patch.object(redis_layer, "write_counters",
                               side_effect=lambda inc, mem=None, ttl=0: (writes.append(dict(inc)), real(inc, mem, ttl))):
            qg.add_tokens(600, NOON)
            qg.record_cache_hit(NOON)
            self.assertEqual(writes, [])  # no network call per LLM call
            status = qg.pool_status(NOON)
            self.assertEqual((status.tokens, status.cache_hits, status.mode), (600, 1, qg.AMBER))
            qg.admit("member-1", qg.ROLE_MEMBER, now=NOON)
        self.assertEqual(len(writes), 1)
        status = qg.pool_status(NOON)
        self.assertEqual((status.tokens, status.cache_hits, status.requests), (600, 1, 1))
        qg.add_tokens(300, NOON)
        self.assertEqual(qg.pool_status(NOON).mode, qg.RED)  # 900 / 1000 tokens

    def test_pending_tokens_from_yesterday_are_dropped(self):
        qg.add_tokens(900, NOON)
        tomorrow = NOON + timedelta(days=1)
        self.assertEqual(qg.pool_status(tomorrow).tokens, 0)
        qg.flush(tomorrow)
        self.assertEqual(qg.pool_status(tomorrow).tokens, 0)

    def test_router_counts_tokens_on_app_keys(self):
        fake = mock.Mock()
        fake.invoke.return_value = AIMessage(content="hi", usage_metadata={"input_tokens": 70, "output_tokens": 30,
                                                                           "total_tokens": 100})
        with mock.patch.object(C, "_build_groq", return_value=fake):
            C.get_llm(fast=True).invoke("hello")
        # The router counts on the real clock's UTC day (it passes no `now`), so read that day: reading the fixed
        # NOON made this test pass only on 2026-12-30.
        self.assertEqual(qg.pool_status(datetime.now(timezone.utc)).tokens, 100)


# ---------------------------------------------------------------------------------------------------------------
# Session-only BYOK
# ---------------------------------------------------------------------------------------------------------------

class TestByok(GovernorTestCase):
    env = {"QUOTA_MEMBER_DAILY": "1,0,0"}

    def test_byok_skips_the_pool_without_counting(self):
        self.fill(9)
        before = self.counters()
        self.assertEqual(before.mode, qg.RED)
        with mock.patch.object(redis_layer, "write_counters") as written:
            for _ in range(5):
                d = qg.admit("member-1", qg.ROLE_MEMBER, heavy=True, byok=True, now=NOON)
                self.assertTrue(d.allowed)
                self.assertEqual((d.reason, d.unlimited), ("byok", True))
        written.assert_not_called()
        after = self.counters()
        self.assertEqual((after.requests, after.heavy, after.active_users), (before.requests, before.heavy, 1))
        self.assertEqual(qg.user_usage("member-1", NOON), (0, 0))

    def test_byok_uses_only_the_users_key_and_writes_nothing(self):
        built: List[tuple] = []
        logged: List[str] = []

        def new(provider):
            def build(model, key, temperature):
                built.append((provider, model, key))
                model_obj = mock.Mock()
                model_obj.invoke.return_value = AIMessage(content="ok", usage_metadata={
                    "input_tokens": 400, "output_tokens": 100, "total_tokens": 500})
                return model_obj
            return build

        workdir = tempfile.mkdtemp(prefix="satyasetu_byok_test_")
        self.addCleanup(lambda: os.rmdir(workdir))
        cwd = os.getcwd()
        os.chdir(workdir)
        self.addCleanup(os.chdir, cwd)
        app_build = mock.Mock(side_effect=AssertionError("the app's key was used"))
        with mock.patch.object(C, "_new_groq", side_effect=new("groq")), \
                mock.patch.object(C, "_new_gemini", side_effect=new("gemini")), \
                mock.patch.object(C, "_build_groq", app_build), mock.patch.object(C, "_build_gemini", app_build), \
                mock.patch.object(C.logger, "info", side_effect=lambda *a: logged.append(str(a))), \
                C.use_user_keys({"groq": USER_GROQ}):
            self.assertTrue(C.user_keys_active())
            llm = C.get_llm()
            plan = [m for m, _ in llm.plan("a question")[2]]
            self.assertEqual(plan, ["openai/gpt-oss-120b"])  # Gemini and optional providers: app keys, left out
            llm.invoke("a question")
        self.assertEqual(built, [("groq", "openai/gpt-oss-120b", USER_GROQ)])
        app_build.assert_not_called()
        self.assertEqual(qg.pool_status(NOON).tokens, 0)  # never counted against the shared pool
        self.assertEqual(os.listdir(workdir), [])  # nothing written to disk
        self.assertNotIn(USER_GROQ, " ".join(logged))
        self.assertFalse(C.user_keys_active())  # the context is gone after the request

    def test_byok_key_never_reaches_a_log_or_error_text(self):
        failing = mock.Mock()
        failing.invoke.side_effect = RuntimeError(f"401 invalid key {USER_GROQ}")
        with mock.patch.object(C, "_new_groq", return_value=failing), mock.patch.object(C, "_new_gemini",
                                                                                        return_value=failing), \
                C.use_user_keys({"groq": USER_GROQ, "gemini": USER_GEMINI}), \
                self.assertLogs("satyasetu", level="WARNING") as logs:
            self.assertEqual(C.scrub_keys(f"key={USER_GROQ}; other={USER_GEMINI}"), "key=***; other=***")
            with self.assertRaises(RuntimeError):
                C.get_llm().invoke("question")
        self.assertTrue(logs.output)
        self.assertNotIn(USER_GROQ, "\n".join(logs.output))
        self.assertIn("***", "\n".join(logs.output))

    def test_byok_ignores_conservation(self):
        with C.use_user_keys({"groq": USER_GROQ}), C.conserving():
            task, _, models = C.get_llm().plan("a question")
        self.assertEqual((task, models[0][0]), (C.TASK_RAG, "openai/gpt-oss-120b"))

    def test_key_format_checks(self):
        self.assertIsNone(C.byok_key_problem("groq", USER_GROQ))
        self.assertIsNone(C.byok_key_problem("gemini", USER_GEMINI))
        self.assertIn("gsk_", C.byok_key_problem("groq", USER_GEMINI))
        self.assertIn("AIza", C.byok_key_problem("gemini", USER_GROQ))
        self.assertIsNotNone(C.byok_key_problem("groq", "gsk_short"))
        self.assertIsNotNone(C.byok_key_problem("groq", "gsk_" + "a" * 20 + " " + "b" * 20))
        self.assertIsNotNone(C.byok_key_problem("openai", USER_GROQ))
        self.assertEqual(C.clean_user_keys({"groq": "  ", "gemini": None}), None)
        self.assertEqual(C.clean_user_keys({"groq": f" {USER_GROQ} ", "other": "x"}), {"groq": USER_GROQ})


# ---------------------------------------------------------------------------------------------------------------
# AMBER conservation in the router
# ---------------------------------------------------------------------------------------------------------------

class TestConservation(GovernorTestCase):
    def setUp(self) -> None:
        super().setUp()
        patches = [mock.patch.object(C, "_build_groq", return_value=mock.Mock()),
                   mock.patch.object(C, "_build_gemini", return_value=mock.Mock())]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_answer_writing_moves_to_the_light_chain(self):
        with C.conserving():
            task, reason, models = C.get_llm().plan("What is the leave policy?")
        self.assertEqual(task, C.TASK_FAST)
        self.assertEqual([m for m, _ in models], ["openai/gpt-oss-20b", "gemini-3.5-flash-lite", "gemini-helium"])
        self.assertIn("conserving the free pool", reason)

    def test_long_context_keeps_its_chain(self):
        with C.conserving():
            task, _, models = C.get_llm().plan("x" * 13000)
        self.assertEqual((task, models[0][0]), (C.TASK_LONG, "gemini-helium"))

    def test_a_heavy_pick_waits_and_a_light_pick_stays(self):
        with C.conserving():
            _, reason, models = C.get_llm(model_override="openai/gpt-oss-120b").plan("hello")
            self.assertEqual(models[0][0], "openai/gpt-oss-20b")
            self.assertIn("paused while the free pool is conserved", reason)
            _, _, models = C.get_llm(model_override="gemini-3.5-flash-lite").plan("hello")
            self.assertEqual(models[0][0], "gemini-3.5-flash-lite")

    def test_off_by_default_and_reset_per_run(self):
        self.assertEqual(C.get_llm().plan("hello")[0], C.TASK_RAG)
        C.set_request_policy(user_keys=None, conserve=True)
        self.assertEqual(C.get_llm().plan("hello")[0], C.TASK_FAST)
        C.set_request_policy(user_keys=None, conserve=False)  # what app.py does at the start of every run
        self.assertEqual(C.get_llm().plan("hello")[0], C.TASK_RAG)


# ---------------------------------------------------------------------------------------------------------------
# Storage: Redis, and the in-memory fallback when Redis is unavailable
# ---------------------------------------------------------------------------------------------------------------

class TestStorage(GovernorTestCase):
    def test_counts_go_to_redis_when_it_works(self):
        fake = FakeRedis()
        with mock.patch.object(redis_layer, "_redis", return_value=fake):
            self.fill(3, heavy=1)
            self.assertEqual(qg.pool_status(NOON).requests, 3)
        self.assertEqual(fake.data["satyasetu:quota:20261230:requests"], 3)
        self.assertEqual(fake.data["satyasetu:quota:20261230:heavy"], 1)
        self.assertEqual(len(fake.data["satyasetu:quota:20261230:users"]), 1)
        self.assertEqual(len(redis_layer._memory), 0)  # nothing fell back to memory
        # Keys live until an hour after the UTC day ends.
        self.assertEqual(fake.ttl["satyasetu:quota:20261230:requests"], 12 * 3600 + 3600)

    def test_falls_back_to_memory_when_redis_is_unreachable(self):
        with mock.patch.object(redis_layer, "_redis", return_value=BrokenRedis()), \
                self.assertLogs("satyasetu.cache", level="WARNING"):
            self.assertTrue(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)
            for _ in range(8):
                self.assertTrue(qg.admit("admin-1", qg.ROLE_ADMIN, now=NOON).allowed)
            status = qg.pool_status(NOON)
        self.assertEqual((status.requests, status.mode, status.active_users), (9, qg.RED, 2))
        self.assertGreater(redis_layer._stats["errors"], 0)
        self.assertFalse(qg.admit("member-1", qg.ROLE_MEMBER, now=NOON).allowed)  # RED, from memory

    def test_without_redis_configured_memory_is_used(self):
        self.assertFalse(redis_layer.configured())
        self.assertEqual(redis_layer.backend(), "memory")
        self.fill(2)
        self.assertEqual(qg.pool_status(NOON).requests, 2)

    def test_memory_store_is_thread_safe(self):
        with mock.patch.dict(os.environ, {"QUOTA_DAILY_REQUESTS": "100000"}):
            def work(n: int) -> None:
                for _ in range(50):
                    qg.admit(f"admin-{n}", qg.ROLE_ADMIN, now=NOON)
                    qg.add_tokens(2, NOON)

            threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            qg.flush(NOON)
            status = qg.pool_status(NOON)
        self.assertEqual((status.requests, status.active_users, status.tokens), (400, 8, 800))

    def test_memory_counter_and_set_helpers(self):
        redis_layer.write_counters({"t:a": 5, "t:b": 0}, {"t:s": "x"}, ttl=60)
        redis_layer.write_counters({"t:a": 2}, {"t:s": "x"}, ttl=60)
        redis_layer.write_counters({}, {"t:s": "y"}, ttl=60)
        self.assertEqual(redis_layer.read_counters(["t:a", "t:b"], ["t:s", "t:none"]), ([7, 0], [2, 0]))


if __name__ == "__main__":
    unittest.main()
