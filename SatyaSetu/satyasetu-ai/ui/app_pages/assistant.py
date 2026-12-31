"""Ask: one session view for both ways of working.

* Search    - the verified answer engine (LangGraph): numbered citations, hallucination guard,
              Quick / Pro Search / Deep Research depth.
* Assistant - an open, streaming chat assistant (write, explain, brainstorm, code) with optional
              web / knowledge-base plugins. Teammates are saved Assistant personas.
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Optional

import streamlit as st

import chat_engine
import glass_theme
import library
import quota_view
import satya_ui as ui
from src.agents.nodes import extract_citations
from src import db
from src.cache import answer_cache
from src.config import APP_VERSION, VectorStoreLockedError, available_models, llm_status

st.set_page_config(layout="centered")

ATTACHMENT_QUESTION = "Summarize the key points of the attached document."
KINDS = {"search": ("Search", ":material/search:"), "assistant": ("Assistant", ":material/auto_awesome:")}
TEXT_TYPES = ["pdf", "txt", "md", "csv"]
NO_PROJECT = "none"

user_lib = ui.lib()
prof = ui.profile()
projects = {p["id"]: p for p in user_lib.projects.all()}
if st.session_state.get("active_space") not in projects:
    st.session_state.active_space = None
thread = ui.current_thread()
project = projects.get(thread.get("space_id") or "")
teammate = user_lib.teammates.get(thread.get("teammate_id"))
history = thread["messages"]


def switch_project() -> None:
    picked = st.session_state.space_picker
    ui.new_thread(space_id=None if picked == NO_PROJECT else picked, teammate_id=st.session_state.get("active_teammate"))


def thread_markdown(messages: List[Dict[str, Any]]) -> str:
    parts, question = [], ""
    for m in messages:
        if m["role"] == "user":
            question = m["content"]
        else:
            parts.append(ui.export_markdown(question, m))
    return "\n\n---\n\n".join(parts)


def save_artifact(question: str, message: Dict[str, Any], kind: str = "answer") -> None:
    user_lib.save_artifact({
        "title": question[:120], "kind": kind, "content": ui.export_markdown(question, message),
        "thread_id": thread["id"], "project_id": thread.get("space_id"),
    })


def on_save_artifact(question: str, message: Dict[str, Any]) -> None:
    save_artifact(question, message)
    st.toast("Saved to Artifacts.", icon=":material/inventory_2:")


# --- Settings shared by the home screen and the pinned ask bar ------------------------------------
ready = ui.llm_ready()
models = {m["id"]: m for m in available_models()} or {"default": {"id": "default", "label": "Auto", "note": ""}}
if st.session_state.get("model_pick") not in models:
    st.session_state.model_pick = prof.get("default_model") if prof.get("default_model") in models else next(iter(models))
st.session_state.setdefault("search_mode", prof.get("default_mode", "quick"))
st.session_state.setdefault("plugins_sel", [k for k, on in (prof.get("plugins") or {}).items() if on])
st.session_state.setdefault("ask_kind", "search")
if teammate:
    st.session_state.ask_kind = "assistant"

ASSISTANT_SUGGESTIONS = {
    ":material/code: Explain code": "Explain what a Python list comprehension is, with two short examples.",
    ":material/summarize: Revise a topic": "Summarise normalization in DBMS for exam revision in five bullet points.",
    ":material/lightbulb: Project ideas": "Suggest ten final-year AI project ideas a student can build for free.",
    ":material/edit_note: Recruiter email": "Write a short, polite email to a recruiter asking about the status of my "
                                            "application.",
}
home_mode = not history and "queued" not in st.session_state


def ask_box() -> Any:
    kind_now = st.session_state.ask_kind
    placeholder = ("Ask anything, attach files, or record a voice note" if kind_now == "search"
                   else f"Message {teammate['name'] if teammate else 'the Assistant'}")
    return st.chat_input(
        placeholder if ready else "Add an LLM API key on the System page to start",
        key="ask_box", submit_mode="disable", disabled=not ready, max_chars=4000,
        accept_file="multiple", file_type=TEXT_TYPES, accept_audio=True,
    )


def model_menu() -> str:
    """Compact model picker drawn inside the ask box, left of the mic (like Perplexity's "Model ⌄").
    Placed by CSS over the chat input (glass_theme.ASK_CSS); a teammate with its own model locks it."""
    locked = teammate.get("model") if teammate and teammate.get("model") in models else None
    current = locked or st.session_state.model_pick
    with st.container(key="ask_model", width="content"):
        with st.popover(models[current]["label"], type="tertiary", disabled=bool(locked),
                        help=f"Model: {models[current]['label']}" + (" (set by this teammate)" if locked else "")):
            st.caption("**Model**")
            st.radio("Model", list(models), key="model_pick", label_visibility="collapsed",
                     format_func=lambda m: models[m]["label"], captions=[m["note"] for m in models.values()])
    return locked or st.session_state.model_pick


def depth_menu() -> str:
    """Search depth picker inside the ask box, left of the model picker and in the same style ("Quick ⌄").
    The box shows the short name; the dropdown lists Quick / Pro Search / Deep Research with a note each."""
    current = st.session_state.search_mode
    with st.container(key="ask_depth", width="content"):
        with st.popover(ui.MODES[current][0].split(" ")[0], type="tertiary",
                        help=f"Search depth: {ui.MODES[current][0]}"):
            st.caption("**Search depth**")
            st.radio("Search depth", list(ui.MODES), key="search_mode", label_visibility="collapsed",
                     persist_state="session",  # keeps the choice while Assistant is on and this is hidden
                     format_func=lambda m: ui.MODES[m][0], captions=[note for _, _, note in ui.MODES.values()])
    return st.session_state.search_mode


def ask_bar() -> tuple:
    """The ask box with its pickers inside it, right to left beside the mic: model, then (Search only) depth.
    Returns (chat input submission, model id, search depth)."""
    with st.container(key="ask_wrap", gap=None):
        submission = ask_box()
        with st.container(key="ask_pickers", horizontal=True, gap=None, vertical_alignment="center",
                          width="content"):
            depth_sel = depth_menu() if st.session_state.ask_kind == "search" else st.session_state.search_mode
            model_sel = model_menu()
    return submission, model_sel, depth_sel


# One line per tool in the Assistant menu (the long descriptions stay on the Plugins page).
TOOL_NOTES = {"web": "Searches the web and cites the results", "knowledge": "Answers from your indexed documents"}


def _set_tools() -> None:
    """A tool was ticked or cleared in the Assistant menu: store the choice, and use Assistant (tools belong to it)."""
    st.session_state.plugins_sel = [k for k in chat_engine.PLUGINS if st.session_state.get(f"tool_{k}")]
    st.session_state.ask_kind = "assistant"


def assistant_tools() -> Dict[str, bool]:
    """The ⌄ inside the Assistant pill: a dropdown like the model picker, to switch web search and/or the knowledge
    base on. The pill and the arrow are drawn as one box (glass_theme._ask_css)."""
    picked = [k for k in chat_engine.PLUGINS if k in (st.session_state.get("plugins_sel") or [])]
    names = [chat_engine.PLUGINS[k]["label"] for k in picked]
    with st.container(key="assistant_tools", width="content"):
        with st.popover("", type="tertiary",
                        help="Assistant tools: " + (", ".join(names) if names else "none (plain chat)")):
            st.caption("**Assistant tools**")
            for k, plugin in chat_engine.PLUGINS.items():
                st.session_state[f"tool_{k}"] = k in picked  # the boxes follow plugins_sel (also set on Plugins page)
                with st.container(gap=None):  # the note sits right under its box, like the model menu
                    st.checkbox(f"{plugin['icon']} {plugin['label']}", key=f"tool_{k}", on_change=_set_tools)
                    st.caption(TOOL_NOTES.get(k, ""))
    return {k: k in picked for k in chat_engine.PLUGINS}


def search_flags() -> tuple[bool, bool]:
    """(use_kb, use_web) for the verified pipeline, from the Knowledge base / Web search tools (the Assistant ⌄
    menu, whose defaults come from the Plugins page). Both on by default = the usual 3-tier routing."""
    picked = st.session_state.get("plugins_sel") or []
    return "knowledge" in picked, "web" in picked


def _sync_kind() -> None:
    """The Assistant pill is an on/off switch: on = Assistant chat, off = verified Search (the default)."""
    st.session_state.ask_kind = "assistant" if st.session_state.get("ask_assistant") else "search"


def controls(show_project: bool) -> tuple:
    """Assistant on/off pill with its tools arrow and (on the home screen) shortcuts and project. Returns
    (kind, plugins). There is no Search button: with Assistant off, questions go to verified Search. The depth and
    model pickers live inside the ask box (`depth_menu`, `model_menu`)."""
    with st.container(horizontal=True, vertical_alignment="center", gap="xsmall" if show_project else "small",
                      key="home_controls" if show_project else "ask_controls"):
        # ask_kind stays the one source of truth (teammates and queued prompts set it); the pill follows it.
        st.session_state.ask_assistant = "assistant" if st.session_state.ask_kind == "assistant" else None
        # One box: the Assistant switch and, inside the same pill, its tools arrow (a teammate brings its own tools).
        with st.container(key="assistant_box", horizontal=True, gap=None, vertical_alignment="center",
                          width="content"):
            picked = st.segmented_control(
                "Assistant", ["assistant"], key="ask_assistant", on_change=_sync_kind,
                format_func=lambda k: f"{KINDS[k][1]} **{KINDS[k][0]}**", label_visibility="collapsed",
                disabled=bool(teammate),
                help="**Off**: verified answers with numbered citations from your documents (Quick / Pro / Deep).  \n"
                     "**On**: open chat for writing, analysis, brainstorming and code. The arrow adds web search or "
                     "your knowledge base. Click again to turn it off.",
            )
            tools = assistant_tools() if not teammate else {}
        kind_sel = "assistant" if picked else "search"
        plugins_sel: Dict[str, bool] = {}
        if kind_sel == "assistant":
            plugins_sel = dict(teammate.get("plugins") or {}) if teammate else tools
        if show_project:
            st.page_link("app_pages/voice.py", label="**VaaniSetu**", icon=":material/graphic_eq:",
                         help="AI voice chat, placement practice and a live translator in Hindi, Hinglish, "
                              "English, Bhojpuri, Maithili, Bengali or Marathi")
            st.page_link("app_pages/image_studio.py", label="**Image Studio**", icon=":material/image:",
                         help="Turn a description into an image with free FLUX models")
            st.page_link("app_pages/resume_grill.py", label="**ResumeGrill**", icon=":material/local_fire_department:",
                         help="Build an ATS-friendly resume from 50 templates, then practise the interview "
                              "questions it will bring")
            st.page_link("app_pages/ai_interviewer.py", label="**AI Interviewer**",
                         icon=":material/record_voice_over:",
                         help="An adaptive mock interview from your resume, with voice, live text and a report "
                              "out of 100%")
        if show_project and projects:
            st.session_state.space_picker = st.session_state.active_space or NO_PROJECT
            st.selectbox(
                "Project", [NO_PROJECT, *projects], key="space_picker", on_change=switch_project,
                label_visibility="collapsed", icon=":material/folder:", width=190,
                format_func=lambda pid: "No project" if pid == NO_PROJECT else projects[pid]["name"],
                help="A project adds its instructions and document scope to every question in the session.",
            )
    return kind_sel, plugins_sel


def _bold_label(label: str) -> str:
    """':material/x: Text' -> ':material/x: **Text**' (keeps the icon outside the bold)."""
    icon, _, text = label.partition(" ") if label.startswith(":material/") else ("", "", label)
    return f"{icon} **{text}**".strip()


def starter_chips(items: Dict[str, str], kind_for: str) -> None:
    """Home starter chips: one wrapping row of small pills; a click asks that question in the current mode."""
    with st.container(horizontal=True, gap="small", horizontal_alignment="center", key="home_suggest"):
        for label, question in items.items():
            st.button(label, key=f"suggest_{kind_for}_{label}", on_click=ui.queue_prompt, args=(question,),
                      kwargs={"kind": kind_for}, help=question)


def suggestion_list(items: Dict[str, str], kind_for: str) -> None:
    with st.container(gap=None):
        for label, question in items.items():
            st.button(_bold_label(label), type="tertiary", key=f"suggest_{label}", on_click=ui.queue_prompt,
                      args=(question,), kwargs={"kind": kind_for})


def _active_model_name() -> str:
    """The model that will answer: the picked one, or the configured default behind "Auto"."""
    pick = models.get(st.session_state.get("model_pick") or "", {})
    if pick and pick.get("id") != "default" and pick.get("label") != "Auto":
        return str(pick["label"])
    status = llm_status()
    name = status["groq_model"] if status["groq_ready"] else status["gemini_model"]
    return f"Auto · {name.split('/')[-1]}"


def _median_latency() -> str:
    """Median answer time over this user's last 30 questions (empty until they have asked one)."""
    times = sorted(int(r.get("latency_ms") or 0) for r in user_lib.usage()[-30:]
                   if r.get("kind") in ("search", "assistant", None) and r.get("latency_ms"))
    if not times:
        return ""
    ms = times[len(times) // 2]
    return f"Median {ms / 1000:.1f}s" if ms >= 1000 else f"Median {ms} ms"


def top_bar() -> None:
    """Glass header on the home screen: live status, notifications, help and share."""
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small",
                      key="top_bar"):
        glass_theme.status_pill(ready, APP_VERSION, _active_model_name(), _median_latency())
        with st.popover("", icon=":material/notifications:", type="tertiary", help="Automation activity", key="top_bell"):
            runs = sorted(((a, r) for a in user_lib.automations.all() for r in (a.get("runs") or [])),
                          key=lambda ar: ar[1].get("time", ""), reverse=True)[:6]
            st.markdown("**Notifications**")
            if not runs:
                st.caption("You're all caught up. Results of your automations will appear here.")
            for automation, run in runs:
                failed = str(run.get("status", "")).startswith("error")
                st.markdown(f"{':red[:material/error:]' if failed else ':green[:material/check_circle:]'} "
                            f"**{ui.escape_md(automation.get('name', 'Automation'))}**  \n"
                            f":gray[{str(run.get('time', ''))[:16].replace('T', ' ')}"
                            f"{' · failed' if failed else ''}]")
            st.page_link("app_pages/automations.py", label="Open Automations", icon=":material/schedule:")
        with st.popover("", icon=":material/help:", type="tertiary", help="Help", key="top_help"):
            st.markdown("**Getting started**")
            st.markdown("- Ask anything for a **verified answer** from your documents with numbered citations.\n"
                        "- Turn on **Assistant** for open chat (writing, analysis, code); click it again to turn "
                        "it off.\n"
                        "- **Quick / Pro / Deep** set how much research goes into an answer.\n"
                        "- Attach PDFs or text with **+**, or record a question with the mic.")
            st.page_link("app_pages/knowledge_base.py", label="Add documents", icon=":material/library_books:")
            st.page_link("app_pages/profile.py", label="Personalize answers", icon=":material/tune:")
        with st.popover("Share", icon=":material/share:", type="tertiary", help="Invite a colleague", key="top_share"):
            st.markdown("**Invite a colleague**")
            st.caption("Send them this link. They sign in or create an account on this workspace.")
            st.code(st.context.url or "http://localhost:8501", language=None)
            st.caption("To share an answer, open the session and use **Save to Artifacts** or export it.")


# --- Home: greeting, big ask box and mode pills (like a fresh chat) --------------------------------
home = st.empty() if home_mode else None
if home_mode:
    with home.container(gap="medium"):
        top_bar()
        st.space(120)
        hero = st.container(gap="medium", key="home_hero")
    with hero:
        first_name = (ui.current_user() or {}).get("display_name", "").split(" ")[0]
        if teammate:
            st.markdown(f"#### {teammate.get('icon') or ':material/smart_toy:'} :violet[{ui.escape_md(teammate['name'])}]")
            st.markdown(f"## {ui.escape_md(teammate.get('description') or 'How can I help you today?')}")
        else:
            st.markdown(f"#### :gray[:violet[:material/auto_awesome:] Hello, {ui.escape_md(first_name) or 'there'}]")
            st.markdown("## What are you preparing for today?")
        if project:
            st.badge(project["name"], icon=":material/folder:", color="blue")
        submission, model, depth = ask_bar()
        kind, plugins = controls(show_project=not teammate)
        if not ready:
            st.warning("Add a free `GROQ_API_KEY` on the System page (or in `.env`) to start.",
                       icon=":material/key:", title="No LLM configured")
            if ui.is_admin():
                st.page_link("app_pages/system.py", label="Open System settings", icon=":material/settings:")
        elif teammate and teammate.get("starters"):
            suggestion_list({f":material/chat: {s}": s for s in teammate["starters"]}, "assistant")
        elif not teammate:
            starter_chips(ASSISTANT_SUGGESTIONS if kind == "assistant" else ui.SUGGESTIONS, kind)
        if ready and not quota_view.reserve_banner("ask_home") and (note := quota_view.conserve_caption()):
            st.caption(note)
else:
    # --- In a session: title row on top, ask bar pinned to the bottom --------------------------------
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        with st.container(horizontal=True, gap="small", vertical_alignment="center", width="content"):
            if history:
                st.caption(f"**{ui.escape_md(library.thread_title(thread)[:60])}**", width="content")
            if teammate:
                st.badge(teammate["name"], icon=teammate.get("icon") or ":material/smart_toy:", color="violet")
            if project:
                st.badge(project["name"], icon=":material/folder:", color="blue")
        if history:
            st.download_button("Export", thread_markdown(history), file_name="satyasetu-session.md",
                               mime="text/markdown", icon=":material/download:", type="tertiary",
                               on_click="ignore", help="Export the session with sources")
    with st.bottom.container():
        kind, plugins = controls(show_project=False)
        submission, model, depth = ask_bar()
mode = "assistant" if kind == "assistant" else depth
use_kb, use_web = search_flags()

# --- What to ask this run ----------------------------------------------------------------------
prompt: Optional[str] = None
files: List[Any] = []
rewrite = False
if submission:
    files = list(submission.files or [])
    prompt = (submission.text or "").strip()
    audio = getattr(submission, "audio", None)
    if audio is not None and not prompt:
        with st.spinner("Transcribing your voice note..."):
            try:
                prompt = chat_engine.transcribe(audio.getvalue())
            except Exception as exc:
                st.error(f"{exc}", icon=":material/mic_off:", title="Could not transcribe the voice note")
                st.stop()
        if not prompt:
            st.warning("The voice note was empty.", icon=":material/mic_off:")
            st.stop()
    prompt = prompt or (ATTACHMENT_QUESTION if files else None)
elif queued := st.session_state.pop("queued", None):
    prompt, rewrite = queued["question"], queued.get("rewrite", False)
    if queued.get("kind"):
        kind = queued["kind"]
    if queued.get("mode") and kind == "search":
        mode = queued["mode"]

# Assistant with only the Knowledge base tool on (web off) = strict "Knowledge Base only": the verified pipeline
# answers from the documents with citations, or says honestly that they don't cover it (never General AI or the
# web). A teammate keeps its own tools and chat.
if prompt and kind == "assistant" and not teammate and plugins.get("knowledge") and not plugins.get("web"):
    kind, mode = "search", depth
    use_kb, use_web = True, False

if prompt and home is not None:
    home.empty()  # the fresh-chat screen gives way to the conversation

replaced: List[Dict[str, Any]] = []
if rewrite and len(history) >= 2:
    replaced = history[-2:]  # put back if the new answer fails (rate limit, error), so nothing is lost
    del history[-2:]  # the new answer replaces the latest turn


# --- Session --------------------------------------------------------------------------------------
def render_question(message: Dict[str, Any], fresh: bool = False) -> None:
    """One question. `fresh` = asked in this run: the page scrolls to it while the answer is written."""
    with ui.turn_anchor("chat", message["id"], fresh=fresh):
        st.subheader(ui.escape_md(message["content"]), anchor=False)
        if message.get("files"):
            st.caption(":material/attach_file: " + ", ".join(message["files"])
                       + (" · read for this answer only, not added to the shared knowledge base"
                          if message.get("session_only") else ""))


def action_row(message: Dict[str, Any], question: str, latest: bool, message_kind: str) -> None:
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        with st.popover("Copy", icon=":material/content_copy:", type="tertiary", key=f"copy_{message['id']}"):
            st.caption("Use the copy icon on the box.")
            st.code(message["content"], language="markdown", wrap_lines=True)
        st.download_button("Export", ui.export_markdown(question, message), file_name="satyasetu-answer.md",
                           mime="text/markdown", icon=":material/download:", type="tertiary", on_click="ignore",
                           key=f"export_{message['id']}")
        st.button("Save", icon=":material/inventory_2:", type="tertiary", key=f"artifact_{message['id']}",
                  on_click=on_save_artifact, args=(question, message), help="Save to Artifacts")
        if latest:
            if message_kind == "search":
                choice = st.menu_button(
                    "Rewrite", list(ui.MODES), format_func=lambda m: f"{ui.MODES[m][1]} {ui.MODES[m][0]}",
                    icon=":material/refresh:", type="tertiary", key=f"rewrite_{message['id']}",
                    help="Ask again at another depth")
                if choice:
                    ui.queue_prompt(question, kind="search", mode=choice, rewrite=True)
                    st.rerun()
            elif st.button("Regenerate", icon=":material/refresh:", type="tertiary", key=f"regen_{message['id']}"):
                ui.queue_prompt(question, kind="assistant", rewrite=True)
                st.rerun()
        if message["result"].get("documents"):
            if st.button("Evidence", icon=":material/fact_check:", type="tertiary", key=f"evidence_{message['id']}"):
                ui.evidence_drawer(message)
        st.feedback("thumbs", key=f"feedback_{message['id']}", persist_state="session",
                    on_change=ui.thank_for_feedback, args=(message["id"],))


def render_search_answer(message: Dict[str, Any], question: str, latest: bool) -> None:
    result = message["result"]
    n_sources = len(result.get("documents") or [])
    answer_tab, sources_tab, steps_tab = st.tabs(
        [":material/auto_awesome: Answer", f":material/link: Sources · {n_sources}",
         f":material/account_tree: Steps · {len(message.get('steps') or [])}"],
        key=f"tabs_{message['id']}",
    )
    with answer_tab:
        ui.render_source_cards(message)
        st.markdown(ui.answer_markdown(message))
        ui.render_trust_badges(message)
        action_row(message, question, latest, "search")
        related = result.get("related_questions") or []
        if latest and related:
            st.markdown("**:material/lightbulb: Related**")
            with st.container(gap=None):
                for i, q in enumerate(related):
                    st.button(q, icon=":material/subdirectory_arrow_right:", type="tertiary",
                              key=f"related_{message['id']}_{i}", on_click=ui.queue_prompt, args=(q,),
                              kwargs={"kind": "search"})
    with sources_tab:
        ui.render_sources_list(message)
    with steps_tab:
        standalone = result.get("standalone_question")
        if standalone and standalone != result.get("question"):
            st.markdown(f":material/history: Understood as: *{ui.escape_md(standalone)}*")
        st.caption(ui.thought_label(message["seconds"], len(message.get("steps") or [])))
        ui.render_step_timeline(message)


def render_assistant_answer(message: Dict[str, Any], question: str, latest: bool) -> None:
    ui.render_source_cards(message)
    st.markdown(ui.answer_markdown(message))
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        st.badge("Assistant", icon=":material/auto_awesome:", color="violet")
        st.badge(ui.model_label(message["result"].get("model")), icon=":material/neurology:", color="gray")
        if message["result"].get("documents"):
            st.badge(ui.plural(len(message["result"]["documents"]), "source"), icon=":material/link:", color="blue")
        st.badge(f"{message.get('seconds', 0):.1f}s", icon=":material/timer:", color="gray")
    action_row(message, question, latest, "assistant")


if history:
    question = ""
    last_answer = max((i for i, m in enumerate(history) if m["role"] == "assistant"), default=-1)
    for i, message in enumerate(history):
        if message["role"] == "user":
            question = message["content"]
            render_question(message if message.get("id") else {**message, "id": f"i{i}"})  # stable id
        else:
            latest = i == last_answer and prompt is None
            if message.get("kind", "search") == "assistant":
                render_assistant_answer(message, question, latest)
            else:
                render_search_answer(message, question, latest)
            st.divider()


# --- Run a new question -----------------------------------------------------------------------------
def index_attachments(pdfs: List[Any]) -> List[str]:
    with st.status(f"Indexing {ui.plural(len(pdfs), 'attachment')}", type="compact") as indexing:
        try:
            names = ui.save_and_index_pdfs(pdfs)
        except VectorStoreLockedError as exc:
            indexing.update(label="Vector store is busy", state="error")
            st.error(str(exc), icon=":material/lock:", title="Could not index the attachment")
            st.stop()
        except Exception as exc:
            indexing.update(label="Could not index the attachment", state="error")
            st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/error:")
            st.stop()
        indexing.update(label=f"Indexed {', '.join(names)}", state="complete")
    return names


def cached_search(key: Optional[str], question: str) -> Optional[tuple]:
    """A verified answer to the same first question about the same documents, reused instantly (0 tokens)."""
    started = time.perf_counter()
    entry = answer_cache.get(key)
    if entry is None:
        return None
    result = dict(entry["result"], question=question, cached=True, usage={},
                  latency_ms=int((time.perf_counter() - started) * 1000))
    ui.record_cache_hit()  # served even in the RED reserve: 0 tokens from the shared pool
    return result, entry.get("steps") or [], float(entry.get("seconds") or 0.0)


def run_search(question: str, turns: List[Dict[str, str]], attached: List[str]) -> Dict[str, Any]:
    instructions = chat_engine.personalization(prof, project)
    source_filter = attached or (project or {}).get("sources") or None
    # Cached answers are verified knowledge-base answers: never served when the Knowledge base is off.
    key = None if turns or not use_kb else answer_cache.make_key(
        question, mode=mode, model=model, instructions=instructions, sources=source_filter, owner=ui.kb_owner())
    hit = None if rewrite else cached_search(key, question)  # Rewrite asks for a fresh answer
    if hit:
        result, steps, seconds = hit
    else:
        ui.enforce_rate_limit()
        ui.warm_models()
        result, steps, seconds = ui.run_pipeline(
            question, mode=mode, history=turns, model=model,
            space_instructions=instructions, source_filter=source_filter, use_kb=use_kb, use_web=use_web,
            kb_owner=ui.kb_owner(),  # this user's personal Knowledge Base + the shared documents
        )
        answer_cache.put(key, result, steps, seconds, turns)
    answer = {"id": ui.new_id(), "role": "assistant", "kind": "search", "content": result["answer"],
              "result": result, "steps": steps, "seconds": seconds}
    ui.render_source_cards(answer)
    st.write_stream(ui.reveal(ui.answer_markdown(answer)))
    ui.log_query(result, steps)
    if mode == "deep" and result["is_grounded"] and not result.get("cached"):
        try:  # the answer is already shown: a database blip must not throw it away
            save_artifact(question, answer, kind="report")
            st.toast("Deep Research report saved to Artifacts.", icon=":material/inventory_2:")
        except Exception as exc:
            if not db.is_transient(exc):
                raise
            st.toast("The report could not be saved to Artifacts right now; use Save to try again.",
                     icon=":material/cloud_off:")
    return answer


def run_assistant(question: str, turns: List[Dict[str, str]], attachments: Dict[str, str]) -> Dict[str, Any]:
    ui.enforce_rate_limit()
    started = time.perf_counter()
    docs: List[Dict[str, Any]] = []
    if any(plugins.values()):
        labels = " and ".join(chat_engine.PLUGINS[k]["label"].lower() for k, on in plugins.items() if on)
        with st.status(f":shimmer[Searching {labels}]", type="compact") as searching:
            if plugins.get("knowledge"):
                ui.warm_models()
            docs = chat_engine.retrieve(turns, question, plugins, (project or {}).get("sources"),
                                        owner=ui.kb_owner())
            searching.update(label=f"Found {ui.plural(len(docs), 'source')}", state="complete")
    usage: Dict[str, int] = {}
    messages = chat_engine.build_messages(
        turns, question, instructions=chat_engine.personalization(prof, project, teammate),
        docs=docs, attachments=attachments)
    result = {"question": question, "documents": docs, "citations": [], "mode": "assistant", "model": model}
    preview = {"id": ui.new_id(), "result": result}
    ui.render_source_cards(preview)
    text = st.write_stream(chat_engine.stream_reply(messages, model=model, usage=usage), cursor=":violet[▍]")
    text = text if isinstance(text, str) else "".join(str(t) for t in text)
    result["citations"] = extract_citations(text, docs)
    seconds = time.perf_counter() - started
    ui.log_usage("assistant", mode="assistant", model=model, latency_ms=int(seconds * 1000), usage=usage)
    return {"id": preview["id"], "role": "assistant", "kind": "assistant", "content": text, "result": result,
            "seconds": seconds, "usage": usage}


if prompt:
    pdfs = [f for f in files if f.name.lower().endswith(".pdf")]
    attached: List[str] = []
    attachments: Dict[str, str] = {}
    if kind == "search" and pdfs and ui.is_guest():
        # Guests never write to the shared index: read the files for this answer only, with the Assistant.
        kind = "assistant"
    if kind == "search":
        if len(pdfs) != len(files):
            st.warning("Search indexes PDF attachments only; other files were skipped. Use Assistant to chat "
                       "about text files.", icon=":material/attach_file:")
        if pdfs:
            attached = index_attachments(pdfs)
    else:
        for f in files:
            try:
                attachments[f.name] = chat_engine.read_attachment(f.name, f.getvalue())
            except Exception as exc:
                st.warning(f"Could not read {f.name}: {exc}", icon=":material/attach_file:")

    turns = ui.chat_history(history)
    user_message = {"id": ui.new_id(), "role": "user", "content": prompt, "kind": kind,
                    "files": attached or list(attachments)}
    if ui.is_guest() and user_message["files"]:
        user_message["session_only"] = True  # shown under the question: guest files never reach the shared index
    history.append(user_message)
    render_question(user_message, fresh=True)
    try:
        answer = run_search(prompt, turns, attached) if kind == "search" else run_assistant(prompt, turns, attachments)
    except ui.RateLimited as exc:
        history.pop()
        history.extend(replaced)
        if not quota_view.handle_refusal(exc, key="ask"):
            st.warning(str(exc), icon=":material/hourglass_top:", title="Slow down a little")
        st.stop()
    except Exception as exc:
        history.pop()
        history.extend(replaced)
        st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/error:", title="The request failed")
        st.stop()
    history.append(answer)
    ui.save_current_thread()
    st.rerun()
