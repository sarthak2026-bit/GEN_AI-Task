"""The theme config exists twice: the app's own .streamlit/config.toml (used when running from this folder) and a
copy at the repository root, which is the one Streamlit Community Cloud loads (it runs from the repo root).
Without the root copy the live app fell back to Streamlit's default theme. They must stay identical, and the
config must never hold secrets (those go in secrets.toml / the Cloud secrets box)."""

import re
import tomllib
import unittest
from pathlib import Path

APP_CONFIG = Path(__file__).resolve().parents[1] / ".streamlit" / "config.toml"
ROOT_CONFIG = Path(__file__).resolve().parents[3] / ".streamlit" / "config.toml"
SECRET_WORDS = re.compile(r"(api[_-]?key|token|secret|password|client_id|cookie)", re.IGNORECASE)


def _flatten(data, prefix=""):
    for key, value in data.items():
        if isinstance(value, dict):
            yield from _flatten(value, f"{prefix}{key}.")
        else:
            yield f"{prefix}{key}", value


class StreamlitConfigTests(unittest.TestCase):
    def test_root_copy_matches_app_config(self):
        if not ROOT_CONFIG.exists():
            self.skipTest("no repository-root copy in this checkout")
        app = tomllib.loads(APP_CONFIG.read_text(encoding="utf-8"))
        root = tomllib.loads(ROOT_CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(root, app, "repo-root .streamlit/config.toml differs from the app's: copy it again")

    def test_config_has_no_secrets(self):
        for path in (APP_CONFIG, ROOT_CONFIG):
            if not path.exists():
                continue
            data = tomllib.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("auth", data, f"{path}: [auth] belongs in secrets.toml")
            for key, _ in _flatten(data):
                self.assertIsNone(SECRET_WORDS.search(key), f"{path}: '{key}' looks like a secret setting")


if __name__ == "__main__":
    unittest.main()
