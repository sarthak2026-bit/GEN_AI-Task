"""Single database adapter for everything users create in SatyaSetu AI.

* `DATABASE_URL` (Streamlit secrets, then the environment) selects the database, e.g. a free Supabase Postgres:
  `postgresql://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:6543/postgres`.
  `postgres://` is normalised to `postgresql://`, the psycopg 3 driver is used, `sslmode=require` is added, and
  `NullPool` opens a fresh connection per unit of work, which is what Supabase's poolers (session `:5432`,
  transaction `:6543`) expect. Server-side prepared statements are off, so transaction pooling works too.
* Without `DATABASE_URL` the app uses a local SQLite file, `library/satyasetu.db` (or under
  `SATYASETU_LIBRARY_DIR`). Fine for a laptop; on Streamlit Community Cloud the disk is wiped on reboot, so set
  `DATABASE_URL` there.

Tables (`init_db` creates them idempotently): users, projects, project_members, chat_sessions, chat_messages,
usage_events, plus teammates, automations and artifacts (the app's custom assistants, scheduled prompts and saved
reports), app_meta (one-time migration markers), auth_sessions ("stay signed in" tokens, hashed) and
password_reset_codes (Forgot password 6-digit codes, hashed). A nullable column added to an existing table later is
added to older databases on start (`_add_missing_columns`). Each row keeps its full record as JSON in `record` next to
the columns used for lookups, so new fields never need a schema change.

The knowledge base is separate: PDFs in object storage (src/storage, Supabase Storage when configured), vectors in
Qdrant (Qdrant Cloud when QDRANT_URL is set), each falling back to local disk.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import sqlalchemy as sa
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.pool import NullPool

log = logging.getLogger("satyasetu.db")

ROOT = Path(__file__).resolve().parent.parent
SQLITE_NAME = "satyasetu.db"

try:  # DATABASE_URL may come from .env when running locally (same as src/config.py)
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env", override=False)
except ImportError:
    pass


class DatabaseError(RuntimeError):
    """The configured database could not be reached or prepared (message never contains the password)."""


# --- schema --------------------------------------------------------------------------------------------

metadata = sa.MetaData()


def _timestamps() -> list:
    return [sa.Column("created", sa.String(32)), sa.Column("updated", sa.String(32)),
            sa.Column("saved_ns", sa.BigInteger, nullable=False, default=0)]  # save order (newest last)


users = sa.Table(
    "users", metadata,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("username", sa.String(64), nullable=False, unique=True),
    sa.Column("email", sa.String(255), index=True),
    sa.Column("role", sa.String(16), nullable=False, default="member"),
    sa.Column("auth", sa.String(16), nullable=False, default="local"),
    sa.Column("sso_sub", sa.String(255), index=True),
    sa.Column("created", sa.String(32)),
    sa.Column("last_login", sa.String(32)),
    sa.Column("seq", sa.BigInteger, nullable=False, default=0),  # sign-up order (the first account is first)
    sa.Column("record", sa.Text, nullable=False),  # full account incl. password hash, recovery code hash, profile
    sa.Column("avatar", sa.LargeBinary),
    sa.Column("avatar_version", sa.BigInteger),
)
projects = sa.Table(
    "projects", metadata,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("user_id", sa.String(32), nullable=False, index=True),  # owner
    sa.Column("name", sa.String(120)),
    *_timestamps(),
    sa.Column("record", sa.Text, nullable=False),
)
project_members = sa.Table(
    "project_members", metadata,
    sa.Column("project_id", sa.String(32), primary_key=True),
    sa.Column("user_id", sa.String(32), primary_key=True, index=True),
    sa.Column("role", sa.String(16), nullable=False, default="owner"),
    sa.Column("added", sa.String(32)),
)
chat_sessions = sa.Table(
    "chat_sessions", metadata,
    sa.Column("id", sa.String(32), primary_key=True),
    sa.Column("user_id", sa.String(32), nullable=False, index=True),
    sa.Column("project_id", sa.String(32), index=True),
    sa.Column("teammate_id", sa.String(32)),
    sa.Column("title", sa.String(200)),
    *_timestamps(),
    sa.Column("record", sa.Text, nullable=False),  # the session without its messages
)
chat_messages = sa.Table(
    "chat_messages", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.String(32), nullable=False, index=True),
    sa.Column("position", sa.Integer, nullable=False),
    sa.Column("message_id", sa.String(64)),
    sa.Column("role", sa.String(16)),
    sa.Column("content", sa.Text),
    sa.Column("record", sa.Text, nullable=False),  # full message: sources, citations, agent steps, usage
    sa.UniqueConstraint("session_id", "position", name="uq_chat_messages_position"),
)
usage_events = sa.Table(
    "usage_events", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("user_id", sa.String(32), nullable=False, index=True),
    sa.Column("time", sa.String(32), index=True),
    sa.Column("kind", sa.String(32)),
    sa.Column("mode", sa.String(64)),
    sa.Column("model", sa.String(128)),
    sa.Column("latency_ms", sa.Integer),
    sa.Column("input_tokens", sa.Integer),
    sa.Column("output_tokens", sa.Integer),
    sa.Column("grounded", sa.Boolean),
    sa.Column("record", sa.Text, nullable=False),
)


def _record_table(name: str) -> sa.Table:
    return sa.Table(name, metadata,
                    sa.Column("id", sa.String(32), primary_key=True),
                    sa.Column("user_id", sa.String(32), nullable=False, index=True),
                    sa.Column("name", sa.String(200)),
                    *_timestamps(),
                    sa.Column("record", sa.Text, nullable=False))


teammates = _record_table("teammates")
automations = _record_table("automations")
artifacts = _record_table("artifacts")
app_meta = sa.Table(
    "app_meta", metadata,
    sa.Column("key", sa.String(64), primary_key=True),
    sa.Column("value", sa.Text),
)
# "Stay signed in" for email/password accounts (ui/accounts.py: create_session). The browser keeps an opaque random
# token in a cookie; only its SHA-256 is stored here, so a database leak can't sign anyone in. Deleted on Sign out.
auth_sessions = sa.Table(
    "auth_sessions", metadata,
    sa.Column("token_hash", sa.String(64), primary_key=True),
    sa.Column("user_id", sa.String(32), nullable=False, index=True),
    sa.Column("created_at", sa.BigInteger, nullable=False),  # Unix seconds
    sa.Column("expires_at", sa.BigInteger, nullable=False, index=True),
    sa.Column("last_seen", sa.BigInteger),
)
# Forgot password: one row per 6-digit code request (ui/accounts.py: request_password_code). Only a salted scrypt
# hash of the code is kept. A request for an email with no account is stored too (user_id NULL, no code, used), so
# the cooldown and hourly cap behave the same either way and reveal nothing about which emails exist.
password_reset_codes = sa.Table(
    "password_reset_codes", metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
    sa.Column("email_hash", sa.String(64), nullable=False, index=True),
    sa.Column("user_id", sa.String(32), index=True),
    sa.Column("code_hash", sa.String(255)),
    sa.Column("expires_at", sa.BigInteger, nullable=False),
    sa.Column("attempts", sa.Integer, nullable=False, default=0),
    sa.Column("used", sa.Boolean, nullable=False, default=False),
    sa.Column("created_at", sa.BigInteger, nullable=False, index=True),
)

USER_TABLES = (chat_messages, chat_sessions, project_members, projects, teammates, automations, artifacts,
               usage_events)


# --- configuration --------------------------------------------------------------------------------------

def library_dir() -> Path:
    return Path(os.getenv("SATYASETU_LIBRARY_DIR") or ROOT / "library")


def configured_url() -> str:
    """`DATABASE_URL` from Streamlit secrets, else from the environment ("" when unset)."""
    url = ""
    try:
        import streamlit as st

        url = str(st.secrets.get("DATABASE_URL") or "")
    except Exception:  # no secrets file, or Streamlit not running
        url = ""
    return (url or os.getenv("DATABASE_URL") or "").strip()


def normalize_url(url: str) -> str:
    """postgres:// or postgresql:// -> postgresql+psycopg:// with sslmode=require (unless one is given)."""
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    if url.startswith("postgresql+psycopg://"):
        parts = urlsplit(url)
        query = dict(parse_qsl(parts.query, keep_blank_values=True))
        query.setdefault("sslmode", "require")
        url = urlunsplit(parts._replace(query=urlencode(query)))
    return url


def resolved_url() -> str:
    """The SQLAlchemy URL in use: the configured Postgres, or the local SQLite fallback."""
    url = configured_url()
    if url:
        return normalize_url(url)
    path = library_dir() / SQLITE_NAME
    return f"sqlite:///{path.as_posix()}"


def is_postgres(url: Optional[str] = None) -> bool:
    return (url or resolved_url()).startswith("postgresql")


def describe(url: Optional[str] = None) -> str:
    """Human-readable target without credentials, e.g. 'Postgres on aws-0-eu.pooler.supabase.com:6543'."""
    url = url or resolved_url()
    if url.startswith("sqlite"):
        return f"local SQLite ({url.split('///', 1)[-1]})"
    parts = urlsplit(url)
    host = parts.hostname or "?"
    return f"Postgres on {host}{f':{parts.port}' if parts.port else ''}"


def mask(text: str, url: Optional[str] = None) -> str:
    """Remove the password (and the whole URL) from an error message."""
    text = " ".join(str(text).split())
    for candidate in filter(None, {url, configured_url()}):
        text = text.replace(candidate, "<DATABASE_URL>")
        try:
            secret = urlsplit(candidate).password
        except ValueError:
            secret = None
        if secret:
            text = text.replace(secret, "****")
    return text[:400]


# --- engine ---------------------------------------------------------------------------------------------

_engines: Dict[str, Engine] = {}
_ready: set = set()
_lock = threading.RLock()


def engine(url: Optional[str] = None) -> Engine:
    url = url or resolved_url()
    with _lock:
        if url not in _engines:
            if url.startswith("sqlite"):
                Path(url.split("///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
                eng = sa.create_engine(url, poolclass=NullPool,
                                       connect_args={"check_same_thread": False, "timeout": 30})

                @sa.event.listens_for(eng, "connect")
                def _sqlite_pragmas(dbapi_conn, _record):  # noqa: ANN001
                    cur = dbapi_conn.cursor()
                    cur.execute("PRAGMA busy_timeout = 30000")
                    cur.close()
            else:
                # NullPool: Supabase's pooler (Supavisor, :6543 transaction / :5432 session) does the pooling, so
                # the app keeps no idle connections of its own that the pooler or a free-tier pause could kill.
                # TCP keepalives notice a dead server during a long statement instead of hanging.
                eng = sa.create_engine(url, poolclass=NullPool, pool_pre_ping=False,
                                       connect_args={"prepare_threshold": None, "connect_timeout": 15,
                                                     "application_name": "satyasetu-ai", "keepalives": 1,
                                                     "keepalives_idle": 30, "keepalives_interval": 10,
                                                     "keepalives_count": 3})
            _engines[url] = eng
        return _engines[url]


class DatabaseUnavailable(DatabaseError):
    """The database dropped or refused the connection mid-session, even after one retry."""


def is_transient(exc: BaseException) -> bool:
    """True for errors worth one retry / the friendly "connection lost" screen: the server or pooler went away,
    refused or reset the connection, or (SQLite) the file was locked. False for real bugs (bad SQL, constraint
    violations, a missing column), which must surface as errors."""
    if isinstance(exc, DatabaseError):
        return True
    if isinstance(exc, sa.exc.DBAPIError) and exc.connection_invalidated:
        return True
    if isinstance(exc, (sa.exc.OperationalError, sa.exc.InterfaceError)):
        orig = getattr(exc, "orig", None)
        if orig is not None and type(orig).__module__.startswith("sqlite3"):
            text = str(orig).lower()
            return "locked" in text or "unable to open" in text or "disk i/o" in text
        return True
    return False


RETRY_PAUSE = 0.5  # seconds before the single retry (a pooler restart or a dropped TLS session)


def _connect(url: Optional[str]) -> Connection:
    """Open a connection, retrying once on a transient failure (pooler hiccup, server restart)."""
    eng = engine(url)
    try:
        return eng.connect()
    except Exception as exc:
        if not is_transient(exc):
            raise
        log.warning("Database connection failed (%s); retrying once.", type(exc).__name__)
        time.sleep(RETRY_PAUSE)
        return eng.connect()


@contextmanager
def db_conn(url: Optional[str] = None) -> Iterator[Connection]:
    """One connection and one transaction: committed on success, rolled back on any error.

    Opening the connection is retried once on a transient failure. For a whole unit of work that is safe to repeat
    (reads, upserts, deletes), use `retry_once`, which also covers a connection that drops mid-statement.
    """
    init_db(url)
    conn = _connect(url)
    with conn:
        with conn.begin():
            yield conn


def retry_once(fn: Callable[[], Any], *, url: Optional[str] = None) -> Any:
    """Run `fn()` (which opens its own `db_conn`); on a transient database error, wait and run it once more.

    Only for idempotent work (reads, upserts, deletes): a retried insert could be stored twice. A second failure
    raises DatabaseUnavailable (message without the password), which the UI shows as "connection lost".
    """
    try:
        return fn()
    except Exception as exc:
        if not is_transient(exc):
            raise
        log.warning("Database error (%s); retrying once.", type(exc).__name__)
        time.sleep(RETRY_PAUSE)
        try:
            return fn()
        except Exception as again:
            if not is_transient(again):
                raise
            raise DatabaseUnavailable(f"The database ({describe(url)}) is not answering: "
                                      f"{type(again).__name__}: {mask(again, url)}") from again


def _is_ready(url: str) -> bool:
    # A deleted SQLite file (tests, a wiped disk) needs its tables again.
    return url in _ready and (not url.startswith("sqlite") or Path(url.split("///", 1)[1]).exists())


def _lock_down_tables(url: str) -> None:
    """Turn on Row Level Security for every app table (idempotent).

    Supabase publishes tables in the `public` schema through its Data API, where the anon key (meant to be public)
    could otherwise read accounts, including password hashes. With RLS on and no policies, the Data API sees
    nothing, while this app, which connects as the tables' owner, is unaffected. On plain Postgres it is harmless.
    A role that may not alter the tables only logs a warning.
    """
    try:
        with engine(url).begin() as conn:
            for table in metadata.sorted_tables:
                conn.execute(sa.text(f'ALTER TABLE "{table.name}" ENABLE ROW LEVEL SECURITY'))
    except Exception as exc:  # noqa: BLE001 - security hardening must never stop the app from starting
        log.warning("Could not enable row level security on the app tables: %s", mask(exc, url))


def _add_missing_columns(url: str) -> None:
    """`ALTER TABLE ... ADD COLUMN` for every nullable column in the schema that an older database lacks.

    `create_all` creates missing tables (CREATE TABLE IF NOT EXISTS) but never changes an existing one, so a column
    added to an existing table later would otherwise be missing on a database made before it. Only nullable columns
    are added (safe on a table that already has rows); Postgres also gets IF NOT EXISTS, so two app servers starting
    at once can't trip over each other. Never stops the app from starting.
    """
    try:
        eng = engine(url)
        inspector = sa.inspect(eng)
        existing = set(inspector.get_table_names())
        statements = []
        for table in metadata.sorted_tables:
            if table.name not in existing:
                continue
            have = {c["name"] for c in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in have or not column.nullable or column.primary_key:
                    continue
                kind = column.type.compile(dialect=eng.dialect)
                guard = "IF NOT EXISTS " if is_postgres(url) else ""
                statements.append(f'ALTER TABLE "{table.name}" ADD COLUMN {guard}"{column.name}" {kind}')
        if statements:
            with eng.begin() as conn:
                for statement in statements:
                    conn.execute(sa.text(statement))
            log.info("Added %d missing column(s) to the app tables.", len(statements))
    except Exception as exc:  # noqa: BLE001
        log.warning("Could not add missing columns to the app tables: %s", mask(exc, url))


def init_db(url: Optional[str] = None) -> str:
    """Create missing tables (idempotent), then run the one-time import of the old JSON library.

    Returns the URL in use. Raises DatabaseError (password masked) when the database can't be reached.
    """
    url = url or resolved_url()
    if _is_ready(url):
        return url
    with _lock:
        if _is_ready(url):
            return url
        try:
            metadata.create_all(engine(url), checkfirst=True)
        except Exception as exc:
            raise DatabaseError(f"Could not open the database ({describe(url)}): "
                                f"{type(exc).__name__}: {mask(exc, url)}") from exc
        _add_missing_columns(url)
        if is_postgres(url):
            _lock_down_tables(url)
        _ready.add(url)
    try:
        from src import db_backfill

        db_backfill.auto_backfill(url)
    except Exception:  # never block start-up on the optional import; it can be run again by hand
        log.exception("One-time import of the JSON library failed; run `python -m src.db_backfill`.")
    return url


def ping(url: Optional[str] = None) -> Dict[str, Any]:
    """Status for the Plugins/System pages: where the data lives and how many rows each table has."""
    url = url or resolved_url()
    out: Dict[str, Any] = {"target": describe(url), "postgres": is_postgres(url), "ok": False, "error": None,
                           "counts": {}}
    try:
        with db_conn(url) as conn:
            for table in (users, chat_sessions, chat_messages, projects, teammates, usage_events):
                out["counts"][table.name] = conn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one()
        out["ok"] = True
    except Exception as exc:
        out["error"] = mask(exc, url)
    return out


# --- small helpers shared by the stores ------------------------------------------------------------------

def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, default=str)


def loads(text: Optional[str], default: Any = None) -> Any:
    try:
        return json.loads(text) if text else default
    except (TypeError, ValueError):
        return default


def now_ns() -> int:
    return time.time_ns()


def upsert(conn: Connection, table: sa.Table, values: Dict[str, Any], keys: tuple = ("id",)) -> None:
    """Insert or update by primary key, the same way on SQLite and Postgres."""
    cond = sa.and_(*(table.c[k] == values[k] for k in keys))
    changes = {k: v for k, v in values.items() if k not in keys}
    if conn.execute(sa.update(table).where(cond).values(**changes)).rowcount == 0:
        conn.execute(sa.insert(table).values(**values))


def get_meta(conn: Connection, key: str) -> Optional[str]:
    return conn.execute(sa.select(app_meta.c.value).where(app_meta.c.key == key)).scalar_one_or_none()


def set_meta(conn: Connection, key: str, value: str) -> None:
    upsert(conn, app_meta, {"key": key, "value": value}, keys=("key",))


def reset_for_tests() -> None:
    """Forget engines and readiness (a new process). Data stays in the database."""
    with _lock:
        for eng in _engines.values():
            eng.dispose()
        _engines.clear()
        _ready.clear()
