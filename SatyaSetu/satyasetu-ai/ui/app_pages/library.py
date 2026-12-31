"""Library: saved sessions and Projects (workspaces with instructions and a document scope)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, Optional

import pandas as pd
import streamlit as st

import library
import satya_ui as ui

st.title("Library", anchor=False)
user_lib = ui.lib()
if ui.is_guest():
    st.caption(":material/timer: Guest mode: sessions and projects are kept for this browser session only. "
               "Create a free account to save them.")
else:
    st.caption("Every session is saved automatically. Projects group sessions under shared instructions and a "
               "document scope.")

ASSISTANT = "app_pages/assistant.py"


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d %b %Y, %H:%M")
    except (TypeError, ValueError):
        return "-"


def open_in_assistant(thread_id: str) -> None:
    ui.open_thread(thread_id)
    st.session_state.goto_assistant = True


def start_in_space(space_id: str) -> None:
    ui.new_thread(space_id=space_id)
    st.session_state.goto_assistant = True


@st.dialog("Delete session?", icon=":material/delete:")
def confirm_delete_thread(thread_id: str, title: str) -> None:
    st.markdown(f"**{ui.escape_md(title)}** and all its answers will be removed from the Library. This cannot be undone.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete session", type="primary", icon=":material/delete:"):
            ui.delete_thread(thread_id)
            st.toast("Session deleted.", icon=":material/delete:")
            st.rerun()


@st.dialog("Delete project?", icon=":material/delete:")
def confirm_delete_space(space: Dict[str, Any]) -> None:
    st.markdown(
        f"**{ui.escape_md(space['name'])}** will be deleted. Its sessions are kept and move to *No project*."
    )
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete project", type="primary", icon=":material/delete:"):
            user_lib.delete_project(space["id"])
            for t in ui.threads().values():
                if t.get("space_id") == space["id"]:
                    t["space_id"] = None
            if st.session_state.get("active_space") == space["id"]:
                st.session_state.active_space = None
            st.toast("Project deleted.", icon=":material/delete:")
            st.rerun()


@st.dialog("Project", width="large", icon=":material/folder:")
def edit_space(space: Optional[Dict[str, Any]] = None) -> None:
    space = space or {}
    available = ui.indexed_sources()
    with st.form("space_form", border=False):
        name = st.text_input("Name", value=space.get("name", ""), max_chars=60, placeholder="e.g. Semester 5 notes")
        description = st.text_input("Description", value=space.get("description", ""), max_chars=200,
                                    placeholder="What this project is for (optional)")
        instructions = st.text_area(
            "Custom instructions", value=space.get("instructions", ""), max_chars=2000, height=140,
            placeholder="e.g. Answer for line managers. Lead with the rule, then the exceptions. Keep it under 150 words.",
            help="Added to the answer writer's instructions for every question in this project. "
                 "They shape tone and format; they never override the citation and grounding rules.",
        )
        scope = st.multiselect(
            "Document scope", available, default=[s for s in space.get("sources", []) if s in available],
            placeholder="All indexed documents",
            help="Retrieval searches only these documents. Leave empty to search the whole knowledge base.",
        )
        if st.form_submit_button("Save project", type="primary", icon=":material/save:"):
            if not name.strip():
                st.error("Give the project a name.", icon=":material/error:")
                return
            saved = user_lib.save_project({**space, "name": name, "description": description,
                                        "instructions": instructions, "sources": scope})
            st.toast(f"Saved project “{saved['name']}”.", icon=":material/check:")
            st.rerun()


if st.session_state.pop("goto_assistant", False):
    st.switch_page(ASSISTANT)

spaces = {s["id"]: s for s in user_lib.projects.all()}
saved_threads = [t for t in reversed(ui.threads().values()) if t["messages"]]

tab_labels = [f":material/forum: Sessions · {len(saved_threads)}", f":material/folder: Projects · {len(spaces)}"]
open_projects = st.query_params.get("tab") == "projects"
if open_projects:
    del st.query_params["tab"]
threads_tab, spaces_tab = st.tabs(tab_labels, default=tab_labels[1] if open_projects else None)

# --- Threads -------------------------------------------------------------------------
with threads_tab:
    if not saved_threads:
        st.info("No saved sessions yet. Ask a question on the Ask page and it appears here.",
                icon=":material/forum:")
        st.page_link(ASSISTANT, label="Open Ask", icon=":material/forum:")
    else:
        with st.container(horizontal=True, vertical_alignment="bottom", gap="small"):
            search = st.text_input("Search sessions", placeholder="Search questions and answers",
                                   icon=":material/search:", label_visibility="collapsed", key="thread_search")
            space_filter = st.selectbox(
                "Project", ["all", None, *spaces], label_visibility="collapsed", key="thread_space_filter",
                format_func=lambda s: "All projects" if s == "all" else (spaces[s]["name"] if s else "No project"),
                width=220,
            )
        needle = (search or "").strip().lower()
        shown = [
            t for t in saved_threads
            if (space_filter == "all" or t.get("space_id") == space_filter)
            and (not needle or any(needle in str(m.get("content", "")).lower() for m in t["messages"]))
        ]
        if not shown:
            st.caption("No sessions match.")
        for t in shown:
            answers = [m for m in t["messages"] if m["role"] == "assistant"]
            last = answers[-1] if answers else None
            with st.container(border=True, gap="xsmall"):
                with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                    st.markdown(f"**{ui.escape_md(library.thread_title(t))}**", width="content")
                    with st.container(horizontal=True, gap="small", width="content"):
                        st.button("Open", icon=":material/open_in_new:", type="tertiary", key=f"open_{t['id']}",
                                  on_click=open_in_assistant, args=(t["id"],))
                        if st.button("", icon=":material/delete:", type="tertiary", key=f"del_{t['id']}",
                                     help="Delete session"):
                            confirm_delete_thread(t["id"], library.thread_title(t))
                if last:
                    st.markdown(f":gray[{ui.escape_md(ui._snippet(last['content'], 220))}]")
                with st.container(horizontal=True, gap="small", vertical_alignment="center"):
                    if t.get("space_id") in spaces:
                        st.badge(spaces[t["space_id"]]["name"], icon=":material/folder:", color="violet")
                    st.badge(ui.plural(len(answers), "answer"), icon=":material/forum:", color="gray")
                    if last:
                        st.badge(ui.mode_label(last["result"].get("mode", "quick")), icon=":material/tune:", color="gray")
                    st.caption(f"Updated {_when(t.get('updated', ''))}", width="content")

# --- Spaces --------------------------------------------------------------------------
with spaces_tab:
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.markdown("Projects keep related research together, with shared instructions and a document scope.",
                    width="content")
        if st.button("New project", icon=":material/add:", type="primary"):
            edit_space()
    if not spaces:
        st.info("No projects yet. Create one, for example *Semester 5 notes* scoped to your DBMS and OS notes.",
                icon=":material/folder:")
    counts = pd.Series([t.get("space_id") for t in saved_threads]).value_counts() if saved_threads else pd.Series(dtype=int)
    for sid, sp in spaces.items():
        with st.container(border=True, gap="xsmall"):
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(f":material/folder_special: **{ui.escape_md(sp['name'])}**", width="content")
                with st.container(horizontal=True, gap="small", width="content"):
                    st.button("New session", icon=":material/edit_square:", type="tertiary", key=f"start_{sid}",
                              on_click=start_in_space, args=(sid,))
                    action = st.menu_button(":material/more_vert:", ["Edit", "Delete"], type="tertiary",
                                            key=f"space_menu_{sid}", help="More options")
                    if action == "Edit":
                        edit_space(sp)
                    elif action == "Delete":
                        confirm_delete_space(sp)
            if sp.get("description"):
                st.caption(sp["description"])
            with st.container(horizontal=True, gap="small"):
                st.badge(ui.plural(int(counts.get(sid, 0)), "session"), icon=":material/forum:", color="gray")
                scope = sp.get("sources") or []
                st.badge(ui.plural(len(scope), "document") if scope else "All documents",
                         icon=":material/description:", color="blue",
                         help="\n".join(scope) if scope else "Searches the whole knowledge base")
                if sp.get("instructions"):
                    st.badge("Custom instructions", icon=":material/tune:", color="violet", help=sp["instructions"])
