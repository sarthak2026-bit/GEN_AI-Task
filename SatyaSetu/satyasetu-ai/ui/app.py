"""SatyaSetu AI console - Streamlit entry point.

Standalone: imports the LangGraph pipeline directly, so the same file runs
locally (`streamlit run ui/app.py`) and on Streamlit Community Cloud
(main file `ui/app.py`, `GROQ_API_KEY` in the app's secrets).
"""

from __future__ import annotations

import importlib
import logging
import os
import sys
from pathlib import Path

import streamlit as st

UI_DIR = Path(__file__).resolve().parent
ROOT = UI_DIR.parent
for path in (str(ROOT), str(UI_DIR)):
    if path not in sys.path:
        sys.path.insert(0, path)

import fresh_code  # noqa: E402

fresh_code = importlib.reload(fresh_code)  # always the version on disk


@st.cache_resource(show_spinner=False)
def code_registry() -> dict:
    """File times of the project's loaded modules, kept for the whole server process (ui/fresh_code.py)."""
    return {}


# A push pulled into the running server (Streamlit Community Cloud) must not leave old modules behind: drop them
# before anything of the project's is imported, so this run imports the code on disk.
try:
    fresh_code.refresh(code_registry(), (UI_DIR, ROOT / "src"))
except Exception:  # never block the app over this
    logging.getLogger("satyasetu").exception("Could not check for updated code.")

# Streamlit secrets -> environment, before src.config reads it.
try:
    for _key in (
        "GROQ_API_KEY", "GOOGLE_API_KEY", "LLM_PROVIDER", "GROQ_MODEL", "GEMINI_MODEL",
        "HF_TOKEN", "IMAGE_MODEL", "IMAGE_BACKUP", "POLLINATIONS_API_KEY",
        # Optional free LLM fallbacks and reranker (each one is used only when set; see .env.example)
        "GEMINI_SPARE_MODEL", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN", "OPENROUTER_API_KEY",
        "SAMBANOVA_API_KEY", "COHERE_API_KEY",
        # Scale-out layers (all optional; each falls back to a local default when unset)
        "QDRANT_URL", "QDRANT_API_KEY", "QDRANT_COLLECTION", "REDIS_URL",
        "SUPABASE_URL", "SUPABASE_SERVICE_KEY", "SUPABASE_KEY", "SUPABASE_ANON_KEY", "SUPABASE_BUCKET",
        "ANSWER_CACHE_TTL", "RATE_LIMIT_PER_MINUTE", "RATE_LIMIT_GUEST_PER_MINUTE",
        "RATE_LIMIT_GUESTS_TOTAL_PER_MINUTE", "QDRANT_TIMEOUT", "BM25_SYNC_SECONDS",
        # Smart pool quota governor (src/quota_governor.py; defaults there)
        "QUOTA_DAILY_REQUESTS", "QUOTA_DAILY_TOKENS", "QUOTA_HEAVY_WEIGHT", "QUOTA_AMBER_AT", "QUOTA_RED_AT",
        "QUOTA_MEMBER_DAILY", "QUOTA_GUEST_DAILY", "QUOTA_HEAVY_DAILY", "QUOTA_FORCE_MODE",
    ):
        if _key in st.secrets and not os.getenv(_key):
            os.environ[_key] = str(st.secrets[_key])
except Exception:  # no secrets.toml locally - .env is used instead
    pass

from src import db, e2e_fake  # noqa: E402
from src.config import APP_VERSION, llm_status, set_request_policy  # noqa: E402

import accounts  # noqa: E402
import auth_view  # noqa: E402
import glass_theme  # noqa: E402
import satya_ui as ui  # noqa: E402
import scheduler  # noqa: E402
import session_cookie  # noqa: E402

# "locked": the sidebar always stays open on desktop, and the collapse arrows are hidden. ("expanded" lost to the
# browser remembering one earlier collapse.) Phones still get a collapsible sidebar. The right edge is Streamlit's
# drag-to-resize handle, styled in glass_theme; the width is remembered per browser.
st.set_page_config(page_title="SatyaSetu AI", page_icon=str(ui.ASSETS / "icon.svg"), layout="wide",
                   initial_sidebar_state="locked")

logo = "logo_dark.svg" if st.context.theme.type == "dark" else "logo_light.svg"
st.logo(str(ui.ASSETS / logo), size="large", icon_image=str(ui.ASSETS / "icon.svg"))
glass_theme.inject()

# Every run starts with this session's own policy: its BYOK keys (session_state only) and no conservation yet
# (enforce_rate_limit turns it on in AMBER). Set before any page code, so a value can never carry over from another
# run on this thread; worker threads copy it with contextvars.copy_context().
set_request_policy(user_keys=ui.byok_keys(), conserve=False)
if e2e_fake.enabled() and st.query_params.get("e2e_pool") in ("green", "amber", "red"):
    st.session_state.e2e_pool_mode = st.query_params["e2e_pool"]  # offline E2E server only: this session's pool mode


@st.cache_resource(show_spinner="Opening your workspace...")
def start_database(url: str) -> str:
    """Once per server process: create any missing tables (src/db.py). Raises on failure, so nothing is cached
    and the next run tries again."""
    return db.init_db(url)


# The workspace database (DATABASE_URL, else local SQLite) must be ready BEFORE anything reads or writes it -
# sign-in, the scheduler, pages. If it can't be reached, stop here instead of starting with no accounts.
try:
    start_database(db.resolved_url())
except db.DatabaseError as exc:
    st.html("<style>[data-testid='stSidebar'] { display: none; }</style>")
    with st.container(horizontal_alignment="center"):
        st.space("large")
        with st.container(width=480, gap="medium"):
            st.markdown("## :material/cloud_off: SatyaSetu AI")
            st.error("The workspace database can't be reached right now, so the app is waiting instead of "
                     "starting empty. Nothing has been changed.", title="Database unavailable",
                     icon=":material/database:")
            st.caption(str(exc))
            st.button("Try again", icon=":material/refresh:", type="primary", width="stretch")
    st.stop()


@st.cache_resource(show_spinner=False)
def start_scheduler():
    """One automations thread per server process."""
    return scheduler.start()


start_scheduler()


SHARED_CLEANUP = "shared-2026-12-30"  # the owner asked to remove every shared document from the live workspace


@st.cache_resource(show_spinner=False)
def cleanup_shared_documents() -> bool:
    """Once per database, on the durable workspace database only (Postgres: the live app; never local SQLite, the
    unit tests or the E2E server): delete every shared document (index, disk, bucket) and keep them deleted, even
    the sample PDFs that ship with the code (src.ingestion.indexer.purge_shared_once). Runs before the restore
    below, so nothing is brought back while it works. Personal documents are never touched."""
    if not db.is_postgres():
        return False
    try:
        from src.ingestion.indexer import purge_shared_once

        purge_shared_once(SHARED_CLEANUP)
    except Exception as exc:  # noqa: BLE001 - a cleanup must never stop the app; it is retried on the next start
        import logging

        logging.getLogger("satyasetu").warning("Shared document cleanup failed: %s", type(exc).__name__)
    return True


cleanup_shared_documents()


@st.cache_resource(show_spinner=False)
def restore_documents() -> bool:
    """Once per server process: bring back uploaded PDFs from object storage (Supabase Storage) that this fresh
    disk is missing (the shared ones, and each user's personal ones into that user's own folder), in the
    background so the first page is not delayed. Without storage settings: nothing."""
    import threading

    from src.config import get_settings
    from src.storage import object_store

    if object_store.configured():
        s = get_settings()
        threading.Thread(target=object_store.restore_all, args=(s.raw_pdf_dir, s.user_pdf_dir),
                         name="restore-documents", daemon=True).start()
    return True


restore_documents()

# --- Sign in ------------------------------------------------------------------------------------
if "user" not in st.session_state:
    # After "Sign out" Streamlit keeps the old (now empty) sidebar mounted, and "locked" leaves no way to
    # close it, so hide it: the sign-in screen looks the same as on a first visit.
    hide_sidebar = "<style>[data-testid='stSidebar'] { display: none; }</style>"
    if accounts.sso_configured() and st.user.is_logged_in:
        # Signed in at the identity provider (signed cookie): first visit creates the account, later visits
        # reopen it. Matching uses the provider's stable subject id, so it survives an email change.
        try:
            with ui.database_guard():
                st.session_state.user = accounts.sso_user(
                    st.user.get("email", ""), st.user.get("name", ""), subject=st.user.get("sub", ""),
                    email_verified=st.user.get("email_verified"), idp=accounts.sso_label())
        except ValueError as exc:
            st.html(hide_sidebar)
            auth_view.sso_problem(str(exc))
            st.stop()
    else:
        with ui.database_guard():
            restored = auth_view.restore_session()  # "stay signed in" cookie of an email/password account
        if not restored:
            st.html(hide_sidebar)
            with ui.database_guard():
                auth_view.render()
            st.stop()

user = ui.current_user()
admin = ui.is_admin()
guest = ui.is_guest()
session_cookie.flush()  # sets the "stay signed in" cookie after an email/password sign-in (hidden, no layout)

# First run on a fresh machine or Streamlit Cloud: build the sample knowledge base once.
if "kb_bootstrapped" not in st.session_state:
    st.session_state.kb_bootstrapped = True
    if ui.index_chunk_count() == 0:  # the whole index (every owner) is empty: a fresh disk
        with st.spinner("Preparing the sample knowledge base (first run only)..."):
            try:
                ui.build_sample_corpus()
                st.cache_data.clear()
            except Exception as exc:
                st.error(f"Could not build the sample knowledge base: {exc}", icon=":material/error:")

ASK = "app_pages/assistant.py"
pages = [
    st.Page(ASK, title="Ask", icon=":material/travel_explore:", default=True),
    st.Page("app_pages/voice.py", title="VaaniSetu", icon=":material/graphic_eq:", url_path="voice"),
    st.Page("app_pages/image_studio.py", title="Image Studio", icon=":material/image:"),
    st.Page("app_pages/resume_grill.py", title="ResumeGrill", icon=":material/local_fire_department:",
            url_path="resume_grill"),
    st.Page("app_pages/ai_interviewer.py", title="AI Interviewer", icon=":material/record_voice_over:",
            url_path="ai_interviewer"),
    st.Page("app_pages/automations.py", title="Automations", icon=":material/bolt:"),
    st.Page("app_pages/artifacts.py", title="Artifacts", icon=":material/inventory_2:"),
    st.Page("app_pages/plugins.py", title="Plugins", icon=":material/extension:"),
    st.Page("app_pages/teammates.py", title="Teammates", icon=":material/group:"),
    st.Page("app_pages/library.py", title="Library", icon=":material/collections_bookmark:"),
    st.Page("app_pages/profile.py", title="Profile", icon=":material/account_circle:"),
    st.Page("app_pages/usage.py", title="Usage", icon=":material/data_usage:"),
    st.Page("app_pages/knowledge_base.py", title="Knowledge base", icon=":material/library_books:"),
    st.Page("app_pages/observability.py", title="Observability", icon=":material/monitoring:"),
]
if admin:
    pages += [
        st.Page("app_pages/evaluation.py", title="Evaluation", icon=":material/science:"),
        st.Page("app_pages/system.py", title="System", icon=":material/settings:"),
    ]
page = st.navigation(pages, position="hidden")


def open_session(thread_id: str) -> None:
    ui.open_thread(thread_id)
    st.session_state.goto_ask = True


def start_with_teammate(teammate_id: str) -> None:
    ui.new_thread(space_id=None, teammate_id=teammate_id)
    st.session_state.goto_ask = True


def start_in_project(project_id: str) -> None:
    ui.new_thread(space_id=project_id)
    st.session_state.goto_ask = True


# "New chat" is a link to the Ask page with ?new=1, so it looks like every other nav row.
if st.query_params.get("new"):
    with ui.database_guard():
        ui.new_thread(space_id=None)
    del st.query_params["new"]

if st.session_state.pop("goto_ask", False) and page.url_path != "":
    st.switch_page(ASK)


def section(title: str) -> None:
    st.divider()
    st.caption(f"**{title}**")


# --- Sidebar ------------------------------------------------------------------------------------
user_lib = ui.lib()
with ui.database_guard(), st.sidebar:
    with st.container(gap="xsmall"):
        with st.container(key="nav_new_chat_on" if page.url_path == "" else "nav_new_chat"):
            st.page_link(ASK, label="**New chat**", icon=":material/edit_square:", query_params={"new": "1"})
        st.page_link("app_pages/library.py", label="**Library**", icon=":material/grid_view:")
        st.page_link("app_pages/voice.py", label="**VaaniSetu**", icon=":material/graphic_eq:")
        st.page_link("app_pages/image_studio.py", label="**Image Studio**", icon=":material/image:")
        st.page_link("app_pages/resume_grill.py", label="**ResumeGrill**", icon=":material/local_fire_department:")
        st.page_link("app_pages/ai_interviewer.py", label="**AI Interviewer**", icon=":material/record_voice_over:")
        st.page_link("app_pages/artifacts.py", label="**Artifacts**", icon=":material/inventory_2:")
        st.page_link("app_pages/automations.py", label="**Automations**", icon=":material/schedule:")
        with st.expander("**More**", icon=":material/more_horiz:", type="compact"):
            with st.container(gap="xsmall"):
                st.page_link("app_pages/plugins.py", label="**Plugins**", icon=":material/extension:")
                st.page_link("app_pages/knowledge_base.py", label="**Knowledge base**", icon=":material/library_books:")
                st.page_link("app_pages/usage.py", label="**Usage**", icon=":material/data_usage:")
                st.page_link("app_pages/observability.py", label="**Observability**", icon=":material/monitoring:")
                if admin:
                    st.page_link("app_pages/evaluation.py", label="**Evaluation**", icon=":material/science:")
                    st.page_link("app_pages/system.py", label="**System**", icon=":material/settings:")

    section("Teammates")
    with st.container(gap=None):
        for mate in user_lib.teammates.all()[-5:]:
            st.button(mate["name"], icon=mate.get("icon") or ":material/smart_toy:", type="tertiary", wrap=False,
                      key=f"mate_{mate['id']}", on_click=start_with_teammate, args=(mate["id"],),
                      help=mate.get("description") or None)
        st.page_link("app_pages/teammates.py", label="New teammate", icon=":material/add:")

    section("Projects")
    with st.container(gap=None):
        for proj in user_lib.projects.all()[-5:]:
            st.button(proj["name"], icon=":material/folder:", type="tertiary", wrap=False,
                      key=f"proj_{proj['id']}", on_click=start_in_project, args=(proj["id"],),
                      help=proj.get("description") or None)
        st.page_link("app_pages/library.py", label="New project", icon=":material/create_new_folder:",
                     query_params={"tab": "projects"})

    recent = [t for t in reversed(ui.threads().values()) if t["messages"]][:12]
    section("Recent")
    if recent:
        with st.container(gap=None):
            for t in recent:
                # Saved titles are already 80 characters at most; the sidebar width decides how much of it shows.
                label = ui.escape_md(" ".join(str(t.get("title") or t["messages"][0]["content"]).split())[:80])
                current = t["id"] == ui.thread_id()
                st.button(f"**{label}**" if current else label, type="tertiary", wrap=False,
                          key=f"thread_{t['id']}", on_click=open_session, args=(t["id"],),
                          icon=":material/chat_bubble:" if current else None)
            if len(ui.threads()) > len(recent):
                st.page_link("app_pages/library.py", label="All sessions", icon=":material/history:")
    else:
        st.caption(":gray[Your sessions will appear here.]")

    st.space("medium")
    status = llm_status()
    online = status["groq_ready"] or status["gemini_ready"]
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                      key="user_card"):
        with st.container(horizontal=True, vertical_alignment="center", gap="small", width="content"):
            ui.user_avatar(user, width=28)
            with st.container(gap=None, width="content"):  # name, with the Guest Mode badge stacked under it
                st.markdown(f"**{ui.escape_md(user.get('display_name', ''))}**", width="content")
                if guest:
                    st.badge("Guest Mode", icon=":material/person_outline:", color="violet")
                elif ui.unlimited():  # shown to admins only; the admin list itself is never shown
                    with st.container(key="admin_unlimited", width="content"):
                        st.badge("Admin · Unlimited", icon=":material/all_inclusive:", color="green",
                                 help="No daily allowance or per-minute limit applies to you; the last part of "
                                      "the shared free quota is held in reserve for admins.")
        with st.popover("", icon=":material/settings:", type="tertiary", help="Settings and account"):
            st.markdown(f"**{ui.escape_md(user.get('display_name', ''))}**")
            if guest:
                st.caption("Guest Mode · nothing is saved after you leave. Create a free account to keep your "
                           "sessions, projects and settings.")
                if st.button("Create Free Account", icon=":material/person_add:", type="primary", width="stretch",
                             key="guest_signup"):
                    auth_view.leave_guest(create_account=True)
            else:
                st.caption(f"@{user['username']} · {user['role'].title()}")
            with st.container(gap=None):
                st.page_link("app_pages/profile.py", label="Profile and personalization", icon=":material/account_circle:")
                st.page_link("app_pages/usage.py", label="Usage", icon=":material/data_usage:")
                st.page_link("app_pages/plugins.py", label="Plugins", icon=":material/extension:")
                if admin:
                    st.page_link("app_pages/system.py", label="System settings", icon=":material/settings:")
            st.caption((":green[:material/circle:] LLM online" if online else ":red[:material/circle:] LLM offline")
                       + f" · v{APP_VERSION}")
            if guest:
                if st.button("Exit Guest Mode", icon=":material/logout:", type="tertiary", key="guest_exit"):
                    auth_view.leave_guest()
            elif st.button("Sign out", icon=":material/logout:", type="tertiary"):
                auth_view.sign_out()

with ui.database_guard():  # Supabase dropping mid-session: a friendly "connection lost" screen, not a traceback
    page.run()