"""Library: everything a user creates, persisted as JSON on local disk.

    library/users.json                       accounts (see accounts.py)
    library/users/<user_id>/threads/<id>.json  sessions: questions, answers, sources, agent steps
    library/users/<user_id>/spaces.json        projects: instructions + document scope
    library/users/<user_id>/teammates.json     teammates: custom assistants (persona, tools, model)
    library/users/<user_id>/automations.json   scheduled prompts
    library/users/<user_id>/artifacts/<id>.json saved reports and notes
    library/users/<user_id>/usage.jsonl        one line per question (tokens, latency, mode)

Plain JSON keeps the project free of extra services. The folder is git-ignored;
set SATYASETU_LIBRARY_DIR to keep it elsewhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent

Thread = Dict[str, Any]
Space = Dict[str, Any]
Record = Dict[str, Any]

_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")
_write_lock = threading.RLock()


def library_dir() -> Path:
    return Path(os.getenv("SATYASETU_LIBRARY_DIR") or ROOT / "library")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def check_id(value: str) -> str:
    if not _ID_RE.match(value or ""):
        raise ValueError(f"Invalid id: {value!r}")
    return value


def write_json(path: Path, data: Any) -> None:
    """Atomic write: a crash mid-save never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _write_lock:
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, ensure_ascii=False, indent=1, default=str)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return default


def thread_title(thread: Thread) -> str:
    if thread.get("title"):
        return thread["title"]
    first = next((m["content"] for m in thread.get("messages", []) if m.get("role") == "user"), "")
    return str(first)[:80] or "Untitled session"


def _with_result(thread: Thread) -> Thread:
    """Give every answer the `result` dict the pages read. Automation runs saved before it was added lack it."""
    for m in thread.get("messages") or []:
        if m.get("role") == "assistant" and not isinstance(m.get("result"), dict):
            m["result"] = {"question": "", "documents": m.get("documents") or [], "citations": [],
                           "mode": m.get("kind") or "assistant", "model": None}
    return thread


def new_thread(thread_id: Optional[str] = None, space_id: Optional[str] = None,
               teammate_id: Optional[str] = None) -> Thread:
    stamp = now()
    return {"id": thread_id or new_id(), "title": "", "space_id": space_id, "teammate_id": teammate_id,
            "created": stamp, "updated": stamp, "messages": []}


def all_user_ids() -> List[str]:
    folder = library_dir() / "users"
    return [p.name for p in folder.iterdir() if p.is_dir() and _ID_RE.match(p.name)] if folder.exists() else []


class _Collection:
    """A list of records stored in one JSON file."""

    def __init__(self, path: Path):
        self.path = path

    def all(self) -> List[Record]:
        data = read_json(self.path, [])
        return [r for r in data if isinstance(r, dict) and r.get("id")] if isinstance(data, list) else []

    def get(self, record_id: Optional[str]) -> Optional[Record]:
        return next((r for r in self.all() if r["id"] == record_id), None) if record_id else None

    def save(self, record: Record) -> Record:
        record = dict(record)
        record.setdefault("id", new_id())
        record.setdefault("created", now())
        record["updated"] = now()
        with _write_lock:
            records = [r for r in self.all() if r["id"] != record["id"]] + [record]
            write_json(self.path, records)
        return record

    def delete(self, record_id: str) -> None:
        with _write_lock:
            write_json(self.path, [r for r in self.all() if r["id"] != record_id])


class UserLibrary:
    """One user's sessions, projects, teammates, automations, artifacts and usage."""

    def __init__(self, user_id: str):
        self.user_id = check_id(user_id)
        self.base = library_dir() / "users" / user_id
        self.projects = _Collection(self.base / "spaces.json")
        self.teammates = _Collection(self.base / "teammates.json")
        self.automations = _Collection(self.base / "automations.json")

    # --- sessions -------------------------------------------------------------
    def _thread_path(self, thread_id: str) -> Path:
        return self.base / "threads" / f"{check_id(thread_id)}.json"

    def list_threads(self) -> List[Thread]:
        """Saved sessions, oldest update first (dict insertion order puts the newest last)."""
        folder = self.base / "threads"
        if not folder.exists():
            return []
        threads = [_with_result(t) for p in folder.glob("*.json")
                   if isinstance(t := read_json(p, None), dict) and t.get("id")]
        return sorted(threads, key=lambda t: t.get("updated", ""))

    def save_thread(self, thread: Thread) -> None:
        if not thread.get("messages"):
            return  # empty sessions are never written
        thread["updated"] = now()
        thread["title"] = thread_title(thread)
        write_json(self._thread_path(thread["id"]), thread)

    def delete_thread(self, thread_id: str) -> None:
        self._thread_path(thread_id).unlink(missing_ok=True)

    # --- projects -------------------------------------------------------------
    def save_project(self, project: Space) -> Space:
        project = dict(project)
        project["name"] = str(project.get("name", "")).strip()[:60] or "Untitled project"
        project["description"] = str(project.get("description", "")).strip()[:200]
        project["instructions"] = str(project.get("instructions", "")).strip()[:2000]
        project["sources"] = sorted({str(s) for s in project.get("sources") or []})
        return self.projects.save(project)

    def delete_project(self, project_id: str) -> None:
        """Delete a project. Its sessions are kept and move to 'No project'."""
        self.projects.delete(project_id)
        for thread in self.list_threads():
            if thread.get("space_id") == project_id:
                thread["space_id"] = None
                write_json(self._thread_path(thread["id"]), thread)

    # --- teammates ------------------------------------------------------------
    def save_teammate(self, mate: Record) -> Record:
        mate = dict(mate)
        mate["name"] = str(mate.get("name", "")).strip()[:40] or "Teammate"
        mate["description"] = str(mate.get("description", "")).strip()[:160]
        mate["instructions"] = str(mate.get("instructions", "")).strip()[:4000]
        mate["starters"] = [str(s).strip()[:120] for s in mate.get("starters") or [] if str(s).strip()][:4]
        mate.setdefault("icon", ":material/smart_toy:")
        mate.setdefault("plugins", {"web": False, "knowledge": True})
        return self.teammates.save(mate)

    # --- automations ----------------------------------------------------------
    def save_automation(self, automation: Record) -> Record:
        automation = dict(automation)
        automation["name"] = str(automation.get("name", "")).strip()[:60] or "Automation"
        automation["prompt"] = str(automation.get("prompt", "")).strip()[:2000]
        automation.setdefault("runs", [])
        automation["runs"] = automation["runs"][-20:]
        return self.automations.save(automation)

    # --- artifacts ------------------------------------------------------------
    def _artifact_path(self, artifact_id: str) -> Path:
        return self.base / "artifacts" / f"{check_id(artifact_id)}.json"

    def list_artifacts(self) -> List[Record]:
        folder = self.base / "artifacts"
        if not folder.exists():
            return []
        items = [a for p in folder.glob("*.json") if isinstance(a := read_json(p, None), dict) and a.get("id")]
        return sorted(items, key=lambda a: a.get("updated", ""), reverse=True)

    def get_artifact(self, artifact_id: str) -> Optional[Record]:
        found = read_json(self._artifact_path(artifact_id), None)
        return found if isinstance(found, dict) else None

    def save_artifact(self, artifact: Record) -> Record:
        artifact = dict(artifact)
        artifact.setdefault("id", new_id())
        artifact.setdefault("created", now())
        artifact["updated"] = now()
        artifact["title"] = str(artifact.get("title", "")).strip()[:120] or "Untitled artifact"
        write_json(self._artifact_path(artifact["id"]), artifact)
        return artifact

    def delete_artifact(self, artifact_id: str) -> None:
        self._artifact_path(artifact_id).unlink(missing_ok=True)

    # --- usage ----------------------------------------------------------------
    def log_usage(self, record: Record) -> None:
        self.base.mkdir(parents=True, exist_ok=True)
        with _write_lock, open(self.base / "usage.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"time": now(), **record}, default=str) + "\n")

    def usage(self) -> List[Record]:
        path = self.base / "usage.jsonl"
        if not path.exists():
            return []
        rows = []
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return rows

    # --- avatar ---------------------------------------------------------------
    @property
    def avatar_path(self) -> Path:
        return self.base / "avatar.png"

    def erase(self) -> None:
        shutil.rmtree(self.base, ignore_errors=True)


class _MemoryCollection(_Collection):
    """Same as _Collection, but the records live in a list in memory."""

    def __init__(self, records: List[Record]):
        self.path = None
        self._records = records

    def all(self) -> List[Record]:
        return [dict(r) for r in self._records]

    def save(self, record: Record) -> Record:
        record = dict(record)
        record.setdefault("id", new_id())
        record.setdefault("created", now())
        record["updated"] = now()
        self._records[:] = [r for r in self._records if r["id"] != record["id"]] + [record]
        return dict(record)

    def delete(self, record_id: str) -> None:
        self._records[:] = [r for r in self._records if r["id"] != record_id]


class GuestLibrary(UserLibrary):
    """A guest's library: the same API as UserLibrary, kept only in `store` (the guest's session state).

    Nothing is written to disk, so a guest never creates files, never shows up in `all_user_ids()` (the
    scheduler and the admin members list) and cannot reach a registered user's folder.
    """

    def __init__(self, store: Dict[str, Any]):
        self.user_id = None
        self.base = None  # no folder on disk
        self._store = store
        for name in ("threads", "artifacts"):
            store.setdefault(name, {})
        for name in ("projects", "teammates", "automations", "usage"):
            store.setdefault(name, [])
        self.projects = _MemoryCollection(store["projects"])
        self.teammates = _MemoryCollection(store["teammates"])
        self.automations = _MemoryCollection(store["automations"])

    def _thread_path(self, thread_id: str) -> Path:
        raise RuntimeError("Guest sessions are not stored on disk.")

    _artifact_path = _thread_path

    def list_threads(self) -> List[Thread]:
        return sorted((_with_result(json.loads(json.dumps(t))) for t in self._store["threads"].values()),
                      key=lambda t: t.get("updated", ""))

    def save_thread(self, thread: Thread) -> None:
        if not thread.get("messages"):
            return
        thread["updated"] = now()
        thread["title"] = thread_title(thread)
        self._store["threads"][check_id(thread["id"])] = json.loads(json.dumps(thread, default=str))

    def delete_thread(self, thread_id: str) -> None:
        self._store["threads"].pop(thread_id, None)

    def delete_project(self, project_id: str) -> None:
        self.projects.delete(project_id)
        for thread in self._store["threads"].values():
            if thread.get("space_id") == project_id:
                thread["space_id"] = None

    def list_artifacts(self) -> List[Record]:
        return sorted((dict(a) for a in self._store["artifacts"].values()),
                      key=lambda a: a.get("updated", ""), reverse=True)

    def get_artifact(self, artifact_id: str) -> Optional[Record]:
        found = self._store["artifacts"].get(artifact_id)
        return dict(found) if found else None

    def save_artifact(self, artifact: Record) -> Record:
        artifact = dict(artifact)
        artifact.setdefault("id", new_id())
        artifact.setdefault("created", now())
        artifact["updated"] = now()
        artifact["title"] = str(artifact.get("title", "")).strip()[:120] or "Untitled artifact"
        self._store["artifacts"][check_id(artifact["id"])] = artifact
        return dict(artifact)

    def delete_artifact(self, artifact_id: str) -> None:
        self._store["artifacts"].pop(artifact_id, None)

    def log_usage(self, record: Record) -> None:
        self._store["usage"].append(json.loads(json.dumps({"time": now(), **record}, default=str)))

    def usage(self) -> List[Record]:
        return [dict(r) for r in self._store["usage"]]

    @property
    def avatar_path(self) -> Path:
        raise RuntimeError("Guests have no profile photo.")

    def erase(self) -> None:
        self._store.clear()


def migrate_legacy(user_id: str) -> None:
    """Move sessions and projects saved before accounts existed into the first account."""
    old_threads, old_spaces = library_dir() / "threads", library_dir() / "spaces.json"
    lib = UserLibrary(user_id)
    if old_threads.exists():
        (lib.base / "threads").mkdir(parents=True, exist_ok=True)
        for path in old_threads.glob("*.json"):
            shutil.move(str(path), lib.base / "threads" / path.name)
        shutil.rmtree(old_threads, ignore_errors=True)
    if old_spaces.exists():
        lib.base.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_spaces), lib.base / "spaces.json")
