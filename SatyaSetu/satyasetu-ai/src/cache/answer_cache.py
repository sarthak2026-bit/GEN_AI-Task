"""Cache of grounded answers, shared by every user and replica (Redis) or by this server (memory fallback).

Only answers that are safe to repeat are stored:
  * the first question of a conversation (follow-ups depend on the earlier turns),
  * grounded in the indexed documents (verified by the hallucination check),
  * not using live web results (those go stale),
  * not a General AI answer (the "direct answer" route, or a "not in your documents" / unverified hand-off).

The key covers everything that changes the answer: the normalised question, search mode, model, personal
instructions, document filter, the **owner** (whose personal Knowledge Base was searched) and the fingerprint of
exactly the documents that owner can read (``index_version`` of their owner scope). So user A's answer from a
private document is never served to user B, and an add / delete in A's Knowledge Base makes A's old entries
unreachable without touching anyone else's; entries also expire after ``ANSWER_CACHE_TTL`` seconds (default 6
hours, 0 = off).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional, Sequence

from src.cache import redis_layer

log = logging.getLogger("satyasetu.cache")

DEFAULT_TTL = 6 * 60 * 60
SCHEMA = "v2"  # bump when the stored shape or the key changes (v2: per-owner keys)


def ttl() -> int:
    raw = redis_layer._secret("ANSWER_CACHE_TTL") or os.getenv("ANSWER_CACHE_TTL", "")
    try:
        return max(0, int(raw)) if raw else DEFAULT_TTL
    except ValueError:
        return DEFAULT_TTL


def enabled() -> bool:
    return ttl() > 0


def normalise(question: str) -> str:
    """Case, spacing and trailing punctuation do not change the answer."""
    text = " ".join((question or "").lower().split())
    return re.sub(r"[\s?.!]+$", "", text)


def current_index_version(owner: Optional[str] = None) -> str:
    """Fingerprint of the documents `owner` may read (default: the shared documents)."""
    try:
        from src.ingestion.indexer import owner_scope
        from src.retrieval.hybrid_retriever import get_retriever

        return get_retriever().index_version(owner_scope(owner))
    except Exception as exc:  # no index yet, Qdrant unreachable...: then nothing is cached
        log.debug("Index version unavailable: %s", exc)
        return ""


def make_key(question: str, *, mode: str, model: Optional[str], instructions: str = "",
             sources: Optional[Sequence[str]] = None, version: Optional[str] = None,
             owner: Optional[str] = None) -> Optional[str]:
    """Cache key, or None when the answer must not be cached (no index fingerprint, empty question).

    `owner`: the signed-in user whose Knowledge Base is searched (None = a guest / shared documents only)."""
    from src.ingestion.indexer import owner_scope

    norm = normalise(question)
    scope = owner_scope(owner)
    version = current_index_version(owner) if version is None else version
    if not norm or not version:
        return None
    material = json.dumps([SCHEMA, norm, mode or "quick", model or "default", instructions or "",
                           sorted(sources or []), list(scope), version], ensure_ascii=False)
    return "answer:" + hashlib.sha256(material.encode("utf-8")).hexdigest()


def cacheable(result: Dict[str, Any], history: Optional[List[Any]]) -> bool:
    # Only verified knowledge-base answers: never General AI, web, "not in your documents" or unverified replies.
    return (not history and bool(result.get("is_grounded")) and not result.get("web_searched")
            and result.get("route") != "direct_answer" and result.get("answer_type", "verified") == "verified"
            and bool(result.get("answer")))


def get(key: Optional[str]) -> Optional[Dict[str, Any]]:
    if not key or not enabled():
        return None
    entry = redis_layer.get_json(key)
    if not isinstance(entry, dict) or not isinstance(entry.get("result"), dict):
        return None
    return entry


def put(key: Optional[str], result: Dict[str, Any], steps: List[Dict[str, Any]], seconds: float,
        history: Optional[List[Any]] = None) -> bool:
    if not key or not enabled() or not cacheable(result, history):
        return False
    return redis_layer.set_json(key, {"result": result, "steps": steps, "seconds": float(seconds)}, ttl())
