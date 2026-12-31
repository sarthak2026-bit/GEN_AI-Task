"""System: LLM provider, health checks, configuration and the agent architecture."""

from __future__ import annotations

import os

import pandas as pd
import streamlit as st

import accounts
import satya_ui as ui
from src import db
from src.cache import redis_layer
from src.config import (APP_TAGLINE, APP_VERSION, VectorStoreLockedError, get_qdrant_client, get_settings, llm_status,
                        qdrant_describe)
from src.storage import object_store

if not ui.is_admin():  # the page is only registered for admins; this guards direct imports too
    st.error("Only workspace admins can open System.", icon=":material/lock:")
    st.stop()

st.title("System", icon=":material/settings:", anchor=False)
st.caption(f"SatyaSetu AI v{APP_VERSION} · {APP_TAGLINE}")

settings = get_settings()
status = llm_status()

provider_col, health_col = st.columns(2, gap="medium")

with provider_col.container(border=True, height="stretch"):
    st.markdown("**Language model**")
    st.caption("The other provider is used automatically as a fallback when its key is set.")
    provider = st.segmented_control(
        "Primary provider",
        ["groq", "gemini"],
        default="gemini" if status["provider"] == "gemini" else "groq",
        format_func={"groq": "Groq", "gemini": "Google Gemini"}.get,
        required=True,
        key="sys_provider",
    )
    if provider and provider != status["provider"]:
        os.environ["LLM_PROVIDER"] = provider
        st.rerun()
    st.table(
        pd.DataFrame(
            [
                {"Provider": "Groq", "Model": status["groq_model"], "Status": "Ready" if status["groq_ready"] else "No API key"},
                {"Provider": "Google Gemini", "Model": status["gemini_model"], "Status": "Ready" if status["gemini_ready"] else "No API key"},
            ]
        ).set_index("Provider"),
        alt="Configured LLM providers, their models and key status",
    )
    if not (status["groq_ready"] or status["gemini_ready"]):
        with st.form("api_key", border=False):
            key = st.text_input("Groq API key", type="password", placeholder="gsk_...", help="Free at console.groq.com/keys. Kept in memory for this server process only.")
            if st.form_submit_button("Connect", type="primary", icon=":material/key:") and key.strip():
                os.environ["GROQ_API_KEY"] = key.strip()
                st.rerun()

with health_col.container(border=True, height="stretch"):
    st.markdown("**Health checks**")
    n_chunks = ui.index_chunk_count()  # admin health check: the whole index (a count only, no names)
    try:
        get_qdrant_client().get_collections()
        store_ok, store_detail = True, qdrant_describe()
    except VectorStoreLockedError:
        store_ok, store_detail = False, "Locked by another process: stop it or set QDRANT_URL"
    except Exception as exc:
        store_ok, store_detail = False, f"Unavailable: {exc.__class__.__name__}"
    checks = [
        ("LLM credentials", status["groq_ready"] or status["gemini_ready"], "At least one provider key is configured"),
        ("Knowledge base", n_chunks > 0, f"{n_chunks:,} chunks indexed" if n_chunks else "Index is empty"),
        ("Vector store", store_ok, store_detail),
        ("BM25 index", settings.bm25_path.exists(), "Sparse index file present" if settings.bm25_path.exists() else "Missing: rebuild the index"),
        ("Evaluation set", settings.eval_dataset_path.exists(), "Ground-truth questions present" if settings.eval_dataset_path.exists() else "Missing"),
    ]
    files = object_store.status()
    if files["configured"]:
        checks.append(("Document backup", bool(files["ok"]),
                       f"{files['target']}: {ui.plural(files['files'] or 0, 'PDF')} stored" if files["ok"]
                       else f"{files['target']}: {files['error']}"))
    cache = redis_layer.status()
    if cache["configured"]:
        checks.append(("Shared cache", cache["backend"] == "redis",
                       f"{cache['description']}: connected" if cache["backend"] == "redis"
                       else f"Using memory instead: {cache['error'] or 'unreachable'}"))
    with st.container(gap="small"):
        for name, ok, detail in checks:
            with st.container(horizontal=True, vertical_alignment="center"):
                if ok:
                    st.badge("Pass", icon=":material/check_circle:", color="green")
                else:
                    st.badge("Fail", icon=":material/error:", color="red")
                st.markdown(f"**{name}** · :gray[{detail}]")

st.subheader("Members", anchor=False)


def change_role(user_id: str) -> None:
    try:
        accounts.set_role(user_id, st.session_state[f"role_{user_id}"])
        st.toast("Role updated.", icon=":material/check:")
    except ValueError as exc:
        del st.session_state[f"role_{user_id}"]  # redraw with the stored role
        st.toast(str(exc), icon=":material/error:")


@st.dialog("Password reset code", icon=":material/lock_reset:")
def reset_code_dialog(member: dict) -> None:
    try:
        code = accounts.admin_reset_code(ui.current_user()["id"], member["id"])
    except ValueError as exc:
        st.error(str(exc), icon=":material/error:")
        return
    st.markdown(f"Give this one-time code to **{ui.escape_md(member.get('display_name', ''))}** "
                f"(@{member['username']}) in person or by direct message:")
    st.code(code, language=None)
    st.caption(f":material/schedule: Valid for {accounts.RESET_CODE_MINUTES} minutes and works once. They enter it "
               "on the sign-in screen under **Forgot password?** and choose a new password. "
               "Creating another code replaces this one.")


with st.container(border=True):
    me = ui.current_user()["id"]
    members = accounts.list_users()
    st.caption(f"{ui.plural(len(members), 'member')} · admins manage the knowledge base, evaluation and this page. "
               "Members can ask, upload documents and manage their own sessions, projects and teammates.")
    if db.is_postgres():
        st.caption(f":material/database: Durable storage on: accounts and the library are in {db.describe()}, "
                   "so they survive restarts and redeploys.")
    else:
        st.caption(":material/database: Durable storage is off: accounts and the library are in "
                   f"{db.describe()} on this server's disk. Add DATABASE_URL to the secrets to keep them across "
                   "restarts.")
    if listed := accounts.admin_emails():
        st.caption(f":material/shield_person: Owner admin list on: {ui.plural(len(listed), 'email')} in ADMIN_EMAILS "
                   "(app secrets) get admin when they sign in with single sign-on, even after a reboot. While it is on, "
                   "only they have admin rights; the Admin role on any other account (or on an email/password "
                   "account) does not count.")
    for member in members:
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small", width="content"):
                ui.user_avatar(member, width=28)
                st.markdown(
                    f"**{ui.escape_md(member.get('display_name', ''))}** "
                    f":gray[@{member['username']} · {'SSO' if member.get('auth') == 'oidc' else 'local'} · "
                    f"last sign-in {str(member.get('last_login', '-'))[:16].replace('T', ' ')}]",
                    width="content",
                )
            st.segmented_control(
                "Role", list(accounts.ROLES), default=member["role"], required=True, key=f"role_{member['id']}",
                format_func=str.title, label_visibility="collapsed", disabled=member["id"] == me,
                on_change=change_role, args=(member["id"],),
                help="You cannot change your own role." if member["id"] == me else None,
            )
            if member.get("auth") != "oidc" and member["id"] != me:
                if st.button("Reset code", key=f"reset_{member['id']}", icon=":material/lock_reset:",
                             type="tertiary", help="Create a one-time code so this member can set a new password."):
                    reset_code_dialog(member)

st.subheader("Agent architecture", anchor=False)
with st.container(border=True):
    st.mermaid_chart(
        """
flowchart LR
    Q([Question]) -- follow-up --> M[Thread memory]
    Q -- first question --> R{Query router}
    M --> R
    R -- greeting --> D[Direct answer] --> E([Answer])
    R -- external --> W[Web search]
    R -- "your documents, Pro / Deep" --> P[Research planner]
    R -- "your documents, Quick" --> RT
    P --> RT[Hybrid retrieval<br/>dense + BM25 -> RRF -> cross-encoder]
    RT --> G{Evidence grader}
    G -- "relevant, Quick / Pro" --> GEN[Answer writer<br/>numbered citations]
    G -- "relevant, Deep" --> WA[Web research] --> GEN
    G -- none, retry < 2 --> RW[Query rewriter] --> RT
    G -- none, retry = 2 --> W --> GEN
    GEN --> H{Hallucination guard}
    H -- grounded --> REL[Related questions] --> E
    H -- hallucinated, retry < 2 --> GEN
    H -- otherwise --> F[Safe fallback] --> REL
""",
        alt="Agent workflow: thread memory, router, research planner for Pro and Deep modes, hybrid retrieval, grader with rewrite loop, web research and fallback, answer writer, hallucination guard with retry, safe fallback, related questions",
    )

st.subheader("Configuration", anchor=False)
config_col, models_col = st.columns(2, gap="medium")
with config_col.container(border=True, height="stretch"):
    st.markdown("**Retrieval and self-correction**")
    st.table(
        pd.DataFrame(
            {
                "Setting": ["Chunk size", "Chunk overlap", "Fusion depth (RRF top-k)", "Rerank depth (to agents)", "Self-correction budget", "Web results"],
                "Value": [
                    f"{settings.chunk_size} chars",
                    f"{settings.chunk_overlap} chars",
                    str(settings.fusion_top_k),
                    str(settings.rerank_top_k),
                    ui.plural(settings.max_retries, "retry").replace("retrys", "retries"),
                    str(settings.web_search_results),
                ],
            }
        ).set_index("Setting"),
        alt="Retrieval and self-correction settings",
    )
with models_col.container(border=True, height="stretch"):
    st.markdown("**Models and storage**")
    st.table(
        pd.DataFrame(
            {
                "Component": ["Embeddings", "Reranker", "Evaluation judge", "Collection", "Vector store path"],
                "Value": [
                    settings.embedding_model,
                    settings.reranker_model,
                    settings.eval_llm_model,
                    settings.collection_name,
                    settings.qdrant_url or str(settings.qdrant_path),
                ],
            }
        ).set_index("Component"),
        alt="Embedding, reranker and judge models and storage locations",
    )
st.caption("Change these values in `.env` and restart the app.")
