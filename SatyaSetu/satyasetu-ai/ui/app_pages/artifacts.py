"""Artifacts: saved answers, Deep Research reports and your own notes - view, edit, download."""

from __future__ import annotations

import html
import re
from datetime import datetime
from typing import Any, Dict, Optional

import streamlit as st

import satya_ui as ui

user_lib = ui.lib()

KINDS = {"report": ("Report", ":material/article:", "violet"), "answer": ("Answer", ":material/question_answer:", "blue"),
         "note": ("Note", ":material/sticky_note_2:", "orange")}


def _when(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d %b %Y, %H:%M")
    except (TypeError, ValueError):
        return "-"


def as_html(artifact: Dict[str, Any]) -> str:
    """Self-contained, printable HTML (open in a browser, Print -> Save as PDF)."""
    body = []
    for block in re.split(r"\n{2,}", artifact.get("content", "")):
        text = html.escape(block.strip())
        if not text:
            continue
        if text.startswith("### "):
            body.append(f"<h3>{text[4:]}</h3>")
        elif text.startswith("## "):
            body.append(f"<h2>{text[3:]}</h2>")
        elif text.startswith("# "):
            body.append(f"<h1>{text[2:]}</h1>")
        else:
            text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
            body.append("<p>" + text.replace("\n", "<br>") + "</p>")
    title = html.escape(artifact.get("title", "Artifact"))
    return (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title>"
            "<style>body{font-family:system-ui,sans-serif;max-width:760px;margin:40px auto;line-height:1.6;"
            "color:#1f2937;padding:0 16px}h1,h2,h3{color:#312e81}</style></head><body>"
            + "".join(body) + "<hr><p style='color:#6b7280'>Generated with SatyaSetu AI</p></body></html>")


@st.dialog("Artifact", width="large", icon=":material/inventory_2:")
def open_artifact(artifact_id: str) -> None:
    artifact = user_lib.get_artifact(artifact_id)
    if not artifact:
        st.error("This artifact no longer exists.", icon=":material/error:")
        return
    view, edit = st.tabs([":material/visibility: Preview", ":material/edit: Edit"])
    with view:
        st.markdown(artifact["content"])
    with edit, st.form(f"edit_{artifact_id}", border=False):
        title = st.text_input("Title", value=artifact["title"], max_chars=120)
        content = st.text_area("Content (markdown)", value=artifact["content"], height=360, max_chars=100_000)
        if st.form_submit_button("Save changes", type="primary", icon=":material/save:"):
            user_lib.save_artifact({**artifact, "title": title, "content": content})
            st.toast("Artifact saved.", icon=":material/check:")
            st.rerun()
    with st.container(horizontal=True, gap="small"):
        st.download_button("Markdown", artifact["content"], file_name=f"{artifact_id}.md", mime="text/markdown",
                           icon=":material/download:", on_click="ignore")
        st.download_button("HTML (printable)", as_html(artifact), file_name=f"{artifact_id}.html", mime="text/html",
                           icon=":material/print:", on_click="ignore")


@st.dialog("New note", width="large", icon=":material/sticky_note_2:")
def new_note() -> None:
    with st.form("new_note", border=False):
        title = st.text_input("Title", max_chars=120)
        content = st.text_area("Content (markdown)", height=300, max_chars=100_000)
        if st.form_submit_button("Create", type="primary", icon=":material/add:"):
            if not title.strip():
                st.error("Give the note a title.", icon=":material/error:")
                return
            user_lib.save_artifact({"title": title, "content": content, "kind": "note"})
            st.rerun()


@st.dialog("Delete artifact?", icon=":material/delete:")
def confirm_delete(artifact: Dict[str, Any]) -> None:
    st.markdown(f"**{ui.escape_md(artifact['title'])}** will be deleted. This cannot be undone.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete", type="primary", icon=":material/delete:"):
            user_lib.delete_artifact(artifact["id"])
            st.rerun()


with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    st.title("Artifacts", anchor=False, width="content")
    if st.button("New note", icon=":material/add:", type="primary"):
        new_note()
st.caption("Answers you saved, Deep Research reports (saved automatically) and your own notes."
           + (" Guest mode: kept for this browser session only." if ui.is_guest() else ""))

artifacts = user_lib.list_artifacts()
if not artifacts:
    st.info("Nothing here yet. Use **Save** under any answer, or run a Deep Research search.",
            icon=":material/inventory_2:")
    st.stop()

with st.container(horizontal=True, gap="small", vertical_alignment="bottom"):
    query = st.text_input("Search artifacts", placeholder="Search titles and content", icon=":material/search:",
                          label_visibility="collapsed")
    kinds = st.pills("Type", list(KINDS), selection_mode="multi", label_visibility="collapsed",
                     format_func=lambda k: f"{KINDS[k][1]} {KINDS[k][0]}")
needle = (query or "").lower().strip()
shown = [a for a in artifacts
         if (not kinds or a.get("kind", "answer") in kinds)
         and (not needle or needle in a["title"].lower() or needle in a.get("content", "").lower())]
if not shown:
    st.caption("No artifacts match.")

cols = st.columns(3, gap="medium")
for i, artifact in enumerate(shown):
    label, icon, color = KINDS.get(artifact.get("kind", "answer"), KINDS["answer"])
    with cols[i % 3].container(border=True, height="stretch", gap="xsmall"):
        st.badge(label, icon=icon, color=color)
        st.markdown(f"**{ui.escape_md(artifact['title'][:90])}**")
        st.caption(ui._snippet(re.sub(r"[#*_`>\[\]]", "", artifact.get("content", "")), 140))
        st.caption(_when(artifact.get("updated", "")))
        with st.container(horizontal=True, gap="small"):
            if st.button("Open", icon=":material/open_in_new:", type="tertiary", key=f"open_{artifact['id']}"):
                open_artifact(artifact["id"])
            if st.button("", icon=":material/delete:", type="tertiary", key=f"del_{artifact['id']}", help="Delete"):
                confirm_delete(artifact)
