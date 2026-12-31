"""AI Interviewer: a realistic, adaptive, resume-grounded mock interview with voice, live text and a /100 report.

Three stages (st.session_state["ai_stage"]):
  * setup  - the wizard: resume (upload / "Use My ResumeGrill Resume" / paste; redacted before any call), language
             and voice (VaaniSetu's 7 languages and voices), candidate level, role + optional JD, focus, length (or
             "Custom counts per section": a checkbox and a 1-15 stepper per section, Experience locked at 0 without
             any, a live total) and the optional browser-only camera monitor (off by default).
  * live   - the HUD (section, difficulty Level X/5, question N / total, camera, End Interview & Evaluate; a custom
             plan shows "Projects (2/4)", "Overall 4/11", "Level 3/5"), each
             question streamed token by token and spoken by a free voice with the same text underneath, answers by
             microphone (Whisper with the quiet-mic boost) or typing, Skip and Repeat (voice). Every answer is scored
             silently and moves the difficulty ladder (src/ai_interviewer/engine.py).
  * report - the weighted score out of 100 (weights always sum to 100 %), verdict, breakdown bars, section scores,
             difficulty trail, delivery snapshot, camera summary or "Not recorded", top 3 strengths / improvements,
             turn-by-turn review and PDF / Markdown export.

Everything lives in st.session_state: nothing is written to disk or the database (Guest Mode stays write-free).
"""

from __future__ import annotations

import time
import uuid
from typing import Any, Dict, List, Optional

import streamlit as st

import quota_view
import satya_ui as ui
import voice_engine as ve
from interview_camera import camera_monitor
from src.ai_interviewer import engine, metrics, report_pdf
from src.ai_interviewer.schema import (CANDIDATE_LEVELS, CUSTOM_LENGTH, CUSTOM_SECTIONS, DEFAULT_SECTION_COUNTS,
                                       EXPERIENCE, FULL_INTERVIEW, LENGTHS, MAX_LEVEL, MAX_SECTION_COUNT,
                                       MIN_SECTION_COUNT, TARGETS, InterviewConfig, Session, Turn)
from src.resume_grill import parser

st.set_page_config(layout="centered")
ss = st.session_state

LANG_ORDER = ["en", "hinglish", "hi", "bn", "mr", "bho", "mai"]
SOURCES = ["Upload file", "Use my ResumeGrill resume", "Paste text"]
FOCUS_MODES = ["Full realistic interview", "Targeted sections"]
CAMERA_WAIT_S = 4.0   # how long "End Interview" waits for the browser's camera summary before going on without it
PRIVACY_NOTE = "Video stays 100% inside your browser and is never uploaded or saved."


def lang_label(code: str) -> str:
    cfg = ve.LANGUAGES[code]
    return cfg["english"] if cfg["label"] == cfg["english"] else f"{cfg['label']} ({cfg['english']})"


def voice_options(code: str) -> List[Dict[str, str]]:
    """The language's native female and male voices (the same edge-tts voices VaaniSetu uses)."""
    return ve.PERSONAS[code][:2]


@st.cache_data(show_spinner=False, max_entries=64)
def spoken(text: str, voice: str, pitch: str) -> bytes:
    """MP3 of a question in memory (cached per text and voice, never on disk). b"" when the voice is unavailable."""
    try:
        return ve.speak(text, voice=voice, pitch=pitch)
    except Exception:
        return b""


def ready_resume() -> Optional[Dict[str, str]]:
    """The resume ResumeGrill already has in this session (built, uploaded or pasted), if any."""
    for item in (ss.get("rg_last_resume"), ss.get("rg_incoming")):
        if item and len(parser._clean(item.get("text", ""))) >= parser.MIN_CHARS:
            return {"text": item["text"], "name": item.get("name", "")}
    cache = ss.get("rg_upload_cache") or {}
    if len(cache.get("text") or "") >= parser.MIN_CHARS:
        return {"text": cache["text"], "name": ""}
    return None


# ------------------------------------------------------------------------------------------------------------
# Stage changes
# ------------------------------------------------------------------------------------------------------------

def reset_to_setup() -> None:
    for key in ("ai_session", "ai_card", "ai_feedback", "ai_finishing", "ai_finish_at", "ai_need_question",
                "ai_autoplay", "ai_error", "ai_quota"):
        ss.pop(key, None)
    ss.ai_stage = "setup"


def practice_weak_section() -> None:
    """A fresh 5-question interview on the weakest section, same resume, role, language and voice."""
    old: Session = ss.ai_session
    config = engine.practice_config(old)
    if config is None:
        reset_to_setup()
        return
    begin(config, old.name, ss.get("ai_pitch", "+0Hz"))


def begin(config: InterviewConfig, name: str, pitch: str) -> None:
    for key in ("ai_card", "ai_feedback", "ai_finishing", "ai_finish_at", "ai_error", "ai_quota"):
        ss.pop(key, None)
    ss.ai_session = engine.new_session(config, name=name)
    ss.ai_pitch = pitch
    ss.ai_id = uuid.uuid4().hex[:12]
    ss.ai_cam_sync = 0
    ss.ai_audio = {}
    ss.ai_replay = 0
    ss.ai_stage = "live"
    ss.ai_need_question = True


def request_finish() -> None:
    ss.ai_finishing = True
    ss.ai_finish_at = time.time()
    ss.ai_cam_sync = int(ss.get("ai_cam_sync", 0)) + 1


def skip_question() -> None:
    session: Session = ss.ai_session
    if session.current is not None:
        engine.skip(session)
        if engine.is_complete(session):
            request_finish()
        else:
            ss.ai_need_question = True


def repeat_question() -> None:
    session: Session = ss.ai_session
    turn = session.current or (session.turns[-1] if session.turns else None)
    if turn is not None:
        ss.ai_autoplay = turn.index
        ss.ai_replay = int(ss.get("ai_replay", 0)) + 1


# ------------------------------------------------------------------------------------------------------------
# Setup wizard
# ------------------------------------------------------------------------------------------------------------

def _slug(section: str) -> str:
    return section.split()[0].lower()   # skills, projects, experience, technical, hr


def resume_has_experience(text: str) -> bool:
    """Whether the resume lists an internship or a job (the same check the interview uses). Remembered per resume in
    this session only (a hash, never the text). No resume yet: True (nothing to judge)."""
    import hashlib

    text = str(text or "").strip()
    if len(parser._clean(text)) < parser.MIN_CHARS:
        return True
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    known = ss.get("ai_exp_for")
    if not known or known[0] != digest:
        known = (digest, parser.parse_resume(text).has("experience"))
        ss.ai_exp_for = known
    return bool(known[1])


def chosen_counts(has_experience: bool) -> Dict[str, int]:
    """The custom counts as the panel shows them (normalized). Fills in the defaults the first time, and keeps
    Experience unticked when the resume has none, even if it was ticked for an earlier resume."""
    for section in CUSTOM_SECTIONS:
        slug = _slug(section)
        ss.setdefault(f"ai_inc_{slug}", True)
        ss.setdefault(f"ai_n_{slug}", DEFAULT_SECTION_COUNTS[section])
    if not has_experience:
        ss[f"ai_inc_{_slug(EXPERIENCE)}"] = False
    return engine.normalize_counts(
        {s: ss.get(f"ai_n_{_slug(s)}") if ss.get(f"ai_inc_{_slug(s)}") else 0 for s in CUSTOM_SECTIONS},
        has_experience)


def counts_panel(has_experience: bool) -> Dict[str, int]:
    """"Custom counts per section": a checkbox and a 1-15 stepper per section (an unticked section is 0), Experience
    locked at 0 when the resume has none, and the live total. Returns the normalized counts."""
    counts = chosen_counts(has_experience)
    with st.container(key="ai_counts", gap="small"):
        st.caption(f"Tick the sections to include and set {MIN_SECTION_COUNT}-{MAX_SECTION_COUNT} questions each. "
                   "They are asked in this order, and the difficulty keeps adapting from one section to the next.")
        for section in CUSTOM_SECTIONS:
            slug = _slug(section)
            inc, n = f"ai_inc_{slug}", f"ai_n_{slug}"
            absent = section == EXPERIENCE and not has_experience
            with st.container(key=f"ai_row_{slug}", gap="xsmall"):
                with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                                  gap="small"):
                    st.checkbox(section, key=inc, disabled=absent, persist_state="session")
                    if ss.get(inc):
                        st.number_input(f"{section} questions", min_value=MIN_SECTION_COUNT,
                                        max_value=MAX_SECTION_COUNT, step=1, key=n, label_visibility="collapsed",
                                        width=132, persist_state="session")
                    else:
                        st.markdown(":gray-badge[0 questions]")
                if absent:
                    st.caption(":material/info: No internship or work experience on your resume, so 0 questions: "
                               "nothing is invented.")
        with st.container(key="ai_counts_total"):
            st.markdown(f"**{engine.plan_summary(counts, has_experience)}**")
    return counts


def setup_view() -> None:
    st.caption("Practise for placements with a realistic mock interview built from your own resume: it starts easy, "
               "then adapts the difficulty to "
               "every answer (Level 1 to 5), speaks each question in your language and ends with a detailed report "
               "out of 100%. Your name and contact details are removed before anything is sent to the AI.")
    resume_text, ready = "", ui.llm_ready()
    quota_view.reserve_banner("ai_setup")
    with st.container(border=True, key="ai_setup_resume"):
        st.markdown("**:material/description: 1. Your resume**")
        existing = ready_resume()
        ss.setdefault("ai_src", SOURCES[1] if existing else SOURCES[0])
        if ss.ai_src == SOURCES[1] and not existing:
            ss.ai_src = SOURCES[0]
        st.pills("Resume source", SOURCES, key="ai_src", required=True, persist_state="session",
                 format_func=lambda s: f"{s} ✓" if s == SOURCES[1] and existing else s,
                 label_visibility="collapsed")
        if ss.ai_src == SOURCES[1]:
            if existing:
                resume_text = existing["text"]
                st.caption(f":material/check_circle: Using the resume from ResumeGrill "
                           f"({len(resume_text):,} characters).")
            else:
                st.caption(":material/info: No ResumeGrill resume in this session yet. Build or upload one in "
                           "ResumeGrill, or upload / paste it here.")
        elif ss.ai_src == SOURCES[2]:
            ss.setdefault("ai_paste", "")
            st.text_area("Paste your resume", key="ai_paste", height=200, persist_state="session",
                         placeholder="Paste the full text of your resume here.")
            resume_text = ss.get("ai_paste", "")
        else:
            upload = st.file_uploader("Resume file (PDF, DOCX or TXT)", type=["pdf", "docx", "txt"], key="ai_upload",
                                      max_upload_size=5)
            if upload is not None:
                cache = ss.get("ai_upload_cache") or {}
                if cache.get("id") != upload.file_id:
                    try:
                        cache = {"id": upload.file_id, "text": parser.extract_text(upload.getvalue(), upload.name),
                                 "error": ""}
                    except parser.ResumeParseError as exc:
                        cache = {"id": upload.file_id, "text": "", "error": str(exc)}
                    ss.ai_upload_cache = cache
                if cache["error"]:
                    st.error(cache["error"], icon=":material/error:", title="Could not read this resume")
                else:
                    resume_text = cache["text"]
                    st.caption(f":material/check: Read {len(resume_text):,} characters from {upload.name}")

    with st.container(border=True, key="ai_setup_voice"):
        st.markdown("**:material/translate: 2. Language and voice**")
        ss.setdefault("ai_lang", "en")
        st.selectbox("Interview language", LANG_ORDER, key="ai_lang", format_func=lang_label, persist_state="session",
                     help="The spoken question and the text on screen use this language and script.")
        voices = voice_options(ss.ai_lang)
        ids = [v["id"] for v in voices]
        if ss.get("ai_voice") not in ids:
            ss.ai_voice = ids[0]
        st.pills("Interviewer voice", ids, key="ai_voice", required=True,
                 format_func=lambda i: next(f"{v['name']} ({v['gender']})" for v in voices if v["id"] == i))

    with st.container(border=True, key="ai_setup_role"):
        st.markdown("**:material/work: 3. You and the role**")
        ss.setdefault("ai_level", CANDIDATE_LEVELS[1])
        st.pills("Candidate level", list(CANDIDATE_LEVELS), key="ai_level", required=True, persist_state="session")
        ss.setdefault("ai_role", "")
        st.text_input("Target job role", key="ai_role", persist_state="session", max_chars=120,
                      placeholder="For example: Data Analyst, Backend Developer, Product Intern")
        ss.setdefault("ai_jd", "")
        st.text_area("Job description (optional)", key="ai_jd", height=110, persist_state="session",
                     max_chars=6000, placeholder="Paste the job description to tailor the questions to it.")

    plan_and_start(resume_text, voices, ready)


@st.fragment
def plan_and_start(resume_text: str, voices: List[Dict[str, str]], ready: bool) -> None:
    """Step 4 (the interview plan) and Start, as one fragment: a click in the plan (a + / - stepper, a checkbox, a
    pill, the camera switch) reruns only this part, and Start always matches the plan. A full page run sets the
    page layout twice (the app's wide default, then this page's centered one), which made the page jump on every
    + / - click on a laptop screen. Steps 1-3 rerun the whole page as before, which redraws this with their values."""
    with st.container(border=True, key="ai_setup_plan"):
        st.markdown("**:material/tune: 4. Interview plan**")
        ss.setdefault("ai_focus_mode", FOCUS_MODES[0])
        ss.setdefault("ai_length", "Standard (10 Qs)")
        custom = ss.ai_length == CUSTOM_LENGTH
        if not custom:   # a custom plan names its own sections
            st.pills("Focus", FOCUS_MODES, key="ai_focus_mode", required=True, persist_state="session",
                     help="Full: Warm-up → Skills → Projects → Experience (skipped if your resume has none) → "
                          "Technical → HR & Behavioral.")
            if ss.ai_focus_mode == FOCUS_MODES[1]:
                ss.setdefault("ai_targets", ["Projects", "Technical Round"])
                st.pills("Sections", list(TARGETS), key="ai_targets", selection_mode="multi",
                         persist_state="session")
        st.pills("Session length", [*LENGTHS, CUSTOM_LENGTH], key="ai_length", required=True,
                 persist_state="session")
        custom = ss.ai_length == CUSTOM_LENGTH
        counts = counts_panel(resume_has_experience(resume_text)) if custom else {}
        ss.setdefault("ai_camera_on", False)
        st.toggle("Camera & expression monitoring (optional)", key="ai_camera_on", persist_state="session",
                  help="Measures face presence, eye contact, composed expression and head stability as anonymous "
                       "percentages, in your browser only.")
        st.caption(f":material/lock: {PRIVACY_NOTE} Off by default; the interview works fully with audio or text.")

    role = (ss.get("ai_role") or "").strip()
    targets = ss.get("ai_targets") or []
    problems = []
    if len(parser._clean(resume_text)) < parser.MIN_CHARS:
        problems.append("add your resume")
    if not role:
        problems.append("enter the target role")
    if custom and not sum(counts.values()):
        problems.append("tick at least one section with 1 or more questions")
    elif not custom and ss.ai_focus_mode == FOCUS_MODES[1] and not targets:
        problems.append("pick at least one section")
    clicked = st.button("Start interview", icon=":material/play_arrow:", type="primary", width="stretch",
                        key="ai_start", disabled=bool(problems) or not ready)
    if not ready:
        st.caption(":material/key: Add a free GROQ_API_KEY or GOOGLE_API_KEY to use the AI Interviewer.")
    elif problems:
        st.caption(":material/info: To start, " + ", ".join(problems) + ".")
    if clicked:
        text, has_exp, name = engine.prepare_resume(resume_text)   # redacted before any call
        lang = ve.LANGUAGES[ss.ai_lang]
        persona = next(v for v in voices if v["id"] == ss.ai_voice)
        if custom:
            focus, total = [FULL_INTERVIEW], sum(counts.values())
        else:
            focus = [FULL_INTERVIEW] if ss.ai_focus_mode == FOCUS_MODES[0] else [TARGETS[t] for t in targets]
            total = LENGTHS[ss.ai_length]
        config = InterviewConfig(
            resume_text=text, role=role, candidate_level=ss.ai_level, jd=(ss.get("ai_jd") or "").strip(),
            language=ss.ai_lang, language_name=lang["english"], script=lang["script"], language_rule=lang["rule"],
            voice=persona["voice"], focus=focus, total=total, camera=bool(ss.ai_camera_on),
            has_experience=has_exp, section_counts=counts)
        try:
            begin(config, name, persona["pitch"])
        except engine.PlanError as exc:   # e.g. only Experience ticked and the resume has none
            st.warning(str(exc), icon=":material/info:")
            return
        st.rerun(scope="app")   # out of the fragment: the whole page switches to the live interview


# ------------------------------------------------------------------------------------------------------------
# Live interview
# ------------------------------------------------------------------------------------------------------------

def hud(session: Session) -> Dict[str, Any]:
    """The compact heads-up display; returns the camera metrics (when the monitor is on)."""
    c = session.config
    turn = session.current or (session.turns[-1] if session.turns else None)
    total = c.total
    number = turn.index if turn else 1
    cam: Dict[str, Any] = {}
    with st.container(border=True, key="ai_hud"):
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                          gap="small"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small", width="content",
                              key="ai_hud_badges"):
                if c.custom:   # "Projects (2/4)", "Overall 4/11", "Level 3/5"
                    p = engine.progress(session)
                    st.badge(f"{p['section']} ({p['section_pos']}/{p['section_total']})" if p["section"]
                             else "Starting", icon=":material/segment:", color="violet")
                    st.badge(f"Overall {p['number']}/{p['total']}", icon=":material/quiz:", color="gray")
                    st.badge(f"Level {session.level}/{MAX_LEVEL}", icon=":material/signal_cellular_alt:",
                             color="blue")
                else:
                    st.badge(turn.section if turn else "Starting", icon=":material/segment:", color="violet")
                    st.badge(f"Difficulty: Level {session.level}/{MAX_LEVEL}",
                             icon=":material/signal_cellular_alt:", color="blue")
                    st.badge(f"Question {number} / {total}" if total else f"Question {number}",
                             icon=":material/quiz:", color="gray")
                st.badge("Camera: on (browser only)" if c.camera else "Camera: off",
                         icon=":material/videocam:" if c.camera else ":material/videocam_off:",
                         color="green" if c.camera else "gray")
            if c.camera:
                cam = camera_monitor(ss.ai_id, int(ss.get("ai_cam_sync", 0)))
        with st.container(horizontal=True, vertical_alignment="center", gap="small", key="ai_hud_actions"):
            st.button("End Interview & Evaluate", icon=":material/flag:", type="primary", key="ai_end",
                      on_click=request_finish, disabled=not session.answered or bool(ss.get("ai_finishing")),
                      help="Finish now and get your report (answer at least one question first).")
            st.button("Leave", icon=":material/close:", type="tertiary", key="ai_leave", on_click=reset_to_setup,
                      help="Leave without a report and go back to the setup.")
    return cam


def question_block(session: Session, turn: Turn, *, fresh: bool = False) -> None:
    """One interviewer question: spoken audio (latest only) with the exact same text underneath."""
    with ui.turn_anchor("ivw", turn.index, fresh=fresh), \
            st.chat_message("assistant", avatar=":material/record_voice_over:"):
        st.caption(f"**Interviewer** · {turn.section} · Level {turn.level}")
        audio = (ss.get("ai_audio") or {}).get(turn.index)
        latest = turn is session.turns[-1]
        if audio and latest and not turn.answered:
            play = ss.get("ai_autoplay") == turn.index
            with st.container(key=f"ai_audio_{turn.index}_{ss.get('ai_replay', 0)}"):
                st.audio(audio, format="audio/mpeg", autoplay=play, alt=f"Question {turn.index}, spoken")
        st.markdown(ui.escape_md(turn.question))


def answer_block(turn: Turn) -> None:
    with st.chat_message("user"):
        if turn.skipped:
            st.caption(":material/skip_next: Skipped")
        else:
            st.caption(":material/mic: Spoken answer" if turn.mode == "voice" else ":material/keyboard: Typed answer")
            st.markdown(ui.escape_md(turn.answer))


def ask_next(session: Session) -> None:
    """Stream the next question into the transcript, voice it, then rerun to show the controls."""
    turn = engine.begin_turn(session)
    usage: Dict[str, Any] = {}
    started = time.perf_counter()
    with ui.turn_anchor("ivw", turn.index, fresh=True), \
            st.chat_message("assistant", avatar=":material/record_voice_over:"):
        st.caption(f"**Interviewer** · {turn.section} · Level {turn.level}")
        try:
            ui.enforce_rate_limit(heavy=turn.index == 1)  # the first question starts an interview: a heavy job
            raw = st.write_stream(engine.question_stream(session, turn, usage=usage), cursor=":violet[▍]")
        except Exception as exc:
            session.turns.pop()   # nothing was asked: the next try asks this question again
            ss.ai_error = (str(exc) if isinstance(exc, ui.RateLimited)
                           else f"The free AI models could not ask the next question ({exc.__class__.__name__}).")
            ss.ai_quota = isinstance(exc, ui.QuotaLimited)
            st.rerun()
    raw = raw if isinstance(raw, str) else "".join(str(part) for part in raw)
    question = engine.finish_question(session, turn, raw)
    audio = spoken(ve.speakable(question), session.config.voice, ss.get("ai_pitch", "+0Hz"))
    if audio:
        ss.ai_audio[turn.index] = audio
        ss.ai_autoplay = turn.index
    ui.log_usage("interview", mode=f"interview-{session.config.language}", model="auto", usage=usage,
                 latency_ms=int((time.perf_counter() - started) * 1000))
    st.rerun()


def take_answer(session: Session, submission: Any) -> None:
    """Show the answer at once, transcribe it if spoken, score it silently, then ask the next question."""
    text = (getattr(submission, "text", None) or (submission if isinstance(submission, str) else "") or "").strip()
    audio = getattr(submission, "audio", None)
    mode, seconds = "typed", None
    if audio is not None and not text:
        data = audio.getvalue()
        stats = ve.audio_stats(data) or {}
        seconds = float(stats.get("seconds") or 0.0) or None
        with st.chat_message("user"), st.spinner("Transcribing your answer..."):
            try:
                text = ve.listen(data, session.config.language)
                mode = "voice"
            except ve.VoiceError as exc:
                st.warning(str(exc), icon=":material/mic_off:", title="Could not understand the recording")
                return
            except Exception as exc:
                st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/mic_off:",
                         title="Could not understand the recording")
                return
    if not text:
        return
    with st.chat_message("user"):
        st.caption(":material/mic: Spoken answer" if mode == "voice" else ":material/keyboard: Typed answer")
        st.markdown(ui.escape_md(text))
    with st.status(":shimmer[Listening to your answer]", type="compact") as status:
        engine.submit_answer(session, text, mode=mode, seconds=seconds)
        status.update(label="Noted", state="complete")
    if engine.is_complete(session):
        request_finish()
        st.rerun()
    ss.ai_need_question = True


def finish(session: Session, cam: Dict[str, Any]) -> None:
    """End the interview: keep the camera summary if the browser measured one, score and write the report."""
    if session.current is not None:   # a question asked but not answered is left out of the report
        session.turns.pop()
    session.camera = cam if (session.config.camera and metrics.camera_recorded(cam)) else {}
    session.ended = True
    with st.spinner("Writing your report..."):
        card = metrics.scorecard(session)
        feedback = engine.final_feedback(session, card)
    ss.ai_card, ss.ai_feedback = card, feedback
    ss.ai_stage = "report"
    ss.pop("ai_finishing", None)
    st.rerun()


@st.fragment(run_every=1.0)
def wait_for_camera() -> None:
    """Rerun the page once the browser's camera summary is overdue (it normally arrives within a second)."""
    if time.time() - float(ss.get("ai_finish_at") or 0) > CAMERA_WAIT_S:
        st.rerun(scope="app")
    st.caption(":material/videocam: Collecting your camera summary (from your browser)...")


def answer_submitted() -> None:
    """The answer box's callback: queue the typed text or recording for this run (as ResumeGrill's chat does)."""
    ss.ai_pending = ss.get("ai_answer")


def answer_box(session: Session, finishing: bool) -> None:
    """The answer box, inline under the transcript. Not a page-level chat input: that one is docked outside the
    theme's main area (stMain), so its touch targets, wide-screen cap and smart auto-scroll would not apply."""
    current = session.current
    with st.container(key="ai_answer_box"):
        st.chat_input(
            "Type or speak your answer" if current else "Preparing the next question...",
            key="ai_answer", accept_audio=True, disabled=current is None or finishing, max_chars=3000,
            submit_mode="disable", on_submit=answer_submitted)


def live_view() -> None:
    session: Session = ss.ai_session
    current = session.current
    finishing = bool(ss.get("ai_finishing"))
    submission = ss.pop("ai_pending", None)
    cam = hud(session)

    if finishing:
        synced = cam.get("sync") == ss.get("ai_cam_sync")
        if not session.config.camera or synced or time.time() - float(ss.get("ai_finish_at") or 0) > CAMERA_WAIT_S:
            finish(session, cam)
        wait_for_camera()

    for turn in session.turns:
        if turn.question:
            question_block(session, turn)
        if turn.answered:
            answer_block(turn)

    if submission and current is not None and not finishing:
        take_answer(session, submission)
        current = session.current

    if ss.get("ai_error"):
        if ss.get("ai_quota"):  # the quota governor said no: the reset time and the own-key option
            st.warning(ss.ai_error, icon=":material/hourglass_top:", title="The interview is paused")
            quota_view.byok_panel("ai")
        else:
            st.error(ss.ai_error, icon=":material/error:", title="The interviewer could not continue")
        if st.button("Try again", icon=":material/refresh:", type="primary", key="ai_retry"):
            ss.pop("ai_error", None)
            ss.pop("ai_quota", None)
            ss.ai_need_question = True
            st.rerun()
        answer_box(session, finishing)
        return

    if ss.pop("ai_need_question", False) and not engine.is_complete(session) and not finishing:
        ask_next(session)

    if current is not None and not finishing:
        has_audio = bool((ss.get("ai_audio") or {}).get(current.index))
        with st.container(horizontal=True, gap="small", key="ai_controls"):
            st.button("Skip question", icon=":material/skip_next:", type="secondary", key="ai_skip",
                      on_click=skip_question)
            st.button("Repeat question (voice)", icon=":material/replay:", type="secondary", key="ai_repeat",
                      on_click=repeat_question, disabled=not has_audio,
                      help=None if has_audio else "The voice is unavailable right now; the question is shown above.")
        st.caption(":material/mic: Tap the mic in the box below to answer out loud, or type your answer. "
                   "Your answers are scored silently; the report comes at the end.")
    answer_box(session, finishing)
    ss.pop("ai_autoplay", None)


# ------------------------------------------------------------------------------------------------------------
# Report
# ------------------------------------------------------------------------------------------------------------

VERDICT_COLORS = {"Interview Ready": "green", "Strong": "blue", "Developing": "orange", "Needs Fundamentals": "red"}


def report_view() -> None:
    session: Session = ss.ai_session
    card: Dict[str, Any] = ss.ai_card
    feedback: Dict[str, Any] = ss.ai_feedback
    with st.container(border=True, key="ai_hero"):
        st.caption("**Your interview score**")
        st.markdown(f"<p class='ai-score'>{card['total']} / 100%</p>", unsafe_allow_html=True)
        with st.container(horizontal=True, gap="small", vertical_alignment="center"):
            st.badge(card["verdict"], icon=":material/workspace_premium:",
                     color=VERDICT_COLORS.get(card["verdict"], "gray"))
            st.badge(ui.plural(card["questions"], "question"), icon=":material/quiz:", color="gray")
            st.badge(f"Trail {card['trail']}", icon=":material/trending_up:", color="violet")
        st.markdown(ui.escape_md(feedback.get("summary", "")))

    with st.container(border=True, key="ai_breakdown"):
        st.markdown(f"**:material/bar_chart: Weighted breakdown** · weights total {card['weights_sum']:.0f}%")
        for row in card["rows"]:
            st.progress(min(1.0, row["score"] / 100),
                        text=f"{row['label']} · weight {row['weight']:.1f}% · {row['score']:.0f}/100")
        if not card["camera_on"]:
            st.caption(":material/videocam_off: Face expression & eye contact: **Not recorded**. Its 10% weight was "
                       "shared proportionally across the five measured parameters.")

    # st.columns (not a horizontal container): the theme stacks columns below 640 px, so phones get full-width cards.
    left, right = st.columns(2, gap="medium")
    with left:
        with st.container(border=True, key="ai_sections", height="stretch"):
            st.markdown("**:material/segment: Section scores**")
            for section, value in card["sections"].items():
                st.progress(min(1.0, value / 100), text=f"{section} · {value:.0f}/100")
            st.caption(f":material/trending_up: Difficulty progression: **{card['trail']}**")
    with right:
        with st.container(border=True, key="ai_delivery", height="stretch"):
            d = card["delivery"]
            st.markdown("**:material/record_voice_over: Delivery snapshot**")
            top = ", ".join(f"{w} ({n})" for w, n in d["top_fillers"]) or "none"
            st.markdown(f"- Average words per answer: **{d['avg_words']}**\n"
                        f"- Filler words: **{d['fillers']}** ({d['fillers_per_100']} per 100 words) · top: {top}\n"
                        f"- Estimated pace: **{report_pdf.pace(d)}**\n"
                        f"- Voice answers: {d['voice_answers']} · skipped: {d['skipped']}")
            if card["camera_on"] and card["camera"]:
                st.markdown("**:material/videocam: Face & eye contact** (browser-only, anonymous)")
                st.markdown("\n".join(f"- {label}: **{report_pdf.cam_pct(card['camera'][key])}**"
                                      for key, label in metrics.CAMERA_FIELDS))
            else:
                st.caption(":material/videocam_off: Camera: Not recorded")

    left, right = st.columns(2, gap="medium")
    with left:
        with st.container(border=True, key="ai_strengths", height="stretch"):
            st.markdown("**:material/thumb_up: Top 3 strengths**")
            st.markdown("\n".join(f"{i}. {ui.escape_md(s)}" for i, s in enumerate(feedback["strengths"], 1)))
    with right:
        with st.container(border=True, key="ai_improvements", height="stretch"):
            st.markdown("**:material/trending_up: Top 3 improvements**")
            st.markdown("\n".join(f"{i}. {ui.escape_md(s)}" for i, s in enumerate(feedback["improvements"], 1)))

    st.markdown("**:material/forum: Turn-by-turn review**")
    for t in session.answered:
        with st.expander(f"Q{t.index} · {t.section} · Level {t.level} · {t.score or 0:.1f}/10"
                         + (" (estimated)" if t.estimated else ""), key=f"ai_turn_{t.index}"):
            st.markdown(f"**Question:** {ui.escape_md(t.question)}")
            st.markdown(f"**Your answer:** {'*(skipped)*' if t.skipped else ui.escape_md(t.answer)}")
            if t.well:
                st.markdown(f":green[**What went well:**] {ui.escape_md(t.well)}")
            if t.missing:
                st.markdown(f":orange[**What was missing:**] {ui.escape_md(t.missing)}")
            if t.ideal_answer:
                st.markdown(f":violet[**Ideal spoken answer:**] {ui.escape_md(t.ideal_answer)}")

    with st.container(horizontal=True, gap="small", key="ai_exports"):
        st.download_button("Download PDF report", report_pdf.report_pdf(session, card, feedback),
                           file_name="ai-interview-report.pdf", mime="application/pdf",
                           icon=":material/picture_as_pdf:", on_click="ignore", key="ai_pdf")
        st.download_button("Download Markdown", report_pdf.report_markdown(session, card, feedback),
                           file_name="ai-interview-report.md", mime="text/markdown", icon=":material/download:",
                           on_click="ignore", key="ai_md")
    with st.container(horizontal=True, gap="small", key="ai_next"):
        st.button("Start new interview", icon=":material/restart_alt:", type="primary", key="ai_new",
                  on_click=reset_to_setup)
        weak = engine.weakest_section(session)
        st.button(f"Practice weak section again ({weak})" if weak else "Practice weak section again",
                  icon=":material/fitness_center:", key="ai_weak", on_click=practice_weak_section,
                  disabled=not weak)


# ------------------------------------------------------------------------------------------------------------
# Page
# ------------------------------------------------------------------------------------------------------------

PAGE_CSS = """
<style>
.st-key-ai_hero [data-testid="stMarkdownContainer"] p.ai-score {
  font-size: clamp(2.6rem, 2rem + 3vw, 3.75rem) !important; font-weight: 750 !important; line-height: 1.05 !important;
  margin: 0 !important; letter-spacing: -0.02em; }
</style>
"""

ss.setdefault("ai_stage", "setup")
if ss.ai_stage != "setup" and not isinstance(ss.get("ai_session"), Session):
    ss.ai_stage = "setup"
if ss.ai_stage == "report" and not ss.get("ai_card"):
    ss.ai_stage = "setup"
st.html(PAGE_CSS)
st.title(":material/record_voice_over: AI Interviewer", anchor=False)
if ss.ai_stage == "live":
    live_view()
elif ss.ai_stage == "report":
    report_view()
else:
    setup_view()
