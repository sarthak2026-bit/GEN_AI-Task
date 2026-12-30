"""Every `alias.NAME` a page uses must exist in the module it names.

On 2026-12-31 the live VaaniSetu page failed with "module 'voice_engine' has no attribute 'SOURCE_LANGUAGES'".
The code on disk was right (ui/fresh_code.py fixes the old module left in the running server); this test makes
sure a page can never reference a name its helper module lacks. It reads each page's source (no page is run):
`import voice_engine as ve` + `ve.SOURCE_LANGUAGES` -> voice_engine must define SOURCE_LANGUAGES.

Run from the satyasetu-ai folder:  python -m unittest discover -s tests -v
"""

from __future__ import annotations

import ast
import importlib
import sys
import unittest
from pathlib import Path
from typing import Dict, Set, Tuple

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "ui"
sys.path[:0] = [str(ROOT), str(UI)]


def used_attributes(path: Path) -> Dict[str, Tuple[str, Set[str]]]:
    """alias -> (module name, attribute names used), for the page's `import <ui module> [as alias]` lines."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    aliases: Dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.Import):
            for name in node.names:
                if (UI / f"{name.name}.py").is_file():  # the app's own helper modules (voice_engine, satya_ui, ...)
                    aliases[name.asname or name.name] = name.name
    used: Dict[str, Tuple[str, Set[str]]] = {a: (m, set()) for a, m in aliases.items()}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in used:
            if isinstance(node.ctx, ast.Load):
                used[node.value.id][1].add(node.attr)
    return used


class PageAttributes(unittest.TestCase):
    def check(self, page: Path) -> int:
        count = 0
        for alias, (module_name, names) in used_attributes(page).items():
            module = importlib.import_module(module_name)
            missing = sorted(n for n in names if not hasattr(module, n))
            self.assertEqual(missing, [], f"{page.name}: {alias} ({module_name}) has no {', '.join(missing)}")
            count += len(names)
        return count

    def test_voice_page_uses_only_names_voice_engine_has(self):
        page = UI / "app_pages" / "voice.py"
        used = used_attributes(page)
        self.assertEqual(used["ve"][0], "voice_engine")
        for name in ("SOURCE_LANGUAGES", "LANGUAGES", "AUTO_LANG", "AUTO_LABEL", "source_name", "listen",
                     "translate", "translate_answer", "translator_voice", "TRANSLATOR_MODES"):
            self.assertIn(name, used["ve"][1], f"the parser missed ve.{name}")
        self.assertGreater(self.check(page), 30)

    def test_every_page_uses_only_names_its_modules_have(self):
        pages = sorted((UI / "app_pages").glob("*.py")) + [UI / "app.py"]
        self.assertGreater(len(pages), 10)
        for page in pages:
            with self.subTest(page=page.name):
                self.check(page)


if __name__ == "__main__":
    unittest.main()
