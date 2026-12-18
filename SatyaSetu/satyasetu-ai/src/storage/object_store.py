"""Knowledge-base PDFs in a Supabase Storage bucket, so uploads survive Streamlit Cloud reboots.

Configured by (Streamlit secrets or environment):

    SUPABASE_URL          https://<project-ref>.supabase.co
    SUPABASE_SERVICE_KEY  the project's secret / service_role key (server-side only; never ship it to a browser)
                          (SUPABASE_KEY or SUPABASE_ANON_KEY also work if your bucket policies allow it)
    SUPABASE_BUCKET       bucket name, default "satyasetu-docs" (created private on first use when the key may)

Without them every function works on the local folder only (`data/raw_pdfs`), exactly as before.

The local folder stays the working copy: the indexer reads PDFs from it. This module copies new PDFs up
(`upload_files`) and restores the ones a fresh container is missing (`restore_missing`). It talks to the
Storage REST API with `requests`, so no extra SDK is needed.
"""

from __future__ import annotations

import base64
import logging
import os
import re
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import quote

import requests

log = logging.getLogger("satyasetu.storage")

PREFIX = "pdfs"  # objects are stored as <bucket>/pdfs/<file name>
TIMEOUT = 30
DEFAULT_BUCKET = "satyasetu-docs"


class StorageError(RuntimeError):
    """The bucket could not be reached or refused the request (message never contains the key)."""


def _secret(name: str) -> str:
    value = ""
    try:
        import streamlit as st

        value = str(st.secrets.get(name) or "")
    except Exception:  # no secrets file / not running under Streamlit
        value = ""
    return (value or os.getenv(name) or "").strip()


def settings() -> Dict[str, str]:
    key = _secret("SUPABASE_SERVICE_KEY") or _secret("SUPABASE_KEY") or _secret("SUPABASE_ANON_KEY")
    return {"url": _secret("SUPABASE_URL").rstrip("/"), "key": key,
            "bucket": _secret("SUPABASE_BUCKET") or DEFAULT_BUCKET}


def configured() -> bool:
    s = settings()
    return bool(s["url"].startswith("https://") or s["url"].startswith("http://")) and bool(s["key"])


def describe() -> str:
    if not configured():
        return "local folder only"
    s = settings()
    host = s["url"].split("://", 1)[-1].split("/", 1)[0]
    return f"Supabase Storage bucket '{s['bucket']}' on {host}"


def _headers(content_type: Optional[str] = None) -> Dict[str, str]:
    key = settings()["key"]
    headers = {"apikey": key}
    if key.startswith("eyJ"):  # legacy JWT keys also go in Authorization; new sb_secret_ keys only in apikey
        headers["Authorization"] = f"Bearer {key}"
    if content_type:
        headers["Content-Type"] = content_type
    return headers


def _clean(message: str) -> str:
    key = settings()["key"]
    return (message.replace(key, "****") if key else message)[:300]


_session_lock = threading.Lock()
_session: Optional[requests.Session] = None
_bucket_ready: set = set()


def _http() -> requests.Session:
    global _session
    with _session_lock:
        if _session is None:
            _session = requests.Session()
        return _session


def _request(method: str, path: str, *, retry: bool = True, **kwargs) -> requests.Response:
    """One Storage API call; retried once on a network error or a 5xx (pooler/edge hiccups)."""
    url = f"{settings()['url']}/storage/v1/{path}"
    for attempt in (0, 1):
        try:
            response = _http().request(method, url, timeout=TIMEOUT, **kwargs)
        except requests.RequestException as exc:
            if attempt or not retry:
                raise StorageError(f"Supabase Storage unreachable: {_clean(type(exc).__name__ + ': ' + str(exc))}") from exc
            time.sleep(0.5)
            continue
        if response.status_code >= 500 and not attempt and retry:
            time.sleep(0.5)
            continue
        return response
    raise StorageError("Supabase Storage unreachable.")  # pragma: no cover


def _fail(response: requests.Response, action: str) -> StorageError:
    return StorageError(f"Supabase Storage {action} failed (HTTP {response.status_code}): {_clean(response.text)}")


_SAFE_NAME = re.compile(r"^[A-Za-z0-9 ._()\-]+$")
_ENCODED = "b64-"  # object names that carry a base64url-encoded original file name


def _object_name(name: str) -> str:
    """Supabase object keys allow only a small ASCII set: other names (Hindi, accents, '#', '%'...) are stored
    base64url-encoded and decoded back by `list_files`, so the restored file keeps its exact name."""
    if _SAFE_NAME.match(name) and not name.startswith(_ENCODED):
        return name
    return _ENCODED + base64.urlsafe_b64encode(name.encode("utf-8")).decode("ascii").rstrip("=")


def _file_name(obj: str) -> str:
    if obj.startswith(_ENCODED):
        raw = obj[len(_ENCODED):]
        try:
            return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return obj
    return obj


def _object_path(name: str) -> str:
    name = Path(name).name  # never a path outside the prefix
    if not name or name in (".", ".."):
        raise ValueError("Empty file name.")
    return f"{PREFIX}/{_object_name(name)}"


def ensure_bucket() -> None:
    """Create the private bucket if it does not exist (needs the secret/service key)."""
    bucket = settings()["bucket"]
    if bucket in _bucket_ready:
        return
    got = _request("GET", f"bucket/{quote(bucket)}", headers=_headers())
    if got.status_code == 200:
        _bucket_ready.add(bucket)
        return
    made = _request("POST", "bucket", headers=_headers("application/json"),
                    json={"id": bucket, "name": bucket, "public": False})
    if made.status_code in (200, 201) or "already exists" in made.text.lower():
        _bucket_ready.add(bucket)
        return
    raise _fail(made, f"creating bucket '{bucket}'")


def upload_bytes(name: str, data: bytes, content_type: str = "application/pdf") -> str:
    ensure_bucket()
    path = _object_path(name)
    response = _request("POST", f"object/{quote(settings()['bucket'])}/{quote(path)}",
                        headers={**_headers(content_type), "x-upsert": "true", "cache-control": "3600"}, data=data)
    if response.status_code not in (200, 201):
        raise _fail(response, f"upload of {Path(name).name}")
    return path


def download_bytes(name: str) -> bytes:
    response = _request("GET", f"object/{quote(settings()['bucket'])}/{quote(_object_path(name))}", headers=_headers())
    if response.status_code != 200:
        raise _fail(response, f"download of {Path(name).name}")
    return response.content


def list_files() -> Dict[str, int]:
    """{file name: size in bytes} of the stored PDFs ({} without a bucket)."""
    if not configured():
        return {}
    ensure_bucket()
    out: Dict[str, int] = {}
    offset = 0
    while True:
        response = _request("POST", f"object/list/{quote(settings()['bucket'])}", headers=_headers("application/json"),
                            json={"prefix": PREFIX, "limit": 1000, "offset": offset,
                                  "sortBy": {"column": "name", "order": "asc"}})
        if response.status_code != 200:
            raise _fail(response, "listing")
        items = response.json() or []
        for item in items:
            if item.get("id") is None:  # a folder placeholder
                continue
            out[_file_name(item["name"])] = int((item.get("metadata") or {}).get("size") or 0)
        if len(items) < 1000:
            return out
        offset += 1000


def delete_files(names: Iterable[str]) -> int:
    paths = [_object_path(n) for n in names]
    if not paths or not configured():
        return 0
    response = _request("DELETE", f"object/{quote(settings()['bucket'])}", headers=_headers("application/json"),
                        json={"prefixes": paths})
    if response.status_code != 200:
        raise _fail(response, "delete")
    return len(response.json() or [])


# --- local-folder workflows used by the app --------------------------------------------------------------

def upload_files(paths: Iterable[Path]) -> Dict[str, object]:
    """Copy local PDFs to the bucket (skips files already stored with the same size). Never raises.

    One file that fails does not stop the others; `error` names every file that could not be stored."""
    report: Dict[str, object] = {"stored": [], "skipped": [], "failed": [], "error": None}
    if not configured():
        return report
    try:
        remote = list_files()
    except (StorageError, ValueError, OSError) as exc:
        report["error"] = str(exc)
        log.warning("Could not copy documents to object storage: %s", exc)
        return report
    problems: List[str] = []
    for path in paths:
        path = Path(path)
        try:
            if not path.is_file():
                continue
            if remote.get(path.name) == path.stat().st_size:
                report["skipped"].append(path.name)
                continue
            upload_bytes(path.name, path.read_bytes())
            report["stored"].append(path.name)
        except (StorageError, ValueError, OSError) as exc:
            report["failed"].append(path.name)
            problems.append(f"{path.name}: {exc}")
    if problems:
        report["error"] = "; ".join(problems)[:600]
        log.warning("Could not copy %d document(s) to object storage: %s", len(problems), report["error"])
    return report


def restore_missing(folder: Path) -> Dict[str, object]:
    """Download stored PDFs that the local folder lacks (a fresh container after a reboot). Never raises."""
    report: Dict[str, object] = {"restored": [], "error": None}
    if not configured():
        return report
    folder = Path(folder)
    # The start-up restore thread and a first-run index_directory may both call this: one at a time, so a file is
    # never written by two threads (the second call then finds everything present and downloads nothing).
    with _restore_lock:
        _restore_into(folder, report)
    if report["restored"]:
        log.info("Restored %d document(s) from %s", len(report["restored"]), describe())
    return report


_restore_lock = threading.Lock()


def _restore_into(folder: Path, report: Dict[str, object]) -> None:
    """Only files that are MISSING here are downloaded: a local file, even with another size, may be a newer
    upload whose copy to the bucket has not happened yet, so it is never overwritten with the stored one."""
    try:
        stored = list_files()
    except (StorageError, ValueError, OSError) as exc:
        report["error"] = str(exc)
        log.warning("Could not restore documents from object storage: %s", exc)
        return
    problems: List[str] = []
    for name in stored:
        target = folder / Path(name).name
        if target.exists():
            continue
        tmp = target.with_suffix(target.suffix + ".part")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(download_bytes(name))
            tmp.replace(target)
            report["restored"].append(target.name)
        except (StorageError, ValueError, OSError) as exc:
            problems.append(f"{target.name}: {exc}")
            tmp.unlink(missing_ok=True)
    if problems:
        report["error"] = "; ".join(problems)[:600]
        log.warning("Could not restore %d document(s) from object storage: %s", len(problems), report["error"])


def status() -> Dict[str, object]:
    """For the Plugins/System pages: where documents live, and whether the bucket answers."""
    out: Dict[str, object] = {"configured": configured(), "target": describe(), "ok": None, "files": None,
                              "error": None}
    if not out["configured"]:
        return out
    try:
        out["files"] = len(list_files())
        out["ok"] = True
    except StorageError as exc:
        out["ok"], out["error"] = False, str(exc)
    return out


def _reset_for_tests() -> None:
    global _session
    with _session_lock:
        _session = None
    _bucket_ready.clear()


__all__: List[str] = ["configured", "describe", "upload_bytes", "download_bytes", "list_files", "delete_files",
                      "upload_files", "restore_missing", "status", "StorageError", "ensure_bucket"]
