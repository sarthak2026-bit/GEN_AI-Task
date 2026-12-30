"""Automations: saved prompts that run on a schedule and land in the user's sessions.

A single daemon thread per server process checks every minute for due
automations. They run only while the console server is running; a run that
was missed while it was stopped happens once at the next start. With several
servers on one database, each due run is claimed once (see `claim`), so it
runs on exactly one of them.
Set SATYASETU_SCHEDULER=0 to disable the background thread.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, Optional

import accounts
import chat_engine
import library
import sqlalchemy as sa
from src import db

logger = logging.getLogger("satyasetu.scheduler")

SCHEDULES = {"hourly": "Every hour", "daily": "Every day", "weekdays": "Every weekday", "weekly": "Every week"}
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_run_lock = threading.Lock()


def next_run(automation: Dict[str, Any], after: Optional[datetime] = None) -> datetime:
    """Next time the automation is due, strictly after `after`."""
    after = after or datetime.now()
    schedule = automation.get("schedule", "daily")
    if schedule == "hourly":
        return after.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    hour, minute = (int(x) for x in str(automation.get("time", "09:00")).split(":")[:2])
    candidate = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if candidate <= after:
        candidate += timedelta(days=1)
    if schedule == "weekdays":
        while candidate.weekday() >= 5:
            candidate += timedelta(days=1)
    elif schedule == "weekly":
        target = int(automation.get("weekday", 0))
        while candidate.weekday() != target:
            candidate += timedelta(days=1)
    return candidate


def describe(automation: Dict[str, Any]) -> str:
    schedule = automation.get("schedule", "daily")
    if schedule == "hourly":
        return "Every hour"
    at = automation.get("time", "09:00")
    if schedule == "weekly":
        return f"Every {WEEKDAYS[int(automation.get('weekday', 0))]} at {at}"
    return f"{SCHEDULES[schedule]} at {at}"


def run_automation(user_id: Optional[str], automation: Dict[str, Any], *, lib: Optional[library.UserLibrary] = None,
                   profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Run one automation now and save the result as a session. Returns the updated automation.

    Pass `lib` and `profile` for a guest (an in-memory GuestLibrary); otherwise they are loaded for `user_id`.
    """
    if lib is None:
        lib = library.UserLibrary(user_id)
    if profile is None:
        profile = (accounts.get_user(user_id) or {}).get("profile") or {}
    project = lib.projects.get(automation.get("project_id"))
    teammate = lib.teammates.get(automation.get("teammate_id"))
    prompt = automation["prompt"]
    # The automation's owner searches their own personal Knowledge Base (plus the shared documents); a guest
    # automation, only the shared ones.
    kb_owner = None if accounts.is_guest({"id": user_id or ""}) or not user_id else user_id
    started = time.perf_counter()
    message_id = library.new_id()
    try:
        if automation.get("kind", "search") == "search":
            from src.graph import run_query

            result = run_query(
                prompt, mode=automation.get("search_mode", "quick"),
                space_instructions=chat_engine.personalization(profile, project),
                source_filter=(project or {}).get("sources") or None, model=automation.get("model"),
                kb_owner=kb_owner,
            )
            answer = {"id": message_id, "role": "assistant", "kind": "search", "content": result["answer"],
                      "result": result, "steps": [], "seconds": result["latency_ms"] / 1000}
            usage = result.get("usage", {})
        else:
            plugins = (teammate or {}).get("plugins") or profile.get("plugins") or {}
            docs = chat_engine.gather_sources(prompt, plugins, (project or {}).get("sources"), owner=kb_owner)
            usage: Dict[str, int] = {}
            messages = chat_engine.build_messages(
                [], prompt, instructions=chat_engine.personalization(profile, project, teammate), docs=docs)
            model = (teammate or {}).get("model") or automation.get("model")
            text = chat_engine.reply(messages, model=model, usage=usage)
            from src.agents.nodes import extract_citations

            # Same shape as an Assistant answer on the Ask page: every renderer reads message["result"].
            answer = {"id": message_id, "role": "assistant", "kind": "assistant", "content": text,
                      "documents": docs, "seconds": time.perf_counter() - started, "usage": usage,
                      "result": {"question": prompt, "documents": docs, "citations": extract_citations(text, docs),
                                 "mode": "assistant", "model": model}}
        thread = library.new_thread(space_id=automation.get("project_id"), teammate_id=automation.get("teammate_id"))
        thread["title"] = f"{automation['name']} · {datetime.now():%d %b %H:%M}"
        thread["automation_id"] = automation["id"]
        thread["messages"] = [{"id": library.new_id(), "role": "user", "content": prompt}, answer]
        lib.save_thread(thread)
        from src.config import usage_fields

        lib.log_usage({"kind": "automation", "mode": automation.get("search_mode", "assistant"),
                       "model": automation.get("model") or "default",
                       "latency_ms": int((time.perf_counter() - started) * 1000), **usage_fields(usage)})
        status, thread_id = "ok", thread["id"]
    except Exception as exc:  # keep the scheduler alive; report on the Automations page
        logger.exception("Automation %s failed", automation.get("id"))
        status, thread_id = f"error: {exc.__class__.__name__}: {exc}"[:300], None
    automation = dict(automation)
    automation["last_run"] = library.now()
    automation["last_status"] = status
    automation["next_run"] = next_run(automation).isoformat(timespec="minutes")
    automation["runs"] = (automation.get("runs") or []) + [{"time": automation["last_run"], "status": status,
                                                             "thread_id": thread_id}]
    return lib.save_automation(automation)


def claim(automation: Dict[str, Any]) -> bool:
    """Claim this automation's current due time, once across every server sharing the database.

    The claim is a row in app_meta whose key names the automation and its due time: the first server to insert
    it runs the automation, every other replica (and this one, if saving the result failed and the old due time
    is still stored) gets a duplicate-key error and skips it. So a run is never repeated and never billed twice.
    """
    key = f"run:{automation['id']}:{automation['next_run']}"[:64]
    try:
        with db.db_conn() as conn:
            conn.execute(sa.insert(db.app_meta).values(key=key, value=library.now()))
        return True
    except sa.exc.IntegrityError:
        return False


def run_due(now: Optional[datetime] = None) -> int:
    """Run every enabled automation whose time has come. Returns how many ran.

    One user's broken automation (or a database blip while loading one user) never stops the others."""
    now = now or datetime.now()
    ran = 0
    with _run_lock:
        for user_id in library.all_user_ids():
            try:
                lib = library.UserLibrary(user_id)
                automations = lib.automations.all()
            except Exception:
                logger.exception("Could not load the automations of %s", user_id)
                continue
            for automation in automations:
                try:
                    if not automation.get("enabled", True) or not automation.get("next_run"):
                        continue
                    if datetime.fromisoformat(automation["next_run"]) <= now and claim(automation):
                        run_automation(user_id, automation, lib=lib)
                        ran += 1
                except Exception:
                    logger.exception("Automation %s could not run", automation.get("id"))
    return ran


def _loop(interval: int) -> None:
    while True:
        try:
            run_due()
        except Exception:
            logger.exception("Scheduler tick failed")
        time.sleep(interval)


def start(interval: int = 60) -> Optional[threading.Thread]:
    if os.getenv("SATYASETU_SCHEDULER", "1") == "0":
        return None
    thread = threading.Thread(target=_loop, args=(interval,), name="satyasetu-scheduler", daemon=True)
    thread.start()
    return thread
