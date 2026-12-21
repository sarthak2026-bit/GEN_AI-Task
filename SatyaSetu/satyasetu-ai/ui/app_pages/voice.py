"""Voice: talk to SatyaSetu out loud, or let two AI voices (different models) discuss a topic."""

from __future__ import annotations

import time
from typing import Any, Dict, List

import streamlit as st

import chat_engine
import satya_ui as ui
import voice_engine as ve
import voice_orb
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


def persona_model(persona: Dict[str, str]) -> str:
    return persona["model"] if persona["model"] in models else preferred(prof.get("default_model", ""))


def start_conversation(lang: str, persona: Dict[str, str], model: str, rate: str, plugins: Dict[str, bool]) -> None:
    """The only place the assistant speaks first: after the user picked a language and a voice and pressed Start."""
    hello = ve.greeting(persona)
    audio, tts_error = synthesize(hello, persona["voice"], rate, persona["pitch"])
    first = {"role": "assistant", "text": hello, "id": ui.new_id(), "audio": audio, "tts_error": tts_error}
    st.session_state.voice_talk = [first]
    st.session_state.voice_cfg = {"lang": lang, "persona": persona["id"], "model": model, "rate": rate,
                                  "plugins": plugins}
    st.session_state.voice_stage = "live"
    st.session_state.voice_autoplay = first["id"]
    st.session_state.voice_rec_n += 1


def change_setup() -> None:
    """Back to the setup screen; the conversation is kept until a new one starts."""
    st.session_state.voice_stage = "setup"
    st.session_state.pop("voice_autoplay", None)


def end_conversation() -> None:
    st.session_state.voice_stage = "setup"
    st.session_state.voice_talk = []
    st.session_state.pop("voice_cfg", None)
    st.session_state.pop("voice_autoplay", None)


def user_caption(msg: Dict[str, Any], lang: str) -> str:
    how = ":material/mic:" if msg.get("spoken") else ":material/keyboard:"
    return f"{how} You · {ve.LANGUAGES[lang]['english']}"


st.title(":material/graphic_eq: Voice", anchor=False)
st.caption("Talk out loud with an AI assistant in your own language. Pick a language, pick a voice, and start.")
if not ready:
    st.warning("Add a free `GROQ_API_KEY` on the System page to use voice.", icon=":material/key:")
    st.stop()

talk_tab, panel_tab = st.tabs([":material/mic: Talk", ":material/groups: Voice panel"])

# --- Talk: set up silently, then a live conversation with the orb and a transcript ---------------------------
with talk_tab:
    cfg = st.session_state.get("voice_cfg")
    if st.session_state.get("voice_stage") != "live" or not cfg or cfg.get("lang") not in ve.LANGUAGES:
        st.session_state.voice_stage = "setup"

    if st.session_state.voice_stage == "setup":
        # Nothing is synthesized or played on this screen: the assistant stays silent until Start.
        lang = st.session_state.get("voice_lang")
        lang = lang if lang in ve.LANGUAGES else None
        personas = ve.PERSONAS[lang] if lang else []
        if st.session_state.get("voice_persona") not in {p["id"] for p in personas}:
            st.session_state.voice_persona = None
        persona = next((p for p in personas if p["id"] == st.session_state.voice_persona), None)

        hint = ("Choose a language to begin." if not lang else
                f"Now choose a voice for {ve.LANGUAGES[lang]['english']}." if not persona else
                f"{persona['name']} is ready. Press Start conversation.")
        st.html(voice_orb.orb_html("idle", hint=hint))

        st.markdown("**:violet[1]  Choose a language**")
        lang = st.segmented_control("Language", list(ve.LANGUAGES), key="voice_lang", format_func=lang_label,
                                    label_visibility="collapsed", width="stretch", persist_state="session")
        if lang == "hinglish":
            st.caption(":material/info: Speak Hindi and English mixed. Replies come in Roman letters, "
                       "the way Hinglish is typed.")
        elif lang in ("bho", "mai"):
            st.caption(f":material/info: {ve.LANGUAGES[lang]['english']} replies use the Hindi voices, which share "
                       "its Devanagari script and sound.")

        st.markdown("**:violet[2]  Choose your AI voice**")
        if not lang:
            st.caption("The voices for your language appear here.")
        else:
            for col, p in zip(st.columns(4, gap="small"), personas):
                chosen = persona is not None and p["id"] == persona["id"]
                with col.container(border=True, height="stretch", gap="small"):
                    st.markdown(f"### {face(p)}\n**{p['name']}**")
                    st.badge("Female" if p["gender"] == "female" else "Male",
                             color="violet" if p["gender"] == "female" else "blue")
                    st.caption(f":material/neurology: {models[persona_model(p)]['label']}  \n"
                               f"{p['style'].capitalize()}")
                    st.button("Selected" if chosen else "Choose", key=f"pick_{p['id']}", width="stretch",
                              type="primary" if chosen else "secondary",
                              icon=":material/check_circle:" if chosen else ":material/record_voice_over:",
                              on_click=pick_persona, args=(p["id"],))

        talk_model, talk_rate = None, "+0%"
        st.session_state.setdefault("voice_plugins", [k for k, on in (prof.get("plugins") or {}).items()
                                                      if on and k in chat_engine.PLUGINS])
        with st.expander("Options", icon=":material/tune:"):
            with st.container(horizontal=True, vertical_alignment="bottom"):
                if persona:
                    talk_model = model_select("Model", f"voice_model_{persona['id']}", persona_model(persona))
                talk_rate = st.segmented_control("Speed", list(ve.SPEEDS), format_func=ve.SPEEDS.get,
                                                 required=True, default="+0%", key="voice_rate")
            # Same grounding plugins as the text chat, starting from the user's profile defaults.
            talk_plugins_sel = st.pills("Answer from", list(chat_engine.PLUGINS), selection_mode="multi",
                                        key="voice_plugins",
                                        format_func=lambda k: f"{chat_engine.PLUGINS[k]['icon']} "
                                                              f"{chat_engine.PLUGINS[k]['label']}",
                                        help="Ground spoken answers in your documents or the web, exactly like "
                                             "the text chat's plugins. Leave both off for a plain conversation.")

        if st.button("Start conversation", icon=":material/play_circle:", type="primary", width="stretch",
                     disabled=not (lang and persona), key="voice_start"):
            with st.spinner(f"{persona['name']} is getting ready..."):
                start_conversation(lang, persona, talk_model or persona_model(persona), talk_rate or "+0%",
                                   {k: k in (talk_plugins_sel or []) for k in chat_engine.PLUGINS})
            st.rerun()

    else:
        lang = cfg["lang"]
        persona = next((p for p in ve.PERSONAS[lang] if p["id"] == cfg["persona"]), ve.PERSONAS[lang][0])
        talk: List[Dict[str, Any]] = st.session_state.voice_talk
        autoplay_id = st.session_state.pop("voice_autoplay", None)

        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small", width="content"):
                st.markdown(f"**{face(persona)} {persona['name']}**")
                st.badge(ve.LANGUAGES[lang]["english"], icon=":material/translate:", color="violet")
            with st.container(horizontal=True, gap="small", width="content"):
                st.button("Change language & voice", icon=":material/tune:", type="tertiary",
                          on_click=change_setup, key="voice_change")
                st.button("End conversation", icon=":material/call_end:", type="secondary",
                          on_click=end_conversation, key="voice_end")

        fresh = next((m for m in talk if m.get("id") == autoplay_id and m.get("audio")), None)
        orb_slot = st.empty()

        def orb(state: str, seconds: float = 0.0) -> None:
            orb_slot.html(voice_orb.orb_html(state, live=True, speak_seconds=seconds,
                                             hint=f"Tap the microphone and speak in {ve.LANGUAGES[lang]['english']}."))

        if fresh:  # a new reply is playing: the orb speaks for as long as its audio lasts
            orb("speaking", voice_orb.mp3_seconds(fresh["audio"]))
        else:
            orb("ready")

        with st.container(height=420, border=True, autoscroll=True, key="voice_transcript"):
            for msg in talk:
                mine = msg["role"] == "user"
                with st.chat_message("user" if mine else persona["name"],
                                     avatar=my_avatar if mine else face(persona)):
                    st.caption(user_caption(msg, lang) if mine else f"**{persona['name']}**")
                    st.markdown(ui.escape_md(msg["text"]))
                    if msg.get("sources"):
                        st.caption(":material/database: " + " · ".join(ui.escape_md(n) for n in msg["sources"]))
                    show_audio(msg, autoplay_id)
            live_turn = st.container()  # the new question appears here while the answer is prepared

        with st.container(key=voice_orb.MIC_KEY):
            recording = st.audio_input(f"Tap the microphone and speak in {ve.LANGUAGES[lang]['english']}",
                                       key=f"voice_rec_{st.session_state.voice_rec_n}", sample_rate=16000)
        with st.form("voice_type", clear_on_submit=True, border=False):
            with st.container(horizontal=True, vertical_alignment="bottom"):
                typed = st.text_input("Or type", placeholder=f"Or type a message to {persona['name']}",
                                      label_visibility="collapsed")
                sent = st.form_submit_button("Send", icon=":material/send:")
        pending = bool(talk) and talk[-1]["role"] == "user"  # asked, but the answer failed last time
        retry = pending and st.button("Answer again", icon=":material/refresh:", type="primary", key="voice_retry")

        question, spoken = "", False
        if recording is not None:
            st.session_state.voice_rec_n += 1  # a fresh recorder for the next turn
            orb("transcribing")
            try:
                question, spoken = ve.listen(recording.getvalue(), lang), True
            except ve.VoiceError as exc:
                orb("ready")
                with live_turn:
                    st.warning(str(exc), icon=":material/mic_off:", title="Could not understand the recording")
            except Exception as exc:  # unexpected: still tell the user what happened
                orb("ready")
                with live_turn:
                    st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/mic_off:",
                             title="Could not understand the recording")
        elif sent and typed.strip():
            question = typed.strip()

        if question:
            # Show and keep what the user said first, so it is never lost if the answer step fails.
            talk.append({"role": "user", "text": question, "spoken": spoken})
            with live_turn, st.chat_message("user", avatar=my_avatar):
                st.caption(user_caption(talk[-1], lang))
                st.markdown(ui.escape_md(question))
        elif retry:
            question = talk[-1]["text"]

        if question:
            usage: Dict[str, int] = {}
            started = time.perf_counter()
            plugins = dict(cfg.get("plugins") or {})
            if plugins.get("knowledge"):
                ui.warm_models()
            orb("searching" if any(plugins.values()) else "thinking")
            try:
                ui.enforce_rate_limit()  # fair use: same per-minute limits as Ask
                # The voice's language wins over the profile's answer language.
                instructions = (chat_engine.personalization({**prof, "language": "Auto"}) + "\n\n"
                                + ve.persona_instructions(persona)).strip()
                answer, docs = ve.talk_reply(paired_turns(talk), question, model=cfg["model"], usage=usage,
                                             plugins=plugins, instructions=instructions, lang=lang, progress=orb)
            except Exception as exc:
                orb("ready")
                message = str(exc) if isinstance(exc, (ve.VoiceError, ui.RateLimited)) else f"{exc.__class__.__name__}: {exc}"
                with live_turn:
                    st.error(f"{message}  \nYour question is saved: use **Answer again** to retry.",
                             icon=":material/error:", title=f"{persona['name']} could not answer")
                if not pending:  # first failure: offer the retry right here
                    st.button("Answer again", icon=":material/refresh:", type="primary", key="voice_retry")
                st.stop()
            audio, tts_error = synthesize(answer, persona["voice"], cfg["rate"], persona["pitch"])
            ui.log_usage("voice", mode=f"voice-{lang}", model=cfg["model"], usage=usage,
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
