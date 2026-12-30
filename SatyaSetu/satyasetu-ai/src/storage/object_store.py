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

Object keys: shared (sample / demo) PDFs are `pdfs/<file>`; a user's personal PDFs are `users/<user id>/<file>`,
restored only into that user's folder (`<USER_PDF_DIR>/<user id>/`), so two users' `notes.pdf` never collide.

Deleting a document (`src.ingestion.indexer.delete_document`) removes its stored copy too. If the bucket can't be
reached then, the name is kept as a *pending delete* in the app database (`app_meta`, which outlives a reboot):
`restore_missing` never brings a pending file back and retries the delete first; uploading the same file again
clears the mark.
"""

from __future__ import annotations

import base64
import json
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

PREFIX = "pdfs"  # shared objects: <bucket>/pdfs/<file name>
USER_PREFIX = "users"  # personal objects: <bucket>/users/<owner id>/<file name>
SHARED = "shared"
_OWNER_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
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


def _owner(owner: Optional[str]) -> str:
    owner = str(owner or SHARED)
    if not _OWNER_RE.match(owner) or owner.startswith("guest-"):
        raise ValueError("Not a valid knowledge-base owner.")
    return owner


def _prefix(owner: Optional[str] = None) -> str:
    owner = _owner(owner)
    return PREFIX if owner == SHARED else f"{USER_PREFIX}/{owner}"


def _object_path(name: str, owner: Optional[str] = None) -> str:
    name = Path(name).name  # never a path outside the prefix
    if not name or name in (".", ".."):
        raise ValueError("Empty file name.")
    return f"{_prefix(owner)}/{_object_name(name)}"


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


def upload_bytes(name: str, data: bytes, content_type: str = "application/pdf", owner: Optional[str] = None) -> str:
    ensure_bucket()
    path = _object_path(name, owner)
    response = _request("POST", f"object/{quote(settings()['bucket'])}/{quote(path)}",
                        headers={**_headers(content_type), "x-upsert": "true", "cache-control": "3600"}, data=data)
    if response.status_code not in (200, 201):
        raise _fail(response, f"upload of {Path(name).name}")
    return path


def download_bytes(name: str, owner: Optional[str] = None) -> bytes:
    response = _request("GET", f"object/{quote(settings()['bucket'])}/{quote(_object_path(name, owner))}",
                        headers=_headers())
    if response.status_code != 200:
        raise _fail(response, f"download of {Path(name).name}")
    return response.content


def _list(prefix: str) -> List[dict]:
    ensure_bucket()
    items_all: List[dict] = []
    offset = 0
    while True:
        response = _request("POST", f"object/list/{quote(settings()['bucket'])}", headers=_headers("application/json"),
                            json={"prefix": prefix, "limit": 1000, "offset": offset,
                                  "sortBy": {"column": "name", "order": "asc"}})
        if response.status_code != 200:
            raise _fail(response, "listing")
        items = response.json() or []
        items_all.extend(items)
        if len(items) < 1000:
            return items_all
        offset += 1000


def list_files(owner: Optional[str] = None) -> Dict[str, int]:
    """{file name: size in bytes} of one owner's stored PDFs (default: the shared ones; {} without a bucket)."""
    if not configured():
        return {}
    out: Dict[str, int] = {}
    for item in _list(_prefix(owner)):
        if item.get("id") is None:  # a folder placeholder
            continue
        out[_file_name(item["name"])] = int((item.get("metadata") or {}).get("size") or 0)
    return out


def list_owners() -> List[str]:
    """Owner ids that have personal PDFs in the bucket (the folders under users/)."""
    if not configured():
        return []
    return sorted(item["name"] for item in _list(USER_PREFIX)
                  if item.get("id") is None and _OWNER_RE.match(str(item.get("name") or "")))


def delete_files(names: Iterable[str], owner: Optional[str] = None) -> int:
    paths = [_object_path(n, owner) for n in names]
    if not paths or not configured():
        return 0
    response = _request("DELETE", f"object/{quote(settings()['bucket'])}", headers=_headers("application/json"),
                        json={"prefixes": paths})
    if response.status_code != 200:
        raise _fail(response, "delete")
    return len(response.json() or [])


# --- pending deletes (no ghost restores) -----------------------------------------------------------------
PENDING_KEY = "kb_pending_storage_deletes"


def _read_pending() -> Dict[str, float]:
    from src import db

    with db.db_conn() as conn:
        raw = db.get_meta(conn, PENDING_KEY)
    data = json.loads(raw) if raw else {}
    return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}


def _write_pending(pending: Dict[str, float]) -> None:
    from src import db

    with db.db_conn() as conn:
        db.set_meta(conn, PENDING_KEY, json.dumps(pending, ensure_ascii=False))


def _pending_key(name: str, owner: Optional[str]) -> str:
    return f"{_owner(owner)}/{Path(name).name}"


def _split_key(key: str) -> tuple:
    owner, _, name = key.partition("/")
    return (owner, name) if name else (SHARED, owner)  # a bare name = shared


def pending_deletes(owner: Optional[str] = None) -> List[str]:
    """File names of one owner's deleted documents whose stored copy could not be removed yet (default: shared).
    Never raises ([] if the database is down)."""
    owner = _owner(owner)
    try:
        return sorted(name for o, name in map(_split_key, _read_pending()) if o == owner)
    except Exception as exc:  # noqa: BLE001 - a missing mark must never break a restore or an upload
        log.warning("Could not read pending document deletes: %s", type(exc).__name__)
        return []


def mark_pending_delete(names: Iterable[str], owner: Optional[str] = None) -> bool:
    """Remember deleted documents whose stored copy is still in the bucket. Returns False if it could not."""
    keys = [_pending_key(n, owner) for n in names if Path(n).name]
    if not keys:
        return True
    try:
        pending = _read_pending()
        pending.update({k: time.time() for k in keys})
        _write_pending(pending)
        return True
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not record pending document deletes: %s", type(exc).__name__)
        return False


def clear_pending(names: Iterable[str], owner: Optional[str] = None) -> None:
    """The documents were deleted from the bucket, or uploaded again on purpose: stop treating them as deleted."""
    keys = {_pending_key(n, owner) for n in names}
    try:
        pending = _read_pending()
        normalised = {"/".join(_split_key(k)): k for k in pending}
        drop = {normalised[k] for k in keys if k in normalised}
        if drop:
            _write_pending({k: v for k, v in pending.items() if k not in drop})
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not clear pending document deletes: %s", type(exc).__name__)


def retry_pending_deletes() -> Dict[str, object]:
    """Try again to remove the stored copies of deleted documents (every owner). Never raises."""
    report: Dict[str, object] = {"deleted": [], "error": None}
    if not configured():
        return report
    try:
        keys = list(_read_pending())
    except Exception as exc:  # noqa: BLE001
        report["error"] = type(exc).__name__
        return report
    by_owner: Dict[str, List[str]] = {}
    for owner, name in map(_split_key, keys):
        by_owner.setdefault(owner, []).append(name)
    for owner, names in by_owner.items():
        try:
            delete_files(names, owner)
        except (StorageError, ValueError, OSError) as exc:
            report["error"] = str(exc)
            continue
        clear_pending(names, owner)
        report["deleted"].extend(f"{owner}/{n}" for n in names)
    if report["deleted"]:
        log.info("Removed %d deleted document(s) from %s", len(report["deleted"]), describe())
    return report


# --- local-folder workflows used by the app --------------------------------------------------------------

def upload_files(paths: Iterable[Path], owner: Optional[str] = None) -> Dict[str, object]:
    """Copy local PDFs to the bucket (skips files already stored with the same size). Never raises.

    One file that fails does not stop the others; `error` names every file that could not be stored."""
    report: Dict[str, object] = {"stored": [], "skipped": [], "failed": [], "error": None}
    if not configured():
        return report
    try:
        remote = list_files(owner)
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
            upload_bytes(path.name, path.read_bytes(), owner=owner)
            report["stored"].append(path.name)
        except (StorageError, ValueError, OSError) as exc:
            report["failed"].append(path.name)
            problems.append(f"{path.name}: {exc}")
    if problems:
        report["error"] = "; ".join(problems)[:600]
        log.warning("Could not copy %d document(s) to object storage: %s", len(problems), report["error"])
    if report["stored"] or report["skipped"]:
        clear_pending([*report["stored"], *report["skipped"]], owner)  # added again on purpose: no longer deleted
    return report


def restore_missing(folder: Path, owner: Optional[str] = None) -> Dict[str, object]:
    """Download one owner's stored PDFs that the local folder lacks (a fresh container after a reboot). Never
    raises. Default owner: the shared documents."""
    report: Dict[str, object] = {"restored": [], "error": None}
    if not configured():
        return report
    folder = Path(folder)
    # The start-up restore thread and a first-run index_directory may both call this: one at a time, so a file is
    # never written by two threads (the second call then finds everything present and downloads nothing).
    with _restore_lock:
        _restore_into(folder, report, _owner(owner))
    if report["restored"]:
        log.info("Restored %d document(s) from %s", len(report["restored"]), describe())
    return report


def restore_all(shared_folder: Path, users_root: Path) -> Dict[str, object]:
    """Restore the shared PDFs into `shared_folder` and every user's personal PDFs into `users_root/<owner>/`
    (each file only into its own owner's folder). Never raises."""
    report = restore_missing(shared_folder)
    restored = list(report.get("restored") or [])
    errors = [report["error"]] if report.get("error") else []
    if configured():
        try:
            owners = list_owners()
        except (StorageError, ValueError, OSError) as exc:
            owners, errors = [], errors + [str(exc)]
        for owner in owners:
            part = restore_missing(Path(users_root) / owner, owner)
            restored += [f"{owner}/{n}" for n in part.get("restored") or []]
            if part.get("error"):
                errors.append(str(part["error"]))
    return {"restored": restored, "error": "; ".join(errors)[:600] or None}


_restore_lock = threading.Lock()


def _restore_into(folder: Path, report: Dict[str, object], owner: str = SHARED) -> None:
    """Only files that are MISSING here are downloaded: a local file, even with another size, may be a newer
    upload whose copy to the bucket has not happened yet, so it is never overwritten with the stored one."""
    # Deleted documents whose stored copy is (or was, until the retry below) still in the bucket: never restored.
    deleted = set(pending_deletes(owner))
    if deleted:
        retry_pending_deletes()  # a delete that failed while the bucket was down: finish it now
    try:
        stored = list_files(owner)
    except (StorageError, ValueError, OSError) as exc:
        report["error"] = str(exc)
        log.warning("Could not restore documents from object storage: %s", exc)
        return
    problems: List[str] = []
    for name in stored:
        target = folder / Path(name).name
        if target.exists() or target.name in deleted:
            continue
        tmp = target.with_suffix(target.suffix + ".part")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            tmp.write_bytes(download_bytes(name, owner))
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
        out["files"] = len(list_files())  # shared documents (personal ones are not counted here)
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
                      "upload_files", "restore_missing", "status", "StorageError", "ensure_bucket", "pending_deletes",
                      "mark_pending_delete", "clear_pending", "retry_pending_deletes", "list_owners", "restore_all"]
