"""Unit tests for ui/fresh_code.py: a push pulled into the running server (Streamlit Community Cloud) must not leave
old modules in sys.modules. On 2026-12-31 a new voice page ran against the old voice_engine ("module
'voice_engine' has no attribute 'SOURCE_LANGUAGES'").

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
No network; every module here is a throwaway one in a temp folder.
"""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "ui")]

import fresh_code  # noqa: E402


def started() -> dict:
    """A registry that has already checked once, just now (after the test's files were written)."""
    return {"started": True, "checked_at": time.time_ns() + 1_000_000_000}


class FreshCode(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="satyasetu_fresh_"))
        self.addCleanup(shutil.rmtree, self.dir, True)

    def fake(self, name: str, text: str = "X = 1\n") -> types.ModuleType:
        path = self.dir / (name.replace(".", "_") + ".py")
        path.write_text(text, encoding="utf-8")
        module = types.ModuleType(name)
        module.__file__ = str(path)
        return module

    def touch(self, module: types.ModuleType, later_s: int = 5) -> None:
        st = os.stat(module.__file__)
        os.utime(module.__file__, ns=(st.st_atime_ns, st.st_mtime_ns + later_s * 1_000_000_000))

    def test_kept_names(self):
        for name in ("src", "src.config", "src.db", "src.cache.redis_layer", "src.retrieval.hybrid_retriever",
                     "src.ingestion.indexer", "src.storage.object_store", "src.quota_governor"):
            self.assertTrue(fresh_code.kept(name), name)
        for name in ("src.agents.nodes", "src.ai_interviewer.engine", "src.graph", "voice_engine", "satya_ui",
                     "srcx", "src.configx"):
            self.assertFalse(fresh_code.kept(name), name)

    def test_nothing_loaded_nothing_dropped(self):
        self.assertEqual(fresh_code.refresh({}, [self.dir]), [])

    def test_changed_module_is_dropped_with_the_others_but_not_the_kept_ones(self):
        ve, ui, cfg = self.fake("ve_fake"), self.fake("ui_fake"), self.fake("src.config")
        registry = started()
        with mock.patch.dict(sys.modules, {"ve_fake": ve, "ui_fake": ui, "src.config": cfg}):
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), [])  # first look: only recorded
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), [])  # unchanged
            self.touch(ve)
            dropped = fresh_code.refresh(registry, [self.dir])
            self.assertEqual(sorted(dropped), ["ui_fake", "ve_fake"])
            self.assertNotIn("ve_fake", sys.modules)
            self.assertIs(sys.modules["src.config"], cfg, "a module holding process state must never be dropped")

    def test_new_registry_with_loaded_modules_drops_them_once(self):
        # app.py itself was updated under a running server: modules loaded by the old code may be old.
        ve, cfg = self.fake("ve_fake"), self.fake("src.config")
        registry: dict = {}
        with mock.patch.dict(sys.modules, {"ve_fake": ve, "src.config": cfg}):
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), ["ve_fake"])
            self.assertIn("src.config", sys.modules)
            sys.modules["ve_fake"] = ve  # the run imported it again
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), [])
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), [])

    def test_changed_kept_module_is_only_logged_once(self):
        ve, cfg = self.fake("ve_fake"), self.fake("src.config")
        registry = started()
        with mock.patch.dict(sys.modules, {"ve_fake": ve, "src.config": cfg}):
            fresh_code.refresh(registry, [self.dir])
            self.touch(cfg)
            with self.assertLogs("satyasetu", "WARNING") as logs:
                self.assertEqual(fresh_code.refresh(registry, [self.dir]), [])
            self.assertIn("src.config", logs.output[0])
            self.touch(cfg, 10)
            with self.assertNoLogs("satyasetu", "WARNING"):
                fresh_code.refresh(registry, [self.dir])
            self.assertIs(sys.modules["ve_fake"], ve)

    def test_change_between_import_and_the_next_check_is_caught(self):
        # Imported during a run, changed on disk before the next run's check ever saw it.
        registry = started()
        ve = self.fake("ve_fake")
        with mock.patch.dict(sys.modules, {"ve_fake": ve}):
            self.touch(ve, 5)  # newer than the previous check
            self.assertEqual(fresh_code.refresh(registry, [self.dir]), ["ve_fake"])

    def test_installed_packages_and_other_folders_are_ignored(self):
        site = self.dir / "site-packages"
        site.mkdir()
        lib = types.ModuleType("lib_fake")
        lib.__file__ = str(site / "lib_fake.py")
        (site / "lib_fake.py").write_text("", encoding="utf-8")
        with mock.patch.dict(sys.modules, {"lib_fake": lib}):
            self.assertNotIn("lib_fake", fresh_code.project_modules([self.dir]))
        self.assertNotIn("json", fresh_code.project_modules([self.dir]))
        self.assertNotIn("fresh_code", fresh_code.project_modules([ROOT / "ui"]))

    def test_the_bug_a_new_attribute_is_seen_after_a_pull(self):
        name = "satyasetu_fresh_engine"
        path = self.dir / f"{name}.py"
        path.write_text("LANGUAGES = ('hi',)\n", encoding="utf-8")
        sys.path.insert(0, str(self.dir))
        self.addCleanup(sys.path.remove, str(self.dir))
        self.addCleanup(sys.modules.pop, name, None)
        registry: dict = started()
        old = importlib.import_module(name)
        fresh_code.refresh(registry, [self.dir])
        self.assertFalse(hasattr(old, "SOURCE_LANGUAGES"))

        path.write_text("LANGUAGES = ('hi',)\nSOURCE_LANGUAGES = ('auto', *LANGUAGES)\n", encoding="utf-8")
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))  # the pull
        self.assertIn(name, fresh_code.refresh(registry, [self.dir]))
        importlib.invalidate_caches()
        new = importlib.import_module(name)
        self.assertEqual(new.SOURCE_LANGUAGES, ("auto", "hi"))


if __name__ == "__main__":
    unittest.main()
