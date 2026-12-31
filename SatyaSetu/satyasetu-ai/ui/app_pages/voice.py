"""VaaniSetu, SatyaSetu AI's voice hub (file and URL stay "voice"): AI Voice Chat, the Placement & Practice Panel
(interview, debate or lesson by voice) and the Live Translator (speak one language, hear the AI in another)."""

from __future__ import annotations

import time
from contextlib import nullcontext
from typing import Any, Dict, List

import streamlit as st

import chat_engine
import satya_ui as ui
import voice_engine as ve
import voice_orb
from src.config import available_models

st.set_page_config(page_title="VaaniSetu · SatyaSetu AI", layout="centered")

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


def synthesize(text: str, voice: str, rate: str, pitch: str = "+0Hz", what: str = "answer") -> tuple:
    """(mp3 bytes, error). On failure the text is still shown, with a note under it."""
    try:
        audio = ve.speak(text, voice, rate, pitch)
    except Exception as exc:
        return b"", f"Voice playback is unavailable right now ({exc}). The full {what} is shown as text."
    if not audio:
        return b"", f"Voice playback returned no audio. The full {what} is shown as text."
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


# --- VaaniSetu hub: hero, three mode cards, a quick guide, then the modes as tabs ---------------------------
# (mode id, icon, name, one-line benefit). The page's file and URL stay "voice", so old bookmarks keep working.
VAANI_MODES = (
    ("chat", ":material/mic:", "AI Voice Chat",
     "Ask anything by voice in 7 languages, with grounded answers and the Rocket Orb."),
    ("practice", ":material/school:", "Placement & Practice Panel",
     "Mock interview, debate and teacher-student coaching for placements and vivas."),
    ("translate", ":material/translate:", "Live Translator",
     "Speak one language; hear and read the translation, or an answer, in another. Swap any time."),
)
VAANI_TABS = {mode: f"{icon} {name}" for mode, icon, name, _ in VAANI_MODES}


def open_mode(mode: str) -> None:
    """A mode card's button selects its tab (the tabs keep their state under the key vaani_mode)."""
    st.session_state.vaani_mode = VAANI_TABS[mode]


with st.container(key="vaani_hero", horizontal_alignment="center", gap="xsmall"):
    st.title(":material/graphic_eq: VaaniSetu", anchor=False, text_alignment="center")
    st.caption("Boost your communication for placements: talk, practise interviews and translate in 7 languages.",
               text_alignment="center")
if not ready:
    st.warning("Add a free `GROQ_API_KEY` on the System page to use VaaniSetu.", icon=":material/key:")
    st.stop()

active_tab = st.session_state.get("vaani_mode", VAANI_TABS["chat"])
for col, (mode, icon, name, benefit) in zip(st.columns(3, gap="small"), VAANI_MODES):
    chosen = active_tab == VAANI_TABS[mode]
    with col.container(border=True, height="stretch", key=f"vaani_card_{mode}", gap="small"):
        st.markdown(f"**{icon} {name}**")
        st.caption(benefit)
        st.space("stretch")
        st.button("Selected" if chosen else "Open", key=f"vaani_open_{mode}", width="stretch",
                  type="primary" if chosen else "secondary",
                  icon=":material/check_circle:" if chosen else ":material/arrow_downward:",
                  on_click=open_mode, args=(mode,), help=None if chosen else f"Open {name} below")
with st.container(horizontal=True, gap="small", horizontal_alignment="center", key="vaani_guide"):
    st.badge("1 · Pick a mode", icon=":material/touch_app:", color="violet")
    st.badge("2 · Choose language & voice", icon=":material/translate:", color="blue")
    st.badge("3 · Click Start", icon=":material/play_circle:", color="green")

# Every tab body still runs on each rerun (no .open guards), so each mode's recorder and state behave as before.
talk_tab, panel_tab, translator_tab = st.tabs([VAANI_TABS[m] for m, *_ in VAANI_MODES], key="vaani_mode",
                                              on_change="rerun")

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

        # autoscroll off: Streamlit's stick-to-bottom would pull a new question out of view while its answer is
        # written; the smart auto-scroll (glass_theme.py) places new turns and shows the latest ones on open.
        with st.container(height=420, border=True, autoscroll=False, key="voice_transcript"):
            for i, msg in enumerate(talk):
                mine = msg["role"] == "user"
                # Each question is an anchor for the smart auto-scroll (glass_theme.py).
                with (ui.turn_anchor("talk", msg.get("id") or f"i{i}") if mine else nullcontext()), \
                        st.chat_message("user" if mine else persona["name"],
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
            talk.append({"role": "user", "text": question, "spoken": spoken, "id": ui.new_id()})
            with live_turn, ui.turn_anchor("talk", talk[-1]["id"], fresh=True), \
                    st.chat_message("user", avatar=my_avatar):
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
                                             plugins=plugins, instructions=instructions, lang=lang, progress=orb,
                                             owner=ui.kb_owner())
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
        last_user = max((i for i, t in enumerate(session["transcript"]) if t["role"] == "user"), default=-1)
        with st.container(border=True):
            for i, t in enumerate(session["transcript"]):
                mine = t["role"] == "user"
                # A new reply is shown only after the AI's answer (one rerun): autoplay_id marks that run, so the
                # latest reply is flagged fresh and the page scrolls to it (glass_theme.py).
                with (ui.turn_anchor("panel", t.get("id") or f"i{i}", fresh=bool(autoplay_id) and i == last_user)
                      if mine else nullcontext()), \
                        st.chat_message("user" if mine else session["ai_name"],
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
                session["transcript"].append({"role": "user", "text": reply, "audio": reply_audio, "id": ui.new_id()})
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

# --- Live translator: speak one language, hear the AI in another -------------------------------------------
TR_MIC = voice_orb.TRANSLATOR_MIC_KEY
TR_AVATAR = ":material/translate:"
TR_KEEP_AUDIO = 24  # recordings and replies kept playable in the history; older turns keep only their text


def source_label(code: str) -> str:
    """"Your language" options: Custom (any language, detected) first, then the fixed languages."""
    return ve.AUTO_LABEL if code == ve.AUTO_LANG else lang_label(code)


def swap_languages() -> None:
    """⇄ on the setup screen: flip the two pickers (callbacks run before the widgets are drawn). Custom can only be
    the language you speak, so it never moves to the reply side."""
    ss = st.session_state
    if ss.get("tr_src") == ve.AUTO_LANG:
        return
    ss.tr_src, ss.tr_tgt = ss.get("tr_tgt"), ss.get("tr_src")


def swap_live() -> None:
    """⇄ during a session: the other person answers back, so the direction flips. History keeps its own pairs."""
    cfg = st.session_state.tr_cfg
    if cfg.get("src") == ve.AUTO_LANG:  # Custom is never a reply language
        return
    cfg["src"], cfg["tgt"] = cfg["tgt"], cfg["src"]
    st.session_state.tr_src, st.session_state.tr_tgt = cfg["src"], cfg["tgt"]
    st.session_state.tr_rec_n = st.session_state.get("tr_rec_n", 0) + 1
    st.session_state.pop("tr_autoplay", None)


def change_languages() -> None:
    """Back to setup with the current pair preselected; the history is kept until End session."""
    cfg = st.session_state.get("tr_cfg") or {}
    st.session_state.tr_stage = "setup"
    st.session_state.tr_src, st.session_state.tr_tgt = cfg.get("src"), cfg.get("tgt")
    st.session_state.pop("tr_autoplay", None)


def end_translation() -> None:
    st.session_state.tr_stage = "setup"
    st.session_state.tr_turns = []
    st.session_state.pop("tr_cfg", None)
    st.session_state.pop("tr_autoplay", None)


def src_title(src: str) -> str:
    name = ve.source_name(src)
    return name[:1].upper() + name[1:]


def pair_label(src: str, tgt: str) -> str:
    return f"{src_title(src)} → {ve.LANGUAGES[tgt]['english']}"


def draw_translator_turn(msg: Dict[str, Any], autoplay_id: Any, fresh: bool = False, index: int = 0) -> None:
    """User: how it was said, the recording, then the exact transcript. AI: the voice, then the exact same text.
    A user turn is an anchor for the smart auto-scroll; `fresh` = said in this run."""
    if msg["role"] == "user":
        with ui.turn_anchor("tr", msg.get("id") or f"i{index}", fresh=fresh), \
                st.chat_message("user", avatar=my_avatar):
            how = ":material/mic:" if msg.get("spoken") else ":material/keyboard:"
            st.caption(f"{how} You · {src_title(msg['src'])}")
            if msg.get("audio"):
                st.audio(msg["audio"], format="audio/wav", alt="Your recording")
            st.markdown(ui.escape_md(msg["text"]))
        return
    with st.chat_message("SatyaSetu", avatar=TR_AVATAR):
        st.caption(f":violet-badge[:material/translate: {pair_label(msg['src'], msg['tgt'])}] "
                   f"{ve.TRANSLATOR_MODES[msg['mode']]}")
        if msg.get("audio"):
            st.audio(msg["audio"], format="audio/mpeg", autoplay=msg.get("id") == autoplay_id,
                     alt=f"Reply in {ve.LANGUAGES[msg['tgt']]['english']}")
        st.markdown(ui.escape_md(msg["text"]))  # exactly the text that was spoken
        if msg.get("tts_error"):
            st.caption(f":material/volume_off: {msg['tts_error']}")
        if msg.get("sources"):
            st.caption(":material/database: " + " · ".join(ui.escape_md(n) for n in msg["sources"]))


def forget_old_audio(turns: List[Dict[str, Any]]) -> None:
    for old in [m for m in turns if m.get("audio")][:-TR_KEEP_AUDIO]:
        old["audio"] = b""


st.session_state.setdefault("tr_turns", [])
st.session_state.setdefault("tr_rec_n", 0)

with translator_tab:
    tr_cfg = st.session_state.get("tr_cfg")
    if (st.session_state.get("tr_stage") != "live" or not tr_cfg or tr_cfg.get("src") not in ve.SOURCE_LANGUAGES
            or tr_cfg.get("tgt") not in ve.LANGUAGES):
        st.session_state.tr_stage = "setup"

    if st.session_state.tr_stage == "setup":
        # Nothing is synthesized or played here: the translator stays silent until Start translation.
        for k, allowed in (("tr_src", ve.SOURCE_LANGUAGES), ("tr_tgt", ve.LANGUAGES)):
            if st.session_state.get(k) not in allowed:
                st.session_state.pop(k, None)
        src, tgt = st.session_state.get("tr_src"), st.session_state.get("tr_tgt")
        hint = ("Choose the language you speak and the language the AI replies in." if not (src and tgt) else
                "Choose two different languages." if src == tgt else
                f"Speak {ve.source_name(src)}, hear {ve.LANGUAGES[tgt]['english']}. "
                "Press Start translation.")
        st.html(voice_orb.orb_html("idle", hint=hint, mic_key=TR_MIC))

        with st.container(horizontal=True, vertical_alignment="bottom", key="tr_pickers"):  # stacked on phones
            src = st.selectbox("Speak in", list(ve.SOURCE_LANGUAGES), index=None, key="tr_src",
                               format_func=source_label, placeholder="Your language", icon=":material/mic:",
                               persist_state="session")
            st.button("Swap", icon=":material/swap_horiz:", key="tr_swap", on_click=swap_languages,
                      disabled=not (src or tgt) or src == ve.AUTO_LANG,
                      help="Custom can only be the language you speak" if src == ve.AUTO_LANG
                      else "Swap the two languages")
            tgt = st.selectbox("AI replies in", list(ve.LANGUAGES), index=None, key="tr_tgt",
                               format_func=lang_label, placeholder="Reply language", icon=":material/volume_up:",
                               persist_state="session")
        if src and tgt and src == tgt:
            st.caption(":material/info: Pick two different languages to translate between.")
        elif src == ve.AUTO_LANG:
            st.caption(":material/info: Custom: speak in any language, even a mix. The AI works out which one "
                       "and replies in the reply language.")
        elif "bho" in (src, tgt) or "mai" in (src, tgt):
            st.caption(":material/info: Bhojpuri and Maithili are heard and spoken with the Hindi voices, "
                       "which share their Devanagari script and sound.")

        tr_mode = st.segmented_control("What should the AI do?", list(ve.TRANSLATOR_MODES), required=True,
                                       default="translate", format_func=ve.TRANSLATOR_MODES.get, key="tr_mode",
                                       width="stretch")
        st.caption(":material/info: " + (
            "The AI says exactly what you said, in the reply language." if tr_mode == "translate" else
            "The AI understands your question and answers it in the reply language, from your documents or "
            "the web if you turn them on under Options."))

        st.session_state.setdefault("tr_plugins", [k for k, on in (prof.get("plugins") or {}).items()
                                                   if on and k in chat_engine.PLUGINS])
        with st.expander("Options", icon=":material/tune:"):
            with st.container(horizontal=True, vertical_alignment="bottom"):
                tr_gender = st.segmented_control(
                    "AI voice", ["female", "male"], required=True, default="female", key="tr_gender",
                    format_func=lambda g: (f"{ve.VOICES[ve.translator_voice(tgt, g)]['name']} · " if tgt else "")
                    + g.capitalize())
                tr_rate = st.segmented_control("Speed", list(ve.SPEEDS), format_func=ve.SPEEDS.get, required=True,
                                               default="+0%", key="tr_rate")
            # Measured on real Maithili and Bhojpuri speech: Gemini and Qwen translate them correctly, GPT-OSS
            # sometimes mistranslates Maithili words, so it is only the fallback here.
            tr_model = model_select("Model", "tr_model",
                                    preferred("gemini-3.5-flash-lite", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"))
            tr_plugins_sel = st.pills("Answer from", list(chat_engine.PLUGINS), selection_mode="multi",
                                      key="tr_plugins", disabled=tr_mode != "answer",
                                      format_func=lambda k: f"{chat_engine.PLUGINS[k]['icon']} "
                                                            f"{chat_engine.PLUGINS[k]['label']}",
                                      help="Translate & answer only: ground answers in your documents or the web, "
                                           "like the text chat's plugins.")

        if st.button("Start translation", icon=":material/play_circle:", type="primary", width="stretch",
                     disabled=not (src and tgt) or src == tgt, key="tr_start"):
            st.session_state.tr_cfg = {
                "src": src, "tgt": tgt, "mode": tr_mode or "translate", "gender": tr_gender or "female",
                "rate": tr_rate or "+0%", "model": tr_model,
                "plugins": {k: k in (tr_plugins_sel or []) for k in chat_engine.PLUGINS}}
            st.session_state.tr_stage = "live"
            st.session_state.tr_rec_n += 1
            st.session_state.pop("tr_autoplay", None)
            st.rerun()

    else:
        src, tgt, tr_mode = tr_cfg["src"], tr_cfg["tgt"], tr_cfg["mode"]
        src_name, tgt_name = ve.source_name(src), ve.LANGUAGES[tgt]["english"]
        custom_src = src == ve.AUTO_LANG
        tr_turns: List[Dict[str, Any]] = st.session_state.tr_turns
        tr_autoplay = st.session_state.pop("tr_autoplay", None)

        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
            with st.container(horizontal=True, vertical_alignment="center", gap="small", width="content"):
                st.badge(pair_label(src, tgt), icon=":material/translate:", color="violet")
                st.badge(ve.TRANSLATOR_MODES[tr_mode], icon=":material/tune:", color="gray")
            with st.container(horizontal=True, gap="small", width="content"):
                st.button("Swap", icon=":material/swap_horiz:", type="tertiary", on_click=swap_live,
                          key="tr_swap_live", disabled=custom_src,
                          help="Custom can only be the language you speak" if custom_src
                          else f"Speak {tgt_name} and hear {src_name} instead")
                st.button("Change languages", icon=":material/tune:", type="tertiary", on_click=change_languages,
                          key="tr_change")
                st.button("End session", icon=":material/call_end:", type="secondary", on_click=end_translation,
                          key="tr_end")

        tr_fresh = next((m for m in tr_turns if m.get("id") == tr_autoplay and m.get("audio")), None)
        tr_orb_slot = st.empty()

        def tr_orb(state: str, seconds: float = 0.0) -> None:
            tr_orb_slot.html(voice_orb.orb_html(state, live=True, speak_seconds=seconds, mic_key=TR_MIC,
                                                hint=f"Tap the microphone and speak {src_name}. "
                                                     f"The AI replies in {tgt_name}."))

        if tr_fresh:  # a new reply is playing: the orb speaks for as long as its audio lasts
            tr_orb("speaking", voice_orb.mp3_seconds(tr_fresh["audio"]))
        else:
            tr_orb("ready")

        with st.container(height=420, border=True, autoscroll=False, key="tr_transcript"):  # see voice_transcript
            if not tr_turns:
                st.caption(f"Your conversation appears here: what you say in {src_name}, and the AI's "
                           f"{tgt_name} reply with its voice.")
            for i, msg in enumerate(tr_turns):
                draw_translator_turn(msg, tr_autoplay, index=i)
            tr_live_turn = st.container()  # the new words appear here while the reply is prepared

        with st.container(key=TR_MIC):
            tr_recording = st.audio_input(f"Tap the microphone and speak {src_name}",
                                          key=f"tr_rec_{st.session_state.tr_rec_n}", sample_rate=16000)
        with st.form("tr_type", clear_on_submit=True, border=False):
            with st.container(horizontal=True, vertical_alignment="bottom"):
                tr_typed = st.text_input("Or type", placeholder=f"Or type in {src_name}",
                                         label_visibility="collapsed", key="tr_typed")
                tr_sent = st.form_submit_button("Send", icon=":material/send:")
        retry_label = "Translate again" if tr_mode == "translate" else "Answer again"
        tr_pending = bool(tr_turns) and tr_turns[-1]["role"] == "user"  # said, but the reply failed last time
        tr_retry = tr_pending and st.button(retry_label, icon=":material/refresh:", type="primary", key="tr_retry")

        said, spoken, said_audio = "", False, b""
        if tr_recording is not None:
            st.session_state.tr_rec_n += 1  # a fresh recorder for the next turn
            tr_orb("transcribing")
            try:
                said_audio = tr_recording.getvalue()
                said, spoken = ve.listen(said_audio, src), True  # locked to the input language and its script
            except ve.VoiceError as exc:
                tr_orb("ready")
                with tr_live_turn:
                    st.warning(str(exc), icon=":material/mic_off:", title="Could not understand the recording")
            except Exception as exc:  # unexpected: still tell the user what happened
                tr_orb("ready")
                with tr_live_turn:
                    st.error(f"{exc.__class__.__name__}: {exc}", icon=":material/mic_off:",
                             title="Could not understand the recording")
        elif tr_sent and tr_typed.strip():
            said = tr_typed.strip()

        if said:
            # The user's own words go on screen (and into the history) before any translation starts.
            tr_turns.append({"role": "user", "text": said, "spoken": spoken, "audio": said_audio if spoken else b"",
                             "src": src, "tgt": tgt, "mode": tr_mode, "id": ui.new_id()})
            with tr_live_turn:
                draw_translator_turn(tr_turns[-1], None, fresh=True, index=len(tr_turns) - 1)
        elif tr_retry:
            said = tr_turns[-1]["text"]

        if said:
            asked = tr_turns[-1]  # the pair and mode it was said with (a Swap since then does not change it)
            q_src, q_tgt, q_mode = asked["src"], asked["tgt"], asked["mode"]
            usage: Dict[str, int] = {}
            started = time.perf_counter()
            plugins = dict(tr_cfg.get("plugins") or {}) if q_mode == "answer" else {}
            if plugins.get("knowledge"):
                ui.warm_models()
            tr_orb("translating" if q_mode == "translate" else "searching" if any(plugins.values()) else "thinking")
            try:
                ui.enforce_rate_limit()  # fair use: same per-minute limits as Ask (guests included)
                if q_mode == "translate":
                    reply_text, docs = ve.translate(said, q_src, q_tgt, model=tr_cfg["model"], usage=usage), []
                else:
                    context = paired_turns([m for m in tr_turns[:-1] if m.get("mode") == "answer"])
                    reply_text, docs = ve.translate_answer(
                        context, said, src=q_src, tgt=q_tgt, model=tr_cfg["model"], usage=usage, plugins=plugins,
                        instructions=chat_engine.personalization({**prof, "language": "Auto"}).strip(),
                        progress=tr_orb, owner=ui.kb_owner())
            except Exception as exc:
                tr_orb("ready")
                message = str(exc) if isinstance(exc, (ve.VoiceError, ui.RateLimited)) else f"{exc.__class__.__name__}: {exc}"
                with tr_live_turn:
                    st.error(f"{message}  \nYour words are saved: use **{retry_label}** to retry.",
                             icon=":material/error:", title="The translator could not reply")
                if not tr_pending:  # first failure: offer the retry right here
                    st.button(retry_label, icon=":material/refresh:", type="primary", key="tr_retry")
                st.stop()
            audio, tts_error = synthesize(reply_text, ve.translator_voice(q_tgt, tr_cfg["gender"]), tr_cfg["rate"],
                                          what="translation" if q_mode == "translate" else "answer")
            ui.log_usage("voice", mode=f"{'translate' if q_mode == 'translate' else 'translate-answer'}-{q_src}-{q_tgt}",
                         model=tr_cfg["model"], usage=usage, latency_ms=int((time.perf_counter() - started) * 1000))
            reply_id = ui.new_id()
            tr_turns.append({"role": "assistant", "text": reply_text, "audio": audio, "tts_error": tts_error,
                             "id": reply_id, "src": q_src, "tgt": q_tgt, "mode": q_mode,
                             "sources": sorted({str((d.get("metadata") or {}).get("source") or d.get("title") or "")
                                                for d in docs} - {""})[:4]})
            forget_old_audio(tr_turns)
            st.session_state.tr_autoplay = reply_id
            st.rerun()
