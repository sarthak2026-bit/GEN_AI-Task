"""Shared key/value cache and rate limiter: Upstash Redis (free tier) with an in-memory fallback.

Set ``REDIS_URL`` (``rediss://default:<password>@<host>.upstash.io:6379``) to share cached answers and rate-limit
counters across every replica and every reboot. Without it, or while Redis is unreachable, the same functions work
from a per-process memory store, so local development needs nothing extra and the app never fails because of the
cache.

Failure policy: the cache is an optimisation, never a dependency. Every Redis error is logged once, a short circuit
breaker (``BREAKER_SECONDS``) stops further Redis calls for a while, and the memory store answers in the meantime.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Sequence, Tuple

log = logging.getLogger("satyasetu.cache")

NAMESPACE = "satyasetu:"
BREAKER_SECONDS = 30.0
SOCKET_TIMEOUT = 2.0
MEMORY_MAX_KEYS = 2000


def _secret(name: str) -> str:
    value = os.getenv(name, "")
    if value:
        return value.strip()
    try:  # Streamlit Cloud secrets, when running inside Streamlit
        import streamlit as st

        return str(st.secrets.get(name, "") or "").strip()
    except Exception:
        return ""


def redis_url() -> str:
    return _secret("REDIS_URL")


def mask(text: Any) -> str:
    """Hide the password in a redis URL (or an error message that quotes one)."""
    return re.sub(r"(rediss?://[^:@/\s]*:)[^@\s]+@", r"\1***@", str(text))


# --- In-memory fallback -------------------------------------------------------------------------------------------
class _Memory:
    """A tiny thread-safe TTL store (LRU-bounded) with the few Redis operations this app needs."""

    def __init__(self, max_keys: int = MEMORY_MAX_KEYS) -> None:
        self._data: "OrderedDict[str, Tuple[str, float]]" = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_keys

    def _alive(self, key: str, now: float) -> Optional[str]:
        item = self._data.get(key)
        if item is None:
            return None
        value, expires = item
        if expires and expires <= now:
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return value

    def get(self, key: str) -> Optional[str]:
        with self._lock:
            return self._alive(key, time.time())

    def set(self, key: str, value: str, ttl: int) -> None:
        with self._lock:
            self._data[key] = (value, time.time() + ttl if ttl > 0 else 0.0)
            self._data.move_to_end(key)
            while len(self._data) > self._max:
                self._data.popitem(last=False)

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def incr(self, key: str, ttl: int) -> int:
        """Increment a counter; the expiry is set when the counter is created (fixed window)."""
        with self._lock:
            now = time.time()
            current = self._alive(key, now)
            if current is None:
                self._data[key] = ("1", now + ttl)
                return 1
            value = int(current) + 1
            self._data[key] = (str(value), self._data[key][1])
            return value

    def incrby(self, key: str, amount: int, ttl: int) -> int:
        """Add ``amount`` to a counter; like ``incr``, the expiry is set when the counter is created."""
        with self._lock:
            now = time.time()
            current = self._alive(key, now)
            if current is None:
                self._data[key] = (str(int(amount)), now + ttl)
                return int(amount)
            try:
                value = int(current) + int(amount)
            except ValueError:
                value = int(amount)
            self._data[key] = (str(value), self._data[key][1])
            self._data.move_to_end(key)
            return value

    def sadd(self, key: str, member: str, ttl: int) -> None:
        """Add one member to a set (stored as a JSON list); the expiry is set when the set is created."""
        with self._lock:
            now = time.time()
            current = self._alive(key, now)
            if current is None:
                self._data[key] = (json.dumps([member]), now + ttl)
                return
            try:
                members = set(json.loads(current))
            except (TypeError, ValueError):
                members = set()
            members.add(member)
            self._data[key] = (json.dumps(sorted(members)), self._data[key][1])
            self._data.move_to_end(key)

    def scard(self, key: str) -> int:
        with self._lock:
            current = self._alive(key, time.time())
        if current is None:
            return 0
        try:
            return len(json.loads(current))
        except (TypeError, ValueError):
            return 0

    def clear(self) -> None:
        with self._lock:
            self._data.clear()

    def __len__(self) -> int:
        return len(self._data)


_memory = _Memory()
_client: Any = None
_client_url = ""
_client_lock = threading.Lock()
_breaker_lock = threading.Lock()
_down_until = 0.0
_last_error = ""
_stats = {"hits": 0, "misses": 0, "errors": 0}


def configured() -> bool:
    return bool(redis_url())


def _redis():
    """The shared Redis client, or None (not configured, package missing, or circuit breaker open)."""
    global _client, _client_url
    url = redis_url()
    if not url or time.monotonic() < _down_until:
        return None
    with _client_lock:
        if _client is not None and _client_url == url:
            return _client
        try:
            import redis  # optional dependency: requirements.txt installs it, local dev may not have it
        except ImportError:
            _trip(RuntimeError("the 'redis' package is not installed (pip install redis)"))
            return None
        if not url.startswith(("redis://", "rediss://")):
            # The Upstash console also shows an https:// REST URL; only the redis(s):// URL works here.
            _trip(ValueError("REDIS_URL must start with rediss:// (Upstash: Connect -> 'redis-cli' / TCP URL), "
                             "not the https:// REST URL"))
            return None
        try:
            _client = redis.Redis.from_url(
                url, decode_responses=True, socket_timeout=SOCKET_TIMEOUT, socket_connect_timeout=SOCKET_TIMEOUT,
                health_check_interval=30, retry_on_timeout=False)
        except Exception as exc:  # malformed URL (bad port, unescaped '@' in the password...)
            _trip(exc)
            return None
        _client_url = url
        return _client


def _trip(exc: BaseException) -> None:
    """Open the circuit breaker: use memory for BREAKER_SECONDS, then try Redis again."""
    global _down_until, _last_error
    message = mask(f"{exc.__class__.__name__}: {exc}")
    with _breaker_lock:
        _stats["errors"] += 1
        if message != _last_error or time.monotonic() >= _down_until:
            log.warning("Redis unavailable, using the in-memory cache for %ss: %s", int(BREAKER_SECONDS), message)
        _last_error = message
        _down_until = time.monotonic() + BREAKER_SECONDS


def _call(op: str, *args: Any) -> Tuple[bool, Any]:
    """Run one Redis command. Returns (True, result) or (False, None) when Redis is not usable right now."""
    client = _redis()
    if client is None:
        return False, None
    try:
        return True, getattr(client, op)(*args)
    except Exception as exc:  # connection refused, timeout, auth, quota exceeded on the free tier...
        _trip(exc)
        return False, None


def backend() -> str:
    """'redis' when the next call would go to Redis, else 'memory'."""
    return "redis" if _redis() is not None else "memory"


# --- Key/value API ------------------------------------------------------------------------------------------------
def get_json(key: str) -> Optional[Any]:
    full = NAMESPACE + key
    ok, raw = _call("get", full)
    if not ok:
        raw = _memory.get(full)
    if raw is None:
        _stats["misses"] += 1
        return None
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    _stats["hits"] += 1
    return value


def _plain(obj: Any) -> Any:
    """numpy scalars (scores) stay numbers; anything else unknown becomes text."""
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    return str(obj)


def set_json(key: str, value: Any, ttl: int) -> bool:
    """Store a JSON-serialisable value for ``ttl`` seconds. Returns False if it could not be serialised."""
    try:
        raw = json.dumps(value, default=_plain, separators=(",", ":"))
    except (TypeError, ValueError):
        return False
    full = NAMESPACE + key
    ok, _ = _call_set(full, raw, ttl)
    if not ok:
        _memory.set(full, raw, int(ttl))
    return True


def _call_set(full: str, raw: str, ttl: int) -> Tuple[bool, Any]:
    client = _redis()
    if client is None:
        return False, None
    try:
        return True, client.set(full, raw, ex=max(1, int(ttl)))
    except Exception as exc:
        _trip(exc)
        return False, None


def delete(key: str) -> None:
    full = NAMESPACE + key
    _call("delete", full)
    _memory.delete(full)


# --- Rate limiting ------------------------------------------------------------------------------------------------
def _incr_window(full: str, window: int) -> int:
    client = _redis()
    if client is not None:
        try:
            pipe = client.pipeline(transaction=True)
            pipe.incr(full)
            pipe.expire(full, window)  # the key names its own time slot, so refreshing the expiry is harmless
            count = pipe.execute()[0]
            return int(count)
        except Exception as exc:
            _trip(exc)
    return _memory.incr(full, window)


def hit(bucket: str, limit: int, window: int = 60) -> Tuple[bool, int]:
    """Count one request in a fixed ``window`` for ``bucket``.

    Returns (allowed, retry_after_seconds). ``limit <= 0`` disables the limit.
    """
    if limit <= 0:
        return True, 0
    window = max(1, int(window))
    slot = int(time.time() // window)
    count = _incr_window(f"{NAMESPACE}rl:{bucket}:{slot}", window + 1)
    if count <= limit:
        return True, 0
    return False, max(1, window - int(time.time() % window))


# --- Daily counters (quota governor) ------------------------------------------------------------------------------
def read_counters(keys: List[str], set_keys: Sequence[str] = ()) -> Tuple[List[int], List[int]]:
    """Integer counters (0 when missing) and set sizes, in one Redis round trip (memory without Redis)."""
    full = [NAMESPACE + k for k in keys]
    sets = [NAMESPACE + k for k in set_keys]
    client = _redis()
    if client is not None:
        try:
            pipe = client.pipeline(transaction=False)
            if full:
                pipe.mget(full)
            for key in sets:
                pipe.scard(key)
            out = pipe.execute()
            values = out.pop(0) if full else []
            return [_as_int(v) for v in values], [int(n or 0) for n in out]
        except Exception as exc:
            _trip(exc)
    return [_as_int(_memory.get(k)) for k in full], [_memory.scard(k) for k in sets]


def write_counters(increments: Dict[str, int], members: Optional[Dict[str, str]] = None, ttl: int = 86400) -> None:
    """Add to counters and put members into sets, in one Redis round trip (memory without Redis). Every key gets
    ``ttl`` seconds (the daily keys name their own day, so refreshing the expiry is harmless)."""
    adds = {NAMESPACE + k: int(v) for k, v in increments.items() if int(v)}
    sets = {NAMESPACE + k: str(m) for k, m in (members or {}).items()}
    if not adds and not sets:
        return
    ttl = max(1, int(ttl))
    client = _redis()
    if client is not None:
        try:
            pipe = client.pipeline(transaction=True)
            for key, amount in adds.items():
                pipe.incrby(key, amount)
                pipe.expire(key, ttl)
            for key, member in sets.items():
                pipe.sadd(key, member)
                pipe.expire(key, ttl)
            pipe.execute()
            return
        except Exception as exc:
            _trip(exc)
    for key, amount in adds.items():
        _memory.incrby(key, amount, ttl)
    for key, member in sets.items():
        _memory.sadd(key, member, ttl)


def _as_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


# --- Status -------------------------------------------------------------------------------------------------------
def describe() -> str:
    url = redis_url()
    if not url:
        return "In-memory (this server only)"
    host = re.sub(r"^rediss?://([^@]*@)?", "", url).split("/")[0].split(":")[0]
    kind = "Upstash Redis" if host.endswith("upstash.io") else "Redis"
    return f"{kind} ({host})"


def status() -> Dict[str, Any]:
    """Health for the System/Plugins pages. Pings Redis when configured (never raises)."""
    info: Dict[str, Any] = {"configured": configured(), "backend": "memory", "description": describe(),
                            "memory_keys": len(_memory), **_stats, "error": _last_error}
    if configured():
        ok, pong = _call("ping")
        info["backend"] = "redis" if ok and pong else "memory"
        info["error"] = "" if info["backend"] == "redis" else _last_error
    return info


def _reset_for_tests() -> None:
    global _client, _client_url, _down_until, _last_error
    with _client_lock:
        _client, _client_url = None, ""
    _down_until, _last_error = 0.0, ""
    _memory.clear()
    for k in _stats:
        _stats[k] = 0
