"""Shared helpers for the SatyaSetu AI console pages.

Keeps rendering of agent steps, numbered sources, answers and the session
query log in one place so every page presents them the same way.
"""

from __future__ import annotations

import importlib.util
import logging
import re
import time
import uuid
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pandas as pd
import streamlit as st

import library
from src import db

ROOT = Path(__file__).resolve().parent.parent
ASSETS = Path(__file__).resolve().parent / "assets"
log = logging.getLogger("satyasetu.ui")

Message = Dict[str, Any]


@contextmanager
def database_guard() -> Iterator[None]:
    """Turn a lost database connection (Supabase paused, pooler restart, network) into a friendly screen.

    Wraps the sign-in screen, the sidebar and every page in app.py. Only connection problems are caught (after the
    data layer's own retry); real bugs still show as errors. Nothing typed is lost: the open session stays in
    memory and is saved on the next successful run.
    """
    try:
        yield
    except Exception as exc:
        if not db.is_transient(exc):
            raise
        log.warning("Database unavailable mid-session: %s", db.mask(exc))
        with st.container(horizontal_alignment="center"):
            with st.container(width=520, gap="medium"):
                st.error("SatyaSetu AI lost its connection to the workspace database for a moment, so this page "
                         "could not load. Nothing you saved was lost. If the database was asleep it is waking up "
                         "now; this usually takes under a minute.", title="Connection lost",
                         icon=":material/cloud_off:")
                st.caption(db.mask(exc))
                st.button("Try again", icon=":material/refresh:", type="primary", key="db_retry")
        st.stop()

# Search modes: key -> (label, Material icon, description)
MODES: Dict[str, tuple[str, str, str]] = {
    "quick": ("Quick", ":material/bolt:", "One hybrid search. Fastest cited answer."),
    "pro": ("Pro Search", ":material/manage_search:", "Plans 2-3 focused searches and merges the evidence."),
    "deep": ("Deep Research", ":material/biotech:", "3-5 searches plus the web, written up as a structured report."),
}

# node -> (title, Material icon)
NODES: Dict[str, tuple[str, str]] = {
    "contextualize": ("Thread memory", ":material/history:"),
    "router": ("Query router", ":material/alt_route:"),
    "plan": ("Research planner", ":material/checklist:"),
    "retrieve": ("Hybrid retrieval", ":material/database_search:"),
    "grade_documents": ("Evidence grader", ":material/fact_check:"),
    "rewrite_query": ("Query rewriter", ":material/edit_note:"),
    "web_search": ("Web search", ":material/travel_explore:"),
    "web_augment": ("Web research", ":material/public:"),
    "generate": ("Answer writer", ":material/edit_document:"),
    "hallucination_check": ("Hallucination guard", ":material/shield:"),
    "related": ("Follow-up suggester", ":material/lightbulb:"),
    "fallback": ("Safe fallback", ":material/block:"),  # only in sessions saved before General AI hand-offs
    "direct_answer": ("General AI", ":material/auto_awesome:"),
    "kb_not_found": ("Knowledge base only", ":material/search_off:"),
}

ROUTES = {
    "vectorstore": "Knowledge base",
    "web_search": "Web search",
    "direct_answer": "General AI",
}

# answer_type -> (badge label, icon, color, help). "general" is never shown as verified.
ANSWER_BADGES: Dict[str, tuple[str, str, str, str]] = {
    "verified": ("Verified grounded", ":material/verified:", "green",
                 "Every claim was checked against your documents and cited inline."),
    "web": ("Web Search", ":material/travel_explore:", "blue",
            "Answered from live web results, cited inline and checked against them."),
    "general": ("General AI", ":material/auto_awesome:", "violet",
                "Answered from the AI model's general knowledge. Not checked against your documents or the web, "
                "so it has no citations."),
    "unverified": ("Not verified", ":material/gpp_maybe:", "orange",
                   "This answer could not be verified against its sources."),
    "kb_miss": ("Not in your Knowledge Base", ":material/search_off:", "gray",
                "Knowledge base only mode (web search off): nothing in your documents could be verified for this "
                "question, so no General AI or web answer was given."),
}

# general_reason -> small extra badge explaining why General AI answered
GENERAL_REASON_BADGES: Dict[str, tuple[str, str]] = {
    "kb_gap": ("Not in your documents", ":material/search_off:"),
    "kb_unverified": ("Not verified against your documents", ":material/gpp_maybe:"),
    "web_unavailable": ("Web search unavailable", ":material/cloud_off:"),
    "web_unverified": ("Web results not verified", ":material/gpp_maybe:"),
}

# Label shown (with a shimmer) while the node is running.
RUNNING_LABELS = {
    "contextualize": "Reading the thread for context",
    "router": "Routing your question",
    "plan": "Planning the research",
    "retrieve": "Searching the knowledge base",
    "grade_documents": "Grading evidence relevance",
    "rewrite_query": "Rewriting the search query",
    "web_search": "Searching the web",
    "web_augment": "Adding web sources",
    "generate": "Writing a cited answer",
    "hallucination_check": "Verifying every claim against the sources",
    "related": "Suggesting follow-up questions",
    "fallback": "Preparing a safe response",
    "direct_answer": "Writing a General AI answer",
    "kb_not_found": "Checking your Knowledge Base",
}

# Home starter chips (verified Search). Student placement and study prep; the last one reads the user's own
# uploaded notes, so the router sends it to their Personal Knowledge Base.
SUGGESTIONS = {
    ":material/code: DSA in Python": "Explain how to detect a cycle in a linked list, with a short Python solution and "
                                     "its time complexity.",
    ":material/school: Project viva prep": "What questions might an examiner ask in a viva on a final-year machine "
                                           "learning project, and how should I answer them?",
    ":material/description: Resume review": "Make this resume bullet stronger with an action verb and a number: "
                                            "'Worked on a website for my college club.'",
    ":material/record_voice_over: HR intro": "Help me write a confident 60-second 'Tell me about yourself' answer for a "
                                             "fresher software developer role.",
    ":material/menu_book: Quiz my notes": "From my uploaded notes, make 5 quick revision questions with answers.",
}

TRUST_COLORS = {"Internal document": "blue", "Government": "green", "Academic": "violet", "Web": "gray"}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------

def new_id() -> str:
    return uuid.uuid4().hex[:12]


def turn_anchor(group: str, turn_id: Any, *, fresh: bool = False):
    """Keyed container around one user turn (question), for the smart auto-scroll in glass_theme.py.

    It renders as `.st-key-ssq_<group>_<id>`; `fresh=True` (the run that adds the turn) renders
    `.st-key-ssnew_<group>_<id>` so the browser scrolls to it at once, while the answer is still being written.
    `group` is one conversation area per page: chat, talk, panel or tr. Adds no space: a plain container has no
    padding, and its gap equals the page's."""
    safe = re.sub(r"[^A-Za-z0-9]", "", str(turn_id)) or "x"
    return st.container(key=f"{'ssnew' if fresh else 'ssq'}_{group}_{safe}")


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>()#+\-!|$~])")


def escape_md(text: str) -> str:
    """Render untrusted text (PDF chunks, web snippets) literally in st.markdown."""
    return _MD_SPECIAL.sub(r"\\\1", text or "")


def badge_text(text: str) -> str:
    """Make text safe inside a :color-badge[...] directive."""
    return re.sub(r"[\[\]:]", " ", str(text or "")).strip()


def plural(n: int, word: str, many: Optional[str] = None) -> str:
    return f"{n} {word if n == 1 else (many or word + 's')}"


def mode_label(mode: str) -> str:
    if mode == "assistant":
        return "Assistant"
    return MODES.get(mode, MODES["quick"])[0]


def model_label(model_id: Optional[str]) -> str:
    from src.config import model_info

    return model_info(model_id)["label"]


def llm_ready() -> bool:
    from src.config import llm_status

    status = llm_status()
    return bool(status["groq_ready"] or status["gemini_ready"])


# ---------------------------------------------------------------------------
# Knowledge base data
# ---------------------------------------------------------------------------

def _bm25_mtime() -> str:
    """The keyword index file's version stamp (nanosecond mtime + size; "" when there is none): the cache key of
    every Knowledge base frame, so a re-index shows at once on every page and replica."""
    from src.config import get_settings, qdrant_is_remote

    if qdrant_is_remote():  # pick up documents another replica indexed (throttled, never blocks on indexing)
        from src.ingestion.indexer import sync_bm25_with_qdrant

        sync_bm25_with_qdrant()
    path = get_settings().bm25_path
    try:
        info = path.stat()
    except OSError:
        return ""
    return f"{info.st_mtime_ns}:{info.st_size}"


@st.cache_resource(show_spinner=False, max_entries=1)
def _index_chunks(mtime: str) -> tuple:
    """The keyword index's chunks, read from disk once per index version (not once per page run). Server memory
    only, like the retriever's own copy: never returned to a page as it is. Treat as read-only."""
    from src.ingestion.indexer import load_bm25_store

    return tuple(load_bm25_store().get("chunks", []))


@st.cache_data(show_spinner=False, max_entries=256, ttl=3600)
def _chunks_frame(mtime: str, scope: tuple) -> pd.DataFrame:
    """The chunks of ONE owner scope (one user's own documents plus the shared ones), cached per scope and index
    version. A cache entry never holds another user's chunks, so nothing private can be served across users.
    `mtime` is a real cache key (no leading underscore: Streamlit does not hash `_` parameters)."""
    from src.ingestion.indexer import chunks_in_scope, owner_of

    rows = [
        {
            "source": c["metadata"]["source"],
            "owner": owner_of(c["metadata"]),
            "page": int(c["metadata"]["page"]),
            "chunk": int(c["metadata"]["chunk_index"]),
            "chars": len(c["text"]),
            "text": c["text"],
        }
        for c in chunks_in_scope(_index_chunks(mtime), scope)
    ]
    return pd.DataFrame(rows, columns=["source", "owner", "page", "chunk", "chars", "text"])


def kb_owner() -> Optional[str]:
    """Whose personal Knowledge Base this session reads and writes: the signed-in user's id; None for a guest
    (guests read the shared documents only and never write)."""
    return None if is_guest() else str(current_user()["id"])


def kb_scope() -> tuple:
    """The owners whose documents this session may read: its own plus the shared ones."""
    from src.ingestion.indexer import owner_scope

    return owner_scope(kb_owner())


def index_chunk_count() -> int:
    """How many chunks the whole index holds (every owner): only for whole-index checks (is it empty? the admin's
    health count). A number, never names or text."""
    return len(_index_chunks(_bm25_mtime()))


def chunks_frame() -> pd.DataFrame:
    """The chunks this session may read: its own personal documents plus the shared ones (cached per owner scope
    until the index file changes). Another user's documents never appear here."""
    return _chunks_frame(_bm25_mtime(), tuple(kb_scope()))


def indexed_sources() -> List[str]:
    chunks = chunks_frame()
    return sorted(chunks["source"].unique()) if not chunks.empty else []


def documents_frame() -> pd.DataFrame:
    """One row per document this session may read, with its owner and `shared` (read-only to non-admins)."""
    from src.ingestion.indexer import SHARED_OWNER, doc_dir

    chunks = chunks_frame()
    columns = ["document", "owner", "shared", "pages", "chunks", "avg_chars", "share", "size_kb"]
    if chunks.empty:
        return pd.DataFrame(columns=columns)
    docs = (
        chunks.groupby(["owner", "source"])
        .agg(pages=("page", "nunique"), chunks=("chunk", "count"), avg_chars=("chars", "mean"))
        .reset_index()
        .rename(columns={"source": "document"})
    )
    docs["shared"] = docs["owner"] == SHARED_OWNER
    docs["share"] = docs["chunks"] / docs["chunks"].sum()
    sizes = []
    for owner, name in zip(docs["owner"], docs["document"]):
        path = doc_dir(owner) / name
        sizes.append(round(path.stat().st_size / 1024, 1) if path.exists() else None)
    docs["size_kb"] = sizes
    return docs.sort_values(["shared", "chunks"], ascending=[True, False])[columns]


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_sample_data", ROOT / "scripts" / "generate_sample_data.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def build_sample_corpus() -> Dict[str, Any]:
    from src.ingestion.indexer import index_directory

    load_generator().generate(force=False)
    return index_directory()


@st.cache_resource(show_spinner=False)
def warm_models() -> bool:
    from src.config import get_embedder, get_reranker

    get_embedder()
    get_reranker()
    return True


def can_edit_knowledge_base() -> bool:
    """Adding documents: every signed-in account (members and admins) has its own personal Knowledge Base;
    guests only read the shared documents (and never write anything)."""
    return not is_guest()


def can_delete_document(owner: str) -> bool:
    """A signed-in user may delete only their own documents; an admin may also delete shared ones. Guests none,
    and nobody may delete another user's personal document."""
    from src.ingestion.indexer import SHARED_OWNER

    if is_guest():
        return False
    if owner == SHARED_OWNER:
        return is_admin()
    return owner == kb_owner()


def delete_document(source: str, owner: Optional[str] = None) -> Dict[str, Any]:
    """Delete one document of one owner everywhere (src.ingestion.indexer.delete_document). Default owner: this
    user's personal Knowledge Base. Refused unless `can_delete_document(owner)`."""
    from src.ingestion.indexer import delete_document as delete

    from src.ingestion.indexer import SHARED_OWNER
    import accounts

    owner = owner or kb_owner()
    allowed = bool(owner) and can_delete_document(owner)
    if allowed and owner == SHARED_OWNER:
        # Everyone loses a shared document, so check the stored account too, not only this session's copy of it
        # (a role taken away since sign-in no longer counts).
        allowed = accounts.is_workspace_admin(accounts.get_user(str(current_user().get("id", ""))))
    if not allowed:
        if is_guest():
            raise PermissionError("Guests cannot delete documents. Sign in to create your personal Knowledge Base.")
        if owner == SHARED_OWNER:
            raise PermissionError(f"Shared documents are read-only for you. {admin_hint()}")
        raise PermissionError("You can delete only your own documents (shared documents: admins only).")
    report = delete(source, owner)
    st.cache_data.clear()  # the documents and chunks tables are read again on the next run
    return report


def save_and_index_pdfs(files: List[Any]) -> List[str]:
    """Save uploaded PDFs to this user's personal folder and index them into their personal Knowledge Base.
    Returns the indexed file names. Guests are refused (they never write)."""
    if is_guest():
        raise PermissionError("Guests cannot add documents. Sign in to create your personal Knowledge Base.")
    from src.ingestion.indexer import doc_dir, index_files

    owner = kb_owner()
    folder = doc_dir(owner)
    folder.mkdir(parents=True, exist_ok=True)
    saved: List[Path] = []
    for upload in files:
        name = Path(upload.name).name
        data = upload.getvalue()
        if not name.lower().endswith(".pdf") or not data.startswith(b"%PDF"):
            raise ValueError(f"'{name}' is not a valid PDF file.")
        target = folder / name
        target.write_bytes(data)
        saved.append(target)
    summary = index_files(saved, owner)
    st.cache_data.clear()
    if not summary.get("chunks"):
        raise ValueError("No extractable text found. Are the PDFs scanned images?")
    return [p.name for p in saved]


# ---------------------------------------------------------------------------
# Threads (persisted in the Library) and the session query log
# ---------------------------------------------------------------------------

def user_avatar(user: Dict[str, Any], width: int = 28) -> None:
    """Show the user's profile photo, or a coloured initials badge when they have none."""
    import accounts

    path = accounts.avatar_path(user["id"])
    if path:
        st.image(str(path), width=width)
    else:
        color = (user.get("profile") or {}).get("avatar_color", "blue")
        st.markdown(f":{color}-badge[{accounts.initials(user)}]", width="content")


def chat_avatar(user: Dict[str, Any]) -> str:
    """Avatar for the user's own chat messages: their photo if they added one."""
    import accounts

    path = accounts.avatar_path(user["id"])
    return str(path) if path else ":material/person:"


def current_user() -> Dict[str, Any]:
    """The signed-in user (public record, no secrets). app.py guarantees one exists on every page."""
    return st.session_state["user"]


def is_guest() -> bool:
    """Guest mode: no account, everything lives in this browser session only."""
    import accounts

    return accounts.is_guest(st.session_state.get("user"))


def is_admin() -> bool:
    """Admin rights for this session: accounts.is_workspace_admin, the same rule as the Admin · Unlimited pill
    (with ADMIN_EMAILS: a listed email signed in with Google; without it: the admin role). Used to check its stored
    role only, so with ADMIN_EMAILS the pill and the admin-only actions could disagree."""
    import accounts

    return not is_guest() and accounts.is_workspace_admin(current_user())


def admin_hint() -> str:
    """Why a signed-in non-admin can't do an admin-only action: accounts.admin_reason (only about this account's own
    email, never who else is on the admin list)."""
    import accounts

    reason = accounts.admin_reason(current_user())
    return f"Only an admin can do this. {reason}".strip()


def profile() -> Dict[str, Any]:
    return current_user().get("profile") or {}


GUEST_NOTE = "Guest mode: this is kept for this browser session only."


def lib() -> library.UserLibrary:
    if is_guest():
        return library.GuestLibrary(st.session_state.setdefault("guest_store", {}))
    return library.UserLibrary(current_user()["id"])


def refresh_user() -> None:
    import accounts

    if is_guest():
        return  # the session copy is the only copy
    fresh = accounts.get_user(current_user()["id"])
    if fresh:
        st.session_state.user = fresh


def update_profile(*, display_name: Optional[str] = None, email: Optional[str] = None,
                   profile_fields: Optional[Dict[str, Any]] = None) -> None:
    """Save account fields: to the database for members, to the session only for guests."""
    import accounts

    fields: Dict[str, Any] = {}
    if display_name is not None:
        fields["display_name"] = display_name
    if email is not None:
        fields["email"] = email
    if profile_fields:
        fields["profile"] = profile_fields
    if not is_guest():
        accounts.update_user(current_user()["id"], **fields)
        refresh_user()
        return
    user = dict(current_user())
    for key, value in fields.items():
        if key == "profile":
            user["profile"] = {**accounts.DEFAULT_PROFILE, **(user.get("profile") or {}), **value}
        else:
            user[key] = str(value).strip()[:120]
    st.session_state.user = user


def threads() -> Dict[str, library.Thread]:
    """Session id -> session, most recently active last.

    Reloaded when the saved sessions may have changed (e.g. an automation ran in the background).
    """
    version = lib().threads_version()
    if "threads" not in st.session_state or st.session_state.get("threads_version") != version:
        loaded = {t["id"]: t for t in lib().list_threads()}
        previous = st.session_state.get("threads") or {}
        for tid, t in previous.items():
            if tid not in loaded:
                loaded[tid] = t  # an open session that is not saved yet
        open_id = st.session_state.get("thread_id")
        if open_id in previous:
            loaded[open_id] = previous[open_id]  # the open session's in-memory copy is the newest
        st.session_state.threads = loaded
        st.session_state.threads_version = version
    return st.session_state.threads


def thread_id() -> str:
    return st.session_state.setdefault("thread_id", new_id())


def current_thread() -> library.Thread:
    tid = thread_id()
    if tid not in threads():
        threads()[tid] = library.new_thread(tid, space_id=st.session_state.get("active_space"),
                                            teammate_id=st.session_state.get("active_teammate"))
    return threads()[tid]


def messages() -> List[Message]:
    return current_thread()["messages"]


def save_current_thread() -> None:
    thread = current_thread()
    threads()[thread["id"]] = threads().pop(thread["id"])  # most recent last
    lib().save_thread(thread)


def open_thread(target: str) -> None:
    st.session_state.thread_id = target
    thread = threads().get(target)
    if thread is not None:
        st.session_state.active_space = thread.get("space_id")
        st.session_state.active_teammate = thread.get("teammate_id")


_KEEP = object()


def new_thread(space_id: Any = _KEEP, teammate_id: Any = None) -> None:
    """Start a fresh session, optionally in a project and/or with a teammate (an empty open session is reused)."""
    if space_id is not _KEEP:
        st.session_state.active_space = space_id
    st.session_state.active_teammate = teammate_id
    if messages():
        st.session_state.thread_id = new_id()
    thread = current_thread()
    thread["space_id"] = st.session_state.get("active_space")
    thread["teammate_id"] = teammate_id


def delete_thread(target: str) -> None:
    lib().delete_thread(target)
    threads().pop(target, None)
    if st.session_state.get("thread_id") == target:
        st.session_state.thread_id = new_id()


def queue_prompt(question: str, *, kind: Optional[str] = None, mode: Optional[str] = None, new: bool = False,
                 rewrite: bool = False) -> None:
    """Ask `question` on the next run of the Ask page (used by Teammates, related questions)."""
    if new:
        new_thread()
    st.session_state.queued = {"question": question, "kind": kind, "mode": mode, "rewrite": rewrite}


def chat_history(history: List[Message]) -> List[Dict[str, str]]:
    """Finished question/answer turns of a thread, for the memory agent."""
    turns: List[Dict[str, str]] = []
    pending: Optional[str] = None
    for m in history:
        if m["role"] == "user":
            pending = m["content"]
        elif pending is not None:
            turns.append({"question": pending, "answer": m["content"]})
            pending = None
    return turns


def query_log() -> List[Dict[str, Any]]:
    return st.session_state.setdefault("query_log", [])


def log_usage(kind: str, *, mode: str, model: str, latency_ms: int, usage: Dict[str, Any],
              grounded: Optional[bool] = None) -> None:
    """Persist one question to the user's usage log (Usage page), with its model routing notes.

    Best effort: if the database is unreachable at this moment the answer is still shown and kept, only this one
    usage row is skipped (an insert is not retried, so it can never be counted twice).
    """
    from src.config import usage_fields

    try:
        lib().log_usage({"kind": kind, "mode": mode, "model": model or "default", "latency_ms": int(latency_ms),
                         "grounded": grounded, **usage_fields(usage)})
    except Exception as exc:
        if not db.is_transient(exc):
            raise
        log.warning("Usage row skipped, database unavailable: %s", db.mask(exc))


class RateLimited(Exception):
    """Raised before a costly model call when this user (or all guests together) asked too much this minute."""

    def __init__(self, retry_after: int) -> None:
        self.retry_after = int(retry_after)
        super().__init__(f"Too many questions right now. Please wait about {self.retry_after} seconds and "
                         "ask again.")


def _limit(name: str, default: int) -> int:
    import os

    raw = os.getenv(name, "")
    try:
        return int(raw) if raw.strip() else default
    except ValueError:
        return default


class QuotaLimited(RateLimited):
    """Raised by the quota governor: today's allowance is used, or the shared pool is in its reserve (RED).
    A RateLimited, so every page that already shows a fair-use warning shows this message too."""

    def __init__(self, decision: Any) -> None:
        self.decision = decision
        self.retry_after = int(decision.resets_in)
        Exception.__init__(self, decision.message)


def unlimited() -> bool:
    """Admin · Unlimited (accounts.unlimited_quota): no allowance, reserve or per-minute limit applies."""
    import accounts

    return accounts.unlimited_quota(st.session_state.get("user"))


def quota_role() -> str:
    from src import quota_governor as qg

    if unlimited():
        return qg.ROLE_ADMIN
    return qg.ROLE_GUEST if is_guest() else qg.ROLE_MEMBER


BYOK_STATE = "byok_keys"  # session_state only: never saved to disk, the database or a log


def byok_keys() -> Optional[Dict[str, str]]:
    """The user's own free API keys for this browser session (BYOK), or None."""
    from src.config import clean_user_keys

    return clean_user_keys(st.session_state.get(BYOK_STATE))


def forced_pool_mode() -> str:
    """The E2E suite's per-session pool mode (?e2e_pool=red), honoured only on the offline E2E server."""
    from src import e2e_fake

    return str(st.session_state.get("e2e_pool_mode") or "") if e2e_fake.enabled() else ""


def pool_status(fresh: bool = False) -> Any:
    from src import quota_governor as qg

    return qg.pool_status(fresh=fresh, force=forced_pool_mode())


def enforce_rate_limit(heavy: bool = False) -> None:
    """Fair use before every costly model call. `heavy` = a ResumeGrill grill or an AI Interviewer interview.

    1. Admin · Unlimited: never limited (the request still counts towards today's shared pool).
    2. Per-minute limits, shared across replicas through Redis (memory without it): per account, per guest session
       and a ceiling for all guests together (a guest can open a new session to reset its own counter). 0 disables a
       limit. BYOK users keep these too (they protect the server, not only the quota).
    3. The quota governor (src/quota_governor.py): the user's daily allowance for the pool's mode, the RED reserve,
       and AMBER conservation (lighter models for this run). BYOK users skip it: their calls use their own key.
    Raises RateLimited / QuotaLimited.
    """
    from src import quota_governor as qg
    from src.cache import redis_layer
    from src.config import set_request_policy

    user = current_user()
    # Set here too, not only at the start of the run: a fragment rerun (e.g. ResumeGrill's live results) does not run
    # app.py, and this is what the worker threads started next copy.
    set_request_policy(user_keys=byok_keys(), conserve=False)
    if unlimited():
        qg.admit(user["id"], qg.ROLE_ADMIN, heavy=heavy, force=forced_pool_mode())
        return
    if is_guest():
        checks = [(f"guest:{user['id']}", _limit("RATE_LIMIT_GUEST_PER_MINUTE", 4)),
                  ("guests:all", _limit("RATE_LIMIT_GUESTS_TOTAL_PER_MINUTE", 30))]
    else:
        checks = [(f"user:{user['id']}", _limit("RATE_LIMIT_PER_MINUTE", 10))]
    for bucket, limit in checks:
        allowed, retry_after = redis_layer.hit(bucket, limit, 60)
        if not allowed:
            raise RateLimited(retry_after)
    decision = qg.admit(user["id"], quota_role(), heavy=heavy, byok=bool(byok_keys()), force=forced_pool_mode())
    set_request_policy(user_keys=byok_keys(), conserve=decision.conserve and not decision.unlimited)
    if not decision.allowed:
        raise QuotaLimited(decision)


def refresh_request_policy() -> None:
    """Re-apply this session's BYOK keys and the pool's conservation before work that is not a new request (e.g.
    resuming a paused background job from a fragment, which does not run app.py)."""
    from src import quota_governor as qg
    from src.config import set_request_policy

    keys = byok_keys()
    conserve = not unlimited() and not keys and pool_status().mode != qg.GREEN
    set_request_policy(user_keys=keys, conserve=conserve)


def record_cache_hit() -> None:
    """A question answered from the answer cache: 0 tokens, shown on the admin pool meter as quota saved."""
    from src import quota_governor as qg

    qg.record_cache_hit()


def log_query(result: Dict[str, Any], steps: List[Dict[str, Any]]) -> None:
    general = result["route"] == "direct_answer" or result.get("answer_type") == "general"
    log_usage("search", mode=result.get("mode", "quick"), model=result.get("model", "default"),
              latency_ms=result["latency_ms"], usage=result.get("usage", {}),
              grounded=None if general else bool(result["is_grounded"]))
    node_ms: Dict[str, int] = {}
    for s in steps:
        node_ms[s["node"]] = node_ms.get(s["node"], 0) + int(s.get("elapsed_ms") or 0)
    query_log().append(
        {
            "time": datetime.now(),
            "question": result["question"],
            "mode": mode_label(result.get("mode", "quick")),
            "route": ROUTES.get(result["route"], result["route"] or "-"),
            "grounded": bool(result["is_grounded"]),
            "self_corrections": int(result["retry_count"]),
            "web_fallback": bool(result["web_searched"]),
            "citations": len(result["citations"]),
            "evidence": len(result["documents"]),
            "latency_ms": int(result["latency_ms"]),
            "steps": len(steps),
            "node_ms": node_ms,
        }
    )


# ---------------------------------------------------------------------------
# Agent steps
# ---------------------------------------------------------------------------

def make_step(node: str, trace: List[Dict[str, Any]], state: Dict[str, Any]) -> Dict[str, Any]:
    """Turn one graph update into a stored, replayable step."""
    entry = trace[-1] if trace else {"message": "", "details": {}}
    details = entry.get("details") or {}
    title, icon = NODES.get(node, (node, ":material/circle:"))
    status = "complete"
    if node == "contextualize":
        standalone = details.get("standalone_question") or state.get("question", "")
        if standalone != state.get("question"):
            label = f"Read the follow-up as: {standalone}"
        else:
            label = "Checked the thread: the question stands on its own"
    elif node == "router":
        label = f"Routed to {ROUTES.get(state.get('route', ''), state.get('route', ''))}"
    elif node == "plan":
        label = f"Planned {plural(len(details.get('sub_queries', [])), 'search', 'searches')}"
    elif node == "retrieve":
        n_queries = len(details.get("sub_queries") or []) or 1
        label = (
            f"Found {plural(len(details.get('chunks', [])), 'passage')} across "
            f"{plural(n_queries, 'query', 'queries')} (dense + BM25 → RRF → cross-encoder)"
        )
    elif node == "grade_documents":
        grades = details.get("grades", [])
        kept = sum(1 for g in grades if g.get("relevant") == "yes")
        label = f"Kept {kept} of {plural(len(grades), 'passage')} as relevant evidence"
        status = "complete" if kept else "error"
    elif node == "rewrite_query":
        label = f"Rewrote the query (attempt {state.get('retry_count', 0)})"
    elif node == "web_search":
        found = len(details.get("results", []))
        if found:
            label = f"Web search returned {plural(found, 'source')}"
        else:
            label = "Web search was unavailable: handing over to General AI"
            status = "error"
    elif node == "web_augment":
        label = f"Added {plural(len(details.get('results', [])), 'web source')} to the internal evidence"
    elif node == "generate":
        label = "Rewrote with strict grounding" if state.get("strict_mode") else "Wrote an answer with numbered citations"
    elif node == "hallucination_check":
        if details.get("grounded"):
            label = "Every claim is grounded in the sources"
        else:
            label = "Unsupported claims detected"
            status = "error"
    elif node == "related":
        label = f"Suggested {plural(len(details.get('questions', [])), 'follow-up question')}"
    elif node == "fallback":
        label = "Withheld the answer: not enough verified evidence"
        status = "error"
    elif node == "kb_not_found":
        label = ("Relevant passages found, but the answer writer was busy" if details.get("reason") == "models_busy"
                 else "Not found in your Knowledge Base (web search and General AI off)")
        status = "error"
    elif node == "direct_answer":
        label = {
            "kb_gap": "Not in your documents: answered with General AI guidance",
            "kb_unverified": "Couldn't verify against your documents: answered with General AI guidance",
            "web_unavailable": "Answered with General AI (live web search unavailable)",
            "web_unverified": "Couldn't verify the web results: answered with General AI",
        }.get(details.get("general_reason", ""), "Answered with General AI (no document search needed)")
    else:
        label = entry.get("message", title)
    return {
        "node": node,
        "title": title,
        "icon": icon,
        "label": label,
        "status": status,
        "message": entry.get("message", ""),
        "details": details,
        "elapsed_ms": entry.get("elapsed_ms"),
    }


def first_node(chat_history_turns: List[Dict[str, str]]) -> str:
    return "contextualize" if chat_history_turns else "router"


def next_node(node: str, state: Dict[str, Any]) -> Optional[str]:
    """Mirror the graph's edges (src/graph.py) to predict which node runs next."""
    from src.agents import nodes as N

    fixed = {
        "contextualize": "router",
        "plan": "retrieve",
        "retrieve": "grade_documents",
        "rewrite_query": "retrieve",
        "web_augment": "generate",
        "generate": "hallucination_check",
    }
    if node in fixed:
        return fixed[node]
    if node == "router":
        return N.decide_route(state)  # type: ignore[arg-type]
    if node == "grade_documents":
        return N.decide_after_grading(state)  # type: ignore[arg-type]
    if node == "web_search":
        return N.decide_after_web_search(state)  # type: ignore[arg-type]
    if node == "hallucination_check":
        decision = N.decide_after_hallucination(state)  # type: ignore[arg-type]
        return {"end": "related", "regenerate": "generate", "fallback": "direct_answer",
                "kb_not_found": "kb_not_found"}.get(decision)
    return None  # related, direct_answer, kb_not_found -> END


def _web_results(results: List[str], fallback: str) -> None:
    st.markdown("\n".join(f"- {escape_md(r)}" for r in results) or escape_md(fallback))


def render_step_body(step: Dict[str, Any], key: str) -> None:
    """Details of one agent step (used live and when replaying history)."""
    node, d = step["node"], step["details"]
    meta = f"{step['icon']} {step['title']}"
    if step.get("elapsed_ms") is not None:
        meta += f" · {step['elapsed_ms']:,} ms"
    st.caption(meta)
    if d.get("model_routing"):  # which model answered this step, and any automatic fallback
        st.caption(":material/route: " + " · ".join(escape_md(str(r)) for r in d["model_routing"]))

    if node == "contextualize":
        st.markdown(f"Standalone question: *{escape_md(d.get('standalone_question', ''))}*")
        st.caption(f"Used {plural(int(d.get('turns', 0)), 'earlier turn')} of this thread. {d.get('reasoning', '')}")
    elif node == "router":
        if d.get("reasoning"):
            st.markdown(escape_md(d["reasoning"]))
        st.caption(f"Search mode: {mode_label(d.get('mode', 'quick'))}")
    elif node == "plan":
        st.markdown("\n".join(f"{i}. {escape_md(q)}" for i, q in enumerate(d.get("sub_queries", []), start=1)))
        if d.get("reasoning"):
            st.caption(d["reasoning"])
    elif node == "retrieve":
        queries = d.get("sub_queries") or ([d["query"]] if d.get("query") else [])
        if queries:
            st.markdown("Searched: " + " · ".join(f"*{escape_md(q)}*" for q in queries))
        if d.get("source_filter"):
            st.caption("Scope: " + ", ".join(d["source_filter"]))
        chunks = d.get("chunks") or []
        if chunks:
            st.dataframe(
                pd.DataFrame(chunks),
                hide_index=True,
                column_config={
                    "tag": st.column_config.TextColumn("Passage"),
                    "rerank": st.column_config.NumberColumn("Cross-encoder", format="%.2f"),
                    "rrf": st.column_config.NumberColumn("RRF", format="%.4f"),
                },
                key=f"{key}_chunks",
                alt="Retrieved passages ranked by cross-encoder relevance score",
            )
    elif node == "grade_documents":
        for g in d.get("grades", []):
            verdict = ":green-badge[:material/check: Relevant]" if g.get("relevant") == "yes" else ":gray-badge[:material/close: Rejected]"
            st.markdown(f"{verdict} **{escape_md(g.get('tag', ''))}** — {escape_md(g.get('reasoning', ''))}")
    elif node == "rewrite_query":
        st.markdown(escape_md(step["message"]))
        if d.get("reasoning"):
            st.caption(d["reasoning"])
    elif node in ("web_search", "web_augment"):
        _web_results(d.get("results") or [], step["message"])
    elif node == "generate":
        cited = d.get("citations") or []
        st.markdown("Cited: " + (", ".join(escape_md(c) for c in cited) if cited else "no numbered sources"))
    elif node == "hallucination_check":
        grounded = ":green-badge[Grounded]" if d.get("grounded") else ":red-badge[Not grounded]"
        answers = d.get("answers_question")
        relevant = ":green-badge[Answers the question]" if answers else ":orange-badge[Partial answer]"
        st.markdown(f"{grounded} {relevant}")
        if d.get("reasoning"):
            st.markdown(escape_md(d["reasoning"]))
        for claim in d.get("unsupported_claims") or []:
            st.markdown(f"- :red[Unsupported:] {escape_md(str(claim))}")
    elif node == "related":
        st.markdown("\n".join(f"- {escape_md(q)}" for q in d.get("questions", [])) or escape_md(step["message"]))
    else:
        st.markdown(escape_md(step["message"]))


def thought_label(seconds: float, steps: int) -> str:
    return f"Researched for {seconds:.1f}s across {plural(steps, 'agent step')}"


def render_step_timeline(message: Message) -> None:
    for i, step in enumerate(message.get("steps") or []):
        with st.status(step["label"], type="step", state=step["status"]):
            render_step_body(step, key=f"{message['id']}_{i}")


def run_pipeline(
    question: str,
    *,
    mode: str = "quick",
    history: Optional[List[Dict[str, str]]] = None,
    space_instructions: str = "",
    source_filter: Optional[List[str]] = None,
    model: Optional[str] = None,
    use_kb: bool = True,
    use_web: bool = True,
    kb_owner: Optional[str] = None,
) -> tuple[Dict[str, Any], List[Dict[str, Any]], float]:
    """Run the LangGraph pipeline, drawing each agent step as it completes.

    `use_kb` / `use_web` are the Knowledge base and Web search toggles (src/graph.py)."""
    from src.graph import stream_query

    started = time.monotonic()
    steps: List[Dict[str, Any]] = []
    result: Optional[Dict[str, Any]] = None
    thinking = st.status(f":shimmer[{mode_label(mode)}: researching]", type="compact", expanded=True)
    pending = thinking.status(f":shimmer[{RUNNING_LABELS[first_node(history or [])]}]", type="step")
    run_key = new_id()
    try:
        for event in stream_query(question, mode=mode, chat_history=history, space_instructions=space_instructions,
                                  source_filter=source_filter, model=model, use_kb=use_kb, use_web=use_web,
                                  kb_owner=kb_owner):
            if event["node"] == "__final__":
                result = event["result"]
                continue
            step = make_step(event["node"], event["trace"], event["state"])
            steps.append(step)
            if pending is None:  # an unexpected extra node: give it its own step
                pending = thinking.status(step["label"], type="step")
            with pending:
                render_step_body(step, key=f"live_{run_key}_{len(steps)}")
            pending.update(label=step["label"], state=step["status"])
            upcoming = next_node(event["node"], event["state"])
            pending = thinking.status(f":shimmer[{RUNNING_LABELS[upcoming]}]", type="step") if upcoming else None
    except Exception:
        thinking.update(label="The pipeline stopped with an error", state="error", expanded=True)
        raise
    seconds = time.monotonic() - started
    thinking.update(label=thought_label(seconds, len(steps)), state="complete", expanded=False)
    if result is None:
        raise RuntimeError("The pipeline finished without a result.")
    return result, steps, seconds


# ---------------------------------------------------------------------------
# Numbered sources and citations
# ---------------------------------------------------------------------------

_CITE_RE = re.compile(r"\[(\d{1,2}(?:\s*,\s*\d{1,2})*)\](?!\()")


def with_citation_badges(answer: str, count: int) -> str:
    """Show [1] / [1, 3] markers as small inline badges (only numbers that match a source)."""
    def repl(match: re.Match) -> str:
        numbers = [n for n in (int(x) for x in re.findall(r"\d+", match.group(1))) if 1 <= n <= count]
        return " ".join(f":blue-badge[{n}]" for n in numbers) if numbers else match.group(0)

    return _CITE_RE.sub(repl, answer or "")


def reveal(text: str, delay: float = 0.012) -> Iterator[str]:
    """Word-by-word reveal of a finished, already-verified answer."""
    for word in re.split(r"(\s+)", text):
        yield word
        if word.strip():
            time.sleep(delay)


def sources(result: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Numbered sources in the order the answer cites them ([n] = sources[n-1])."""
    from src.agents.nodes import trust_label

    cited = {c["index"] for c in result.get("citations") or []}
    out = []
    for n, doc in enumerate(result.get("documents") or [], start=1):
        meta = doc.get("metadata", {})
        is_web = meta.get("type") == "web"
        out.append(
            {
                "index": n,
                "cited": n in cited,
                "web": is_web,
                "title": (meta.get("title") or meta.get("domain") or "Web result") if is_web else meta.get("source", "unknown"),
                "where": meta.get("domain", "web") if is_web else f"page {meta.get('page', '?')}",
                "url": meta.get("url") if is_web and str(meta.get("url", "")).startswith(("http://", "https://")) else None,
                "trust": trust_label(meta),
                "content": doc.get("content", ""),
                "scores": doc.get("scores", {}),
            }
        )
    return out


def _snippet(text: str, limit: int = 280) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def render_source_cards(message: Message, limit: int = 4) -> None:
    """Perplexity-style row of numbered source cards above the answer (hover the ? for a preview)."""
    srcs = sources(message["result"])
    if not srcs:
        return
    shown = [s for s in srcs if s["cited"]][:limit] or srcs[:limit]
    with st.container(horizontal=True, gap="small"):
        for s in shown:
            with st.container(border=True, width=200, gap="xsmall"):
                title = escape_md(s["title"][:40])
                head = f"[{title}]({s['url']})" if s["url"] else title
                st.markdown(f":blue-badge[{s['index']}] {head}", help=_snippet(s["content"]))
                icon = ":material/public:" if s["web"] else ":material/description:"
                color = TRUST_COLORS.get(s["trust"], "gray")
                st.markdown(f":{color}-badge[{icon} {badge_text(s['trust'])}] :gray[{badge_text(s['where'])}]")
        extra = len(srcs) - len(shown)
        if extra > 0:
            if st.button(f"+{extra} more", type="tertiary", key=f"more_src_{message['id']}"):
                evidence_drawer(message)


def render_sources_list(message: Message) -> None:
    """Full numbered source list (the Sources tab)."""
    srcs = sources(message["result"])
    if not srcs:
        st.caption("This answer did not use any sources.")
        return
    for s in srcs:
        with st.container(border=True, gap="xsmall"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small"):
                st.markdown(f":blue-badge[{s['index']}] **{escape_md(s['title'])}**", width="content")
                color = TRUST_COLORS.get(s["trust"], "gray")
                st.badge(s["trust"], color=color, width="content")
                st.caption(s["where"], width="content")
                if s["cited"]:
                    st.badge("Cited", icon=":material/format_quote:", color="green", width="content")
                if s["url"]:
                    st.link_button("Open", s["url"], icon=":material/open_in_new:", type="tertiary")
            st.markdown(escape_md(_snippet(s["content"], 600)))


@st.dialog("Verified evidence", position="right", width="large", icon=":material/fact_check:")
def evidence_drawer(message: Message) -> None:
    result = message["result"]
    st.caption(f"Question: {result['question']}")
    srcs = sources(result)
    if not srcs:
        st.info("No evidence passages were used for this answer.", icon=":material/info:")
        return
    for s in srcs:
        with st.container(border=True):
            st.markdown(f":blue-badge[{s['index']}] **{escape_md(s['title'])}** · {escape_md(s['where'])}")
            if s["url"]:
                st.link_button("Open source", s["url"], icon=":material/open_in_new:", type="tertiary")
            scores = s["scores"]
            parts = [f"{name} {scores[k]:.3f}" for k, name in (("rerank", "cross-encoder"), ("rrf", "RRF"), ("dense", "dense"), ("bm25", "BM25")) if k in scores]
            st.caption(" · ".join([s["trust"]] + parts))
            st.markdown(escape_md(s["content"]))


def answer_markdown(message: Message) -> str:
    """Answer text with inline citation badges, ready for st.markdown."""
    return with_citation_badges(message["content"], len(message["result"].get("documents") or []))


def export_markdown(question: str, message: Message) -> str:
    lines = [f"# {question}", "", message["content"], ""]
    srcs = [s for s in sources(message["result"]) if s["cited"]]
    if srcs:
        lines += ["## Sources", ""]
        for s in srcs:
            ref = s["url"] or s["where"]
            lines.append(f"{s['index']}. {s['title']} ({s['trust']}) - {ref}")
    lines += ["", f"_Generated by SatyaSetu AI ({mode_label(message['result'].get('mode', 'quick'))})._"]
    return "\n".join(lines)


def answer_kind(result: Dict[str, Any]) -> str:
    """verified | web | general | unverified. Sessions saved before answer types existed are read from the
    route and the grounding flag."""
    kind = result.get("answer_type") or ""
    if kind in ANSWER_BADGES:
        return kind
    if result.get("route") == "direct_answer":
        return "general"
    return "verified" if result.get("is_grounded") else "unverified"


def render_trust_badges(message: Message) -> None:
    result = message["result"]
    kind = answer_kind(result)
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key=f"trust_{message['id']}"):
        main, main_icon, main_color, main_help = ANSWER_BADGES[kind]
        st.badge(main, icon=main_icon, color=main_color, help=main_help)
        reason = GENERAL_REASON_BADGES.get(result.get("general_reason") or "") if kind == "general" else None
        if reason:
            st.badge(reason[0], icon=reason[1], color="orange")
        label, icon, _ = MODES.get(result.get("mode", "quick"), MODES["quick"])
        st.badge(label, icon=icon, color="violet")
        route = ROUTES.get(result["route"], result["route"] or "-")
        if route.lower() != main.lower():  # "Web search" next to "Web Search" says nothing new
            st.badge(route, icon=":material/alt_route:", color="blue")
        if result["retry_count"]:
            st.badge(plural(result["retry_count"], "self-correction"), icon=":material/autorenew:", color="orange")
        if result["web_searched"] and kind != "web":
            st.badge("Includes web sources", icon=":material/travel_explore:", color="gray")
        if result.get("cached"):
            st.badge("Instant answer (cached)", icon=":material/bolt:", color="green",
                     help="Someone asked this same question about the same documents recently, so the verified "
                          "answer was reused instead of running the search again.")
        st.badge(f"{result['latency_ms'] / 1000:.1f}s", icon=":material/timer:", color="gray")


def thank_for_feedback(message_id: str) -> None:
    if st.session_state.get(f"feedback_{message_id}") is not None:
        st.toast("Thanks, feedback recorded.", icon=":material/thumb_up:")
