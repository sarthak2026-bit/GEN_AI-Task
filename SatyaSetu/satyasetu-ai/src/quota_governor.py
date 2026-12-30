"""Smart Dynamic Pool Quota Governor: one shared daily budget of free-tier LLM use, and per-user allowances that
shrink as the budget runs low.

The app runs on free tiers with daily caps (Groq, Gemini). Instead of a fixed "N chats a day" for everyone, the
governor counts what the whole app used today (UTC day) and picks a **pool mode**:

========  =================  ==========================================================================================
Mode      Pool used today    Effect for everyone who is not an admin
========  =================  ==========================================================================================
GREEN     below 50 %         Generous: members ``QUOTA_MEMBER_DAILY`` (60), guests ``QUOTA_GUEST_DAILY`` (20) a day,
                             heavy jobs ``QUOTA_HEAVY_DAILY`` (10), every model.
AMBER     50 % to below 80 % Conservation: smaller allowances (25 / 8 / 3) and ``conserve`` = answer-writing calls use
                             the light chain (gpt-oss-20b, Gemini Flash-Lite, optional free fallbacks); the answer cache
                             is used as always.
RED       80 % and above     Reserve: the last 20 % is kept for admins. Others get cached answers only (allowance 0 by
                             default), a notice with the reset time, and the option of their own free API key (BYOK).
========  =================  ==========================================================================================

Who is never limited here:

* **Admins** (``unlimited``): their requests count towards the pool (they use the same free keys) but are never
  refused, in any mode.
* **BYOK** (a user's own free key for this browser session only): not counted and never refused, because those calls
  do not touch the app's keys.

"Pool used" is the larger of two shares: request units (``requests + heavy x (QUOTA_HEAVY_WEIGHT - 1)``) against
``QUOTA_DAILY_REQUESTS``, and estimated tokens against ``QUOTA_DAILY_TOKENS``. ``QUOTA_DAILY_REQUESTS=0`` turns the
governor off (always GREEN, no daily allowances). ``QUOTA_FORCE_MODE=green|amber|red`` pins the mode (operations,
e.g. to save quota before a demo).

Storage: Upstash Redis through ``src.cache.redis_layer`` (shared by every replica), with that module's thread-safe
in-memory fallback when Redis is not configured or unreachable. Keys name their UTC day and expire an hour after it
ends. Users are stored only as a short one-way hash of their internal id: never a name or an email.

Token counts and cache hits are added up in this process (no network call per LLM call) and written with the next
admission, so a question costs at most two Redis round trips here (one read, one write).
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional, Tuple

from src.cache import redis_layer

log = logging.getLogger("satyasetu.quota")

GREEN, AMBER, RED = "green", "amber", "red"
MODES = (GREEN, AMBER, RED)
ROLE_ADMIN, ROLE_MEMBER, ROLE_GUEST = "admin", "member", "guest"
ROLES = (ROLE_ADMIN, ROLE_MEMBER, ROLE_GUEST)

IST = timezone(timedelta(hours=5, minutes=30))
KEY_PREFIX = "quota:"
STATUS_CACHE_SECONDS = 5.0  # the UI's status reads (notice, admin meter); admissions always read fresh

# Defaults sized for the free tiers in AGENTS.md section 2a (about 100 requests / 200K tokens a day per Groq model,
# plus the Gemini models). One Ask question makes about 3-10 LLM calls. Tune them in the app's secrets.
DEFAULTS: Dict[str, str] = {
    "QUOTA_DAILY_REQUESTS": "300",
    "QUOTA_DAILY_TOKENS": "1000000",
    "QUOTA_HEAVY_WEIGHT": "3",
    "QUOTA_AMBER_AT": "50",
    "QUOTA_RED_AT": "80",
    # Per-user daily allowance in GREEN, AMBER, RED (0 in RED = cached answers only).
    "QUOTA_MEMBER_DAILY": "60,25,0",
    "QUOTA_GUEST_DAILY": "20,8,0",
    "QUOTA_HEAVY_DAILY": "10,3,0",
    "QUOTA_FORCE_MODE": "",
}
ENV_VARS = tuple(DEFAULTS)
HEAVY_LABEL = "ResumeGrill / AI Interviewer"


def _raw(name: str) -> str:
    value = os.getenv(name, "").strip()
    if value:
        return value
    try:  # Streamlit Cloud secrets, when running inside Streamlit
        import streamlit as st

        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def _int(name: str, minimum: int = 0) -> int:
    try:
        return max(minimum, int(float(_raw(name) or DEFAULTS[name])))
    except ValueError:
        return max(minimum, int(DEFAULTS[name]))


def _triple(name: str) -> Dict[str, int]:
    """'60,25,0' -> {green: 60, amber: 25, red: 0}; a bad value falls back to the default for that slot."""
    default = [int(x) for x in DEFAULTS[name].split(",")]
    parts = [p.strip() for p in (_raw(name) or DEFAULTS[name]).split(",")]
    out: Dict[str, int] = {}
    for i, mode in enumerate(MODES):
        try:
            out[mode] = max(0, int(parts[i]))
        except (IndexError, ValueError):
            out[mode] = default[i]
    return out


@dataclass(frozen=True)
class Budget:
    requests: int            # request units a day (0 = governor off)
    tokens: int              # estimated tokens a day (0 = not used for the mode)
    heavy_weight: int        # one heavy job counts as this many requests
    amber_at: float          # % of the pool used where AMBER starts
    red_at: float            # % of the pool used where RED starts
    member_daily: Dict[str, int] = field(default_factory=dict)
    guest_daily: Dict[str, int] = field(default_factory=dict)
    heavy_daily: Dict[str, int] = field(default_factory=dict)
    force_mode: str = ""

    @property
    def enabled(self) -> bool:
        return self.requests > 0


def budget() -> Budget:
    """The budget from the environment / secrets (cheap; read on every call so a changed secret applies at once)."""
    amber = min(_int("QUOTA_AMBER_AT"), 100)
    red = min(max(_int("QUOTA_RED_AT"), amber), 100)
    force = _raw("QUOTA_FORCE_MODE").lower()
    return Budget(requests=_int("QUOTA_DAILY_REQUESTS"), tokens=_int("QUOTA_DAILY_TOKENS"),
                  heavy_weight=_int("QUOTA_HEAVY_WEIGHT", 1), amber_at=float(amber), red_at=float(red),
                  member_daily=_triple("QUOTA_MEMBER_DAILY"), guest_daily=_triple("QUOTA_GUEST_DAILY"),
                  heavy_daily=_triple("QUOTA_HEAVY_DAILY"), force_mode=force if force in MODES else "")


# --- The UTC day ----------------------------------------------------------------------------------------------------
def _utc(now: Optional[datetime]) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def day_key(now: Optional[datetime] = None) -> str:
    return _utc(now).strftime("%Y%m%d")


def next_reset(now: Optional[datetime] = None) -> datetime:
    """The next UTC midnight (when every daily counter starts again)."""
    t = _utc(now)
    return datetime(t.year, t.month, t.day, tzinfo=timezone.utc) + timedelta(days=1)


def seconds_to_reset(now: Optional[datetime] = None) -> int:
    return max(1, int((next_reset(now) - _utc(now)).total_seconds() + 0.999))


def reset_text(now: Optional[datetime] = None) -> str:
    """'00:00 UTC (05:30 IST), in 3 h 12 min'."""
    left = seconds_to_reset(now)
    hours, minutes = divmod((left + 59) // 60, 60)
    when = f"{hours} h {minutes} min" if hours else f"{max(minutes, 1)} min"
    ist = next_reset(now).astimezone(IST).strftime("%H:%M")
    return f"00:00 UTC ({ist} IST), in {when}"


def _ttl(now: Optional[datetime]) -> int:
    return seconds_to_reset(now) + 3600


def _keys(day: str) -> Dict[str, str]:
    base = f"{KEY_PREFIX}{day}:"
    return {"requests": base + "requests", "tokens": base + "tokens", "heavy": base + "heavy",
            "cache_hits": base + "cache_hits", "users": base + "users"}


def user_hash(user_id: str) -> str:
    """A short one-way id for counters: never the user's name, email or raw id."""
    return hashlib.sha256(f"satyasetu-quota:{user_id}".encode("utf-8")).hexdigest()[:16]


def _user_keys(day: str, user_id: str) -> Tuple[str, str]:
    h = user_hash(user_id)
    return f"{KEY_PREFIX}{day}:u:{h}", f"{KEY_PREFIX}{day}:h:{h}"


# --- Tokens and cache hits, added up in memory ---------------------------------------------------------------------
_pending_lock = threading.Lock()
_pending: Dict[str, int] = {"tokens": 0, "cache_hits": 0}
_pending_day = ""


def _take_pending(day: str) -> Dict[str, int]:
    """The amounts added since the last write (dropped when the UTC day changed since: they belong to yesterday)."""
    global _pending_day
    with _pending_lock:
        taken = dict(_pending) if _pending_day in ("", day) else {"tokens": 0, "cache_hits": 0}
        _pending["tokens"] = _pending["cache_hits"] = 0
        _pending_day = day
    return taken


def _peek_pending(day: str) -> Dict[str, int]:
    with _pending_lock:
        return dict(_pending) if _pending_day in ("", day) else {"tokens": 0, "cache_hits": 0}


def _add_pending(name: str, amount: int, now: Optional[datetime]) -> None:
    global _pending_day
    day = day_key(now)
    with _pending_lock:
        if _pending_day not in ("", day):
            _pending["tokens"] = _pending["cache_hits"] = 0
        _pending_day = day
        _pending[name] += int(amount)


def add_tokens(tokens: int, now: Optional[datetime] = None) -> None:
    """Count tokens one LLM call used on the app's keys (memory only; written with the next admission)."""
    if tokens > 0:
        _add_pending("tokens", tokens, now)


def record_cache_hit(now: Optional[datetime] = None) -> None:
    """A question answered from the answer cache (0 tokens): shown on the admin meter as quota saved."""
    _add_pending("cache_hits", 1, now)


def flush(now: Optional[datetime] = None) -> None:
    """Write the pending token and cache-hit counts now (admissions do this by themselves)."""
    day = day_key(now)
    taken = _take_pending(day)
    keys = _keys(day)
    redis_layer.write_counters({keys["tokens"]: taken["tokens"], keys["cache_hits"]: taken["cache_hits"]},
                               ttl=_ttl(now))


# --- Pool status ----------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class PoolStatus:
    day: str
    requests: int
    tokens: int
    heavy: int
    cache_hits: int
    active_users: int
    used_pct: float
    mode: str
    resets_in: int
    enabled: bool
    forced: bool = False

    @property
    def label(self) -> str:
        return self.mode.upper()


def used_pct(requests: int, heavy: int, tokens: int, b: Budget) -> float:
    if not b.enabled:
        return 0.0
    units = requests + heavy * (b.heavy_weight - 1)
    shares = [units / b.requests]
    if b.tokens > 0:
        shares.append(tokens / b.tokens)
    return round(max(shares) * 100.0, 1)


def mode_for(pct: float, b: Optional[Budget] = None) -> str:
    """GREEN below ``amber_at`` %, AMBER from ``amber_at`` to below ``red_at`` %, RED from ``red_at`` %."""
    b = b or budget()
    if not b.enabled:
        return GREEN
    if pct >= b.red_at:
        return RED
    if pct >= b.amber_at:
        return AMBER
    return GREEN


_status_lock = threading.Lock()
_status_cache: Dict[str, object] = {"at": 0.0, "value": None}


def _status_from(values: Tuple[int, int, int, int], users: int, b: Budget, now: Optional[datetime],
                 force: str = "") -> PoolStatus:
    requests, tokens, heavy, cache_hits = values
    day = day_key(now)
    pending = _peek_pending(day)
    tokens += pending["tokens"]
    cache_hits += pending["cache_hits"]
    pct = used_pct(requests, heavy, tokens, b)
    forced = force if force in MODES else b.force_mode
    mode = forced or mode_for(pct, b)
    return PoolStatus(day=day, requests=requests, tokens=tokens, heavy=heavy, cache_hits=cache_hits,
                      active_users=users, used_pct=pct, mode=mode, resets_in=seconds_to_reset(now),
                      enabled=b.enabled, forced=bool(forced))


def pool_status(now: Optional[datetime] = None, *, fresh: bool = False, force: str = "") -> PoolStatus:
    """Today's app-wide usage and mode. Cached for a few seconds per process unless ``fresh`` (or ``now``) is given."""
    b = budget()
    cacheable = now is None and not fresh and not force
    if cacheable:
        with _status_lock:
            cached = _status_cache["value"]
            if cached is not None and time.monotonic() - float(_status_cache["at"]) < STATUS_CACHE_SECONDS \
                    and cached.day == day_key():  # type: ignore[attr-defined]
                return cached  # type: ignore[return-value]
    keys = _keys(day_key(now))
    values, sets = redis_layer.read_counters([keys["requests"], keys["tokens"], keys["heavy"], keys["cache_hits"]],
                                             [keys["users"]])
    status = _status_from(tuple(values), sets[0], b, now, force)  # type: ignore[arg-type]
    if cacheable:
        with _status_lock:
            _status_cache.update(at=time.monotonic(), value=status)
    return status


# --- Decisions ------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Decision:
    allowed: bool
    mode: str
    reason: str               # admin | byok | off | ok | daily_cap | heavy_cap | reserve
    message: str = ""
    conserve: bool = False    # AMBER: answer-writing calls use the light model chain
    unlimited: bool = False   # admin or BYOK: no allowance applies
    resets_in: int = 0
    remaining: Optional[int] = None  # questions left today for this user (None = no allowance applies)
    heavy: bool = False


def allowance(role: str, mode: str, b: Optional[Budget] = None) -> Tuple[Optional[int], Optional[int]]:
    """(questions a day, heavy jobs a day) for a role in a mode; None = unlimited."""
    b = b or budget()
    if role == ROLE_ADMIN or not b.enabled:
        return None, None
    daily = (b.guest_daily if role == ROLE_GUEST else b.member_daily)[mode]
    return daily, min(b.heavy_daily[mode], daily)


def _refusal(reason: str, mode: str, limit: int, now: Optional[datetime]) -> str:
    when = reset_text(now)
    if reason == "reserve":
        return ("Today's shared free AI quota is almost used up, so the rest is held in reserve. Saved (cached) "
                f"answers still work. The quota resets at {when}. You can also add your own free API key to keep "
                "going now.")
    if reason == "heavy_cap":
        return (f"You've used today's {limit} {HEAVY_LABEL} runs while the shared free quota is "
                f"{'running low' if mode != GREEN else 'busy'}. More open up at {when}, or add your own free API "
                "key to keep going now.")
    return (f"You've used today's {limit} free questions"
            + (" (the shared free quota is running low, so allowances are smaller)" if mode != GREEN else "")
            + f". More open up at {when}, or add your own free API key to keep going now.")


def check(user_id: str, role: str, *, heavy: bool = False, byok: bool = False, now: Optional[datetime] = None,
          status: Optional[PoolStatus] = None, used: Tuple[int, int] = (0, 0)) -> Decision:
    """Would this request be allowed? No counting. ``used`` = (questions, heavy jobs) this user made today."""
    b = budget()
    status = status or pool_status(now, fresh=True)
    resets = seconds_to_reset(now)
    if role == ROLE_ADMIN:
        return Decision(True, status.mode, "admin", unlimited=True, resets_in=resets, heavy=heavy)
    if byok:
        return Decision(True, status.mode, "byok", unlimited=True, resets_in=resets, heavy=heavy)
    if not b.enabled:
        return Decision(True, GREEN, "off", resets_in=resets, heavy=heavy)
    daily, heavy_cap = allowance(role, status.mode, b)
    assert daily is not None and heavy_cap is not None
    conserve = status.mode != GREEN
    asked, heavy_used = used
    remaining = max(daily - asked, 0)
    if status.mode == RED and daily == 0:
        return Decision(False, RED, "reserve", _refusal("reserve", RED, 0, now), conserve, resets_in=resets,
                        remaining=0, heavy=heavy)
    if asked >= daily:
        return Decision(False, status.mode, "daily_cap", _refusal("daily_cap", status.mode, daily, now), conserve,
                        resets_in=resets, remaining=0, heavy=heavy)
    if heavy and heavy_used >= heavy_cap:
        return Decision(False, status.mode, "heavy_cap", _refusal("heavy_cap", status.mode, heavy_cap, now),
                        conserve, resets_in=resets, remaining=remaining, heavy=heavy)
    return Decision(True, status.mode, "ok", conserve=conserve, resets_in=resets, remaining=remaining - 1,
                    heavy=heavy)


def admit(user_id: str, role: str, *, heavy: bool = False, byok: bool = False, now: Optional[datetime] = None,
          force: str = "") -> Decision:
    """Decide on one LLM-backed request and, when it is allowed on the app's keys, count it.

    BYOK requests are neither counted nor refused. Admin requests are counted (they use the pool) but never refused.
    ``force`` pins the mode for this decision (the E2E suite's per-session override; ``QUOTA_FORCE_MODE`` does the
    same for everyone).
    """
    if role not in ROLES:
        raise ValueError(f"Unknown quota role {role!r}; use one of {ROLES}.")
    if byok:
        return Decision(True, pool_status(now, force=force).mode, "byok", unlimited=True,
                        resets_in=seconds_to_reset(now), heavy=heavy)
    day = day_key(now)
    keys = _keys(day)
    u_key, h_key = _user_keys(day, user_id)
    values, sets = redis_layer.read_counters(
        [keys["requests"], keys["tokens"], keys["heavy"], keys["cache_hits"], u_key, h_key], [keys["users"]])
    status = _status_from(tuple(values[:4]), sets[0], budget(), now, force)  # type: ignore[arg-type]
    decision = check(user_id, role, heavy=heavy, now=now, status=status, used=(values[4], values[5]))
    pending = _take_pending(day)
    increments = {keys["tokens"]: pending["tokens"], keys["cache_hits"]: pending["cache_hits"]}
    members: Dict[str, str] = {}
    if decision.allowed:
        increments.update({keys["requests"]: 1, u_key: 1})
        if heavy:
            increments.update({keys["heavy"]: 1, h_key: 1})
        members[keys["users"]] = user_hash(user_id)
    redis_layer.write_counters(increments, members, ttl=_ttl(now))
    with _status_lock:
        _status_cache["value"] = None  # the next status read sees this request
    if not decision.allowed:
        log.info("Quota: refused a %s request (%s, pool %s at %.0f%%)", role, decision.reason, status.mode,
                 status.used_pct)
    return decision


def user_usage(user_id: str, now: Optional[datetime] = None) -> Tuple[int, int]:
    """(questions, heavy jobs) this user made today on the app's keys."""
    day = day_key(now)
    values, _ = redis_layer.read_counters(list(_user_keys(day, user_id)))
    return values[0], values[1]


def _reset_for_tests() -> None:
    global _pending_day
    with _pending_lock:
        _pending["tokens"] = _pending["cache_hits"] = 0
        _pending_day = ""
    with _status_lock:
        _status_cache.update(at=0.0, value=None)
