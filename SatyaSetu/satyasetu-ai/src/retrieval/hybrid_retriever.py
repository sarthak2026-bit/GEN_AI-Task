"""Hybrid retrieval pipeline.

    Qdrant dense (bge-small)  ─┐
                               ├─ Reciprocal Rank Fusion -> top-12 -> Cross-Encoder rerank -> top-4
    BM25 sparse (rank_bm25)   ─┘

Every result is a plain dict so it serializes cleanly through LangGraph state,
FastAPI and Streamlit:
    {"id", "content", "metadata": {"source", "page", "owner_id", ...}, "scores": {...}}

Personal Knowledge Bases: every search takes `owners`, the owner scope of the person asking
(`indexer.owner_scope(user_id)` = their own documents plus the shared ones). Qdrant filters on `owner_id`, and the
BM25 index (scores, IDF and all) is built over that scope's chunks only. `owners=None` means the shared documents
only, so a caller that forgets the scope can never see a personal document.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from typing import Dict, List, Optional, Sequence, Tuple

from src.config import get_embedder, get_qdrant_client, get_reranker, get_settings, qdrant_is_remote
from rank_bm25 import BM25Okapi

from src.ingestion.indexer import (SHARED_OWNER, chunks_in_scope, index_version, load_bm25_store, owner_filter,
                                   owner_of, sync_bm25_with_qdrant, tokenize)

logger = logging.getLogger("satyasetu.retrieval")

RRF_K = 60  # standard RRF damping constant
SCOPE_CACHE = 64  # per-scope BM25 indexes kept in memory


def scope_of(owners: Optional[Sequence[str]]) -> Tuple[str, ...]:
    """A normalised owner scope (sorted, unique). None or empty = the shared documents only."""
    return tuple(sorted(set(owners or ()))) or (SHARED_OWNER,)


class HybridRetriever:
    def __init__(self, candidate_k: int = 24):
        self.candidate_k = candidate_k
        self._bm25_store: Optional[Dict] = None
        self._bm25_mtime: float = -1.0
        self._lock = threading.Lock()
        self._scoped: "OrderedDict[tuple, Dict]" = OrderedDict()  # (store version, scope) -> chunks, bm25, version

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

    def _scope(self, owners: Optional[Sequence[str]]) -> Dict:
        """The chunks, BM25 index and fingerprint of one owner scope (cached until the index changes)."""
        store = self._bm25()
        scope = scope_of(owners)
        key = (store.get("version"), id(store), scope)
        with self._lock:
            hit = self._scoped.get(key)
            if hit is not None:
                self._scoped.move_to_end(key)
                return hit
        chunks = chunks_in_scope(store.get("chunks", []), scope)
        entry = {"chunks": chunks, "bm25": BM25Okapi([tokenize(c["text"]) for c in chunks]) if chunks else None,
                 "version": index_version(chunks)}
        with self._lock:
            self._scoped[key] = entry
            while len(self._scoped) > SCOPE_CACHE:
                self._scoped.popitem(last=False)
        return entry

    def index_version(self, owners: Optional[Sequence[str]] = None) -> str:
        """Fingerprint of the chunks one owner scope can read (changes after any add / delete in that scope, and
        only then); part of the answer-cache key."""
        return str(self._scope(owners).get("version") or "")

    def sparse_search(self, query: str, k: int, sources: Optional[Sequence[str]] = None,
                      owners: Optional[Sequence[str]] = None) -> List[Dict]:
        scoped = self._scope(owners)
        bm25, chunks = scoped.get("bm25"), scoped.get("chunks", [])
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
                "metadata": {**chunks[i]["metadata"], "owner_id": owner_of(chunks[i]["metadata"])},
                "scores": {"bm25": float(scores[i])},
            }
            for i in ranked
            if scores[i] > 0
        ]

    # ----------------------------------------------------------------- Dense
    def dense_search(self, query: str, k: int, sources: Optional[Sequence[str]] = None,
                     owners: Optional[Sequence[str]] = None) -> List[Dict]:
        from qdrant_client import models

        client = get_qdrant_client()
        name = get_settings().collection_name
        if not client.collection_exists(name):
            return []
        vector = get_embedder().embed_query(query)
        must = [owner_filter(scope_of(owners))]  # always: only documents this scope may read
        if sources:
            must.append(models.FieldCondition(key="source", match=models.MatchAny(any=list(sources))))
        query_filter = models.Filter(must=must)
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
                        "owner_id": owner_of(payload),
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
        owners: Optional[Sequence[str]] = None,
    ) -> List[Dict]:
        """Hybrid search for `query` (plus any planner sub-queries), fused with RRF and
        reranked against `query` by the cross-encoder.

        `sources` restricts both indexes to those documents (used by Spaces). `owners` is the asker's owner scope
        (None = shared documents only).
        """
        s = get_settings()
        queries = list(dict.fromkeys([q for q in (sub_queries or []) if q.strip()] or [query]))
        fusion_k = fusion_k or s.fusion_top_k * (2 if len(queries) > 1 else 1)
        final_k = final_k or s.rerank_top_k
        lists: List[List[Dict]] = []
        for q in queries:
            lists.append(self.dense_search(q, self.candidate_k, sources, owners))
            lists.append(self.sparse_search(q, self.candidate_k, sources, owners))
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
