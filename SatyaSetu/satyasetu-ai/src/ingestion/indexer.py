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

**Personal Knowledge Bases.** Every chunk carries an `owner_id`: a signed-in user's id for their personal documents,
or `"shared"` for the sample / demo documents everyone can read (points and BM25 chunks written before owners
existed have none and count as shared). Personal PDFs live in `<USER_PDF_DIR>/<user id>/` (shared ones in
`RAW_PDF_DIR`), so two users' `notes.pdf` never collide; their chunk ids include the owner too. Every read goes
through an owner scope (`owner_scope`): the user's own documents plus the shared ones, never anyone else's.

`delete_document(source, owner)` removes one document everywhere: its Qdrant points, its BM25 chunks (the index
fingerprint changes, so cached answers that used it are never served again), the local PDF and the stored copy
(or a pending-delete mark when the bucket is down, so a reboot never restores it).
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
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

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


# --- Owners ------------------------------------------------------------------------------------------------------
SHARED_OWNER = "shared"          # sample / demo documents: readable by everyone, managed by admins
GUEST_PREFIX = "guest-"          # guest ids (ui/accounts.py): never own documents
_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def safe_owner(owner: Optional[str]) -> str:
    """The owner id as stored (and used as a folder / object-key part). None or "" = shared. Anything that is
    not a plain id (a path, spaces, a guest) is refused, so it can never name a folder outside its root."""
    owner = str(owner or SHARED_OWNER)
    if not _OWNER_RE.match(owner) or owner.startswith(GUEST_PREFIX):
        raise ValueError("Not a valid knowledge-base owner.")
    return owner


def owner_scope(owner: Optional[str]) -> Tuple[str, ...]:
    """Which documents a user may read: their own plus the shared ones. No owner, a guest or "shared" = only the
    shared documents."""
    if not owner or owner == SHARED_OWNER or str(owner).startswith(GUEST_PREFIX):
        return (SHARED_OWNER,)
    return (safe_owner(owner), SHARED_OWNER)


def owner_of(meta: Dict) -> str:
    """The owner of a chunk / payload. Written before owners existed = shared."""
    return str((meta or {}).get("owner_id") or SHARED_OWNER)


def doc_dir(owner: Optional[str] = None) -> Path:
    """The folder that holds an owner's PDFs: RAW_PDF_DIR for shared, USER_PDF_DIR/<owner> for a user."""
    owner = safe_owner(owner)
    s = get_settings()
    return s.raw_pdf_dir if owner == SHARED_OWNER else s.user_pdf_dir / owner


def chunks_in_scope(chunks: Iterable[Dict], owners: Sequence[str]) -> List[Dict]:
    allowed = set(owners)
    return [c for c in chunks if owner_of(c["metadata"]) in allowed]


def tokenize(text: str) -> List[str]:
    """Lowercase alphanumeric tokenizer used for BM25 (index and query side)."""
    return [t for t in _TOKEN_RE.findall(text.lower()) if t not in _STOPWORDS]


def chunk_documents(pages: Sequence[Document], owner: str = SHARED_OWNER) -> List[Document]:
    s = get_settings()
    owner = safe_owner(owner)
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
            meta["owner_id"] = owner
            # Shared chunk ids are unchanged from before owners existed; a personal one includes its owner, so
            # two users' notes.pdf never share a point.
            key = f"{source}::{meta['page']}::{idx}" if owner == SHARED_OWNER else f"{owner}::{source}::{meta['page']}::{idx}"
            meta["chunk_id"] = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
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
                         "chunk_id": str(payload.get("chunk_id") or point_id), "owner_id": owner_of(payload)}}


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
        chunks.sort(key=lambda c: (owner_of(c["metadata"]), c["metadata"]["source"], c["metadata"]["page"],
                                   c["metadata"]["chunk_index"]))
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
        for field in ("source", "owner_id"):  # owner_id: every search is filtered by its owner scope
            try:
                client.create_payload_index(collection_name=name, field_name=field,
                                            field_schema=models.PayloadSchemaType.KEYWORD, wait=True)
            except Exception as exc:  # noqa: BLE001 - an existing index or an older server: filtering still works
                logger.debug("Payload index on %r not created: %s", field, exc)


def owner_filter(owners: Sequence[str]):
    """Qdrant condition "the point belongs to one of `owners`". A point with no owner_id (indexed before owners
    existed) counts as shared."""
    from qdrant_client import models

    should = [models.FieldCondition(key="owner_id", match=models.MatchAny(any=list(owners)))]
    if SHARED_OWNER in owners:
        should.append(models.IsEmptyCondition(is_empty=models.PayloadField(key="owner_id")))
    return models.Filter(should=should)


def document_filter(source: str, owner: str):
    """Qdrant filter for one document: this file name AND this owner (so a.pdf of user A never matches B's)."""
    from qdrant_client import models

    return models.Filter(must=[models.FieldCondition(key="source", match=models.MatchValue(value=source)),
                               owner_filter([owner])])


def _delete_source(source: str, owner: str = SHARED_OWNER) -> None:
    from qdrant_client import models

    client = get_qdrant_client()
    name = get_settings().collection_name
    if client.collection_exists(name):
        client.delete(collection_name=name,
                      points_selector=models.FilterSelector(filter=document_filter(source, safe_owner(owner))))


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


def index_documents(pages: Sequence[Document], owner: str = SHARED_OWNER) -> Dict:
    """Chunk pages and upsert them into Qdrant + BM25 for `owner`. Re-indexing a source replaces that owner's
    copy only."""
    from qdrant_client import models

    owner = safe_owner(owner)
    if not pages:
        return {"files": [], "pages": 0, "chunks": 0, "owner": owner}

    with _index_lock:
        chunks = chunk_documents(pages, owner)
        sources = sorted({c.metadata["source"] for c in chunks})
        embedder = get_embedder()
        _ensure_collection(embedder.dimension)
        client = get_qdrant_client()
        name = get_settings().collection_name

        for src in sources:
            _delete_source(src, owner)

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
                        "owner_id": owner,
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
            kept = [c for c in store.get("chunks", [])
                    if not (c["metadata"]["source"] in sources and owner_of(c["metadata"]) == owner)]
            kept.extend(
                {
                    "id": c.metadata["chunk_id"],
                    "text": c.page_content,
                    "metadata": {
                        "source": c.metadata["source"],
                        "page": int(c.metadata["page"]),
                        "chunk_index": int(c.metadata["chunk_index"]),
                        "chunk_id": c.metadata["chunk_id"],
                        "owner_id": owner,
                    },
                }
                for c in chunks
            )
            _save_bm25_store(kept)

    summary = {"files": sources, "pages": len(pages), "chunks": len(chunks), "owner": owner}
    logger.info("Indexed %s", {**summary, "owner": "shared" if owner == SHARED_OWNER else "a user"})
    return summary


# --- Removed shared documents ------------------------------------------------------------------------------------
# A deleted shared document must stay deleted. The sample PDFs ship with the code (data/raw_pdfs), so a fresh disk
# would index them again; their names are therefore kept in the app database (app_meta, which outlives a reboot)
# and skipped when the shared folder is indexed. Indexing the same file name again as shared clears its mark.
REMOVED_SHARED_KEY = "kb_removed_shared"


def _meta_get(key: str) -> Optional[str]:
    """One value of the app database's app_meta table (tests replace this and `_meta_set` with a dict)."""
    from src import db

    with db.db_conn() as conn:
        return db.get_meta(conn, key)


def _meta_set(key: str, value: str) -> None:
    from src import db

    with db.db_conn() as conn:
        db.set_meta(conn, key, value)


def removed_shared() -> set:
    """Names of shared documents that were deleted. Never raises (empty if the database can't be read)."""
    import json

    try:
        raw = _meta_get(REMOVED_SHARED_KEY)
        data = json.loads(raw) if raw else []
        return {str(n) for n in data} if isinstance(data, list) else set()
    except Exception as exc:  # noqa: BLE001 - a missing mark must never break indexing
        logger.warning("Could not read the removed shared documents: %s", type(exc).__name__)
        return set()


def _update_removed_shared(add: Iterable[str] = (), drop: Iterable[str] = ()) -> bool:
    import json

    add, drop = set(add), set(drop)
    if not add and not drop:
        return True
    try:
        raw = _meta_get(REMOVED_SHARED_KEY)
        before = set(json.loads(raw)) if raw else set()
        names = (before | add) - drop
        if names != before:
            _meta_set(REMOVED_SHARED_KEY, json.dumps(sorted(names), ensure_ascii=False))
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not update the removed shared documents: %s", type(exc).__name__)
        return False


def purge_shared_once(marker: str) -> Optional[Dict]:
    """Delete every shared document from every layer (index, disk, bucket) once per database, and keep them
    deleted (`removed_shared`). `marker` names the cleanup; a second call with it does nothing (returns None).
    Used for a one-time cleanup the owner asked for (ui/app.py). Personal documents are never touched."""
    key = f"kb_purge:{marker}"[:64]
    if _meta_get(key):
        return None
    names = set(index_stats(SHARED_OWNER)["sources"])
    folder = get_settings().raw_pdf_dir
    if folder.is_dir():
        names |= {p.name for p in folder.glob("*.pdf")}
    if object_store.configured():
        try:
            names |= set(object_store.list_files(SHARED_OWNER))
        except (object_store.StorageError, ValueError, OSError) as exc:
            logger.warning("Shared cleanup: could not list the bucket (%s)", type(exc).__name__)
    report = {"deleted": [], "chunks": 0, "errors": []}
    for name in sorted(names):
        try:
            part = delete_document(name, SHARED_OWNER)
        except Exception as exc:  # noqa: BLE001 - one document must not stop the others
            report["errors"].append(f"{type(exc).__name__}")
            continue
        report["deleted"].append(name)
        report["chunks"] += part["chunks"]
        report["errors"] += part["errors"]
    if not report["errors"]:
        _meta_set(key, str(int(time.time())))
    logger.info("Shared cleanup %s: %d document(s), %d chunk(s) removed, %d error(s)", marker,
                len(report["deleted"]), report["chunks"], len(report["errors"]))
    return report


def index_files(paths: Iterable[Path], owner: str = SHARED_OWNER) -> Dict:
    """Index PDFs for `owner`, then copy them to object storage (if configured) so they survive a reboot."""
    owner = safe_owner(owner)
    paths = [Path(p) for p in paths]
    summary = index_documents(load_pdfs(paths), owner)
    if summary.get("chunks"):
        if owner == SHARED_OWNER:
            _update_removed_shared(drop=summary["files"])  # added again on purpose
        summary["storage"] = object_store.upload_files((p for p in paths if p.name in summary["files"]), owner)
    return summary


def _index_folder(directory: Path, owner: str) -> Dict:
    """Index one owner's folder, skipping documents deleted while the bucket was down and deleted shared ones."""
    deleted = set(object_store.pending_deletes(owner)) if object_store.configured() else set()
    if owner == SHARED_OWNER:
        deleted |= removed_shared()
    pages = [p for p in load_directory(directory) if p.metadata.get("source") not in deleted] \
        if directory.is_dir() else []
    summary = index_documents(pages, owner)
    if summary.get("chunks"):
        summary["storage"] = object_store.upload_files(
            (p for p in sorted(directory.glob("*.pdf")) if p.name not in deleted), owner)
    return summary


def index_directory(directory: Path | None = None) -> Dict:
    """Index PDFs from disk. With object storage, PDFs missing here are restored first, and local PDFs not yet in
    the bucket are copied up afterwards. A deleted document still waiting for its stored copy to be removed
    (`object_store.pending_deletes`) is skipped, so it never comes back.

    With `directory`: that folder only, as shared documents (the API's /ingest, the CLI's --dir). Without: the
    shared folder plus every user's personal folder, each indexed under its own owner (a fresh disk after a reboot
    gets every personal Knowledge Base back)."""
    if directory is not None:
        directory = Path(directory)
        restored = object_store.restore_missing(directory)
        summary = _index_folder(directory, SHARED_OWNER)
        summary["restored"] = restored.get("restored", [])
        return summary
    s = get_settings()
    restored = object_store.restore_all(s.raw_pdf_dir, s.user_pdf_dir)
    summary = _index_folder(s.raw_pdf_dir, SHARED_OWNER)
    users = sorted(p for p in s.user_pdf_dir.iterdir() if p.is_dir() and _OWNER_RE.match(p.name)) \
        if s.user_pdf_dir.is_dir() else []
    personal = {"owners": 0, "files": 0, "chunks": 0}
    for folder in users:
        part = _index_folder(folder, folder.name)
        if part.get("chunks"):
            personal["owners"] += 1
            personal["files"] += len(part["files"])
            personal["chunks"] += part["chunks"]
            if (part.get("storage") or {}).get("error") and not (summary.get("storage") or {}).get("error"):
                summary["storage"] = part["storage"]
    summary["restored"] = restored.get("restored", [])
    summary["personal"] = personal
    summary["chunks"] = summary.get("chunks", 0) + personal["chunks"]
    return summary


def _source_chunk_count(source: str, owner: str) -> int:
    if qdrant_is_remote():
        client = get_qdrant_client()
        name = get_settings().collection_name
        if not client.collection_exists(name):
            return 0
        return int(client.count(collection_name=name, count_filter=document_filter(source, owner), exact=True).count)
    return sum(1 for c in _read_bm25_file().get("chunks", [])
               if c["metadata"]["source"] == source and owner_of(c["metadata"]) == owner)


def delete_document(source: str, owner: str = SHARED_OWNER, directory: Path | None = None) -> Dict:
    """Delete one indexed document of one owner from every layer (another owner's file with the same name is
    never touched). Who may delete what is decided by the caller (ui/satya_ui.py: delete_document). Returns an
    honest per-layer report:

        {"source", "owner", "chunks" (removed), "index": "deleted",
         "file": "deleted" | "missing" | "<error>",
         "storage": "deleted" | "not configured" | "pending" (bucket down: marked so it is never restored)
                    | "<error>",
         "errors": [what failed, for the UI]}

    The index goes first: if Qdrant can't be changed (locked, unreachable) this raises and nothing else is
    touched, so the document stays whole. The file and the bucket copy are removed after that, and a failure
    there is reported, not raised (the document is already out of search)."""
    name = Path(str(source or "")).name
    if not name or name != source or name in (".", ".."):
        raise ValueError("Not a document name.")
    owner = safe_owner(owner)
    report: Dict = {"source": name, "owner": owner, "chunks": 0, "index": "", "file": "", "storage": "",
                    "errors": []}

    with _index_lock:
        report["chunks"] = _source_chunk_count(name, owner)
        _delete_source(name, owner)  # Qdrant points of this file name AND this owner
        if qdrant_is_remote():
            _write_generation()  # every other replica rebuilds its BM25 cache without it
            rebuild_bm25_from_qdrant()
        else:
            store = _read_bm25_file()
            _save_bm25_store([c for c in store.get("chunks", [])
                              if not (c["metadata"]["source"] == name and owner_of(c["metadata"]) == owner)])
        report["index"] = "deleted"
    if owner == SHARED_OWNER and not _update_removed_shared(add=[name]):
        report["errors"].append("it could not be marked deleted, so a sample document may come back after a restart")

    path = Path(directory or doc_dir(owner)) / name
    try:
        if path.exists():
            path.unlink()
            report["file"] = "deleted"
        else:
            report["file"] = "missing"
    except OSError as exc:
        report["file"] = f"{type(exc).__name__}: {exc}"
        report["errors"].append(f"the PDF file could not be removed ({type(exc).__name__})")

    if not object_store.configured():
        report["storage"] = "not configured"
    else:
        try:
            object_store.delete_files([name], owner)
            object_store.clear_pending([name], owner)
            report["storage"] = "deleted"
        except (object_store.StorageError, ValueError, OSError) as exc:
            if object_store.mark_pending_delete([name], owner):
                report["storage"] = "pending"
                report["errors"].append("the backup copy could not be removed now (it is marked deleted and "
                                        "will never be restored; the delete is retried later)")
            else:
                report["storage"] = str(exc)
                report["errors"].append("the backup copy could not be removed and could not be marked deleted, "
                                        "so it may come back after a server restart")
    logger.info("Deleted a %s document: %s", "shared" if owner == SHARED_OWNER else "personal",
                {k: v for k, v in report.items() if k not in ("errors", "owner")})
    return report


def index_stats(owner: Optional[str] = None) -> Dict:
    """Chunks, sources and fingerprint of what `owner` may read (default: the shared documents only)."""
    store = load_bm25_store()
    chunks = chunks_in_scope(store.get("chunks", []), owner_scope(owner))
    sources: Dict[str, int] = {}
    for c in chunks:
        sources[c["metadata"]["source"]] = sources.get(c["metadata"]["source"], 0) + 1
    return {"chunks": len(chunks), "sources": sources, "version": index_version(chunks)}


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
