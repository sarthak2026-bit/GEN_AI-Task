"""Automations: prompts that run on a schedule and drop their answer into your sessions."""

from __future__ import annotations

from datetime import datetime, time as dtime
from typing import Any, Dict, Optional

import streamlit as st

import satya_ui as ui
import scheduler

user_lib = ui.lib()
projects = {p["id"]: p for p in user_lib.projects.all()}
mates = {m["id"]: m for m in user_lib.teammates.all()}

EXAMPLES = [
    ("Daily security brief", "Summarise today's most important cybersecurity incidents and what a fintech security team should do about them.", "assistant", "daily"),
    ("Weekly policy refresher", "Give a 5-bullet refresher of the key leave and conduct rules employees most often get wrong.", "search", "weekly"),
]


def _when(stamp: Optional[str]) -> str:
    if not stamp:
        return "-"
    try:
        return datetime.fromisoformat(stamp).strftime("%d %b, %H:%M")
    except ValueError:
        return stamp


def open_session(thread_id: str) -> None:
    st.session_state.pop("threads", None)  # reload: the scheduler saved new sessions on disk
    ui.open_thread(thread_id)
    st.session_state.goto_ask = True


@st.dialog("Automation", width="large", icon=":material/bolt:")
def edit_automation(auto: Optional[Dict[str, Any]] = None) -> None:
    auto = auto or {}
    with st.form("automation_form", border=False):
        name = st.text_input("Name", value=auto.get("name", ""), max_chars=60, placeholder="e.g. Daily security brief")
        prompt = st.text_area("Prompt", value=auto.get("prompt", ""), max_chars=2000, height=120,
                              placeholder="What should run each time?")
        kind_col, mode_col = st.columns(2)
        kinds = ["search", "assistant"]
        kind = kind_col.segmented_control(
            "Run as", kinds, default=auto.get("kind", "search"), required=True,
            format_func=lambda k: ":material/search: Search" if k == "search" else ":material/auto_awesome: Assistant",
        )
        depth = mode_col.segmented_control("Search depth", list(ui.MODES), default=auto.get("search_mode", "quick"),
                                           required=True, format_func=lambda m: ui.MODES[m][0],
                                           help="Used when running as Search.")
        sched_col, time_col, day_col = st.columns(3)
        schedules = list(scheduler.SCHEDULES)
        schedule = sched_col.selectbox("Repeat", schedules, index=schedules.index(auto.get("schedule", "daily")),
                                       format_func=lambda s: scheduler.SCHEDULES[s])
        hh, mm = (int(x) for x in auto.get("time", "09:00").split(":"))
        at = time_col.time_input("Time", value=dtime(hh, mm), step=900, help="Ignored for hourly automations.")
        weekday = day_col.selectbox("Day", range(7), index=int(auto.get("weekday", 0)),
                                    format_func=lambda d: scheduler.WEEKDAYS[d], help="For weekly automations.")
        proj_col, mate_col = st.columns(2)
        project = proj_col.selectbox("Project", [None, *projects], index=([None, *projects].index(auto.get("project_id"))
                                     if auto.get("project_id") in projects else 0),
                                     format_func=lambda p: projects[p]["name"] if p else "No project")
        mate = mate_col.selectbox("Teammate (Assistant runs)", [None, *mates],
                                  index=([None, *mates].index(auto.get("teammate_id")) if auto.get("teammate_id") in mates else 0),
                                  format_func=lambda m: mates[m]["name"] if m else "None")
        enabled = st.toggle("Enabled", value=auto.get("enabled", True))
        if st.form_submit_button("Save automation", type="primary", icon=":material/save:"):
            if not name.strip() or not prompt.strip():
                st.error("Give the automation a name and a prompt.", icon=":material/error:")
                return
            record = {**auto, "name": name, "prompt": prompt, "kind": kind, "search_mode": depth,
                      "schedule": schedule, "time": at.strftime("%H:%M"), "weekday": int(weekday),
                      "project_id": project, "teammate_id": mate if kind == "assistant" else None,
                      "enabled": enabled}
            record["next_run"] = scheduler.next_run(record).isoformat(timespec="minutes")
            user_lib.save_automation(record)
            st.toast("Automation saved.", icon=":material/check:")
            st.rerun()


@st.dialog("Delete automation?", icon=":material/delete:")
def confirm_delete(auto: Dict[str, Any]) -> None:
    st.markdown(f"**{ui.escape_md(auto['name'])}** stops running. Sessions it created are kept.")
    with st.container(horizontal=True, horizontal_alignment="right"):
        if st.button("Cancel", type="tertiary"):
            st.rerun()
        if st.button("Delete", type="primary", icon=":material/delete:"):
            user_lib.automations.delete(auto["id"])
            st.rerun()


def toggle(auto: Dict[str, Any]) -> None:
    enabled = st.session_state[f"enabled_{auto['id']}"]
    record = {**auto, "enabled": enabled}
    if enabled:
        record["next_run"] = scheduler.next_run(record).isoformat(timespec="minutes")
    user_lib.save_automation(record)


with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    st.title("Automations", anchor=False, width="content")
    if st.button("New automation", icon=":material/add:", type="primary"):
        edit_automation()
st.caption("Recurring prompts that run while the SatyaSetu server is running. Each run is saved as a session "
           "you can open from here or from the sidebar.")
if ui.is_guest():
    st.caption(":material/timer: Guest mode: automations run only when you press **Run now**, and they are "
               "cleared when you leave. Create a free account for scheduled runs.")

automations = user_lib.automations.all()
if not automations:
    st.info("No automations yet. Start from an example or create your own.", icon=":material/bolt:")
    for i, (name, prompt, kind, schedule) in enumerate(EXAMPLES):
        with st.container(border=True):
            st.markdown(f"**{name}** · :gray[{scheduler.SCHEDULES[schedule]} at 09:00]")
            st.caption(prompt)
            if st.button("Use example", icon=":material/add:", type="tertiary", key=f"ex_{i}"):
                edit_automation({"name": name, "prompt": prompt, "kind": kind, "schedule": schedule, "time": "09:00"})

for auto in reversed(automations):
    with st.container(border=True, gap="xsmall"):
        with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
            st.markdown(f":material/bolt: **{ui.escape_md(auto['name'])}**", width="content")
            with st.container(horizontal=True, gap="small", width="content", vertical_alignment="center"):
                st.toggle("Enabled", value=auto.get("enabled", True), key=f"enabled_{auto['id']}",
                          on_change=toggle, args=(auto,), label_visibility="collapsed")
                if st.button("Run now", icon=":material/play_arrow:", type="tertiary", key=f"run_{auto['id']}"):
                    with st.spinner(f"Running {auto['name']}..."):
                        if ui.is_guest():
                            scheduler.run_automation(None, auto, lib=user_lib, profile=ui.profile())
                        else:
                            scheduler.run_automation(ui.current_user()["id"], auto)
                    st.session_state.pop("threads", None)  # reload sessions in the sidebar
                    st.rerun()
                action = st.menu_button(":material/more_vert:", ["Edit", "Delete"], type="tertiary",
                                        key=f"auto_menu_{auto['id']}", help="More options")
                if action == "Edit":
                    edit_automation(auto)
                elif action == "Delete":
                    confirm_delete(auto)
        st.caption(auto["prompt"])
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.badge(scheduler.describe(auto), icon=":material/schedule:", color="blue")
            st.badge("Search" if auto.get("kind", "search") == "search" else "Assistant",
                     icon=":material/search:" if auto.get("kind", "search") == "search" else ":material/auto_awesome:",
                     color="violet")
            if auto.get("enabled", True):
                st.caption(f"Next run {_when(auto.get('next_run'))}", width="content")
            status = auto.get("last_status")
            if status:
                ok = status == "ok"
                st.badge(f"Last run {_when(auto.get('last_run'))}", icon=":material/check:" if ok else ":material/error:",
                         color="green" if ok else "red", help=None if ok else status)
        runs = [r for r in reversed(auto.get("runs") or []) if r.get("thread_id")][:3]
        if runs:
            with st.container(horizontal=True, gap="small"):
                for r in runs:
                    st.button(f"Open {_when(r['time'])}", icon=":material/open_in_new:", type="tertiary",
                              key=f"open_{auto['id']}_{r['thread_id']}", on_click=open_session, args=(r["thread_id"],))
