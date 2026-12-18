"""Chunking + dual indexing (Qdrant dense vectors and a pickled BM25 index).

Run directly to (re)index every PDF in `data/raw_pdfs`:

    python -m src.ingestion.indexer            # index / update
    python -m src.ingestion.indexer --reset    # wipe and rebuild

Local mode (default): the embedded Qdrant folder and the BM25 pickle on this disk are the index.
Remote mode (QDRANT_URL, e.g. Qdrant Cloud): Qdrant is the single source of truth. Every chunk's text is in its
payload, so the BM25 pickle is only a local cache: it is rebuilt from Qdrant when missing (a fresh container after
a reboot) or when the cluster's chunk count no longer matches (another replica indexed or removed documents).
With object storage configured (src/storage/object_store.py), indexed PDFs are also copied to the bucket, and
`index_directory` first restores any PDFs this disk is missing.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import os
import pickle
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Dict, Iterable, List, Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from rank_bm25 import BM25Okapi

from src.config import get_embedder, get_qdrant_client, get_settings, qdrant_is_remote
from src.ingestion.pdf_loader import load_directory, load_pdfs
from src.storage import object_store

logger = logging.getLogger("satyasetu.ingestion.indexer")

_index_lock = threading.RLock()
_last_sync = 0.0  # monotonic time of the last remote freshness check
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[.\-][a-z0-9]+)*")
_STOPWORDS = frozenset(
    "a an the and or of to in on for with by is are was were be been it its this that as at from "
    "what which who whom how when where why do does did can could should would will shall may "
    "must our your their we you they i me my he she his her them us not no if then than so".split()
)


def tokenize(text: str) -> List[str]:
    """Lowercase alphanumeric tokenizer used for BM25 (index and query side)."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


def chunk_documents(pages: Sequence[Document]) -> List[Document]:
    s = get_settings()
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=s.chunk_size,
        chunk_overlap=s.chunk_overlap,
        separators=["\n\n", "\n", ". ", "; ", ", ", " ", ""],
    )
    chunks: List[Document] = []
    counters: Dict[str, int] = {}
    for page in pages:
        for piece in splitter.split_text(page.page_content):
            piece = piece.strip()
            if len(piece) < 20:
                continue
            source = page.metadata["source"]
            idx = counters.get(source, 0)
            counters[source] = idx + 1
            meta = dict(page.metadata)
            meta["chunk_index"] = idx
            meta["chunk_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{source}::{meta['page']}::{idx}"))
            chunks.append(Document(page_content=piece, metadata=meta))
    return chunks


# ---------------------------------------------------------------------------
# BM25 persistence
# ---------------------------------------------------------------------------

def index_version(chunks: Sequence[Dict]) -> str:
    """Deterministic fingerprint of the indexed text: equal on every replica, different after any re-index that
    changes a chunk. Used to invalidate cached answers."""
    digest = hashlib.sha1()
    for c in sorted(chunks, key=lambda c: c["id"]):
        digest.update(c["id"].encode())
        digest.update(c["text"].encode("utf-8", "replace"))
    return digest.hexdigest()[:16]


def _read_bm25_file() -> Dict:
    path = get_settings().bm25_path
    if not path.exists():
        return {"chunks": [], "bm25": None, "version": index_version([])}
    with open(path, "rb") as fh:
        store = pickle.load(fh)
    store.setdefault("version", index_version(store.get("chunks", [])))  # pickles written before versions
    return store


def load_bm25_store() -> Dict:
    """The BM25 store. In remote mode it is first brought in line with Qdrant (at most every BM25_SYNC_SECONDS)."""
    if qdrant_is_remote():
        sync_bm25_with_qdrant()
    return _read_bm25_file()


def _save_bm25_store(chunks: List[Dict], generation: str = "") -> None:
    path = get_settings().bm25_path
    path.parent.mkdir(parents=True, exist_ok=True)
    bm25 = BM25Okapi([tokenize(c["text"]) for c in chunks]) if chunks else None
    tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
    with open(tmp, "wb") as fh:
        pickle.dump({"chunks": chunks, "bm25": bm25, "version": index_version(chunks), "generation": generation}, fh)
    tmp.replace(path)
    logger.info("Saved BM25 index with %d chunks -> %s", len(chunks), path)


# --- Remote index generation ------------------------------------------------------------------------------------
# Every index change in remote mode writes a new random "generation" into a one-point side collection. Replicas
# compare it (one cheap call) with the generation their BM25 cache was built from, so a re-index that keeps the
# same number of chunks (an edited PDF) is noticed too, not only a changed count.
_GENERATION_ID = 1


def _generation_collection() -> str:
    return get_settings().collection_name + "__meta"


def _write_generation() -> str:
    from qdrant_client import models

    client = get_qdrant_client()
    name = _generation_collection()
    if not client.collection_exists(name):
        client.create_collection(collection_name=name,
                                 vectors_config=models.VectorParams(size=1, distance=models.Distance.DOT))
    generation = uuid.uuid4().hex
    client.upsert(collection_name=name, wait=True, points=[
        models.PointStruct(id=_GENERATION_ID, vector=[1.0], payload={"generation": generation, "at": time.time()})])
    return generation


def remote_generation() -> str:
    client = get_qdrant_client()
    name = _generation_collection()
    if not client.collection_exists(name):
        return ""
    points = client.retrieve(collection_name=name, ids=[_GENERATION_ID], with_payload=True, with_vectors=False)
    return str((points[0].payload or {}).get("generation", "")) if points else ""


def _chunk_record(payload: Dict, point_id: str) -> Dict:
    return {"id": str(payload.get("chunk_id") or point_id), "text": payload.get("text", ""),
            "metadata": {"source": payload.get("source", "unknown"), "page": int(payload.get("page") or 0),
                         "chunk_index": int(payload.get("chunk_index") or 0),
                         "chunk_id": str(payload.get("chunk_id") or point_id)}}


def remote_chunk_count() -> int:
    client = get_qdrant_client()
    name = get_settings().collection_name
    if not client.collection_exists(name):
        return 0
    return int(client.count(collection_name=name, exact=True).count)


def rebuild_bm25_from_qdrant() -> int:
    """Rebuild the local BM25 pickle from the chunk texts stored in Qdrant. Returns the number of chunks."""
    with _index_lock:
        client = get_qdrant_client()
        name = get_settings().collection_name
        generation = remote_generation()  # read first: a change while scrolling triggers another rebuild later
        chunks: List[Dict] = []
        if client.collection_exists(name):
            offset = None
            while True:
                points, offset = client.scroll(collection_name=name, limit=512, offset=offset,
                                               with_payload=True, with_vectors=False)
                chunks.extend(_chunk_record(p.payload or {}, str(p.id)) for p in points)
                if offset is None:
                    break
        chunks.sort(key=lambda c: (c["metadata"]["source"], c["metadata"]["page"], c["metadata"]["chunk_index"]))
        _save_bm25_store(chunks, generation)
        logger.info("Rebuilt the BM25 index from Qdrant: %d chunks", len(chunks))
        return len(chunks)


def sync_bm25_with_qdrant(force: bool = False) -> bool:
    """Remote mode: rebuild the BM25 cache if it is missing, or its generation or chunk count differs from Qdrant's.

    Checked at most every BM25_SYNC_SECONDS (default 60) unless `force`. Returns True when it rebuilt. Errors
    (Qdrant unreachable) are logged and the existing cache is kept, so keyword search keeps working.
    """
    global _last_sync
    if not qdrant_is_remote():
        return False
    now = time.monotonic()
    interval = float(os.getenv("BM25_SYNC_SECONDS", "60"))
    path = get_settings().bm25_path
    if not force and path.exists() and now - _last_sync < interval:
        return False
    # Indexing holds the lock while it embeds (minutes for big PDFs) and rebuilds the cache itself at the end:
    # a search must not wait for it, so skip the check instead of blocking.
    if not _index_lock.acquire(blocking=force):
        return False
    try:
        if not force and path.exists() and time.monotonic() - _last_sync < interval:
            return False  # another thread just checked
        _last_sync = time.monotonic()
        try:
            remote, generation = remote_chunk_count(), remote_generation()
            store = _read_bm25_file() if path.exists() else {}
            local = len(store.get("chunks", [])) if path.exists() else -1
            if force or local != remote or store.get("generation", "") != generation:
                rebuild_bm25_from_qdrant()
                return True
        except Exception as exc:  # noqa: BLE001 - never break search because the check failed
            logger.warning("Could not check the BM25 index against Qdrant: %s", exc)
        return False
    finally:
        _index_lock.release()


# ---------------------------------------------------------------------------
# Qdrant helpers
# ---------------------------------------------------------------------------

def _ensure_collection(dimension: int) -> None:
    from qdrant_client import models

    client = get_qdrant_client()
    name = get_settings().collection_name
    if not client.collection_exists(name):
        client.create_collection(
            collection_name=name,
            vectors_config=models.VectorParams(size=dimension, distance=models.Distance.COSINE),
        )
        logger.info("Created Qdrant collection '%s' (dim=%d)", name, dimension)
    if qdrant_is_remote():
        # A keyword index on `source` keeps project/attachment filters and per-document deletes fast on a server
        # (and is required when the cluster runs in strict mode). Creating it again is a no-op.
        try:
            client.create_payload_index(collection_name=name, field_name="source",
                                        field_schema=models.PayloadSchemaType.KEYWORD, wait=True)
        except Exception as exc:  # noqa: BLE001 - an existing index or an older server: filtering still works
            logger.debug("Payload index on 'source' not created: %s", exc)


def _delete_source(source: str) -> None:
    from qdrant_client import models

    client = get_qdrant_client()
    name = get_settings().collection_name
    if client.collection_exists(name):
        client.delete(
            collection_name=name,
            points_selector=models.FilterSelector(
                filter=models.Filter(
                    must=[models.FieldCondition(key="source", match=models.MatchValue(value=source))]
                )
            ),
        )


def reset_index() -> None:
    """Drop the Qdrant collection and the BM25 pickle (in remote mode: for every replica). PDFs are kept."""
    with _index_lock:
        client = get_qdrant_client()
        name = get_settings().collection_name
        if client.collection_exists(name):
            client.delete_collection(name)
        if qdrant_is_remote():
            _write_generation()
        path = get_settings().bm25_path
        if path.exists():
            path.unlink()
        logger.info("Index reset.")


def index_documents(pages: Sequence[Document]) -> Dict:
    """Chunk pages and upsert them into Qdrant + BM25. Re-indexing a source replaces it."""
    from qdrant_client import models

    if not pages:
        return {"files": [], "pages": 0, "chunks": 0}

    with _index_lock:
        chunks = chunk_documents(pages)
        sources = sorted({c.metadata["source"] for c in chunks})
        embedder = get_embedder()
        _ensure_collection(embedder.dimension)
        client = get_qdrant_client()
        name = get_settings().collection_name

        for src in sources:
            _delete_source(src)

        batch = 64
        for start in range(0, len(chunks), batch):
            part = chunks[start : start + batch]
            vectors = embedder.embed_documents([c.page_content for c in part])
            points = [
                models.PointStruct(
                    id=c.metadata["chunk_id"],
                    vector=vec,
                    payload={
                        "text": c.page_content,
                        "source": c.metadata["source"],
                        "page": int(c.metadata["page"]),
                        "chunk_index": int(c.metadata["chunk_index"]),
                        "chunk_id": c.metadata["chunk_id"],
                    },
                )
                for c, vec in zip(part, vectors)
            ]
            client.upsert(collection_name=name, points=points, wait=True)

        if qdrant_is_remote():
            _write_generation()  # tells every other replica to rebuild its BM25 cache
            rebuild_bm25_from_qdrant()  # Qdrant holds every replica's documents: it is the truth
        else:
            store = _read_bm25_file()
            kept = [c for c in store.get("chunks", []) if c["metadata"]["source"] not in sources]
            kept.extend(
                {
                    "id": c.metadata["chunk_id"],
                    "text": c.page_content,
                    "metadata": {
                        "source": c.metadata["source"],
                        "page": int(c.metadata["page"]),
                        "chunk_index": int(c.metadata["chunk_index"]),
                        "chunk_id": c.metadata["chunk_id"],
                    },
                }
                for c in chunks
            )
            _save_bm25_store(kept)

    summary = {"files": sources, "pages": len(pages), "chunks": len(chunks)}
    logger.info("Indexed %s", summary)
    return summary


def index_files(paths: Iterable[Path]) -> Dict:
    """Index PDFs, then copy them to object storage (if configured) so they survive a reboot."""
    paths = [Path(p) for p in paths]
    summary = index_documents(load_pdfs(paths))
    if summary.get("chunks"):
        summary["storage"] = object_store.upload_files(p for p in paths if p.name in summary["files"])
    return summary


def index_directory(directory: Path | None = None) -> Dict:
    """Index every PDF in the folder. With object storage, PDFs missing here are restored first, and local PDFs
    not yet in the bucket are copied up afterwards."""
    directory = Path(directory or get_settings().raw_pdf_dir)
    restored = object_store.restore_missing(directory)
    summary = index_documents(load_directory(directory))
    summary["restored"] = restored.get("restored", [])
    if summary.get("chunks"):
        summary["storage"] = object_store.upload_files(sorted(directory.glob("*.pdf")))
    return summary


def index_stats() -> Dict:
    """Number of indexed chunks, the indexed sources, and the index version."""
    store = load_bm25_store()
    chunks = store.get("chunks", [])
    sources: Dict[str, int] = {}
    for c in chunks:
        sources[c["metadata"]["source"]] = sources.get(c["metadata"]["source"], 0) + 1
    return {"chunks": len(chunks), "sources": sources, "version": store.get("version")}


def main() -> None:
    parser = argparse.ArgumentParser(description="Index PDFs into SatyaSetu AI (Qdrant + BM25).")
    parser.add_argument("--dir", type=Path, default=None, help="Directory of PDFs (default: data/raw_pdfs)")
    parser.add_argument("--reset", action="store_true", help="Delete the existing index first")
    args = parser.parse_args()
    if args.reset:
        reset_index()
    summary = index_directory(args.dir)
    print(f"[SatyaSetu AI] Indexed {summary['chunks']} chunks from {len(summary['files'])} file(s): {summary['files']}")


if __name__ == "__main__":
    main()
