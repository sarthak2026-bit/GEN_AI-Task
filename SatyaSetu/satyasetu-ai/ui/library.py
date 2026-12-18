"""Library: everything a user creates, stored in the app database (src/db.py).

    users            accounts (see accounts.py)
    chat_sessions    sessions (title, project, teammate) + chat_messages (questions, answers, sources, steps)
    projects         projects: instructions + document scope (+ project_members: the owner)
    teammates        custom assistants (persona, tools, model)
    automations      scheduled prompts
    artifacts        saved reports and notes
    usage_events     one row per question (tokens, latency, mode)

The database is Postgres when DATABASE_URL is set (e.g. Supabase, so nothing is lost when Streamlit Cloud
reboots), otherwise a local SQLite file in library/ (git-ignored; SATYASETU_LIBRARY_DIR moves it). Guests use
GuestLibrary, which keeps the same data in their browser session only.

Reads are cached in this process for a few seconds and every write here clears the writer's cache, so pages
don't open a database connection for each list they show.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # `src` lives at the repo root
    sys.path.insert(0, str(ROOT))

import logging  # noqa: E402

import sqlalchemy as sa  # noqa: E402

from src import db  # noqa: E402

Thread = Dict[str, Any]
Space = Dict[str, Any]
Record = Dict[str, Any]

log = logging.getLogger("satyasetu.library")
_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")
_write_lock = threading.RLock()
CACHE_SECONDS = 30.0  # changes made outside this process (another replica, SQL editor) show up within this


def library_dir() -> Path:
    return db.library_dir()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def check_id(value: str) -> str:
    if not _ID_RE.match(value or ""):
        raise ValueError(f"Invalid id: {value!r}")
    return value


def read_json(path: Path, default: Any) -> Any:
    """Read a JSON file (used for the one-time import of libraries saved before the database)."""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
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


# --- column values ---------------------------------------------------------------------------------------

def text(value: Any, limit: int) -> Optional[str]:
    """A string column value: no NUL bytes (Postgres rejects them), cut to the column size, None when empty."""
    if value is None:
        return None
    out = str(value).replace("\x00", "")[:limit]
    return out or None


def _int(value: Any) -> Optional[int]:
    try:
        return int(round(float(value))) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _bool(value: Any) -> Optional[bool]:
    return None if value is None else bool(value)


def _ref(value: Any) -> Optional[str]:
    """A link to another record (project, teammate): kept only when it is a valid id."""
    return value if isinstance(value, str) and _ID_RE.match(value) else None


# --- process cache ---------------------------------------------------------------------------------------

_cache: Dict[Tuple[str, str, str], Tuple[float, int, Any]] = {}
_stale: "OrderedDict[Tuple[str, str, str], Any]" = OrderedDict()  # last good copy, served only while the DB is down
STALE_MAX = 1000  # most recently used lists kept as stale copies (bounded memory with many users)
CACHE_MAX = 4000  # above this many entries, expired cache entries are pruned
_generation: Dict[Tuple[str, str], int] = {}
_cache_lock = threading.Lock()


def cached(owner: str, kind: str, loader: Callable[[], Any]) -> Any:
    """`loader()` result, reused for CACHE_SECONDS unless `owner`'s data changes. Callers get a private copy.

    A transient database error is retried once; if the database is still unreachable and this list was loaded
    before, the last good copy is returned (pages keep working while Supabase blips). Otherwise the error
    propagates to the UI's "connection lost" screen.
    """
    url = db.resolved_url()
    key = (url, owner, kind)
    with _cache_lock:
        gen = _generation.get((url, owner), 0)
        hit = _cache.get(key)
        if hit and hit[0] > time.monotonic() and hit[1] == gen:
            return copy.deepcopy(hit[2])
    try:
        value = db.retry_once(loader)
    except Exception as exc:
        with _cache_lock:
            stale = _stale.get(key, _MISSING)
        if stale is _MISSING or not db.is_transient(exc):
            raise
        log.warning("Database unreachable; showing the last loaded %s for %s.", kind, owner)
        return copy.deepcopy(stale)
    with _cache_lock:
        _stale[key] = value
        _stale.move_to_end(key)
        while len(_stale) > STALE_MAX:
            _stale.popitem(last=False)
        if _generation.get((url, owner), 0) == gen:  # nothing was written while loading
            _cache[key] = (time.monotonic() + CACHE_SECONDS, gen, value)
            if len(_cache) > CACHE_MAX:
                now = time.monotonic()
                for old in [k for k, v in _cache.items() if v[0] <= now]:
                    del _cache[old]
    return copy.deepcopy(value)


_MISSING = object()


def _write(work: Callable[[sa.Connection], Any]) -> None:
    """Run an idempotent write (upsert / delete) in one transaction; retried once on a transient database error."""
    def unit() -> None:
        with db.db_conn() as conn:
            work(conn)

    if db.is_postgres():
        # Postgres runs concurrent transactions itself: no process-wide lock, so one user's slow write (or a
        # retry during a database blip) never holds up everyone else's.
        db.retry_once(unit)
        return
    with _write_lock:  # SQLite: one writer at a time avoids "database is locked"
        db.retry_once(unit)


def invalidate(owner: str) -> None:
    url = db.resolved_url()
    with _cache_lock:
        _generation[(url, owner)] = _generation.get((url, owner), 0) + 1
        for key in [k for k in _cache if k[0] == url and k[1] == owner]:
            del _cache[key]


def generation(owner: str) -> int:
    with _cache_lock:
        return _generation.get((db.resolved_url(), owner), 0)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
        _stale.clear()
        _generation.clear()


def all_user_ids() -> List[str]:
    """Every registered account (the scheduler runs their automations)."""
    def load() -> List[str]:
        with db.db_conn() as conn:
            return list(conn.execute(sa.select(db.users.c.id).order_by(db.users.c.seq)).scalars())

    return cached("users", "ids", load)


def _owned_upsert(conn: sa.Connection, table: sa.Table, user_id: str, values: Dict[str, Any]) -> None:
    """Insert or update a record of this user. A record id that belongs to someone else is refused."""
    owner = conn.execute(sa.select(table.c.user_id).where(table.c.id == values["id"])).scalar_one_or_none()
    if owner is not None and owner != user_id:
        raise PermissionError("That record belongs to another account.")
    db.upsert(conn, table, {**values, "user_id": user_id})


class _Collection:
    """A user's records of one kind (projects, teammates, automations), oldest saved first."""

    def __init__(self, table: sa.Table, user_id: str):
        self.table = table
        self.user_id = user_id

    def all(self) -> List[Record]:
        def load() -> List[Record]:
            with db.db_conn() as conn:
                rows = conn.execute(sa.select(self.table.c.record).where(self.table.c.user_id == self.user_id)
                                    .order_by(self.table.c.saved_ns, self.table.c.id)).scalars()
                return [r for r in (db.loads(x) for x in rows) if isinstance(r, dict) and r.get("id")]

        return cached(self.user_id, self.table.name, load)

    def get(self, record_id: Optional[str]) -> Optional[Record]:
        return next((r for r in self.all() if r["id"] == record_id), None) if record_id else None

    def save(self, record: Record) -> Record:
        record = json.loads(db.dumps(record))
        record["id"] = check_id(record.get("id") or new_id())
        record.setdefault("created", now())
        record["updated"] = now()
        def _work(conn: sa.Connection) -> None:
            _owned_upsert(conn, self.table, self.user_id, {
                "id": record["id"], "name": text(record.get("name") or record.get("title"), 200),
                "created": record["created"], "updated": record["updated"], "saved_ns": db.now_ns(),
                "record": db.dumps(record)})
            self._after_save(conn, record)
        _write(_work)
        invalidate(self.user_id)
        return record

    def _after_save(self, conn: sa.Connection, record: Record) -> None:
        pass

    def delete(self, record_id: str) -> None:
        def _work(conn: sa.Connection) -> None:
            conn.execute(sa.delete(self.table).where(self.table.c.id == record_id,
                                                     self.table.c.user_id == self.user_id))
            self._after_delete(conn, record_id)
        _write(_work)
        invalidate(self.user_id)

    def _after_delete(self, conn: sa.Connection, record_id: str) -> None:
        pass


class _Projects(_Collection):
    def _after_save(self, conn: sa.Connection, record: Record) -> None:
        exists = conn.execute(sa.select(db.project_members.c.role).where(
            db.project_members.c.project_id == record["id"],
            db.project_members.c.user_id == self.user_id)).first()
        if not exists:
            conn.execute(sa.insert(db.project_members).values(project_id=record["id"], user_id=self.user_id,
                                                              role="owner", added=now()))

    def _after_delete(self, conn: sa.Connection, record_id: str) -> None:
        if conn.execute(sa.select(db.projects.c.id).where(db.projects.c.id == record_id)).first() is None:
            conn.execute(sa.delete(db.project_members).where(db.project_members.c.project_id == record_id))


def _session_values(thread: Thread) -> Dict[str, Any]:
    meta = {k: v for k, v in thread.items() if k != "messages"}
    return {"id": thread["id"], "project_id": _ref(thread.get("space_id")),
            "teammate_id": _ref(thread.get("teammate_id")), "title": text(thread_title(thread), 200),
            "created": text(thread.get("created"), 32), "updated": text(thread.get("updated"), 32),
            "saved_ns": db.now_ns(), "record": db.dumps(meta)}


def _message_rows(session_id: str, messages: List[Record]) -> List[Dict[str, Any]]:
    rows = []
    for position, message in enumerate(messages or []):
        if not isinstance(message, dict):
            continue
        rows.append({"session_id": session_id, "position": position, "message_id": text(message.get("id"), 64),
                     "role": text(message.get("role"), 16), "content": text(message.get("content"), 1_000_000),
                     "record": db.dumps(message)})
    return rows


def write_thread(conn: sa.Connection, user_id: str, thread: Thread) -> None:
    """Store a session and bring its messages up to date (one transaction).

    Messages never change after they are created, so a row whose position still holds the same message id is
    kept, and only new or replaced messages are written: an answer at the end of a long session writes two rows,
    not the whole history again (less database traffic and size on free tiers). Safe to retry."""
    m = db.chat_messages
    _owned_upsert(conn, db.chat_sessions, user_id, _session_values(thread))
    rows = _message_rows(thread["id"], thread.get("messages") or [])
    stored = dict(conn.execute(sa.select(m.c.position, m.c.message_id).where(m.c.session_id == thread["id"])).all())
    keep = {r["position"] for r in rows if r["message_id"] and stored.get(r["position"]) == r["message_id"]}
    stale = [p for p in stored if p not in keep]
    if stale:
        conn.execute(sa.delete(m).where(m.c.session_id == thread["id"], m.c.position.in_(stale)))
    fresh = [r for r in rows if r["position"] not in keep]
    if fresh:
        conn.execute(sa.insert(m), fresh)


class UserLibrary:
    """One user's sessions, projects, teammates, automations, artifacts and usage."""

    def __init__(self, user_id: str):
        self.user_id = check_id(user_id)
        self.base = library_dir() / "users" / user_id  # files from before the database (erase() removes them)
        self.projects = _Projects(db.projects, self.user_id)
        self.teammates = _Collection(db.teammates, self.user_id)
        self.automations = _Collection(db.automations, self.user_id)

    # --- sessions -------------------------------------------------------------
    def list_threads(self) -> List[Thread]:
        """Saved sessions, oldest update first (dict insertion order puts the newest last)."""
        def load() -> List[Thread]:
            s, m = db.chat_sessions, db.chat_messages
            with db.db_conn() as conn:
                sessions = {row.id: db.loads(row.record, {}) for row in conn.execute(
                    sa.select(s.c.id, s.c.record).where(s.c.user_id == self.user_id))}
                for thread in sessions.values():
                    thread["messages"] = []
                rows = conn.execute(sa.select(m.c.session_id, m.c.record)
                                    .join(s, s.c.id == m.c.session_id)
                                    .where(s.c.user_id == self.user_id)
                                    .order_by(m.c.session_id, m.c.position))
                for row in rows:
                    message = db.loads(row.record)
                    if isinstance(message, dict) and row.session_id in sessions:
                        sessions[row.session_id]["messages"].append(message)
            threads = [_with_result(t) for t in sessions.values() if isinstance(t, dict) and t.get("id")]
            return sorted(threads, key=lambda t: t.get("updated", ""))

        # Keyed by the stamp, so a change saved elsewhere (another server, an automation) is loaded fresh.
        return cached(self.user_id, f"threads:{self._threads_stamp()}", load)

    def _threads_stamp(self) -> str:
        """A tiny query (session count and newest save time): the full history is only reloaded when it moves."""
        def load() -> str:
            s = db.chat_sessions
            with db.db_conn() as conn:
                count, newest = conn.execute(sa.select(sa.func.count(), sa.func.max(s.c.saved_ns))
                                             .where(s.c.user_id == self.user_id)).one()
            return f"{int(count or 0)}-{int(newest or 0)}"

        return cached(self.user_id, "threads_stamp", load)

    def threads_version(self) -> Tuple[int, str]:
        """Changes when this user's sessions changed: a save here, or (checked every CACHE_SECONDS with one small
        query) a save on another server or by an automation."""
        return generation(self.user_id), self._threads_stamp()

    def save_thread(self, thread: Thread) -> None:
        if not thread.get("messages"):
            return  # empty sessions are never written
        check_id(thread["id"])
        thread["updated"] = now()
        thread["title"] = thread_title(thread)
        def _work(conn: sa.Connection) -> None:
            write_thread(conn, self.user_id, json.loads(db.dumps(thread)))
        _write(_work)
        invalidate(self.user_id)

    def delete_thread(self, thread_id: str) -> None:
        s = db.chat_sessions
        def _work(conn: sa.Connection) -> None:
            if conn.execute(sa.delete(s).where(s.c.id == thread_id, s.c.user_id == self.user_id)).rowcount:
                conn.execute(sa.delete(db.chat_messages).where(db.chat_messages.c.session_id == thread_id))
        _write(_work)
        invalidate(self.user_id)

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
        s = db.chat_sessions
        def _work(conn: sa.Connection) -> None:
            rows = conn.execute(sa.select(s.c.id, s.c.record).where(s.c.user_id == self.user_id,
                                                                    s.c.project_id == project_id)).all()
            for row in rows:
                meta = db.loads(row.record, {})
                meta["space_id"] = None
                conn.execute(sa.update(s).where(s.c.id == row.id).values(project_id=None, record=db.dumps(meta)))
        _write(_work)
        invalidate(self.user_id)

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
    def list_artifacts(self) -> List[Record]:
        def load() -> List[Record]:
            a = db.artifacts
            with db.db_conn() as conn:
                rows = conn.execute(sa.select(a.c.record).where(a.c.user_id == self.user_id)).scalars()
                items = [r for r in (db.loads(x) for x in rows) if isinstance(r, dict) and r.get("id")]
            return sorted(items, key=lambda r: r.get("updated", ""), reverse=True)

        return cached(self.user_id, "artifacts", load)

    def get_artifact(self, artifact_id: str) -> Optional[Record]:
        return next((a for a in self.list_artifacts() if a["id"] == artifact_id), None)

    def save_artifact(self, artifact: Record) -> Record:
        artifact = json.loads(db.dumps(artifact))
        artifact["id"] = check_id(artifact.get("id") or new_id())
        artifact.setdefault("created", now())
        artifact["updated"] = now()
        artifact["title"] = str(artifact.get("title", "")).strip()[:120] or "Untitled artifact"
        def _work(conn: sa.Connection) -> None:
            _owned_upsert(conn, db.artifacts, self.user_id, {
                "id": artifact["id"], "name": text(artifact["title"], 200), "created": artifact["created"],
                "updated": artifact["updated"], "saved_ns": db.now_ns(), "record": db.dumps(artifact)})
        _write(_work)
        invalidate(self.user_id)
        return artifact

    def delete_artifact(self, artifact_id: str) -> None:
        def _work(conn: sa.Connection) -> None:
            conn.execute(sa.delete(db.artifacts).where(db.artifacts.c.id == artifact_id,
                                                       db.artifacts.c.user_id == self.user_id))
        _write(_work)
        invalidate(self.user_id)

    # --- usage ----------------------------------------------------------------
    def log_usage(self, record: Record) -> None:
        with db.db_conn() as conn:
            insert_usage(conn, self.user_id, {"time": now(), **record})
        invalidate(self.user_id)

    def usage(self) -> List[Record]:
        def load() -> List[Record]:
            u = db.usage_events
            with db.db_conn() as conn:
                rows = conn.execute(sa.select(u.c.record).where(u.c.user_id == self.user_id).order_by(u.c.id))
                return [r for r in (db.loads(x) for x in rows.scalars()) if isinstance(r, dict)]

        return cached(self.user_id, "usage", load)

    # --- avatar ---------------------------------------------------------------
    @property
    def avatar_path(self) -> Optional[Path]:
        import accounts

        return accounts.avatar_path(self.user_id)

    def erase(self) -> None:
        """Delete everything this user created (the account row itself is removed by accounts.delete_user)."""
        def _work(conn: sa.Connection) -> None:
            erase_user_rows(conn, self.user_id)
        _write(_work)
        shutil.rmtree(self.base, ignore_errors=True)  # so an old JSON copy can't be imported back later
        for cached_photo in (library_dir() / ".cache" / "avatars").glob(f"{self.user_id}-*.png"):
            cached_photo.unlink(missing_ok=True)
        invalidate(self.user_id)


def insert_usage(conn: sa.Connection, user_id: str, record: Record) -> None:
    record = json.loads(db.dumps(record))
    conn.execute(sa.insert(db.usage_events).values(
        user_id=user_id, time=text(record.get("time"), 32), kind=text(record.get("kind"), 32),
        mode=text(record.get("mode"), 64), model=text(record.get("model"), 128),
        latency_ms=_int(record.get("latency_ms")), input_tokens=_int(record.get("input_tokens")),
        output_tokens=_int(record.get("output_tokens")), grounded=_bool(record.get("grounded")),
        record=db.dumps(record)))


def erase_user_rows(conn: sa.Connection, user_id: str) -> None:
    s = db.chat_sessions
    conn.execute(sa.delete(db.chat_messages).where(
        db.chat_messages.c.session_id.in_(sa.select(s.c.id).where(s.c.user_id == user_id))))
    conn.execute(sa.delete(db.project_members).where(db.project_members.c.project_id.in_(
        sa.select(db.projects.c.id).where(db.projects.c.user_id == user_id))))
    conn.execute(sa.delete(db.project_members).where(db.project_members.c.user_id == user_id))
    for table in (s, db.projects, db.teammates, db.automations, db.artifacts, db.usage_events):
        conn.execute(sa.delete(table).where(table.c.user_id == user_id))


class _MemoryCollection:
    """Same API as _Collection, but the records live in a list in memory."""

    def __init__(self, records: List[Record]):
        self._records = records

    def all(self) -> List[Record]:
        return [dict(r) for r in self._records]

    def get(self, record_id: Optional[str]) -> Optional[Record]:
        return next((r for r in self.all() if r["id"] == record_id), None) if record_id else None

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

    Nothing is written to the database or to disk, so a guest never shows up in `all_user_ids()` (the
    scheduler and the admin members list) and cannot reach a registered user's records.
    """

    def __init__(self, store: Dict[str, Any]):
        self.user_id = None
        self.base = None  # nothing on disk
        self._store = store
        for name in ("threads", "artifacts"):
            store.setdefault(name, {})
        for name in ("projects", "teammates", "automations", "usage"):
            store.setdefault(name, [])
        self.projects = _MemoryCollection(store["projects"])
        self.teammates = _MemoryCollection(store["teammates"])
        self.automations = _MemoryCollection(store["automations"])

    def list_threads(self) -> List[Thread]:
        return sorted((_with_result(json.loads(json.dumps(t))) for t in self._store["threads"].values()),
                      key=lambda t: t.get("updated", ""))

    def threads_version(self) -> Tuple[int, int]:
        return 0, 0  # the guest's sessions change only through this browser session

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
    """Import sessions and projects saved before accounts existed (library/threads, library/spaces.json) into
    the first account. The files are renamed to *.imported afterwards, never deleted."""
    old_threads, old_spaces = library_dir() / "threads", library_dir() / "spaces.json"
    if not old_threads.is_dir() and not old_spaces.is_file():
        return
    lib = UserLibrary(user_id)
    def _work(conn: sa.Connection) -> None:
        if old_threads.is_dir():
            for path in sorted(old_threads.glob("*.json")):
                thread = read_json(path, None)
                if isinstance(thread, dict) and _ID_RE.match(str(thread.get("id") or "")) and thread.get("messages"):
                    exists = conn.execute(sa.select(db.chat_sessions.c.id)
                                          .where(db.chat_sessions.c.id == thread["id"])).first()
                    if not exists:
                        write_thread(conn, lib.user_id, thread)
        if old_spaces.is_file():
            for project in read_json(old_spaces, []) or []:
                if isinstance(project, dict) and _ID_RE.match(str(project.get("id") or "")):
                    exists = conn.execute(sa.select(db.projects.c.id).where(db.projects.c.id == project["id"])).first()
                    if not exists:
                        _owned_upsert(conn, db.projects, lib.user_id, {
                            "id": project["id"], "name": text(project.get("name"), 200),
                            "created": text(project.get("created"), 32), "updated": text(project.get("updated"), 32),
                            "saved_ns": db.now_ns(), "record": db.dumps(project)})
                        lib.projects._after_save(conn, project)
    _write(_work)
    for path in (old_threads, old_spaces):
        if path.exists():
            target = path.with_name(path.name + ".imported")
            if target.exists():
                target = path.with_name(f"{path.name}.imported-{int(time.time())}")
            os.replace(path, target)
    invalidate(lib.user_id)
