"""Playwright E2E fixtures: a throwaway SatyaSetu server for real-browser tests.

The server runs on a free scratch port (never 8501) with a temp SQLite database and a temp library folder, so
the tests never touch library/satyasetu.db or a running dev server. Its shared PDF folder (RAW_PDF_DIR) is a temp
copy holding only the two sample PDFs, and each account's personal PDFs go to a temp USER_PDF_DIR, so a test that
adds or deletes a document never touches data/raw_pdfs or data/user_pdfs (or any personal PDF kept there). Every chat model is the offline fake
(src/e2e_fake.py) and the API keys are dummies, so asking a question costs nothing; Redis and the Supabase object
store are switched off so nothing leaves this machine except the page's own requests. Screenshots go to a temp folder that is deleted with the rest after the run unless
E2E_KEEP_ARTIFACTS=1 is set (then its path is printed).

    pytest tests/e2e                    # headless Chromium
    pytest tests/e2e --headed           # watch it
"""

from __future__ import annotations

import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Dict, Iterator, List

import pytest

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DEV_PORT = 8501
BOOT_TIMEOUT_S = 180

# The only PDFs the test server's knowledge base starts with (copied into its temp PDF folder).
SAMPLE_PDFS = ("HR_Compliance_Policy.pdf", "FinTech_Security_SOP.pdf")


def _sample_pdf_dir(e2e_tmp: Path, env: Dict[str, str]) -> Path:
    """A temp PDF folder with copies of the sample PDFs (generated first on a fresh clone, as the app would)."""
    source = ROOT / "data" / "raw_pdfs"
    if not all((source / name).exists() for name in SAMPLE_PDFS):
        subprocess.run([sys.executable, "scripts/generate_sample_data.py"], cwd=ROOT, env=env, check=True,
                       capture_output=True, timeout=120)
    target = e2e_tmp / "raw_pdfs"
    target.mkdir(exist_ok=True)
    for name in SAMPLE_PDFS:
        shutil.copy2(source / name, target / name)
    return target


# Switched off for the test server: set to "" so load_dotenv(override=False) cannot fill them from .env.
DISABLED_ENV = ("REDIS_URL", "SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_SERVICE_KEY", "SUPABASE_ANON_KEY",
                "QDRANT_URL", "QDRANT_API_KEY",
                # Optional free LLM providers and the Cohere reranker: never called from a test run.
                "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "OPENROUTER_API_KEY", "SAMBANOVA_API_KEY",
                "COHERE_API_KEY")


def pytest_configure(config) -> None:
    # pytest-playwright's own base_url fixture triggers this pytest 9 deprecation; it is not ours to fix.
    config.addinivalue_line("filterwarnings",
                            "ignore:Session-scoped fixtures defined as instance methods:pytest.PytestRemovedIn10Warning")


def _free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port != DEV_PORT:
            return port


def _wait_healthy(base_url: str, proc: subprocess.Popen, log: Path) -> None:
    deadline = time.time() + BOOT_TIMEOUT_S
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Streamlit exited early (code {proc.returncode}):\n{log.read_text(errors='replace')[-3000:]}")
        try:
            with urllib.request.urlopen(f"{base_url}/_stcore/health", timeout=2) as r:
                if r.read().decode().strip() == "ok":
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Streamlit did not become healthy in {BOOT_TIMEOUT_S}s:\n{log.read_text(errors='replace')[-3000:]}")


@pytest.fixture(scope="session")
def e2e_tmp() -> Iterator[Path]:
    tmp = Path(tempfile.mkdtemp(prefix="satyasetu_e2e_"))
    yield tmp
    if os.getenv("E2E_KEEP_ARTIFACTS") == "1":
        print(f"\nE2E artifacts kept in {tmp}")
    else:
        for _ in range(20):  # Windows frees the server's file handles a moment after it exits
            shutil.rmtree(tmp, ignore_errors=True)
            if not tmp.exists():
                break
            time.sleep(0.5)
        else:
            print(f"\nCould not delete the E2E temp folder {tmp}; remove it by hand.")


@pytest.fixture(scope="session")
def e2e_account() -> Dict[str, str]:
    return {"username": f"e2e_{secrets.token_hex(3)}", "password": f"E2e-{secrets.token_urlsafe(12)}9a"}


@pytest.fixture(scope="session")
def e2e_member() -> Dict[str, str]:
    """A second, ordinary (non-admin) account: its personal Knowledge Base must never show the admin's documents."""
    return {"username": f"e2e_m_{secrets.token_hex(3)}", "password": f"E2e-{secrets.token_urlsafe(12)}7b"}


@pytest.fixture(scope="session")
def app_server(e2e_tmp: Path, e2e_account: Dict[str, str], e2e_member: Dict[str, str]) -> Iterator[str]:
    """Start `streamlit run ui/app.py` on a scratch port against a temp database; yield its base URL."""
    library_dir = e2e_tmp / "library"
    library_dir.mkdir()
    env = dict(os.environ)
    env.update({
        "DATABASE_URL": f"sqlite:///{(e2e_tmp / 'e2e.db').as_posix()}",
        "SATYASETU_LIBRARY_DIR": str(library_dir),
        "E2E_USERNAME": e2e_account["username"],
        "E2E_PASSWORD": e2e_account["password"],
        "E2E_MEMBER_USERNAME": e2e_member["username"],
        "E2E_MEMBER_PASSWORD": e2e_member["password"],
        "PYTHONIOENCODING": "utf-8",
        **{name: "" for name in DISABLED_ENV},
        # Every chat model is the offline fake (src/e2e_fake.py; it also needs the temp DATABASE_URL above), and
        # the real keys are replaced, so a test can ask a question without any network call or quota.
        "SATYASETU_E2E_FAKE_LLM": "1",
        "GROQ_API_KEY": "e2e-fake-groq-key",
        "GOOGLE_API_KEY": "e2e-fake-google-key",
        "GEMINI_API_KEY": "",
        "HF_TOKEN": "",
        "RATE_LIMIT_PER_MINUTE": "60",  # the auto-scroll tests ask a dozen questions on one account in a minute
        # The ResumeGrill tests run as Guests: a grill plus several Grill Assistant messages within a minute, and
        # several Guest tests back to back on the shared "all guests" ceiling.
        "RATE_LIMIT_GUEST_PER_MINUTE": "60",
        "RATE_LIMIT_GUESTS_TOTAL_PER_MINUTE": "300",
        # Quota governor: a pool so large the whole suite stays GREEN, with no admin list (the seeded first account
        # is the admin, so it is Admin · Unlimited). tests/e2e/test_quota.py pins AMBER / RED per session with
        # ?e2e_pool=..., which only this offline E2E server honours.
        "QUOTA_DAILY_REQUESTS": "1000000", "QUOTA_DAILY_TOKENS": "0", "QUOTA_FORCE_MODE": "", "ADMIN_EMAILS": "",
        "QUOTA_MEMBER_DAILY": "100000,100000,0", "QUOTA_GUEST_DAILY": "100000,100000,0",
        "QUOTA_HEAVY_DAILY": "100000,100000,0",
        # The Knowledge plugin of a question searches an empty temp index, never the repo's qdrant_db/, and the
        # embedding models load from the local cache only (no Hugging Face Hub request).
        "QDRANT_PATH": str(e2e_tmp / "qdrant_db"),
        "BM25_PATH": str(e2e_tmp / "qdrant_db" / "bm25_index.pkl"),
        "HF_HUB_OFFLINE": "1",
        "TRANSFORMERS_OFFLINE": "1",
        # Forgot password: no real email is ever sent. With the offline fake on, src/auth/email_sender.py keeps each
        # message in memory and appends {"to", "code"} here (inside this temp folder only), so
        # tests/e2e/test_auth_otp.py can type the 6-digit code. Real SMTP / Resend settings are blanked.
        "SATYASETU_E2E_OUTBOX": str(e2e_tmp / "outbox.jsonl"),
        "SMTP_HOST": "", "SMTP_USER": "", "SMTP_PASS": "", "SMTP_FROM": "", "RESEND_API_KEY": "",
    })
    # Documents added or deleted by a test live in these temp folders only (tests/e2e/test_knowledge_base.py):
    # the shared sample PDFs, and each signed-in account's personal PDFs (USER_PDF_DIR/<user id>/).
    env["RAW_PDF_DIR"] = str(_sample_pdf_dir(e2e_tmp, env))
    env["USER_PDF_DIR"] = str(e2e_tmp / "user_pdfs")
    seeded = subprocess.run([sys.executable, str(HERE / "seed_db.py")], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert seeded.returncode == 0, f"seeding the temp DB failed:\n{seeded.stdout}\n{seeded.stderr}"
    env.pop("E2E_PASSWORD")
    env.pop("E2E_MEMBER_PASSWORD")

    port = _free_port()
    base_url = f"http://127.0.0.1:{port}"
    log = e2e_tmp / "streamlit.log"
    with log.open("w", encoding="utf-8") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", "ui/app.py", "--server.headless=true",
             "--server.address=127.0.0.1", f"--server.port={port}", "--server.fileWatcherType=none",
             "--browser.gatherUsageStats=false"],
            cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT)
        try:
            _wait_healthy(base_url, proc, log)
            yield base_url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()


@pytest.fixture(scope="session")
def e2e_outbox(e2e_tmp: Path) -> Path:
    """The offline E2E server's email outbox (one JSON line per Forgot password code; temp folder only)."""
    return e2e_tmp / "outbox.jsonl"


@pytest.fixture(scope="session")
def shots(e2e_tmp: Path) -> Path:
    """Folder for screenshots: inside the temp dir, never the repo."""
    path = e2e_tmp / "screenshots"
    path.mkdir(exist_ok=True)
    return path


@pytest.fixture
def console_errors(page) -> List[str]:
    """JS console errors and uncaught page errors seen by this test's page."""
    errors: List[str] = []
    page.on("console", lambda msg: errors.append(f"console: {msg.text}") if msg.type == "error" else None)
    page.on("pageerror", lambda exc: errors.append(f"pageerror: {exc}"))
    return errors


@pytest.fixture
def browser_context_args(browser_context_args):
    return {**browser_context_args, "viewport": {"width": 1366, "height": 768}}
