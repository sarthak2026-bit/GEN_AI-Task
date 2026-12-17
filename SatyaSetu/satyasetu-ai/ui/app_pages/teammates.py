"""Teammates: saved assistants with their own instructions, plugins and model (like custom GPTs or Gems)."""

from __future__ import annotations

from typing import Any, Dict, Optional

import streamlit as st

import chat_engine
import satya_ui as ui
from src.config import MODEL_CATALOG

user_lib = ui.lib()

ICONS = {
    ":material/smart_toy:": "Robot", ":material/gavel:": "Legal", ":material/shield:": "Security",
    ":material/payments:": "Finance", ":material/groups:": "People", ":material/code:": "Engineering",
    ":material/edit_note:": "Writer", ":material/school:": "Tutor", ":material/analytics:": "Analyst",
}

TEMPLATES: Dict[str, Dict[str, Any]] = {
    "Policy explainer": {
        "icon": ":material/groups:", "description": "Explains HR policies in plain language for new joiners.",
        "instructions": "You help new employees understand company HR policies. Use simple language, short "
                        "bullets and a friendly tone. Always say which policy a rule comes from. If the "
                        "knowledge base does not cover something, tell them to contact HR.",
        "plugins": {"knowledge": True, "web": False},
        "starters": ["How does leave carry-forward work?", "What should I do in my first week?"],
    },
    "Compliance reviewer": {
        "icon": ":material/gavel:", "description": "Checks a draft process or document against policy.",
        "instructions": "You review text the user pastes against company compliance, KYC/AML and security "
                        "policies. Output a table: Issue | Policy reference | Severity | Fix. Be precise and "
                        "never approve something the sources do not support.",
        "plugins": {"knowledge": True, "web": False},
        "starters": ["Review this onboarding checklist for KYC gaps:"],
    },
    "Security news analyst": {
        "icon": ":material/shield:", "description": "Summarises current cyber threats and what they mean for us.",
        "instructions": "You track cybersecurity news. For each topic give: what happened, who is affected, "
                        "and concrete actions for a fintech security team. Cite every fact.",
        "plugins": {"knowledge": False, "web": True},
        "starters": ["What are this week's biggest security incidents?"],
    },
    "Email writer": {
        "icon": ":material/edit_note:", "description": "Drafts clear, professional workplace emails.",
        "instructions": "You draft concise, polite, professional emails. Ask for missing details only if "
                        "essential. Provide a subject line and the email body.",
        "plugins": {"knowledge": False, "web": False},
        "starters": ["Write an email asking my manager for 3 days of leave"],
    },
}


def chat_with(mate_id: str) -> None:
    ui.new_thread(space_id=None, teammate_id=mate_id)
    st.session_state.goto_ask = True


@st.dialog("Teammate", width="large", icon=":material/smart_toy:")
def edit_mate(mate: Optional[Dict[str, Any]] = None) -> None:
    mate = mate or {}
    models = {m["id"]: m for m in MODEL_CATALOG}
    with st.form("mate_form", border=False):
        name_col, icon_col = st.columns([3, 2])
        name = name_col.text_input("Name", value=mate.get("name", ""), max_chars=40, placeholder="e.g. Policy explainer")
        icons = list(ICONS)
        icon = icon_col.selectbox("Icon", icons, index=icons.index(mate.get("icon")) if mate.get("icon") in icons else 0,
                                  format_func=lambda i: f"{i} {ICONS[i]}")
        description = st.text_input("Description", value=mate.get("description", ""), max_chars=160,
                                    placeholder="What this teammate is for")
        instructions = st.text_area(
            "Instructions", value=mate.get("instructions", ""), max_chars=4000, height=180,
            placeholder="Who is this teammate, what does it do, and how should it answer?",
            help="Sent as the teammate's system instructions on every message.",
        )
        plugins_col, model_col = st.columns(2)
        current = mate.get("plugins") or {"knowledge": True}
        enabled = plugins_col.pills(
            "Plugins", list(chat_engine.PLUGINS), selection_mode="multi",
            default=[k for k, on in current.items() if on and k in chat_engine.PLUGINS],
            format_func=lambda k: f"{chat_engine.PLUGINS[k]['icon']} {chat_engine.PLUGINS[k]['label']}",
        )
        model_ids = list(models)
        model = model_col.selectbox("Model", model_ids,
                                    index=model_ids.index(mate.get("model")) if mate.get("model") in model_ids else 0,
                                    format_func=lambda m: f"{models[m]['label']} · {models[m]['note']}")
        starters = st.text_area("Conversation starters (one per line, up to 4)",
                                value="\n".join(mate.get("starters") or []), height=100, max_chars=500)
        if st.form_submit_button("Save teammate", type="primary", icon=":material/save:"):
            if not name.strip() or not instructions.strip():
                st.error("A teammate needs a name and instructions.", icon=":material/error:")
                return
            saved = user_lib.save_teammate({
                **mate, "name": name, "icon": icon, "description": description, "instructions": instructions,
                "plugins": {k: k in (enabled or []) for k in chat_engine.PLUGINS}, "model": model,
                "starters": starters.splitlines(),
            })
            st.toast(f"Saved {saved['name']}.", icon=":material/check:")
            st.rerun()


@st.dialog("Delete teammate?", icon=":material/delete:")
def confirm_delete(mate: Dict[str, Any]) -> None:
    st.markdown(f"**{ui.escape_md(mate['name'])}** will be deleted. Past sessions with it are kept.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete", type="primary", icon=":material/delete:"):
            user_lib.teammates.delete(mate["id"])
            st.rerun()


with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    st.title("Teammates", anchor=False, width="content")
    if st.button("New teammate", icon=":material/add:", type="primary"):
        edit_mate()
st.caption("Persistent assistants that work the way you want: their own instructions, plugins and model. "
           "Start a session with one from here or from the sidebar.")

mates = user_lib.teammates.all()
if not mates:
    st.markdown("**Start from a template**")
    cols = st.columns(2, gap="medium")
    for i, (title, template) in enumerate(TEMPLATES.items()):
        with cols[i % 2].container(border=True, height="stretch"):
            st.markdown(f"{template['icon']} **{title}**")
            st.caption(template["description"])
            if st.button("Use template", icon=":material/add:", type="tertiary", key=f"tpl_{i}"):
                edit_mate({"name": title, **template})
else:
    cols = st.columns(2, gap="medium")
    for i, mate in enumerate(reversed(mates)):
        with cols[i % 2].container(border=True, height="stretch"):
            with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
                st.markdown(f"{mate.get('icon') or ':material/smart_toy:'} **{ui.escape_md(mate['name'])}**",
                            width="content")
                action = st.menu_button(":material/more_vert:", ["Edit", "Delete"], type="tertiary",
                                        key=f"mate_menu_{mate['id']}", help="More options")
                if action == "Edit":
                    edit_mate(mate)
                elif action == "Delete":
                    confirm_delete(mate)
            st.caption(mate.get("description") or "No description")
            with st.container(horizontal=True, gap="small"):
                for key, on in (mate.get("plugins") or {}).items():
                    if on and key in chat_engine.PLUGINS:
                        st.badge(chat_engine.PLUGINS[key]["label"], icon=chat_engine.PLUGINS[key]["icon"], color="blue")
                st.badge(ui.model_label(mate.get("model")), icon=":material/neurology:", color="gray")
            st.button("Chat", icon=":material/chat:", type="primary", key=f"chat_{mate['id']}",
                      on_click=chat_with, args=(mate["id"],))
    with st.expander("Templates"):
        for i, (title, template) in enumerate(TEMPLATES.items()):
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(f"{template['icon']} **{title}** · :gray[{template['description']}]", width="content")
                if st.button("Use", type="tertiary", key=f"tpl2_{i}"):
                    edit_mate({"name": title, **template})
