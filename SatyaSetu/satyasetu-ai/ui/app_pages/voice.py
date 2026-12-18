"""Voice: talk to SatyaSetu out loud, or let two AI voices (different models) discuss a topic."""

from __future__ import annotations

import time
from typing import Any, Dict, List

import streamlit as st

import chat_engine
import satya_ui as ui
import voice_engine as ve
from src.config import available_models

st.set_page_config(layout="centered")

prof = ui.profile()
ready = ui.llm_ready()
models = {m["id"]: m for m in available_models()} or {"default": {"id": "default", "label": "Auto", "note": ""}}
model_ids = list(models)
voice_ids = list(ve.VOICES)
AVATARS = (":material/record_voice_over:", ":material/support_agent:")

my_avatar = ui.chat_avatar(ui.current_user())
st.session_state.setdefault("voice_talk", [])
st.session_state.setdefault("voice_rec_n", 0)


def preferred(*ids: str) -> str:
    return next((m for m in ids if m in models), model_ids[0])


def model_select(label: str, key: str, default: str) -> str:
    if st.session_state.get(key) not in models:
        st.session_state[key] = default
    return st.selectbox(label, model_ids, key=key, format_func=lambda m: models[m]["label"],
                        icon=":material/neurology:")


def voice_select(label: str, key: str, default: str) -> str:
    st.session_state.setdefault(key, default)
    return st.selectbox(label, voice_ids, key=key, format_func=ve.voice_label, icon=":material/graphic_eq:")


def synthesize(text: str, voice: str, rate: str, pitch: str = "+0Hz") -> tuple:
    """(mp3 bytes, error). On failure the text is still shown, with a note under it."""
    try:
        audio = ve.speak(text, voice, rate, pitch)
    except Exception as exc:
        return b"", f"Voice playback is unavailable right now ({exc}). The full answer is shown as text."
    if not audio:
        return b"", "Voice playback returned no audio. The full answer is shown as text."
    return audio, ""


def show_audio(msg: Dict[str, Any], autoplay_id: Any, fmt: str = "audio/mpeg") -> None:
    if msg.get("audio"):
        st.audio(msg["audio"], format=fmt, autoplay=msg.get("id") == autoplay_id)
    elif msg.get("tts_error"):
        st.caption(f":material/volume_off: {msg['tts_error']}")


def recording_text(recording: Any, language: str) -> str:
    """Transcript of a recording, or '' after showing a clear, actionable warning."""
    with st.spinner("Listening..."):
        try:
            return ve.listen(recording.getvalue(), language)
        except ve.VoiceError as exc:
            st.warning(str(exc), icon=":material/mic_off:", title="Could not understand the recording")
        except Exception as exc:  # unexpected: still tell the user what happened
            st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/mic_off:",
                     title="Could not understand the recording")
    return ""


def lang_label(code: str) -> str:
    lang = ve.LANGUAGES[code]
    return lang["label"] if lang["label"] == lang["english"] else f"{lang['label']} · {lang['english']}"


def pick_persona(persona_id: str) -> None:
    st.session_state.voice_persona = persona_id


def paired_turns(messages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """Finished user -> assistant exchanges (the opening greeting has no question, so it is skipped)."""
    return [{"question": a["text"], "answer": b["text"]} for a, b in zip(messages, messages[1:])
            if a["role"] == "user" and b["role"] == "assistant"]


def face(persona: Dict[str, str]) -> str:
    return ":material/face_3:" if persona["gender"] == "female" else ":material/face_6:"


st.title(":material/graphic_eq: Voice", anchor=False)
st.caption("Talk out loud with an AI assistant in your own language. Pick a language, pick a voice, and speak.")
if not ready:
    st.warning("Add a free `GROQ_API_KEY` on the System page to use voice.", icon=":material/key:")
    st.stop()

talk_tab, panel_tab = st.tabs([":material/mic: Talk", ":material/groups: Voice panel"])

# --- Talk: choose a language and an assistant, then speak with it -----------------------------------
with talk_tab:
    st.markdown("**:violet[1]  Choose a language**")
    lang = st.segmented_control("Language", list(ve.LANGUAGES), required=True, default="hi", key="voice_lang",
                                format_func=lang_label, label_visibility="collapsed", width="stretch",
                                persist_state="session")
    if lang in ("bho", "mai"):
        st.caption(f":material/info: {ve.LANGUAGES[lang]['english']} replies use the Hindi voices, which share "
                   "its Devanagari script and sound.")

    personas = ve.PERSONAS[lang]
    if st.session_state.get("voice_persona") not in {p["id"] for p in personas}:
        st.session_state.voice_persona = personas[0]["id"]
    persona = next(p for p in personas if p["id"] == st.session_state.voice_persona)

    st.markdown("**:violet[2]  Choose your AI assistant**")
    for col, p in zip(st.columns(4, gap="small"), personas):
        chosen = p["id"] == persona["id"]
        with col.container(border=True, height="stretch", gap="small"):
            st.markdown(f"### {face(p)}\n**{p['name']}**")
            st.badge("Female" if p["gender"] == "female" else "Male",
                     color="violet" if p["gender"] == "female" else "blue")
            p_model = p["model"] if p["model"] in models else preferred(prof.get("default_model", ""))
            st.caption(f":material/neurology: {models[p_model]['label']}  \n{p['style'].capitalize()}")
            st.button("Talking" if chosen else "Talk", key=f"pick_{p['id']}", width="stretch",
                      type="primary" if chosen else "secondary",
                      icon=":material/graphic_eq:" if chosen else ":material/mic:",
                      on_click=pick_persona, args=(p["id"],))

    # A new assistant (or language) starts a new conversation that opens with its spoken greeting.
    if st.session_state.get("voice_talk_for") != persona["id"]:
        hello = ve.greeting(persona)
        hello_audio, hello_error = synthesize(hello, persona["voice"], "+0%", persona["pitch"])
        st.session_state.voice_talk = [{"role": "assistant", "text": hello, "id": ui.new_id(),
                                        "audio": hello_audio, "tts_error": hello_error}]
        st.session_state.voice_talk_for = persona["id"]
        st.session_state.voice_autoplay = st.session_state.voice_talk[0]["id"]

    st.markdown(f"**:violet[3]  Talk with {persona['name']}**")
    with st.container(horizontal=True, vertical_alignment="bottom"):
        default_model = persona["model"] if persona["model"] in models else preferred(prof.get("default_model", ""))
        talk_model = model_select("Model", f"voice_model_{persona['id']}", default_model)
        talk_rate = st.segmented_control("Speed", list(ve.SPEEDS), format_func=ve.SPEEDS.get, required=True,
                                         default="+0%", key="voice_rate")
    # Same grounding plugins as the text chat, starting from the user's profile defaults.
    st.session_state.setdefault("voice_plugins", [k for k, on in (prof.get("plugins") or {}).items()
                                                  if on and k in chat_engine.PLUGINS])
    talk_plugins_sel = st.pills("Answer from", list(chat_engine.PLUGINS), selection_mode="multi",
                                key="voice_plugins", format_func=lambda k: f"{chat_engine.PLUGINS[k]['icon']} "
                                f"{chat_engine.PLUGINS[k]['label']}",
                                help="Ground spoken answers in your documents or the web, exactly like the "
                                     "text chat's plugins. Leave both off for a plain conversation.")
    talk_plugins = {k: k in (talk_plugins_sel or []) for k in chat_engine.PLUGINS}

    talk: List[Dict[str, Any]] = st.session_state.voice_talk
    autoplay_id = st.session_state.pop("voice_autoplay", None)
    convo = st.container(border=True)
    with convo:
        for msg in talk:
            mine = msg["role"] == "user"
            with st.chat_message("user" if mine else persona["name"],
                                 avatar=my_avatar if mine else face(persona)):
                st.markdown(ui.escape_md(msg["text"]))
                if msg.get("sources"):
                    st.caption(":material/database: " + " · ".join(ui.escape_md(n) for n in msg["sources"]))
                show_audio(msg, autoplay_id)
        live_turn = st.container()  # the new question appears here while the answer is prepared

        recording = st.audio_input(f"Tap the microphone and speak in {ve.LANGUAGES[lang]['english']}",
                                   key=f"voice_rec_{st.session_state.voice_rec_n}")
        with st.form("voice_type", clear_on_submit=True, border=False):
            with st.container(horizontal=True, vertical_alignment="bottom"):
                typed = st.text_input("Or type", placeholder=f"Or type a message to {persona['name']}",
                                      label_visibility="collapsed")
                sent = st.form_submit_button("Send", icon=":material/send:")
    pending = bool(talk) and talk[-1]["role"] == "user"  # asked, but the answer failed last time
    with st.container(horizontal=True):
        if pending:
            retry = st.button("Answer again", icon=":material/refresh:", type="primary", key="voice_retry")
        else:
            retry = False
        if len(talk) > 1:
            st.button("New conversation", icon=":material/restart_alt:", type="tertiary",
                      on_click=lambda: st.session_state.pop("voice_talk_for", None))

    question = ""
    if recording is not None:
        question = recording_text(recording, ve.LANGUAGES[lang]["whisper"])
        st.session_state.voice_rec_n += 1  # a fresh recorder for the next turn
    elif sent and typed.strip():
        question = typed.strip()

    if question:
        # Show and keep what the user said first, so it is never lost if the answer step fails.
        talk.append({"role": "user", "text": question})
        with live_turn, st.chat_message("user", avatar=my_avatar):
            st.markdown(ui.escape_md(question))
    elif retry:
        question = talk[-1]["text"]

    if question:
        usage: Dict[str, int] = {}
        started = time.perf_counter()
        if talk_plugins.get("knowledge"):
            ui.warm_models()
        with live_turn, st.spinner(f"{persona['name']} is thinking..."):
            try:
                ui.enforce_rate_limit()  # fair use: same per-minute limits as Ask
                answer, docs = ve.talk_reply(
                    paired_turns(talk), question, model=talk_model, usage=usage, plugins=talk_plugins,
                    instructions=(chat_engine.personalization(prof) + "\n\n" + ve.persona_instructions(persona)).strip())
            except Exception as exc:
                message = str(exc) if isinstance(exc, (ve.VoiceError, ui.RateLimited)) else f"{exc.__class__.__name__}: {exc}"
                st.error(f"{message}  \nYour question is saved: use **Answer again** to retry.",
                         icon=":material/error:", title=f"{persona['name']} could not answer")
                if not pending:  # first failure: offer the retry right here
                    st.button("Answer again", icon=":material/refresh:", type="primary", key="voice_retry")
                st.stop()
            audio, tts_error = synthesize(answer, persona["voice"], talk_rate, persona["pitch"])
        ui.log_usage("voice", mode=f"voice-{lang}", model=talk_model, usage=usage,
                     latency_ms=int((time.perf_counter() - started) * 1000))
        reply_id = ui.new_id()
        talk.append({"role": "assistant", "text": answer, "audio": audio, "tts_error": tts_error, "id": reply_id,
                     "sources": sorted({str((d.get("metadata") or {}).get("source") or d.get("title") or "")
                                        for d in docs} - {""})[:4]})
        st.session_state.voice_autoplay = reply_id
        st.rerun()

# --- Practice: an interview, debate or lesson between the user and the AI --------------------------
def session_script(session: Dict[str, Any]) -> str:
    split = ve.PANEL_STYLES[session["style"]]["roles"][session["role"]]
    head = (f"# {ve.PANEL_STYLES[session['style']]['label']}: {session['topic']}\n\n"
            f"*You: {split['you']}. {session['ai_name']} ({models.get(session['model'], {'label': session['model']})['label']}): "
            f"{split['ai_short']}.*\n\n")
    return head + "\n\n".join(f"**{'You' if t['role'] == 'user' else session['ai_name']}:** {t['text']}"
                              for t in session["transcript"])


def ai_turn(session: Dict[str, Any], final: bool = False) -> None:
    """Generate, voice and append the AI's next line."""
    usage: Dict[str, int] = {}
    started = time.perf_counter()
    with st.spinner(f"{session['ai_name']} is speaking..."):
        try:
            ui.enforce_rate_limit()
            text = ve.session_turn(session["topic"], session["transcript"], ai_name=session["ai_name"],
                                   style=session["style"], role=session["role"], model=session["model"],
                                   final=final, usage=usage)
        except Exception as exc:
            message = str(exc) if isinstance(exc, (ve.VoiceError, ui.RateLimited)) else f"{exc.__class__.__name__}: {exc}"
            st.error(message, icon=":material/error:", title=f"{session['ai_name']} could not answer")
            st.stop()
        audio, tts_error = synthesize(text, session["voice"], session["rate"])
    ui.log_usage("voice", mode=f"session-{session['style']}", model=session["model"], usage=usage,
                 latency_ms=int((time.perf_counter() - started) * 1000))
    entry_id = ui.new_id()
    session["transcript"].append({"role": "ai", "text": text, "audio": audio, "tts_error": tts_error,
                                  "id": entry_id})
    st.session_state.panel_autoplay = entry_id
    if final:
        session["done"] = True


def end_session() -> None:
    st.session_state.voice_session["done"] = True


with panel_tab:
    session = st.session_state.get("voice_session")
    live = bool(session) and not session.get("done")

    if not live:
        st.caption("Practise with the AI by voice: you take one part, the AI takes the other.")
        topic = st.text_input("Topic", placeholder="e.g. Should Indian companies adopt a 4-day work week?",
                              key="panel_topic")
        with st.container(horizontal=True, vertical_alignment="bottom"):
            style = st.segmented_control("Format", list(ve.PANEL_STYLES), required=True, default="interview",
                                         format_func=lambda s: ve.PANEL_STYLES[s]["label"], key="panel_style")
            n_turns = st.slider("Turns", 2, 10, 6, key="panel_turns", help="How many times you reply before the "
                                "AI wraps up. You can end the session any time.")
            panel_rate = st.segmented_control("Speed", list(ve.SPEEDS), format_func=ve.SPEEDS.get, required=True,
                                              default="+0%", key="panel_rate")
        roles = ve.PANEL_STYLES[style]["roles"]
        if len(roles) > 1:
            role = st.segmented_control("Your role", list(roles), required=True, default=list(roles)[0],
                                        format_func=lambda r: roles[r]["label"], key=f"panel_role_{style}")
        else:
            role = next(iter(roles))
        split = roles[role]

        you_col, ai_col = st.columns(2)
        with you_col.container(border=True, height="stretch"):
            st.markdown("**:material/person: You**")
            st.markdown(split["you"])
            st.caption(":material/mic: Speak with the microphone or type your replies.")
        with ai_col.container(border=True, height="stretch"):
            st.markdown(f"**{AVATARS[1]} AI assistant**")
            ai_voice = voice_select("Voice", "panel_voice_b", "en-IN-PrabhatNeural")
            ai_model = model_select("Model", "panel_model_b",
                                    preferred("gemini-3.5-flash-lite", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"))
            st.caption(split["ai_short"])

        if st.button("Start the session", icon=":material/play_circle:", type="primary",
                     disabled=not topic.strip(), width="stretch"):
            session = {"topic": topic.strip(), "style": style, "role": role, "voice": ai_voice, "model": ai_model,
                       "rate": panel_rate, "turns": n_turns, "ai_name": ve.VOICES[ai_voice]["name"],
                       "transcript": [], "done": False}
            st.session_state.voice_session = session
            st.session_state.panel_rec_n = st.session_state.get("panel_rec_n", 0) + 1
            ai_turn(session)  # the AI opens: greets, asks or explains, depending on the format
            st.rerun()

    if session:
        split = ve.PANEL_STYLES[session["style"]]["roles"][session["role"]]
        user_turns = sum(t["role"] == "user" for t in session["transcript"])
        if live:
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(f"**{ui.escape_md(session['topic'])}**")
                st.button("End session", icon=":material/stop_circle:", type="tertiary", on_click=end_session)
        else:
            st.divider()
            st.subheader(ui.escape_md(session["topic"]), anchor=False)
        with st.container(horizontal=True, gap="small"):
            st.badge(ve.PANEL_STYLES[session["style"]]["label"], icon=":material/forum:", color="violet")
            st.badge(f"You: {split['you'].split(':')[0]}", icon=":material/person:", color="blue")
            st.badge(f"{session['ai_name']}: {split['ai_short']}", icon=":material/support_agent:", color="green")
            st.badge(f"Turn {min(user_turns + 1, session['turns'])} of {session['turns']}" if live else "Finished",
                     icon=":material/timer:", color="gray")

        autoplay_id = st.session_state.pop("panel_autoplay", None)
        with st.container(border=True):
            for t in session["transcript"]:
                mine = t["role"] == "user"
                with st.chat_message("user" if mine else session["ai_name"],
                                     avatar=my_avatar if mine else AVATARS[1]):
                    st.markdown(f"**{'You' if mine else session['ai_name']}**  \n{ui.escape_md(t['text'])}")
                    show_audio(t, autoplay_id, "audio/wav" if mine else "audio/mpeg")
            if live:
                recording = st.audio_input("Tap the microphone and reply",
                                           key=f"panel_rec_{st.session_state.get('panel_rec_n', 0)}")
                with st.form("panel_type", clear_on_submit=True, border=False):
                    with st.container(horizontal=True, vertical_alignment="bottom"):
                        typed = st.text_input("Or type", placeholder="Or type your reply",
                                              label_visibility="collapsed")
                        sent = st.form_submit_button("Send", icon=":material/send:")

        if live:
            reply, reply_audio = "", b""
            if recording is not None:
                reply = recording_text(recording, "")  # practice sessions follow whatever language you speak
                reply_audio = recording.getvalue() if reply else b""
                st.session_state.panel_rec_n = st.session_state.get("panel_rec_n", 0) + 1
            elif sent and typed.strip():
                reply = typed.strip()
            if reply:
                session["transcript"].append({"role": "user", "text": reply, "audio": reply_audio})
                ai_turn(session, final=user_turns + 1 >= session["turns"])
                st.rerun()
        else:
            script = session_script(session)
            with st.container(horizontal=True):
                st.download_button("Download transcript", script, file_name="satyasetu-voice-session.md",
                                   mime="text/markdown", icon=":material/description:", on_click="ignore")
                if st.button("Save to Artifacts", icon=":material/inventory_2:"):
                    ui.lib().save_artifact({
                        "title": f"{ve.PANEL_STYLES[session['style']]['label']}: {session['topic']}"[:120],
                        "kind": "report", "content": script, "thread_id": None, "project_id": None})
                    st.toast("Saved to Artifacts.", icon=":material/inventory_2:")
                st.button("Clear", icon=":material/delete_sweep:", type="tertiary",
                          on_click=lambda: st.session_state.pop("voice_session", None))
