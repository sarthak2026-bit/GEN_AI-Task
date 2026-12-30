"""Unit tests for deleting a knowledge-base document from every layer, with no ghost restores.

src/ingestion/indexer.py: delete_document; src/storage/object_store.py: pending deletes, restore_missing;
ui/satya_ui.py: the guest rule. Qdrant, the bucket and the database are in-memory stubs, so there is no network
and no model download. Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, List
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

from src.cache import answer_cache  # noqa: E402
from src.ingestion import indexer  # noqa: E402
from src.retrieval import hybrid_retriever  # noqa: E402
from src.storage import object_store  # noqa: E402

KEEP, DROP = "hr_leave_policy.pdf", "old_travel_policy.pdf"


class FakeQdrant:
    """The few Qdrant calls delete_document makes, over an in-memory list of payloads."""

    def __init__(self, payloads: List[Dict]) -> None:
        self.payloads = list(payloads)
        self.fail: Exception | None = None

    def collection_exists(self, name: str) -> bool:
        return True

    @staticmethod
    def _source(selector_or_filter) -> str:
        flt = getattr(selector_or_filter, "filter", selector_or_filter)
        return flt.must[0].match.value

    def delete(self, collection_name: str, points_selector) -> None:
        if self.fail:
            raise self.fail
        source = self._source(points_selector)
        self.payloads = [p for p in self.payloads if p["source"] != source]

    def count(self, collection_name: str, count_filter=None, exact: bool = True):
        source = self._source(count_filter)
        return SimpleNamespace(count=sum(1 for p in self.payloads if p["source"] == source))


class FakeBucket:
    """Supabase Storage stand-in: a set of stored names; `online=False` makes every call fail."""

    def __init__(self, names: List[str]) -> None:
        self.names, self.online, self.deleted = set(names), True, []

    def delete_files(self, names, owner=None) -> int:
        if not self.online:
            raise object_store.StorageError("Supabase Storage unreachable: ConnectionError")
        names = list(names)
        self.deleted.extend(names)
        self.names -= set(names)
        return len(names)

    def list_files(self, owner=None) -> Dict[str, int]:
        if not self.online:
            raise object_store.StorageError("Supabase Storage unreachable: ConnectionError")
        return {n: 100 for n in self.names}

    def download_bytes(self, name: str, owner=None) -> bytes:
        return b"%PDF-1.4 restored"


def chunk(source: str, page: int, idx: int, text: str) -> Dict:
    cid = f"{source}-{page}-{idx}"
    return {"id": cid, "text": text,
            "metadata": {"source": source, "page": page, "chunk_index": idx, "chunk_id": cid}}


class KnowledgeBaseDelete(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satyasetu_kbdel_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.pdfs = self.tmp / "raw_pdfs"
        self.pdfs.mkdir()
        for name in (KEEP, DROP):
            (self.pdfs / name).write_bytes(b"%PDF-1.4 test")
        self.settings = SimpleNamespace(raw_pdf_dir=self.pdfs, user_pdf_dir=self.tmp / "user_pdfs",
                                        bm25_path=self.tmp / "bm25.pkl", collection_name="test_docs")
        chunks = [chunk(KEEP, 1, 0, "Full-time employees get 24 days of paid annual leave."),
                  chunk(KEEP, 2, 1, "Leave can be carried forward up to 10 days."),
                  chunk(DROP, 1, 0, "Domestic travel is booked through the travel desk."),
                  chunk(DROP, 1, 1, "Hotel stays are capped at 4,000 rupees a night."),
                  chunk(DROP, 2, 2, "Claims must be filed within 30 days of travel.")]
        self.qdrant = FakeQdrant([{"source": c["metadata"]["source"], "text": c["text"]} for c in chunks])
        self.bucket = FakeBucket([KEEP, DROP])
        self.meta: Dict[str, str] = {}  # the app database's app_meta table
        patches = [
            mock.patch.object(indexer, "get_settings", lambda: self.settings),
            mock.patch.object(indexer, "get_qdrant_client", lambda: self.qdrant),
            mock.patch.object(indexer, "qdrant_is_remote", lambda: False),
            mock.patch.object(hybrid_retriever, "get_settings", lambda: self.settings),
            mock.patch.object(hybrid_retriever, "qdrant_is_remote", lambda: False),
            mock.patch.object(object_store, "configured", lambda: True),
            mock.patch.object(object_store, "delete_files", self.bucket.delete_files),
            mock.patch.object(object_store, "list_files", self.bucket.list_files),
            mock.patch.object(object_store, "download_bytes", self.bucket.download_bytes),
            mock.patch.object(object_store, "_read_pending", self._read_pending),
            mock.patch.object(object_store, "_write_pending", self._write_pending),
            mock.patch.object(indexer, "_meta_get", self.meta.get),  # removed shared documents: same dict
            mock.patch.object(indexer, "_meta_set", self.meta.__setitem__),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        indexer._save_bm25_store(chunks)

    def _read_pending(self) -> Dict[str, float]:
        import json

        return json.loads(self.meta.get(object_store.PENDING_KEY, "{}"))

    def _write_pending(self, pending: Dict[str, float]) -> None:
        import json

        self.meta[object_store.PENDING_KEY] = json.dumps(pending)

    def indexed_sources(self) -> Dict[str, int]:
        return indexer.index_stats()["sources"]

    # --- tests -----------------------------------------------------------------------------------------------
    def test_delete_removes_qdrant_chunks_bm25_local_file_and_stored_copy(self):
        report = indexer.delete_document(DROP)
        self.assertEqual(report["chunks"], 3)
        self.assertEqual((report["index"], report["file"], report["storage"]), ("deleted", "deleted", "deleted"))
        self.assertEqual(report["errors"], [])
        self.assertEqual({p["source"] for p in self.qdrant.payloads}, {KEEP}, "Qdrant points of the source gone")
        self.assertEqual(self.indexed_sources(), {KEEP: 2}, "BM25 registry no longer lists it")
        self.assertFalse((self.pdfs / DROP).exists(), "local PDF deleted")
        self.assertTrue((self.pdfs / KEEP).exists(), "other documents untouched")
        self.assertEqual(self.bucket.deleted, [DROP], "remote object deleted")
        self.assertEqual(object_store.pending_deletes(), [])

    def test_delete_invalidates_cached_answers(self):
        retriever = hybrid_retriever.HybridRetriever()
        before_version = retriever.index_version()
        before_key = answer_cache.make_key("How are hotel stays capped?", mode="quick", model=None,
                                           version=before_version)
        indexer.delete_document(DROP)
        after_version = retriever.index_version()  # hot-reloaded from the rewritten BM25 store
        self.assertTrue(after_version)
        self.assertNotEqual(before_version, after_version, "the index fingerprint changes")
        after_key = answer_cache.make_key("How are hotel stays capped?", mode="quick", model=None,
                                          version=after_version)
        self.assertNotEqual(before_key, after_key, "an answer cached before the delete is never served again")

    def test_no_ghost_restore_after_the_delete(self):
        indexer.delete_document(DROP)
        report = object_store.restore_missing(self.pdfs)
        self.assertEqual(report["restored"], [])
        self.assertFalse((self.pdfs / DROP).exists())

    def test_storage_offline_marks_pending_and_never_restores(self):
        self.bucket.online = False
        report = indexer.delete_document(DROP)
        self.assertEqual(report["index"], "deleted", "the document is out of search at once")
        self.assertEqual(report["file"], "deleted")
        self.assertEqual(report["storage"], "pending")
        self.assertEqual(len(report["errors"]), 1, "the partial failure is reported")
        self.assertEqual(object_store.pending_deletes(), [DROP])
        self.assertIn(DROP, self.bucket.names, "still in the bucket while it is down")

        # A reboot while the bucket is back: the delete is retried first, then nothing is restored.
        self.bucket.online = True
        restored = object_store.restore_missing(self.pdfs)
        self.assertEqual(restored["restored"], [])
        self.assertNotIn(DROP, self.bucket.names, "the pending delete was finished")
        self.assertEqual(object_store.pending_deletes(), [])
        self.assertFalse((self.pdfs / DROP).exists())

    def test_storage_flaky_restore_still_skips_pending_documents(self):
        self.bucket.online = False
        indexer.delete_document(DROP)
        self.bucket.online = True
        with mock.patch.object(object_store, "retry_pending_deletes", lambda: {"deleted": [], "error": "down"}):
            restored = object_store.restore_missing(self.pdfs)  # listing works, the retried delete did not
        self.assertEqual(restored["restored"], [])
        self.assertFalse((self.pdfs / DROP).exists(), "a pending delete is never downloaded again")

    def test_rebuild_from_disk_skips_pending_documents(self):
        self.bucket.online = False
        indexer.delete_document(DROP)
        (self.pdfs / DROP).write_bytes(b"%PDF-1.4 a stale copy on another disk")
        loaded = []

        def fake_load_directory(directory):
            from langchain_core.documents import Document

            pages = [Document(page_content=f"text of {p.name}", metadata={"source": p.name, "page": 1})
                     for p in sorted(Path(directory).glob("*.pdf"))]
            loaded.extend(pages)
            return pages

        seen: List[str] = []
        with mock.patch.object(indexer, "load_directory", fake_load_directory), \
                mock.patch.object(indexer, "index_documents",
                                  lambda pages, owner="shared": seen.extend(p.metadata["source"] for p in pages)
                                  or {"chunks": 0}):
            indexer.index_directory(self.pdfs)
        self.assertIn(DROP, [p.metadata["source"] for p in loaded])
        self.assertEqual(seen, [KEEP], "the deleted document is not indexed again")

    def test_uploading_the_same_file_again_clears_the_pending_mark(self):
        self.bucket.online = False
        indexer.delete_document(DROP)
        self.bucket.online = True
        (self.pdfs / DROP).write_bytes(b"%PDF-1.4 test")
        with mock.patch.object(object_store, "upload_bytes", lambda name, data, **kw: f"pdfs/{name}"):
            object_store.upload_files([self.pdfs / DROP])
        self.assertEqual(object_store.pending_deletes(), [])

    def test_index_failure_deletes_nothing(self):
        self.qdrant.fail = RuntimeError("Qdrant unreachable")
        with self.assertRaises(RuntimeError):
            indexer.delete_document(DROP)
        self.assertTrue((self.pdfs / DROP).exists(), "file kept: the document is still whole")
        self.assertIn(DROP, self.bucket.names)
        self.assertEqual(self.indexed_sources()[DROP], 3)

    def test_missing_local_file_and_no_bucket(self):
        (self.pdfs / DROP).unlink()
        with mock.patch.object(object_store, "configured", lambda: False):
            report = indexer.delete_document(DROP)
        self.assertEqual((report["file"], report["storage"]), ("missing", "not configured"))
        self.assertEqual(report["errors"], [])
        self.assertNotIn(DROP, self.indexed_sources())

    def test_rejects_paths_and_empty_names(self):
        for bad in ("", "../secrets.pdf", "sub/dir.pdf", ".."):
            with self.subTest(name=bad), self.assertRaises(ValueError):
                indexer.delete_document(bad)
        self.assertEqual(self.indexed_sources(), {KEEP: 2, DROP: 3})


class DeletePermissions(unittest.TestCase):
    def test_guests_cannot_delete_members_can(self):
        import satya_ui as ui

        member = {"id": "a1b2c3d4e5f6", "role": "member"}
        with mock.patch.object(indexer, "delete_document") as delete,                 mock.patch.object(ui, "current_user", return_value=member):
            with mock.patch.object(ui, "is_guest", return_value=True):
                self.assertFalse(ui.can_edit_knowledge_base())
                with self.assertRaises(PermissionError):
                    ui.delete_document(DROP)
                delete.assert_not_called()
            with mock.patch.object(ui, "is_guest", return_value=False):
                delete.return_value = {"chunks": 3, "errors": []}
                self.assertTrue(ui.can_edit_knowledge_base())
                self.assertEqual(ui.delete_document(DROP)["chunks"], 3)  # default owner: their own KB
                delete.assert_called_once_with(DROP, member["id"])


if __name__ == "__main__":
    unittest.main()
