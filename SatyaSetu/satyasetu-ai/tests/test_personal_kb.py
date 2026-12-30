"""Unit tests for Per-User Personal Knowledge Bases (strict isolation by owner_id).

Every layer is checked for leaks between two users, A and B: Qdrant points (a real embedded Qdrant in a temp
folder, with a tiny deterministic embedder and reranker, so the owner filters run on real Qdrant), the BM25
keyword index, the local PDF folders, the Supabase Storage object keys (an in-memory bucket behind the real key
builder), the answer cache keys, the UI permission rules and the pipeline's owner scope. No network, no model
download. Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui"), str(ROOT / "tests")]

from fpdf import FPDF  # noqa: E402
from langchain_core.documents import Document  # noqa: E402
from qdrant_client import QdrantClient, models  # noqa: E402

from src import config as C  # noqa: E402
from src.agents import prompts as P  # noqa: E402
from src.cache import answer_cache, redis_layer  # noqa: E402
from src.ingestion import indexer  # noqa: E402
from src.retrieval import cohere_rerank, hybrid_retriever  # noqa: E402
from src.storage import object_store  # noqa: E402

A, B = "aaaa1111aaaa", "bbbb2222bbbb"  # two users' ids (library.new_id() format)
SHARED = indexer.SHARED_OWNER
ALPHA = "Alpha project budget is forty two lakh rupees for the Mumbai office renovation."
BETA = "Beta product launch date is the fifteenth of March at the Pune campus."
LEGACY = "Shared sample policy: visitors must sign the register at the reception desk."
_WORD = re.compile(r"[a-z0-9]+")


class FakeEmbedder:
    """Hashed bag of words: texts that share words get similar vectors. Deterministic, no model."""

    dimension = 64

    def _vec(self, text: str) -> List[float]:
        vec = [0.0] * self.dimension
        for word in _WORD.findall(text.lower()):
            h = int(hashlib.md5(word.encode()).hexdigest(), 16)
            vec[h % self.dimension] += 1.0 if (h >> 8) % 2 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)


class FakeReranker:
    """Score = shared words between query and passage (a positive logit when they overlap)."""

    def predict(self, pairs, show_progress_bar=False):
        out = []
        for query, passage in pairs:
            q, p = set(_WORD.findall(query.lower())), set(_WORD.findall(passage.lower()))
            out.append(float(len(q & p)) - 0.5)
        return out


class FakeBucket:
    """Supabase Storage stand-in keyed by the REAL object paths (object_store._object_path)."""

    def __init__(self) -> None:
        self.objects: Dict[str, bytes] = {}
        self.online = True

    def _check(self):
        if not self.online:
            raise object_store.StorageError("Supabase Storage unreachable: ConnectionError")

    def upload_bytes(self, name, data, content_type="application/pdf", owner=None):
        self._check()
        path = object_store._object_path(name, owner)
        self.objects[path] = bytes(data)
        return path

    def list_files(self, owner=None):
        self._check()
        prefix = object_store._prefix(owner) + "/"
        return {k[len(prefix):]: len(v) for k, v in self.objects.items()
                if k.startswith(prefix) and "/" not in k[len(prefix):]}

    def list_owners(self):
        self._check()
        return sorted({k.split("/")[1] for k in self.objects if k.startswith("users/")})

    def delete_files(self, names, owner=None):
        self._check()
        for n in names:
            self.objects.pop(object_store._object_path(n, owner), None)
        return len(list(names))

    def download_bytes(self, name, owner=None):
        self._check()
        return self.objects[object_store._object_path(name, owner)]


def make_pdf(path: Path, *lines: str) -> Path:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.multi_cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


class KBTestCase(unittest.TestCase):
    """A temp knowledge base: real embedded Qdrant, fake embedder / reranker / bucket / database."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satyasetu_pkb_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.settings = dataclasses.replace(
            C.get_settings(), raw_pdf_dir=self.tmp / "raw_pdfs", user_pdf_dir=self.tmp / "user_pdfs",
            bm25_path=self.tmp / "bm25.pkl", collection_name="test_personal_kb")
        self.settings.raw_pdf_dir.mkdir(parents=True)
        self.client = QdrantClient(path=str(self.tmp / "qdrant"))
        self.addCleanup(self.client.close)
        self.bucket = FakeBucket()
        self.meta: Dict[str, str] = {}
        embedder, reranker = FakeEmbedder(), FakeReranker()
        patches = [
            mock.patch.object(indexer, "get_settings", lambda: self.settings),
            mock.patch.object(indexer, "get_qdrant_client", lambda: self.client),
            mock.patch.object(indexer, "get_embedder", lambda: embedder),
            mock.patch.object(indexer, "qdrant_is_remote", lambda: False),
            mock.patch.object(hybrid_retriever, "get_settings", lambda: self.settings),
            mock.patch.object(hybrid_retriever, "get_qdrant_client", lambda: self.client),
            mock.patch.object(hybrid_retriever, "get_embedder", lambda: embedder),
            mock.patch.object(hybrid_retriever, "get_reranker", lambda: reranker),
            mock.patch.object(hybrid_retriever, "qdrant_is_remote", lambda: False),
            mock.patch.object(hybrid_retriever, "_retriever", hybrid_retriever.HybridRetriever()),
            mock.patch.object(cohere_rerank, "relevance", lambda query, docs: None),
            mock.patch.object(object_store, "configured", lambda: True),
            mock.patch.object(object_store, "upload_bytes", self.bucket.upload_bytes),
            mock.patch.object(object_store, "list_files", self.bucket.list_files),
            mock.patch.object(object_store, "list_owners", self.bucket.list_owners),
            mock.patch.object(object_store, "delete_files", self.bucket.delete_files),
            mock.patch.object(object_store, "download_bytes", self.bucket.download_bytes),
            mock.patch.object(object_store, "_read_pending", lambda: json.loads(self.meta.get("p", "{}"))),
            mock.patch.object(object_store, "_write_pending", lambda d: self.meta.__setitem__("p", json.dumps(d))),
            # app_meta for the removed shared documents and the one-time cleanup marker (never the real database)
            mock.patch.object(indexer, "_meta_get", self.meta.get),
            mock.patch.object(indexer, "_meta_set", self.meta.__setitem__),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # --- helpers ------------------------------------------------------------------------------------------------
    def upload(self, owner: str, name: str, *lines: str) -> Dict:
        path = make_pdf(indexer.doc_dir(owner) / name, *lines)
        return indexer.index_files([path], owner)

    def add_legacy_shared(self, name: str, text: str) -> None:
        """A document indexed before owners existed: no owner_id in Qdrant or BM25."""
        indexer.index_documents([Document(page_content=text, metadata={"source": name, "page": 1})], SHARED)
        points, _ = self.client.scroll(self.settings.collection_name, limit=100, with_payload=True)
        for p in points:
            if (p.payload or {}).get("source") == name:
                self.client.delete_payload(self.settings.collection_name, keys=["owner_id"], points=[p.id])
        store = indexer._read_bm25_file()
        for c in store["chunks"]:
            if c["metadata"]["source"] == name:
                c["metadata"].pop("owner_id", None)
        indexer._save_bm25_store(store["chunks"])

    def search(self, owner, query: str) -> List[Dict]:
        return hybrid_retriever.get_retriever().retrieve(query, owners=indexer.owner_scope(owner))

    def texts(self, docs: List[Dict]) -> str:
        return " ".join(d["content"] for d in docs)


class PersonalKB(KBTestCase):
    # --- isolation ----------------------------------------------------------------------------------------------
    def test_user_a_private_document_is_invisible_to_user_b_in_every_layer(self):
        self.upload(A, "alpha.pdf", ALPHA)
        r = hybrid_retriever.get_retriever()
        query = "Alpha project budget Mumbai office"
        mine = self.search(A, query)
        self.assertIn("forty two lakh", self.texts(mine))
        self.assertTrue(all(d["metadata"]["owner_id"] in (A, SHARED) for d in mine))
        # B: neither the vector search, nor the keyword index, nor the fused search see it.
        for owner in (B, None):
            with self.subTest(owner=owner):
                scope = indexer.owner_scope(owner)
                self.assertEqual(r.dense_search(query, 20, owners=scope), [])
                self.assertEqual(r.sparse_search(query, 20, owners=scope), [])
                self.assertEqual(self.search(owner, query), [])
                self.assertNotIn("alpha.pdf", indexer.index_stats(owner)["sources"])
        self.assertIn("alpha.pdf", indexer.index_stats(A)["sources"])
        # Local disk and the bucket: under A's own folder / key only.
        self.assertTrue((self.settings.user_pdf_dir / A / "alpha.pdf").exists())
        self.assertFalse((self.settings.raw_pdf_dir / "alpha.pdf").exists())
        self.assertEqual(list(self.bucket.objects), [f"users/{A}/alpha.pdf"])
        self.assertEqual(self.bucket.list_files(B), {})
        self.assertEqual(self.bucket.list_files(), {}, "nothing in the shared prefix")

    def test_same_filename_stays_isolated_and_delete_touches_only_its_owner(self):
        self.upload(A, "notes.pdf", ALPHA)
        self.upload(B, "notes.pdf", BETA)
        a_file, b_file = self.settings.user_pdf_dir / A / "notes.pdf", self.settings.user_pdf_dir / B / "notes.pdf"
        self.assertTrue(a_file.exists() and b_file.exists())
        self.assertNotEqual(a_file.read_bytes(), b_file.read_bytes(), "B's upload did not overwrite A's file")
        self.assertEqual(sorted(self.bucket.objects), [f"users/{A}/notes.pdf", f"users/{B}/notes.pdf"])
        # Each user's notes.pdf answers only that user's questions (and cites only their own copy).
        a_hits, b_hits = self.search(A, "launch date Pune campus budget"), self.search(B, "launch date Pune campus budget")
        self.assertIn("forty two lakh", self.texts(a_hits))
        self.assertNotIn("Pune", self.texts(a_hits))
        self.assertIn("Pune", self.texts(b_hits))
        self.assertNotIn("forty two lakh", self.texts(b_hits))
        b_chunks = indexer.index_stats(B)["sources"]["notes.pdf"]

        report = indexer.delete_document("notes.pdf", A)
        self.assertEqual((report["index"], report["file"], report["storage"]), ("deleted", "deleted", "deleted"))
        self.assertFalse(a_file.exists())
        self.assertTrue(b_file.exists(), "B's file untouched")
        self.assertEqual(list(self.bucket.objects), [f"users/{B}/notes.pdf"], "B's backup untouched")
        self.assertEqual(indexer.index_stats(B)["sources"].get("notes.pdf"), b_chunks, "B's chunks untouched")
        self.assertIn("Pune", self.texts(self.search(B, "launch date Pune")))
        self.assertEqual(self.search(A, "Alpha project budget"), [])

    def test_answer_cache_keys_are_per_owner_and_per_owner_fingerprint(self):
        self.upload(A, "alpha.pdf", ALPHA)
        question = "What is the Alpha project budget?"
        key_a = answer_cache.make_key(question, mode="quick", model=None, owner=A)
        key_b = answer_cache.make_key(question, mode="quick", model=None, owner=B)
        key_guest = answer_cache.make_key(question, mode="quick", model=None, owner=None)
        self.assertTrue(key_a and key_b and key_guest)
        self.assertEqual(len({key_a, key_b, key_guest}), 3, "never the same entry for two owners")
        # A's verified answer is cached; B asking the same question gets nothing from it.
        result = {"answer": "42 lakh [1]", "is_grounded": True, "answer_type": "verified", "route": "vectorstore"}
        with mock.patch.object(redis_layer, "_client", lambda: None, create=True):
            self.assertTrue(answer_cache.put(key_a, result, [], 1.0))
            self.assertIsNotNone(answer_cache.get(key_a))
            self.assertIsNone(answer_cache.get(key_b))
            self.assertIsNone(answer_cache.get(key_guest))
        # A's own add changes A's fingerprint (A's old entries unreachable) but not B's.
        version_a, version_b = answer_cache.current_index_version(A), answer_cache.current_index_version(B)
        self.upload(A, "more.pdf", "Another private note about the Alpha vendor contract.")
        self.assertNotEqual(answer_cache.current_index_version(A), version_a)
        self.assertEqual(answer_cache.current_index_version(B), version_b)
        self.assertEqual(answer_cache.make_key(question, mode="quick", model=None, owner=B), key_b)

    def test_legacy_documents_without_owner_are_shared_and_read_only(self):
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)
        self.upload(A, "alpha.pdf", ALPHA)
        for owner in (A, B, None):  # everyone (guests too) reads the shared document
            with self.subTest(owner=owner):
                hits = self.search(owner, "visitors sign the register reception")
                self.assertIn("reception desk", self.texts(hits))
                legacy = [d for d in hits if d["metadata"]["source"] == "visitor_policy.pdf"]
                self.assertEqual({d["metadata"]["owner_id"] for d in legacy}, {SHARED})
                self.assertTrue(all(d["metadata"]["owner_id"] in indexer.owner_scope(owner) for d in hits))
        # Deleting "visitor_policy.pdf" as A's personal document removes nothing; as shared it goes.
        self.assertEqual(indexer.delete_document("visitor_policy.pdf", A)["chunks"], 0)
        self.assertIn("reception desk", self.texts(self.search(B, "visitors register reception")))
        self.assertEqual(indexer.delete_document("visitor_policy.pdf", SHARED)["chunks"], 1)
        self.assertEqual(self.search(B, "visitors register reception"), [])
        points, _ = self.client.scroll(self.settings.collection_name, limit=100, with_payload=True)
        self.assertEqual({p.payload["source"] for p in points}, {"alpha.pdf"}, "A's document untouched")

    def test_restore_brings_each_file_back_to_its_owner_and_never_a_deleted_one(self):
        make_pdf(self.settings.raw_pdf_dir / "sample.pdf", LEGACY)
        indexer.index_files([self.settings.raw_pdf_dir / "sample.pdf"], SHARED)
        self.upload(A, "notes.pdf", ALPHA)
        self.upload(B, "notes.pdf", BETA)
        self.bucket.online = False
        self.assertEqual(indexer.delete_document("notes.pdf", A)["storage"], "pending")
        self.assertEqual(object_store.pending_deletes(A), ["notes.pdf"])
        self.assertEqual(object_store.pending_deletes(B), [], "B's file is not marked")
        # A reboot: fresh disk, the bucket is back.
        shutil.rmtree(self.settings.user_pdf_dir)
        (self.settings.raw_pdf_dir / "sample.pdf").unlink()
        self.bucket.online = True
        report = object_store.restore_all(self.settings.raw_pdf_dir, self.settings.user_pdf_dir)
        self.assertEqual(sorted(report["restored"]), sorted(["sample.pdf", f"{B}/notes.pdf"]))
        self.assertTrue((self.settings.raw_pdf_dir / "sample.pdf").exists())
        self.assertIn(b"%PDF", (self.settings.user_pdf_dir / B / "notes.pdf").read_bytes())
        self.assertFalse((self.settings.user_pdf_dir / A / "notes.pdf").exists(), "never resurrected")
        self.assertNotIn(f"users/{A}/notes.pdf", self.bucket.objects, "the pending delete was finished")

    def test_rebuild_from_disk_indexes_each_folder_under_its_owner(self):
        make_pdf(self.settings.raw_pdf_dir / "sample.pdf", LEGACY)
        make_pdf(self.settings.user_pdf_dir / A / "notes.pdf", ALPHA)
        make_pdf(self.settings.user_pdf_dir / B / "notes.pdf", BETA)
        summary = indexer.index_directory()
        self.assertEqual(summary["personal"]["owners"], 2)
        self.assertEqual(set(indexer.index_stats(A)["sources"]), {"sample.pdf", "notes.pdf"})
        self.assertIn("forty two lakh", self.texts(self.search(A, "Alpha budget")))
        self.assertNotIn("Pune", self.texts(self.search(A, "Pune launch date")))
        self.assertEqual(set(indexer.index_stats(None)["sources"]), {"sample.pdf"})

    # --- deleted shared documents stay deleted; the one-time shared cleanup ---------------------------------------
    def test_a_deleted_sample_document_is_not_indexed_again_from_disk(self):
        sample = make_pdf(self.settings.raw_pdf_dir / "sample.pdf", LEGACY)
        indexer.index_files([sample], SHARED)
        self.assertEqual(indexer.delete_document("sample.pdf", SHARED)["errors"], [])
        self.assertEqual(indexer.removed_shared(), {"sample.pdf"})
        make_pdf(sample, LEGACY)  # a fresh disk: the sample PDF ships with the code again
        indexer.index_directory()
        self.assertEqual(indexer.index_stats(None)["sources"], {}, "stays deleted")
        self.assertNotIn("pdfs/sample.pdf", self.bucket.objects, "not uploaded again either")
        indexer.index_files([sample], SHARED)  # added again on purpose
        self.assertEqual(set(indexer.index_stats(None)["sources"]), {"sample.pdf"})
        self.assertEqual(indexer.removed_shared(), set())

    def test_shared_cleanup_runs_once_and_never_touches_personal_documents(self):
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)  # indexed before owners existed
        self.upload(SHARED, "sample.pdf", BETA)                 # on disk and in the bucket
        self.bucket.objects["pdfs/only_in_bucket.pdf"] = b"%PDF-1.4 stored"
        self.upload(A, "alpha.pdf", ALPHA)
        report = indexer.purge_shared_once("test")
        self.assertEqual(report["deleted"], ["only_in_bucket.pdf", "sample.pdf", "visitor_policy.pdf"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(indexer.index_stats(None)["sources"], {}, "no shared document left in the index")
        self.assertEqual(list(self.settings.raw_pdf_dir.glob("*.pdf")), [], "nor on disk")
        self.assertEqual([k for k in self.bucket.objects if k.startswith("pdfs/")], [], "nor in the bucket")
        self.assertEqual(set(indexer.index_stats(A)["sources"]), {"alpha.pdf"}, "personal documents untouched")
        self.assertIn(f"users/{A}/alpha.pdf", self.bucket.objects)
        self.assertIsNone(indexer.purge_shared_once("test"), "once per database")
        # A reboot: the sample PDF is back on disk with the code, the index is rebuilt; it stays deleted.
        make_pdf(self.settings.raw_pdf_dir / "sample.pdf", BETA)
        indexer.index_directory()
        self.assertEqual(indexer.index_stats(None)["sources"], {})
        self.assertEqual(set(indexer.index_stats(A)["sources"]), {"alpha.pdf"})

    def test_owner_ids_can_never_name_a_path(self):
        for bad in ("../x", "a/b", "guest-abc123", "", "a b"):
            with self.subTest(owner=bad):
                if bad == "":
                    self.assertEqual(indexer.safe_owner(bad), SHARED)
                    continue
                with self.assertRaises(ValueError):
                    indexer.doc_dir(bad)
                with self.assertRaises(ValueError):
                    object_store._object_path("notes.pdf", bad)
        self.assertEqual(indexer.owner_scope("guest-abc123"), (SHARED,))
        self.assertEqual(object_store._object_path("notes.pdf", A), f"users/{A}/notes.pdf")
        self.assertEqual(object_store._object_path("notes.pdf"), "pdfs/notes.pdf")


class ChatPluginScope(KBTestCase):
    def test_knowledge_plugin_reads_only_the_owners_documents(self):
        import chat_engine

        self.upload(A, "alpha.pdf", ALPHA)
        plugins = {"knowledge": True, "web": False}
        self.assertIn("forty two lakh", self.texts(chat_engine.gather_sources("Alpha budget Mumbai", plugins, owner=A)))
        self.assertEqual(chat_engine.gather_sources("Alpha budget Mumbai", plugins, owner=B), [])
        self.assertEqual(chat_engine.gather_sources("Alpha budget Mumbai", plugins), [], "no owner = shared only")


class UIScope(KBTestCase):
    """documents_frame / chunks_frame / permissions, as the Knowledge base page sees them."""

    def as_user(self, user, guest=False, real_accounts=False):
        """Act as `user`. The admin rule itself is never mocked (satya_ui.is_admin -> accounts.is_workspace_admin).
        Without `real_accounts` the account store is a stand-in holding just this user, with no ADMIN_EMAILS (the
        classic rule); with it, the test's own temp database and admin list are used."""
        import accounts
        import satya_ui as ui

        stack = [mock.patch.object(ui, "current_user", return_value=user),
                 mock.patch.object(ui, "is_guest", return_value=guest),
                 # the page's index stamp reads bm25_path through src.config: the test's temp index
                 mock.patch.object(C, "get_settings", lambda: self.settings),
                 mock.patch.object(C, "qdrant_is_remote", lambda: False)]
        if not real_accounts:
            stack += [mock.patch.object(accounts, "admin_emails", lambda: set()),
                      mock.patch.object(accounts, "get_user",
                                        lambda uid: dict(user) if uid == str(user.get("id")) else None)]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)
        ui._chunks_frame.clear()
        ui._index_chunks.clear()
        return ui

    def test_page_shows_only_own_and_shared_documents(self):
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)
        self.upload(A, "alpha.pdf", ALPHA)
        self.upload(B, "beta.pdf", BETA)
        ui = self.as_user({"id": B, "role": "member"})
        docs = ui.documents_frame()
        self.assertEqual(sorted(docs["document"]), ["beta.pdf", "visitor_policy.pdf"])
        self.assertEqual(dict(zip(docs["document"], docs["shared"])), {"beta.pdf": False, "visitor_policy.pdf": True})
        self.assertNotIn("alpha.pdf", set(ui.chunks_frame()["source"]))
        self.assertEqual(ui.indexed_sources(), ["beta.pdf", "visitor_policy.pdf"])
        self.assertEqual(ui.index_chunk_count(), 3, "the whole index is only counted, never listed")

    def test_page_cache_is_per_owner_scope_and_follows_the_index(self):
        """A reads first (filling the cache), then B: B must get its own entry, never A's cached frame; a new
        upload shows at once (the index stamp is a real cache key)."""
        self.upload(A, "alpha.pdf", ALPHA)
        self.upload(B, "beta.pdf", BETA)
        ui = self.as_user({"id": A, "role": "member"})
        self.assertEqual(set(ui.chunks_frame()["source"]), {"alpha.pdf"})
        with mock.patch.object(ui, "current_user", return_value={"id": B, "role": "member"}):
            self.assertEqual(set(ui.chunks_frame()["source"]), {"beta.pdf"})
            self.upload(B, "gamma.pdf", BETA)  # no cache clear: the index file's stamp changes
            self.assertEqual(set(ui.chunks_frame()["source"]), {"beta.pdf", "gamma.pdf"})
        self.assertEqual(set(ui.chunks_frame()["source"]), {"alpha.pdf"})
        self.assertEqual(ui.index_chunk_count(), 3)

    def test_permissions_member_admin_guest(self):
        self.upload(A, "notes.pdf", ALPHA)
        self.upload(B, "notes.pdf", BETA)
        ui = self.as_user({"id": A, "role": "member"})
        self.assertTrue(ui.can_delete_document(A))
        self.assertFalse(ui.can_delete_document(B))
        self.assertFalse(ui.can_delete_document(SHARED))
        for owner in (B, SHARED):
            with self.subTest(owner=owner), self.assertRaises(PermissionError):
                ui.delete_document("notes.pdf", owner)
        self.assertTrue((self.settings.user_pdf_dir / B / "notes.pdf").exists(), "A cannot delete B's notes.pdf")
        self.assertEqual(ui.delete_document("notes.pdf")["owner"], A, "default: A's own notes.pdf")
        self.assertTrue((self.settings.user_pdf_dir / B / "notes.pdf").exists())

    def test_admin_may_delete_shared_but_not_another_users_document(self):
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)
        self.upload(B, "beta.pdf", BETA)
        ui = self.as_user({"id": A, "role": "admin", "auth": "local"})  # no ADMIN_EMAILS: the classic admin
        self.assertTrue(ui.can_delete_document(SHARED))
        self.assertFalse(ui.can_delete_document(B))
        with self.assertRaises(PermissionError):
            ui.delete_document("beta.pdf", B)
        self.assertEqual(ui.delete_document("visitor_policy.pdf", SHARED)["chunks"], 1)

    def test_guest_cannot_add_or_delete_anything(self):
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)
        self.upload(A, "alpha.pdf", ALPHA)
        ui = self.as_user({"id": "guest-0123456789ab", "role": "member", "is_guest": True}, guest=True)
        self.assertIsNone(ui.kb_owner())
        self.assertEqual(ui.kb_scope(), (SHARED,))
        self.assertFalse(ui.can_edit_knowledge_base())
        for owner in (SHARED, A, None):
            with self.subTest(owner=owner), self.assertRaises(PermissionError):
                ui.delete_document("visitor_policy.pdf" if owner != A else "alpha.pdf", owner)

        class Upload:
            name = "guest.pdf"

            def getvalue(self):
                return b"%PDF-1.4 guest"

        before = sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*.pdf"))
        with self.assertRaises(PermissionError):
            ui.save_and_index_pdfs([Upload()])
        after = sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*.pdf"))
        self.assertEqual(before, after, "no file written")
        self.assertEqual(sorted(ui.documents_frame()["document"]), ["visitor_policy.pdf"], "shared docs only")


class SharedDeleteAdminRule(KBTestCase):
    """Deleting a shared document uses the same admin rule as the Admin · Unlimited pill (accounts.unlimited_quota),
    on real accounts in a temp database: with ADMIN_EMAILS only a Google (SSO) account with a listed, verified email
    is admin; a member, a password account with the same listed email, a legacy password admin and a guest are not."""

    OWNER_EMAIL = "owner@example.com"
    PASSWORD = "Sunrise-2026x"
    as_user = UIScope.as_user

    def setUp(self) -> None:
        super().setUp()
        import os

        from src import db

        env = mock.patch.dict(os.environ, {"DATABASE_URL": f"sqlite:///{(self.tmp / 'accounts.db').as_posix()}",
                                           "SATYASETU_LIBRARY_DIR": str(self.tmp / "library")})
        env.start()
        self.addCleanup(env.stop)
        db.reset_for_tests()
        self.addCleanup(db.reset_for_tests)
        import accounts

        self.accounts = accounts
        self.listed = {self.OWNER_EMAIL}
        listed = mock.patch.object(accounts, "admin_emails", lambda: set(self.listed))
        listed.start()
        self.addCleanup(listed.stop)
        self.add_legacy_shared("visitor_policy.pdf", LEGACY)

    def sso(self, email: str, sub: str):
        return self.accounts.sso_user(email, email.split("@")[0], subject=sub, email_verified=True, idp="Google")

    def shared_rows(self, ui) -> List[str]:
        docs = ui.documents_frame()
        return sorted(docs.loc[docs["shared"], "document"])

    def assert_refused(self, user, guest=False):
        ui = self.as_user(user, guest=guest, real_accounts=True)
        self.assertFalse(ui.is_admin())
        self.assertFalse(self.accounts.unlimited_quota(user), "no pill either")
        self.assertFalse(ui.can_delete_document(SHARED))
        with self.assertRaises(PermissionError) as refused:
            ui.delete_document("visitor_policy.pdf", SHARED)
        self.assertEqual(self.shared_rows(ui), ["visitor_policy.pdf"], "nothing deleted")
        return str(refused.exception)

    def test_sso_admin_can_delete_a_shared_document_members_cannot(self):
        # The first account is a password account: with ADMIN_EMAILS it is not admin (being first doesn't count).
        first = self.accounts.create_user("firstuser", self.PASSWORD, "First")
        self.assertEqual(first["role"], "member")
        member = self.sso("member@example.com", "sub-member")
        self.assertEqual(member["role"], "member")
        message = self.assert_refused(member)
        self.assertIn("Shared documents are read-only", message)
        self.assertNotIn(self.OWNER_EMAIL, message, "the admin list is never shown")

        admin = self.sso("Owner@Example.com", "sub-owner")  # case doesn't matter
        self.assertEqual((admin["role"], admin["auth"]), ("admin", "oidc"))
        ui = self.as_user(admin, real_accounts=True)
        self.assertTrue(ui.is_admin())
        self.assertTrue(self.accounts.unlimited_quota(admin), "the pill and the delete right agree")
        self.assertTrue(ui.can_delete_document(SHARED))
        self.assertFalse(ui.can_delete_document(B), "never another user's personal document")
        self.assertEqual(ui.delete_document("visitor_policy.pdf", SHARED)["chunks"], 1)
        self.assertEqual(self.shared_rows(ui), [])

    def test_password_account_with_a_listed_email_is_not_admin(self):
        local = self.accounts.create_account("Owner Typed", self.OWNER_EMAIL, self.PASSWORD)
        self.assertEqual((local["auth"], local["role"]), ("local", "member"))
        message = self.assert_refused(local)
        self.assertIn("Continue with Google", message, "says where admin rights come from")

    def test_legacy_password_admin_does_not_count_while_the_list_is_on(self):
        # Made before ADMIN_EMAILS was set (the classic first-account admin), then the list was switched on.
        self.listed = set()
        legacy = self.accounts.create_user("legacyadmin", self.PASSWORD, "Legacy", email=self.OWNER_EMAIL)
        self.assertEqual(legacy["role"], "admin")
        self.listed = {self.OWNER_EMAIL}
        self.assertIn("Continue with Google", self.assert_refused(legacy))
        # Without the list it is the admin again (the classic rule, unchanged).
        self.listed = set()
        ui = self.as_user(legacy, real_accounts=True)
        self.assertTrue(ui.is_admin())
        self.assertEqual(ui.delete_document("visitor_policy.pdf", SHARED)["chunks"], 1)

    def test_guest_cannot_delete_a_shared_document(self):
        guest = {"id": "guest-0123456789ab", "role": "admin", "is_guest": True, "auth": "guest"}
        self.assertIn("Guests cannot delete", self.assert_refused(guest, guest=True))

    def test_gmail_dots_and_case_still_match_the_list(self):
        self.listed = {"asha.verma@gmail.com"}
        admin = self.sso("AshaVerma@googlemail.com", "sub-g")  # same Gmail mailbox, written differently
        self.assertEqual(admin["role"], "admin")
        ui = self.as_user(admin, real_accounts=True)
        self.assertTrue(ui.is_admin())
        self.assertEqual(ui.delete_document("visitor_policy.pdf", SHARED)["chunks"], 1)
        self.assertFalse(self.accounts.on_admin_list("ashaverma@example.com"), "dots only ignored for Gmail")
        self.assertFalse(self.accounts.on_admin_list("other@gmail.com"))

    def test_the_refusal_says_why_for_this_account_only(self):
        reason = self.accounts.admin_reason
        member = self.sso("member@example.com", "sub-member")
        text = reason(member)
        self.assertIn("`member@example.com`", text)
        self.assertIn("not on the admin list", text)
        self.assertNotIn(self.OWNER_EMAIL, text, "never names who is on the list")
        local = self.accounts.create_account("Typed", "typed@example.com", self.PASSWORD)
        self.assertIn("Continue with Google", reason(local))
        self.assertIn("Guests are never admins", reason({"id": "guest-0123456789ab", "is_guest": True}))
        self.assertEqual(reason(self.sso(self.OWNER_EMAIL, "sub-owner")), "")
        self.listed = set()
        self.assertIn("No admin list", reason(member))
        ui = self.as_user(member, real_accounts=True)
        self.assertTrue(ui.admin_hint().startswith("Only an admin can do this. No admin list"))

    def test_admin_role_taken_away_after_sign_in_is_refused(self):
        self.listed = {self.OWNER_EMAIL, "second@example.com"}
        admin = self.sso(self.OWNER_EMAIL, "sub-owner")
        self.sso("second@example.com", "sub-second")  # the workspace keeps an admin
        ui = self.as_user(admin, real_accounts=True)  # the session still holds the admin record
        self.accounts.set_role(admin["id"], "member")  # another admin takes the role away
        self.assertTrue(ui.can_delete_document(SHARED), "the session copy still says admin")
        with self.assertRaises(PermissionError):
            ui.delete_document("visitor_policy.pdf", SHARED)
        self.assertEqual(self.shared_rows(ui), ["visitor_policy.pdf"])


class AdminListFromSecrets(unittest.TestCase):
    """ADMIN_EMAILS is read from the top level of the secrets, from inside a [section] it was pasted under by
    mistake (TOML puts every key after a header in that section), else from the environment."""

    def read(self, secrets, env=""):
        import os

        import accounts
        import streamlit as st

        with mock.patch.object(st, "secrets", secrets), mock.patch.dict(os.environ, {"ADMIN_EMAILS": env}):
            return accounts.admin_emails()

    def test_top_level_section_and_environment(self):
        self.assertEqual(self.read({"ADMIN_EMAILS": ["Owner@Example.com"]}), {"owner@example.com"})
        self.assertEqual(self.read({"GROQ_API_KEY": "x", "auth": {"client_id": "x", "ADMIN_EMAILS": "a@b.co, c@d.co"}}),
                         {"a@b.co", "c@d.co"})
        self.assertEqual(self.read({"auth": {"client_id": "x"}}, env="env@example.com"), {"env@example.com"})
        self.assertEqual(self.read({}), set(), "no list: the classic first-account rule")


class PipelineScope(unittest.TestCase):
    """The answer pipeline searches only the asker's scope; default = KB + web smartly; KB only stays strict."""

    def setUp(self) -> None:
        from test_answer_routing import LEAVE_DOC, WEB_DOC, Harness

        self.Harness, self.LEAVE_DOC, self.WEB_DOC = Harness, LEAVE_DOC, WEB_DOC

    def test_default_mode_uses_the_users_kb_and_the_web(self):
        h = self.Harness("vectorstore", docs=[self.LEAVE_DOC], web=[self.WEB_DOC])
        result = h.run("How many days of paid annual leave do I get?", kb_owner=A)
        self.assertEqual(h.owner_scopes, [(A, SHARED)], "the user's own KB plus the shared documents")
        self.assertEqual(result["answer_type"], "verified")
        h = self.Harness("web_search", docs=[self.LEAVE_DOC], web=[self.WEB_DOC])
        result = h.run("What is the RBI repo rate today?", kb_owner=A)
        self.assertEqual((h.retrievals, h.web_calls), (0, 1))
        self.assertEqual(result["answer_type"], "web")

    def test_knowledge_base_only_blocks_web_and_says_not_found(self):
        h = self.Harness("web_search", docs=[], web=[self.WEB_DOC])
        result = h.run("What is today's weather?", kb_owner=A, use_kb=True, use_web=False)
        self.assertEqual(h.web_calls, 0)
        self.assertEqual(h.general_calls, [])
        self.assertEqual(result["answer"], P.KB_ONLY_MISS_ANSWER)
        self.assertTrue(h.owner_scopes and all(s == (A, SHARED) for s in h.owner_scopes))

    def test_no_owner_reads_shared_documents_only(self):
        h = self.Harness("vectorstore", docs=[self.LEAVE_DOC])
        h.run("How many leave days?")
        self.assertEqual(h.owner_scopes, [(SHARED,)])
        h = self.Harness("vectorstore", docs=[self.LEAVE_DOC])
        h.run("How many leave days?", kb_owner="guest-0123456789ab")
        self.assertEqual(h.owner_scopes, [(SHARED,)])


if __name__ == "__main__":
    unittest.main()
