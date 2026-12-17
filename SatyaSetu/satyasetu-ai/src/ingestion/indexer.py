"""Chunking + dual indexing (Qdrant dense vectors and a pickled BM25 index).

Run directly to (re)index every PDF in `data/raw_pdfs`:

    python -m src.ingestion.indexer            # index / update
    python -m src.ingestion.indexer --reset    # wipe and rebuild
"""

from __future__ import annotations

import argparse
import logging
import pickle
import re
import threading
import uuid
from pathlib import Path
from typing import Dict, Iterable, List, Sequence

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from rank_bm25 import BM25Okapi

from src.config import get_embedder, get_qdrant_client, get_settings
from src.ingestion.pdf_loader import load_directory, load_pdfs

logger = logging.getLogger("satyasetu.ingestion.indexer")

_index_lock = threading.Lock()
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

def load_bm25_store() -> Dict:
    path = get_settings().bm25_path
    if not path.exists():
        return {"chunks": [], "bm25": None}
    with open(path, "rb") as fh:
        return pickle.load(fh)


def _save_bm25_store(chunks: List[Dict]) -> None:
    path = get_settings().bm25_path
    path.parent.mkdir(parents=True, exist_ok=True)
    bm25 = BM25Okapi([tokenize(c["text"]) for c in chunks]) if chunks else None
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as fh:
        pickle.dump({"chunks": chunks, "bm25": bm25}, fh)
    tmp.replace(path)
    logger.info("Saved BM25 index with %d chunks -> %s", len(chunks), path)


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
    """Drop the Qdrant collection and the BM25 pickle."""
    with _index_lock:
        client = get_qdrant_client()
        name = get_settings().collection_name
        if client.collection_exists(name):
            client.delete_collection(name)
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

        store = load_bm25_store()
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
    return index_documents(load_pdfs(paths))


def index_directory(directory: Path | None = None) -> Dict:
    directory = directory or get_settings().raw_pdf_dir
    return index_documents(load_directory(directory))


def index_stats() -> Dict:
    """Number of indexed chunks and the list of indexed sources."""
    store = load_bm25_store()
    chunks = store.get("chunks", [])
    sources: Dict[str, int] = {}
    for c in chunks:
        sources[c["metadata"]["source"]] = sources.get(c["metadata"]["source"], 0) + 1
    return {"chunks": len(chunks), "sources": sources}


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
