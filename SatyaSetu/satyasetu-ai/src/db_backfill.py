"""One-time import of libraries saved before the database, and copying between databases.

Older versions kept everything as JSON files in `library/`:

    library/users.json, library/users/<id>/{threads/*.json, spaces.json, teammates.json, automations.json,
    artifacts/*.json, usage.jsonl, avatar.png}

Safe by design: records are only ADDED (an id that already exists in the database is left alone, a username
that is already taken is skipped and reported), the JSON files are never changed or deleted, and a marker in
`app_meta` stops the same folder from being imported twice.

* Local SQLite (no DATABASE_URL): runs automatically on first start, so upgrading keeps your data.
* Postgres / Supabase: never automatic. Run it yourself, after checking with --dry-run:

    python -m src.db_backfill --dry-run                       # what would be imported into DATABASE_URL
    python -m src.db_backfill                                 # import library/ into DATABASE_URL
    python -m src.db_backfill --library D:/old/library        # another folder
    python -m src.db_backfill --from-db sqlite:///library/satyasetu.db   # copy a local SQLite database

DATABASE_URL is read from the environment (or .streamlit/secrets.toml when run inside Streamlit).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import sqlalchemy as sa

from src import db

log = logging.getLogger("satyasetu.db_backfill")
_ID_RE = re.compile(r"^[a-f0-9]{6,32}$")


def _ui_modules():
    """library/accounts hold the row mapping; they live in ui/ (imported lazily: ui imports this package)."""
    ui_dir = str(db.ROOT / "ui")
    if ui_dir not in sys.path:
        sys.path.insert(0, ui_dir)
    import accounts
    import library

    return library, accounts


def _read(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default


def _records(path: Path) -> List[Dict[str, Any]]:
    data = _read(path, [])
    return [r for r in data if isinstance(r, dict) and _ID_RE.match(str(r.get("id") or ""))] \
        if isinstance(data, list) else []


def has_json_library(folder: Path) -> bool:
    return (folder / "users.json").is_file()


def _marker(folder: Path) -> str:
    return "json_backfill:" + hashlib.sha1(str(folder.resolve()).lower().encode()).hexdigest()[:16]


def _exists(conn: sa.Connection, table: sa.Table, record_id: str) -> bool:
    return conn.execute(sa.select(table.c.id).where(table.c.id == record_id)).first() is not None


def import_json_library(folder: Path, url: Optional[str] = None, *, dry_run: bool = False,
                        force: bool = False) -> Dict[str, Any]:
    """Add the accounts and libraries in `folder` to the database. Returns counts (and what was skipped)."""
    library, accounts = _ui_modules()
    folder = Path(folder)
    report: Dict[str, Any] = {"folder": str(folder), "target": db.describe(url), "dry_run": dry_run,
                              "users": 0, "sessions": 0, "messages": 0, "projects": 0, "teammates": 0,
                              "automations": 0, "artifacts": 0, "usage_events": 0, "photos": 0, "skipped": []}
    if not has_json_library(folder):
        report["skipped"].append("no users.json in this folder")
        return report
    users = _records(folder / "users.json")
    with db.db_conn(url) as conn:
        if not force and db.get_meta(conn, _marker(folder)):
            report["skipped"].append("already imported (use --force to add anything still missing)")
            return report
        taken = {r.username: r.id for r in conn.execute(sa.select(db.users.c.username, db.users.c.id))}
        for seq, user in enumerate(users):
            name = str(user.get("username") or "")
            if _exists(conn, db.users, user["id"]):
                pass  # already there: keep the database copy, but still add any missing library records
            elif name in taken:
                report["skipped"].append(f"account @{name}: that username already exists in the database")
                continue
            else:
                report["users"] += 1
                taken[name] = user["id"]
                if not dry_run:
                    conn.execute(sa.insert(db.users).values(**accounts.user_columns(user), seq=seq))
            _import_user_library(conn, library, folder / "users" / user["id"], user["id"], report, dry_run)
        if not dry_run:
            db.set_meta(conn, _marker(folder), json.dumps({k: v for k, v in report.items() if k != "skipped"}))
    if not dry_run:
        library.clear_cache()
    return report


def _import_user_library(conn: sa.Connection, library: Any, base: Path, user_id: str, report: Dict[str, Any],
                         dry_run: bool) -> None:
    if not base.is_dir():
        return
    for path in sorted((base / "threads").glob("*.json")):
        thread = _read(path, None)
        if isinstance(thread, dict) and _ID_RE.match(str(thread.get("id") or "")) and thread.get("messages") \
                and not _exists(conn, db.chat_sessions, thread["id"]):
            report["sessions"] += 1
            report["messages"] += len(thread.get("messages") or [])
            if not dry_run:
                library.write_thread(conn, user_id, thread)
    for kind, table, file in (("projects", db.projects, "spaces.json"), ("teammates", db.teammates, "teammates.json"),
                              ("automations", db.automations, "automations.json")):
        for saved, record in enumerate(_records(base / file)):
            if _exists(conn, table, record["id"]):
                continue
            report[kind] += 1
            if not dry_run:
                conn.execute(sa.insert(table).values(
                    id=record["id"], user_id=user_id, name=library.text(record.get("name"), 200),
                    created=library.text(record.get("created"), 32), updated=library.text(record.get("updated"), 32),
                    saved_ns=saved, record=db.dumps(record)))
                if table is db.projects:
                    conn.execute(sa.insert(db.project_members).values(project_id=record["id"], user_id=user_id,
                                                                      role="owner", added=record.get("created")))
    for path in sorted((base / "artifacts").glob("*.json")):
        artifact = _read(path, None)
        if isinstance(artifact, dict) and _ID_RE.match(str(artifact.get("id") or "")) \
                and not _exists(conn, db.artifacts, artifact["id"]):
            report["artifacts"] += 1
            if not dry_run:
                conn.execute(sa.insert(db.artifacts).values(
                    id=artifact["id"], user_id=user_id, name=library.text(artifact.get("title"), 200),
                    created=library.text(artifact.get("created"), 32),
                    updated=library.text(artifact.get("updated"), 32), saved_ns=0, record=db.dumps(artifact)))
    usage_file = base / "usage.jsonl"
    if usage_file.is_file():
        already = conn.execute(sa.select(sa.func.count()).select_from(db.usage_events)
                               .where(db.usage_events.c.user_id == user_id)).scalar_one()
        if not already:  # usage rows have no id: import them only into an empty history
            for line in usage_file.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict):
                    report["usage_events"] += 1
                    if not dry_run:
                        library.insert_usage(conn, user_id, row)
    photo = base / "avatar.png"
    if photo.is_file():
        has = conn.execute(sa.select(db.users.c.avatar_version).where(db.users.c.id == user_id)).scalar()
        if not has:
            report["photos"] += 1
            if not dry_run:
                conn.execute(sa.update(db.users).where(db.users.c.id == user_id).values(
                    avatar=photo.read_bytes(), avatar_version=db.now_ns()))


def auto_backfill(url: str) -> Optional[Dict[str, Any]]:
    """Called by db.init_db: import the JSON library once, automatically, but only into the local SQLite
    fallback. A hosted database is filled only by running this module by hand."""
    folder = db.library_dir()
    if db.is_postgres(url) or not has_json_library(folder):
        return None
    report = import_json_library(folder, url)
    if report["users"] or report["sessions"]:
        log.info("Imported the JSON library into %s: %s", db.describe(url), report)
    return report


def copy_database(src_url: str, dst_url: Optional[str] = None, *, dry_run: bool = False) -> Dict[str, int]:
    """Copy every row that the target doesn't have yet (by primary key) from one database to another, e.g. a
    local SQLite file into Supabase. Rows already in the target are left unchanged."""
    src_url, dst_url = db.normalize_url(src_url), dst_url or db.resolved_url()
    if src_url == dst_url:
        raise ValueError("Source and target are the same database.")
    db.init_db(src_url)
    counts: Dict[str, int] = {}
    with db.engine(src_url).connect() as src, db.db_conn(dst_url) as dst:
        taken = {r.username for r in dst.execute(sa.select(db.users.c.username))}
        user_ids = set(dst.execute(sa.select(db.users.c.id)).scalars())
        copied_sessions: set = set()
        for table in (db.users, db.projects, db.project_members, db.teammates, db.automations, db.artifacts,
                      db.chat_sessions):
            keys = list(table.primary_key.columns)
            have = {tuple(r) for r in dst.execute(sa.select(*keys))}
            rows = [dict(r._mapping) for r in src.execute(sa.select(table))
                    if tuple(getattr(r, c.name) for c in keys) not in have]
            if table is db.users:
                rows = [r for r in rows if r["username"] not in taken]
                user_ids |= {r["id"] for r in rows}
            else:  # only records whose account is in the target
                rows = [r for r in rows if r["user_id"] in user_ids]
            if table is db.chat_sessions:
                copied_sessions = {r["id"] for r in rows}
            counts[table.name] = len(rows)
            if rows and not dry_run:
                dst.execute(sa.insert(table), rows)
        rows = [{k: v for k, v in r._mapping.items() if k != "id"}
                for r in src.execute(sa.select(db.chat_messages).order_by(db.chat_messages.c.id))
                if r.session_id in copied_sessions]
        counts["chat_messages"] = len(rows)
        if rows and not dry_run:
            dst.execute(sa.insert(db.chat_messages), rows)
        with_usage = set(dst.execute(sa.select(db.usage_events.c.user_id).distinct()).scalars())
        rows = [{k: v for k, v in r._mapping.items() if k != "id"}
                for r in src.execute(sa.select(db.usage_events).order_by(db.usage_events.c.id))
                if r.user_id in user_ids and r.user_id not in with_usage]  # usage rows have no id of their own
        counts["usage_events"] = len(rows)
        if rows and not dry_run:
            dst.execute(sa.insert(db.usage_events), rows)
    if not dry_run:
        _ui_modules()[0].clear_cache()
    return counts


def main(argv: Optional[Iterable[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Import an old JSON library or a local SQLite database into "
                                                 "the app database (DATABASE_URL, else local SQLite).")
    parser.add_argument("--library", type=Path, default=None, help="JSON library folder (default: library/)")
    parser.add_argument("--from-db", default=None, help="copy from this database URL instead, e.g. "
                                                        "sqlite:///library/satyasetu.db")
    parser.add_argument("--dry-run", action="store_true", help="only report what would be added")
    parser.add_argument("--force", action="store_true", help="import a folder again (still never overwrites)")
    args = parser.parse_args(list(argv) if argv is not None else None)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    target = db.resolved_url()
    print(f"Target: {db.describe(target)}")
    try:
        if args.from_db:
            counts = copy_database(args.from_db, target, dry_run=args.dry_run)
            print(("Would copy" if args.dry_run else "Copied") + ": " + json.dumps(counts))
        else:
            report = import_json_library(args.library or db.library_dir(), target, dry_run=args.dry_run,
                                         force=args.force)
            print(json.dumps(report, indent=1))
    except db.DatabaseError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
