"""Hybrid retrieval pipeline.

    Qdrant dense (bge-small)  ─┐
                               ├─ Reciprocal Rank Fusion -> top-12 -> Cross-Encoder rerank -> top-4
    BM25 sparse (rank_bm25)   ─┘

Every result is a plain dict so it serializes cleanly through LangGraph state,
FastAPI and Streamlit:
    {"id", "content", "metadata": {"source", "page", ...}, "scores": {...}}
"""

from __future__ import annotations

import logging
import threading
from typing import Dict, List, Optional, Sequence

from src.config import get_embedder, get_qdrant_client, get_reranker, get_settings, qdrant_is_remote
from src.ingestion.indexer import load_bm25_store, sync_bm25_with_qdrant, tokenize

logger = logging.getLogger("satyasetu.retrieval")

RRF_K = 60  # standard RRF damping constant


class HybridRetriever:
    def __init__(self, candidate_k: int = 24):
        self.candidate_k = candidate_k
        self._bm25_store: Optional[Dict] = None
        self._bm25_mtime: float = -1.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ BM25
    def _bm25(self) -> Dict:
        """Load (or hot-reload after re-indexing) the pickled BM25 index.

        With a remote Qdrant (QDRANT_URL) the pickle is a cache of Qdrant's chunk texts: it is first brought up to
        date with the cluster (throttled), so documents indexed by another replica become keyword-searchable too.
        """
        if qdrant_is_remote():
            sync_bm25_with_qdrant()
        path = get_settings().bm25_path
        mtime = path.stat().st_mtime if path.exists() else 0.0
        with self._lock:
            if self._bm25_store is None or mtime != self._bm25_mtime:
                self._bm25_store = load_bm25_store()
                self._bm25_mtime = mtime
            return self._bm25_store

    def index_version(self) -> str:
        """Fingerprint of the indexed chunks (changes after any re-index); part of the answer-cache key."""
        return str(self._bm25().get("version") or "")

    def sparse_search(self, query: str, k: int, sources: Optional[Sequence[str]] = None) -> List[Dict]:
        store = self._bm25()
        bm25, chunks = store.get("bm25"), store.get("chunks", [])
        tokens = tokenize(query)
        if bm25 is None or not chunks or not tokens:
            return []
        scores = bm25.get_scores(tokens)
        allowed = set(sources or [])
        candidates = [i for i in range(len(chunks)) if not allowed or chunks[i]["metadata"]["source"] in allowed]
        ranked = sorted(candidates, key=lambda i: scores[i], reverse=True)[:k]
        return [
            {
                "id": chunks[i]["id"],
                "content": chunks[i]["text"],
                "metadata": dict(chunks[i]["metadata"]),
                "scores": {"bm25": float(scores[i])},
            }
            for i in ranked
            if scores[i] > 0
        ]

    # ----------------------------------------------------------------- Dense
    def dense_search(self, query: str, k: int, sources: Optional[Sequence[str]] = None) -> List[Dict]:
        from qdrant_client import models

        client = get_qdrant_client()
        name = get_settings().collection_name
        if not client.collection_exists(name):
            return []
        vector = get_embedder().embed_query(query)
        query_filter = (
            models.Filter(must=[models.FieldCondition(key="source", match=models.MatchAny(any=list(sources)))])
            if sources
            else None
        )
        response = client.query_points(
            collection_name=name, query=vector, query_filter=query_filter, limit=k, with_payload=True
        )
        results = []
        for point in response.points:
            payload = point.payload or {}
            results.append(
                {
                    "id": str(point.id),
                    "content": payload.get("text", ""),
                    "metadata": {
                        "source": payload.get("source", "unknown"),
                        "page": payload.get("page", 0),
                        "chunk_index": payload.get("chunk_index", 0),
                        "chunk_id": payload.get("chunk_id", str(point.id)),
                    },
                    "scores": {"dense": float(point.score)},
                }
            )
        return results

    # ------------------------------------------------------------ Fusion/RRF
    @staticmethod
    def reciprocal_rank_fusion(result_lists: List[List[Dict]], top_k: int) -> List[Dict]:
        fused: Dict[str, Dict] = {}
        for results in result_lists:
            for rank, doc in enumerate(results, start=1):
                entry = fused.setdefault(doc["id"], {**doc, "scores": {}})
                entry["scores"].update(doc["scores"])
                entry["scores"]["rrf"] = entry["scores"].get("rrf", 0.0) + 1.0 / (RRF_K + rank)
        return sorted(fused.values(), key=lambda d: d["scores"]["rrf"], reverse=True)[:top_k]

    # ---------------------------------------------------------------- Rerank
    @staticmethod
    def rerank(query: str, docs: List[Dict], top_k: int) -> List[Dict]:
        if not docs:
            return []
        scores = get_reranker().predict([(query, d["content"]) for d in docs], show_progress_bar=False)
        for d, s in zip(docs, scores):
            d["scores"]["rerank"] = float(s)
        # Optional hook: with COHERE_API_KEY set, order by Cohere's relevance too; otherwise (or on any failure)
        # the local cross-encoder order stands, silently.
        from src.retrieval import cohere_rerank

        extra = cohere_rerank.relevance(query, docs)
        if extra is not None:
            for d, s in zip(docs, extra):
                d["scores"]["cohere"] = s
            return sorted(docs, key=lambda d: (d["scores"]["cohere"], d["scores"]["rerank"]), reverse=True)[:top_k]
        return sorted(docs, key=lambda d: d["scores"]["rerank"], reverse=True)[:top_k]

    # ---------------------------------------------------------------- Public
    def retrieve(
        self,
        query: str,
        fusion_k: Optional[int] = None,
        final_k: Optional[int] = None,
        *,
        sub_queries: Optional[Sequence[str]] = None,
        sources: Optional[Sequence[str]] = None,
    ) -> List[Dict]:
        """Hybrid search for `query` (plus any planner sub-queries), fused with RRF and
        reranked against `query` by the cross-encoder.

        `sources` restricts both indexes to those documents (used by Spaces).
        """
        s = get_settings()
        queries = list(dict.fromkeys([q for q in (sub_queries or []) if q.strip()] or [query]))
        fusion_k = fusion_k or s.fusion_top_k * (2 if len(queries) > 1 else 1)
        final_k = final_k or s.rerank_top_k
        lists: List[List[Dict]] = []
        for q in queries:
            lists.append(self.dense_search(q, self.candidate_k, sources))
            lists.append(self.sparse_search(q, self.candidate_k, sources))
        fused = self.reciprocal_rank_fusion(lists, fusion_k)
        reranked = self.rerank(query, fused, final_k)
        logger.info(
            "retrieve(%r, %d queries): lists=%s fused=%d final=%d",
            query[:60], len(queries), [len(x) for x in lists], len(fused), len(reranked),
        )
        return reranked


_retriever: Optional[HybridRetriever] = None
_retriever_lock = threading.Lock()


def get_retriever() -> HybridRetriever:
    global _retriever
    with _retriever_lock:
        if _retriever is None:
            _retriever = HybridRetriever()
        return _retriever
