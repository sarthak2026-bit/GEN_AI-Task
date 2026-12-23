"""Playwright E2E fixtures: a throwaway SatyaSetu server for real-browser tests.

The server runs on a free scratch port (never 8501) with a temp SQLite database and a temp library folder, so
the tests never touch library/satyasetu.db or a running dev server. The app still reads .env for API keys
(read-only); Redis and the Supabase object store are switched off so nothing leaves this machine except the
page's own requests. Screenshots go to a temp folder that is deleted with the rest after the run unless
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

# Switched off for the test server: set to "" so load_dotenv(override=False) cannot fill them from .env.
DISABLED_ENV = ("REDIS_URL", "SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_SERVICE_KEY", "SUPABASE_ANON_KEY")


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
def app_server(e2e_tmp: Path, e2e_account: Dict[str, str]) -> Iterator[str]:
    """Start `streamlit run ui/app.py` on a scratch port against a temp database; yield its base URL."""
    library_dir = e2e_tmp / "library"
    library_dir.mkdir()
    env = dict(os.environ)
    env.update({
        "DATABASE_URL": f"sqlite:///{(e2e_tmp / 'e2e.db').as_posix()}",
        "SATYASETU_LIBRARY_DIR": str(library_dir),
        "E2E_USERNAME": e2e_account["username"],
        "E2E_PASSWORD": e2e_account["password"],
        "PYTHONIOENCODING": "utf-8",
        **{name: "" for name in DISABLED_ENV},
    })
    seeded = subprocess.run([sys.executable, str(HERE / "seed_db.py")], cwd=ROOT, env=env,
                            capture_output=True, text=True, encoding="utf-8", timeout=120)
    assert seeded.returncode == 0, f"seeding the temp DB failed:\n{seeded.stdout}\n{seeded.stderr}"
    env.pop("E2E_PASSWORD")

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
