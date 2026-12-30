"""Plugins: tools the Assistant can use, and the integrations behind the workspace."""

from __future__ import annotations

import streamlit as st

import accounts
import chat_engine
import quota_view
import satya_ui as ui
from src import db
from src.cache import redis_layer
from src.config import (cooldown_status, get_settings, llm_status, optional_provider_status, qdrant_describe,
                        qdrant_is_remote, short_model)
from src.storage import object_store

st.title("Plugins", anchor=False)
st.caption("Choose which tools the Assistant uses by default. Every plugin here is free; none needs a paid API.")

prof = ui.profile()
status = llm_status()
n_docs = len(ui.indexed_sources())


def save_defaults() -> None:
    plugins = {key: bool(st.session_state.get(f"plugin_{key}")) for key in chat_engine.PLUGINS}
    ui.update_profile(profile_fields={"plugins": plugins})
    st.session_state.plugins_sel = [k for k, on in plugins.items() if on]
    st.toast("Default plugins saved for this session." if ui.is_guest() else "Default plugins saved.",
             icon=":material/check:")


if ui.is_guest():
    st.caption(f":material/timer: {ui.GUEST_NOTE}")
st.subheader("Assistant tools", anchor=False)
details = {
    "web": "Internet access via DuckDuckGo. Sources are numbered and cited in the reply.",
    "knowledge": f"{ui.plural(n_docs, 'indexed document')} in the knowledge base."
                 if n_docs else "The knowledge base is empty: add PDFs on the Knowledge base page.",
}
for key, plugin in chat_engine.PLUGINS.items():
    with st.container(border=True):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown(f"{plugin['icon']} **{plugin['label']}**", width="content")
            st.toggle("On by default", value=bool((prof.get("plugins") or {}).get(key)), key=f"plugin_{key}",
                      on_change=save_defaults)
        st.caption(plugin["description"])
        st.caption(details[key])

st.subheader("Built-in capabilities", anchor=False)
sso_state, sso_issue = accounts.sso_status()
sso_ready = sso_state == "ready"
rows = [
    (":material/mic:", "Voice input", "Record a question in the ask box; Groq Whisper turns it into text.",
     status["groq_ready"], "Needs GROQ_API_KEY"),
    (":material/attach_file:", "File attachments",
     "Search indexes attached PDFs and answers from them; Assistant reads PDF, TXT, MD and CSV files.", True, ""),
    (":material/bolt:", "Automations", "Scheduled prompts that run while the server is running.", True, ""),
    (":material/swap_horiz:", "Model fallback", "If Groq fails or rate-limits, requests retry on Gemini.",
     status["groq_ready"] and status["gemini_ready"], "Needs both GROQ_API_KEY and GOOGLE_API_KEY"),
    (":material/key:", "Single sign-on",
     f"\"Continue with {accounts.sso_label()}\" is on the sign-in screen; new users get an account automatically."
     if sso_ready else "Company sign-in with Google, Microsoft or any OpenID Connect provider.",
     sso_ready, sso_issue or "Add an [auth] section with your OpenID Connect client to the app's secrets "
                           "(.streamlit/secrets.toml, or App settings → Secrets on Streamlit Cloud)"),
    (":material/database:", "Durable storage",
     "Accounts, sessions, projects, teammates, automations, artifacts, usage and photos are kept in "
     f"{db.describe()} and survive restarts.", db.is_postgres(),
     "Add DATABASE_URL (for example a free Supabase Postgres) to the app's secrets"),
    (":material/hub:", "Cloud vector database",
     f"Document search runs on {qdrant_describe()}, shared by every server and kept across restarts."
     if qdrant_is_remote() else "Document search runs on an embedded Qdrant on this server's disk.",
     qdrant_is_remote(), "Add QDRANT_URL and QDRANT_API_KEY (a free Qdrant Cloud cluster) to the app's secrets"),
    (":material/cloud_upload:", "Document backup",
     f"Uploaded PDFs are copied to {object_store.describe()} and restored automatically after a restart."
     if object_store.configured() else "Uploaded PDFs are kept on this server's disk only.",
     object_store.configured(), "Add SUPABASE_URL and SUPABASE_SERVICE_KEY (free Supabase Storage) to the app's secrets"),
    (":material/bolt:", "Instant answers and fair use",
     f"Verified answers to repeated questions are reused for everyone via {redis_layer.describe()}, and "
     "question limits per minute keep the free models available for all.",
     redis_layer.configured(), "Add REDIS_URL (a free Upstash Redis database) to share the cache and limits "
                               "across servers; without it they work per server"),
]
for icon, name, description, ready, needs in rows:
    with st.container(border=True):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown(f"{icon} **{name}**", width="content")
            if ready:
                st.badge("Ready", icon=":material/check_circle:", color="green")
            elif name == "Single sign-on" and sso_state == "incomplete":
                st.badge("Needs attention", icon=":material/warning:", color="orange", help=needs)
            else:
                st.badge("Not configured", icon=":material/info:", color="gray", help=needs)
        st.caption(description)
        if name == "Single sign-on" and sso_state == "incomplete":
            st.caption(f":material/warning: {sso_issue}")

st.subheader("Free model providers", anchor=False)
st.caption("Requests try these in order and skip any provider that is rate-limited or down for a short cool-down. "
           "Optional providers join the fallback chain only when their free key is set; keys are never shown here.")
settings = get_settings()
cooling = cooldown_status()
providers = [
    (":material/bolt:", "Groq", "Main free models (GPT-OSS 120B / 20B, Qwen) and Whisper speech-to-text.",
     status["groq_ready"], "GROQ_API_KEY", False),
    (":material/auto_awesome:", "Google Gemini",
     "Translation, long context and fallback (Flash-Lite, Helium"
     + (f", spare {settings.gemini_spare_model}" if settings.gemini_spare_model else "") + ").",
     status["gemini_ready"], "GOOGLE_API_KEY", True),
]
for row in optional_provider_status(settings):
    providers.append((":material/cloud:", row["label"], "Free fallback models: " + ", ".join(row["models"]) + ".",
                      row["ready"], " + ".join(row["env"]), True))
providers.append((":material/sort:", "Cohere reranker",
                  "Re-orders document passages with Cohere Rerank on top of the local cross-encoder.",
                  bool(settings.cohere_api_key), "COHERE_API_KEY", True))
for icon, name, description, ready, env, optional in providers:
    with st.container(border=True):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown(f"{icon} **{name}**", width="content")
            if ready:
                st.badge("Ready", icon=":material/check_circle:", color="green")
            elif optional:
                st.badge("Not configured (optional)", icon=":material/info:", color="gray",
                         help=f"Add {env} to the app's secrets to turn it on")
            else:
                st.badge("Not configured", icon=":material/warning:", color="orange", help=f"Add {env}")
        st.caption(description)
if cooling:
    st.caption(":material/schedule: Cooling down now: " + ", ".join(
        f"{short_model(m)} ({info['reason']}, {info['seconds_left']:.0f}s)" for m, info in cooling.items()))

st.subheader("Your own free API key", anchor=False)
if ui.unlimited():
    st.caption(":material/all_inclusive: You have unlimited access as an admin, so you don't need your own key. "
               "Other people can add theirs here when the shared free quota runs low.")
else:
    st.caption("Optional. When the shared free quota runs low, questions can use your own free Groq or Gemini key "
               "instead: they then skip the daily allowance and never use the shared quota.")
quota_view.byok_panel("plugins")
