"""Seed the throwaway E2E database: one local account and one usage row with a model fallback.

Run by conftest.py in a subprocess whose environment points DATABASE_URL and SATYASETU_LIBRARY_DIR at a temp
folder, so it can never write to the real library/satyasetu.db. The account name and password come from the
environment (E2E_USERNAME / E2E_PASSWORD), generated fresh for every test run.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))
sys.path.insert(0, str(ROOT))

url = os.environ.get("DATABASE_URL", "")
if not url.startswith("sqlite:///") or "satyasetu_e2e_" not in url:
    sys.exit(f"refusing to seed: DATABASE_URL is not a temp E2E SQLite file ({url[:12]}...)")

import accounts  # noqa: E402  (needs ui/ on sys.path)
import library  # noqa: E402

user = accounts.create_user(os.environ["E2E_USERNAME"], os.environ["E2E_PASSWORD"], display_name="E2E Tester")
library.UserLibrary(user["id"]).log_usage({
    "kind": "search", "mode": "quick", "model": "default", "latency_ms": 1234, "grounded": True,
    "input_tokens": 120, "output_tokens": 80, "llm_calls": 3, "fallbacks": 1,
    "routing": "Auto → gemini-helium (long context / deep analysis) · Fallback → gpt-oss-120b (overloaded)",
})
print("seeded", user["username"])
