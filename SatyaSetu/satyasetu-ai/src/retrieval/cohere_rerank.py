"""Optional Cohere reranker (free trial key): used ONLY when COHERE_API_KEY is set.

The local cross-encoder always runs first (its score stays in `scores["rerank"]`, which the app's relevance
thresholds read). With a Cohere key the candidates are then ordered by Cohere's relevance score as well
(`scores["cohere"]`). No key, a timeout, a quota error or any other failure returns None, and the existing hybrid
ranking is used silently: the reranker can make results better, never break them.

Privacy: with a key set, the query and the candidate passages are sent to Cohere (see PRIVACY.md).
"""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from src.config import get_settings

logger = logging.getLogger("satyasetu.retrieval")

COHERE_URL = "https://api.cohere.com/v2/rerank"
COHERE_MODEL = "rerank-v3.5"
TIMEOUT_S = 4.0
MAX_DOC_CHARS = 2_000


def enabled() -> bool:
    from src import e2e_fake

    return bool(get_settings().cohere_api_key) and not e2e_fake.enabled()


def relevance(query: str, docs: List[Dict]) -> Optional[List[float]]:
    """Cohere relevance score per doc (same order as `docs`), or None when Cohere is off or fails."""
    if not docs or not enabled():
        return None
    try:
        import httpx

        response = httpx.post(
            COHERE_URL, timeout=TIMEOUT_S,
            headers={"Authorization": f"Bearer {get_settings().cohere_api_key}", "Content-Type": "application/json"},
            json={"model": COHERE_MODEL, "query": query[:2_000],
                  "documents": [str(d.get("content", ""))[:MAX_DOC_CHARS] for d in docs]},
        )
        response.raise_for_status()
        scores = [0.0] * len(docs)
        for item in response.json().get("results", []):
            index = int(item.get("index", -1))
            if 0 <= index < len(docs):
                scores[index] = float(item.get("relevance_score", 0.0))
        return scores
    except Exception as exc:  # quota, timeout, network, API change: keep the local ranking
        logger.info("Cohere rerank skipped (%s); using the local cross-encoder ranking.", exc.__class__.__name__)
        return None
