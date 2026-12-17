"""Voice mode: speech in (Groq Whisper), speech out (free Microsoft Edge neural voices via edge-tts).

* LANGUAGES / PERSONAS - six languages, each with female and male AI assistants on different models.
* talk_reply   - one spoken turn of a voice conversation with the chosen assistant.
* session_turn - the AI's next line in a practice session with the user: interview, debate, or a
                 lesson where the AI teaches and the user learns.
* speak        - text to MP3 bytes in the chosen voice.
"""

from __future__ import annotations

import array
import asyncio
import io
import math
import re
import sys
import unicodedata
import wave
from typing import Any, Dict, List, Optional, Tuple

from langchain_core.messages import HumanMessage, SystemMessage

import chat_engine

# Free neural voices (no API key). Each id is an edge-tts ShortName.
VOICES: Dict[str, Dict[str, str]] = {
    "en-IN-NeerjaNeural": {"name": "Neerja", "accent": "Indian English", "gender": "female"},
    "en-IN-PrabhatNeural": {"name": "Prabhat", "accent": "Indian English", "gender": "male"},
    "hi-IN-SwaraNeural": {"name": "Swara", "accent": "Hindi", "gender": "female"},
    "hi-IN-MadhurNeural": {"name": "Madhur", "accent": "Hindi", "gender": "male"},
    "en-US-AriaNeural": {"name": "Aria", "accent": "American English", "gender": "female"},
    "en-US-GuyNeural": {"name": "Guy", "accent": "American English", "gender": "male"},
    "en-GB-SoniaNeural": {"name": "Sonia", "accent": "British English", "gender": "female"},
    "en-GB-RyanNeural": {"name": "Ryan", "accent": "British English", "gender": "male"},
    "bn-IN-TanishaaNeural": {"name": "Tanishaa", "accent": "Bengali", "gender": "female"},
    "bn-IN-BashkarNeural": {"name": "Bashkar", "accent": "Bengali", "gender": "male"},
    "mr-IN-AarohiNeural": {"name": "Aarohi", "accent": "Marathi", "gender": "female"},
    "mr-IN-ManoharNeural": {"name": "Manohar", "accent": "Marathi", "gender": "male"},
}

# Languages for Voice mode. `whisper` is the speech-recognition hint; Bhojpuri and Maithili have no
# dedicated recognizer or voice, so they use Hindi (same Devanagari script, closely related sound).
# English has no hint: Indian users often speak Hindi or Hinglish to an English assistant, and a forced
# "en" makes Whisper translate that speech badly instead of transcribing it.
LANGUAGES: Dict[str, Dict[str, str]] = {
    "hi": {"label": "हिन्दी", "english": "Hindi", "whisper": "hi",
           "rule": "Reply only in simple, natural Hindi written in Devanagari script.",
           "greeting": "नमस्ते! मैं {name} हूँ। बताइए, आज मैं आपकी क्या मदद करूँ?"},
    "en": {"label": "English", "english": "English", "whisper": "",
           "rule": "Reply only in clear, simple English.",
           "greeting": "Hello! I'm {name}. What would you like to talk about today?"},
    "bho": {"label": "भोजपुरी", "english": "Bhojpuri", "whisper": "hi",
            "rule": "Reply only in Bhojpuri (भोजपुरी) written in Devanagari script. Use real everyday Bhojpuri "
                    "words and grammar (for example हम, रउआ, बा, बानी, बाटे, का, कइसे, होई), not standard Hindi.",
            "greeting": "प्रणाम! हम {name} बानी। बताईं, रउआ के का मदद करीं?"},
    "mai": {"label": "मैथिली", "english": "Maithili", "whisper": "hi",
            "rule": "Reply only in Maithili (मैथिली) written in Devanagari script. Use real everyday Maithili "
                    "words and grammar (for example हम, अहाँ, छी, अछि, की, कोना, सकैत छी), not standard Hindi.",
            "greeting": "प्रणाम! हम {name} छी। कहू, हम अहाँक की सहायता करी?"},
    "bn": {"label": "বাংলা", "english": "Bengali", "whisper": "bn",
           "rule": "Reply only in simple, natural Bengali written in Bengali script.",
           "greeting": "নমস্কার! আমি {name}। বলুন, আজ আমি আপনাকে কীভাবে সাহায্য করতে পারি?"},
    "mr": {"label": "मराठी", "english": "Marathi", "whisper": "mr",
           "rule": "Reply only in simple, natural Marathi written in Devanagari script.",
           "greeting": "नमस्कार! मी {name}. सांगा, आज मी तुम्हाला काय मदत करू?"},
}

# Native voice per language and gender (Bhojpuri and Maithili borrow the Hindi voices).
_NATIVE = {
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"), "bho": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    "mai": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"), "bn": ("bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"),
    "mr": ("mr-IN-AarohiNeural", "mr-IN-ManoharNeural"), "en": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
}
# A second, distinct voice per gender: another accent for English, a pitch-shifted native voice otherwise.
_SECOND = {"en": ("en-US-AvaNeural", "en-GB-OliverNeural")}

_NAMES = {
    "hi": ("Swara", "Madhur", "Kavya", "Arjun"), "en": ("Neerja", "Prabhat", "Ava", "Oliver"),
    "bho": ("Sona", "Ramu", "Phoolmati", "Bhola"), "mai": ("Maithili", "Vidyapati", "Janaki", "Mithilesh"),
    "bn": ("Tanishaa", "Bashkar", "Rupa", "Sourav"), "mr": ("Aarohi", "Manohar", "Sayali", "Omkar"),
}
# (gender, model, personality) for the four assistants of every language. Fast models only: voice needs
# replies in seconds. GPT-OSS 20B is weak in Bengali, Marathi, Bhojpuri and Maithili, so Qwen replaces it there.
_STRONG_MULTILINGUAL = "qwen/qwen3.8-27b"
_SLOTS = (
    ("female", "gemini-3.5-flash-lite", "warm and friendly, explains patiently"),
    ("male", "openai/gpt-oss-120b", "calm and knowledgeable, gives precise answers"),
    ("female", "qwen/qwen3.8-27b", "cheerful and quick, keeps it short"),
    ("male", "openai/gpt-oss-20b", "practical and to the point, like a helpful friend"),
)


def _personas() -> Dict[str, List[Dict[str, str]]]:
    out: Dict[str, List[Dict[str, str]]] = {}
    for lang, names in _NAMES.items():
        female, male = _NATIVE[lang]
        second_f, second_m = _SECOND.get(lang, (female, male))
        voices = ((female, "+0Hz"), (male, "+0Hz"),
                  (second_f, "+0Hz" if lang in _SECOND else "+12Hz"),
                  (second_m, "+0Hz" if lang in _SECOND else "-10Hz"))
        out[lang] = [
            {"id": f"{lang}-{i}", "lang": lang, "name": names[i], "gender": gender,
             "model": _STRONG_MULTILINGUAL if model == "openai/gpt-oss-20b" and lang not in ("en", "hi") else model,
             "style": style, "voice": voices[i][0], "pitch": voices[i][1]}
            for i, (gender, model, style) in enumerate(_SLOTS)
        ]
    return out


PERSONAS: Dict[str, List[Dict[str, str]]] = _personas()


def persona_instructions(persona: Dict[str, str]) -> str:
    lang = LANGUAGES[persona["lang"]]
    self_form = "feminine" if persona["gender"] == "female" else "masculine"
    return (f"Your name is {persona['name']}. You are a {persona['gender']} voice assistant in SatyaSetu AI; "
            f"your personality: {persona['style']}. When you refer to yourself, use {self_form} grammatical forms. "
            f"{lang['rule']} Even if the user writes or speaks in another language, answer in {lang['english']}.")


def greeting(persona: Dict[str, str]) -> str:
    return LANGUAGES[persona["lang"]]["greeting"].format(name=persona["name"])

SPEEDS = {"-15%": "Slow", "+0%": "Normal", "+15%": "Fast"}

# Practice sessions between the user and one AI speaker. Each format offers one or more role splits:
# `you` is the user's part, `ai` the AI's part, `open` how the AI starts the session.
PANEL_STYLES: Dict[str, Dict[str, Any]] = {
    "interview": {
        "label": "Interview",
        "roles": {
            "you_ask": {
                "label": "I ask, AI answers",
                "you": "The host: you ask the questions",
                "ai_short": "The expert guest",
                "ai": "the expert guest being interviewed: answer each of the host's questions clearly with concrete "
                      "facts and examples, then invite the next question",
                "open": "Greet the host in one sentence, introduce yourself as the expert on the topic, and say you "
                        "are ready for the first question.",
            },
            "ai_asks": {
                "label": "AI interviews me",
                "you": "The guest: you answer the questions",
                "ai_short": "The interviewer",
                "ai": "the interviewer: ask one sharp, relevant question at a time, react briefly and fairly to each "
                      "answer, then ask the next question",
                "open": "Greet the guest in one sentence and ask your first interview question on the topic.",
            },
        },
    },
    "debate": {
        "label": "Debate",
        "roles": {
            "you_for": {
                "label": "I argue FOR",
                "you": "You argue FOR the topic",
                "ai_short": "Argues AGAINST the topic",
                "ai": "arguing AGAINST the topic: rebut the user's last point politely but firmly with a reason or "
                      "example, then add one argument of your own",
                "open": "Greet the user briefly, say you will argue against the topic, and invite their opening "
                        "argument.",
            },
            "you_against": {
                "label": "I argue AGAINST",
                "you": "You argue AGAINST the topic",
                "ai_short": "Argues FOR the topic",
                "ai": "arguing FOR the topic: rebut the user's last point politely but firmly with a reason or "
                      "example, then add one argument of your own",
                "open": "Greet the user briefly, make your opening argument for the topic in two sentences, and "
                        "invite their reply.",
            },
        },
    },
    "teach": {
        "label": "Teacher and student",
        "roles": {
            "you_learn": {
                "label": "AI teaches me",
                "you": "The student: ask doubts and answer the teacher's questions",
                "ai_short": "The teacher",
                "ai": "a patient teacher: explain step by step in plain words with a simple example, clear the "
                      "student's doubts, and check understanding with one short question",
                "open": "Greet the student warmly, introduce the topic in two simple sentences, and ask what they "
                        "already know about it.",
            },
        },
    },
}

SPOKEN_STYLE = (
    "This is a spoken voice conversation: your reply is read aloud. Answer in 1 to 4 short, natural sentences. "
    "No markdown, no lists, no headings, no URLs, no citation numbers. Reply in the language the user speaks "
    "(Hindi or Hinglish if they use it), unless a language is set below."
)

_MD = [
    (re.compile(r"<think>.*?(</think>|$)", re.S | re.I), " "),  # reasoning models: never read the thinking aloud
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"\s*\[(\d+)\]"), ""),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"[*_#>`|~]+"), ""),
    (re.compile(r"^\s*[-•]\s+", re.M), ""),
    (re.compile(r"\s+"), " "),
]


def voice_label(voice_id: str) -> str:
    v = VOICES.get(voice_id, {"name": voice_id, "accent": "", "gender": ""})
    return f"{v['name']} · {v['accent']}"


def speakable(text: str, limit: int = 2500) -> str:
    """Strip markdown, links and citation markers so the voice reads clean sentences."""
    for pattern, repl in _MD:
        text = pattern.sub(repl, text or "")
    return text.strip()[:limit]


def speak(text: str, voice: str = "en-IN-NeerjaNeural", rate: str = "+0%", pitch: str = "+0Hz") -> bytes:
    """Synthesize `text` as MP3 bytes. Raises RuntimeError if the voice service is unreachable."""
    try:
        import edge_tts
    except ImportError as exc:  # pragma: no cover - dependency listed in requirements.txt
        raise RuntimeError("Voice output needs the edge-tts package: pip install edge-tts") from exc
    clean = speakable(text)
    if not clean:
        return b""

    async def _run() -> bytes:
        audio = bytearray()
        async for chunk in edge_tts.Communicate(clean, voice, rate=rate, pitch=pitch).stream():
            if chunk["type"] == "audio":
                audio.extend(chunk["data"])
        return bytes(audio)

    try:
        return asyncio.run(_run())
    except RuntimeError as exc:
        if "event loop" not in str(exc):
            raise RuntimeError(f"The voice service did not respond: {exc}") from exc
        loop = asyncio.new_event_loop()  # a loop is already running in this thread
        try:
            return loop.run_until_complete(_run())
        finally:
            loop.close()
    except Exception as exc:
        raise RuntimeError(f"The voice service did not respond: {exc}") from exc


# ---------------------------------------------------------------------------
# Speech in: check the recording, transcribe it, reject Whisper's silence hallucinations
# ---------------------------------------------------------------------------

class VoiceError(RuntimeError):
    """A voice step failed; the message is written for the user and says what to do next."""


MIN_SECONDS = 0.4      # shorter than this is a mis-tap, not a question
SPEECH_RMS = 300       # 16-bit frame loudness that counts as voice (about -40 dBFS)
MIN_SPEECH_SECONDS = 0.25

# What Whisper writes for silence, breathing or hum (checked on our own recordings): the assistant
# would otherwise answer a question nobody asked. _JUNK is never a real question; _MAYBE_JUNK only
# counts as noise when the clip has almost no speech in it.
_JUNK = {"झाल", "झाल झाल", "subtitles by the amara org community", "thanks for watching",
         "thank you for watching", "please subscribe", "सब्सक्राइब करें", "like and subscribe"}
_MAYBE_JUNK = {"thank you", "thanks", "you", "bye", "ok", "okay", "धन्यवाद", "शुक्रिया"}


def _norm(text: str) -> str:
    """Lowercase, punctuation to spaces (Unicode-aware: keeps Devanagari vowel signs), single spaces."""
    return " ".join("".join(" " if unicodedata.category(ch).startswith("P") else ch
                            for ch in (text or "").lower()).split())


def audio_stats(data: bytes) -> Optional[Dict[str, float]]:
    """Duration and voiced seconds of a 16-bit PCM WAV (what st.audio_input records). None if not a WAV."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            width, channels, rate, frames = w.getsampwidth(), w.getnchannels(), w.getframerate(), w.getnframes()
            raw = w.readframes(frames)
    except Exception:
        return None
    if width != 2 or not rate:
        return {"seconds": frames / rate if rate else 0.0, "voiced": -1.0, "peak": -1.0}
    samples = array.array("h")
    samples.frombytes(raw[: len(raw) - len(raw) % 2])
    if sys.byteorder == "big":
        samples.byteswap()
    if channels > 1:
        samples = samples[::channels]
    step = max(1, int(rate * 0.03))  # 30 ms frames
    voiced_frames = 0
    peak = 0
    for start in range(0, len(samples), step):
        frame = samples[start:start + step]
        if not frame:
            continue
        peak = max(peak, max(abs(s) for s in frame))
        if math.sqrt(sum(s * s for s in frame) / len(frame)) >= SPEECH_RMS:
            voiced_frames += 1
    return {"seconds": len(samples) / rate, "voiced": voiced_frames * step / rate, "peak": float(peak)}


def check_recording(data: bytes) -> Dict[str, float]:
    """Raise VoiceError for an empty, too short or silent recording; return its stats otherwise."""
    if not data:
        raise VoiceError("The recording is empty. Tap the microphone, speak, then tap it again to stop.")
    stats = audio_stats(data) or {"seconds": -1.0, "voiced": -1.0, "peak": -1.0}
    if 0 <= stats["seconds"] < MIN_SECONDS:
        raise VoiceError("The recording is too short. Hold on a moment after tapping the microphone, "
                         "then say your full question.")
    if 0 <= stats["voiced"] < MIN_SPEECH_SECONDS:
        raise VoiceError("I couldn't hear any speech. Check that the right microphone is selected and allowed "
                         "in your browser, then speak a little closer to it.")
    return stats


def clean_transcript(text: str, stats: Optional[Dict[str, float]] = None) -> str:
    """'' when the transcript is noise: no letters, or a known silence phrase from a near-silent clip."""
    text = (text or "").strip()
    if not any(ch.isalpha() for ch in text):
        return ""
    key = _norm(text)
    if key in {_norm(j) for j in _JUNK}:
        return ""
    if key in {_norm(j) for j in _MAYBE_JUNK} and (stats or {}).get("voiced", -1.0) < 0.35:
        return ""
    return text


def _friendly(exc: Exception, stage: str) -> str:
    """Turn provider errors into a sentence that says what to do."""
    text = str(exc)
    low = text.lower()
    if "too short" in low or "empty_audio" in low or "file is empty" in low:
        return "The recording is too short or empty. Tap the microphone, say your full question, then stop."
    if "401" in low or "invalid api key" in low or "authentication" in low or ("api_key" in low and "invalid" in low):
        key = "GROQ_API_KEY" if stage == "listen" else "GROQ_API_KEY or GOOGLE_API_KEY"
        return f"The {key} was rejected. Check the key in .env (local) or in the app's Secrets (Streamlit Cloud)."
    if "429" in low or "rate limit" in low or "quota" in low or "resource_exhausted" in low:
        return ("The free model quota is used up for the moment. Wait a minute, or pick another model "
                "for this assistant.")
    if "connect" in low or "timed out" in low or "timeout" in low or "network" in low:
        return "Could not reach the AI service. Check the internet connection and try again."
    return f"{exc.__class__.__name__}: {text[:300]}"


def listen(audio: bytes, language: str = "", filename: str = "speech.wav") -> str:
    """Recording -> clean transcript. Raises VoiceError with a user-facing message; never returns noise."""
    stats = check_recording(audio)
    try:
        raw = chat_engine.transcribe(audio, filename, language=language or None)
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError(_friendly(exc, "listen")) from exc
    text = clean_transcript(raw, stats)
    if not text:
        raise VoiceError("I didn't catch any words. Speak a little louder or closer to the microphone and "
                         "try again.")
    return text


# ---------------------------------------------------------------------------
# Answer: the same grounding and model path as the text chat (Assistant mode)
# ---------------------------------------------------------------------------

def english_search_query(turns: List[Dict[str, str]], message: str) -> str:
    """Standalone English search query. The embedder and reranker are English models, so a Hindi,
    Hinglish or Maithili question would otherwise match nothing in the knowledge base."""
    query = chat_engine.search_query(turns, message)
    if all(ord(ch) < 128 for ch in query):
        return query
    try:
        from src.config import get_llm

        out = get_llm(temperature=0.0, fast=True).invoke([
            SystemMessage(content="Translate the user's question into a short English search query. "
                                  "Reply with the query only, no quotes or explanation."),
            HumanMessage(content=query)])
        english = chat_engine._text(out).strip().strip('"').splitlines()[0].strip() if chat_engine._text(out) else ""
        return english or query
    except Exception:  # offline or quota: search with the original words
        return query


def talk_reply(turns: List[Dict[str, str]], message: str, *, model: Optional[str], instructions: str = "",
               usage: Optional[Dict[str, int]] = None, plugins: Optional[Dict[str, bool]] = None,
               scope: Optional[List[str]] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """One spoken reply and the sources it used. `turns` are earlier {question, answer} pairs.

    Runs exactly what the text chat runs - chat_engine.retrieve -> build_messages -> stream_reply - with a
    spoken-style instruction on top. An empty answer is retried once on the default model chain.
    """
    plugins = plugins or {}
    query = english_search_query(turns, message) if any(plugins.values()) else None
    docs = chat_engine.retrieve(turns, message, plugins, scope, query=query)
    messages = chat_engine.build_messages(turns, message, docs=docs,
                                          instructions=(SPOKEN_STYLE + "\n\n" + instructions).strip())
    return _spoken_reply(messages, model, usage), docs


def _spoken_reply(messages: list, model: Optional[str], usage: Optional[Dict[str, int]]) -> str:
    """Speakable model reply; an error or empty answer is retried once on the default model chain."""
    tried: List[Optional[str]] = [model] + ([None] if model not in (None, "", "default") else [])
    errors: List[str] = []
    for candidate in tried:
        try:
            answer = speakable(chat_engine.reply(messages, model=candidate, usage=usage), limit=1500)
        except Exception as exc:
            errors.append(_friendly(exc, "answer"))
            continue
        if answer:
            return answer
    raise VoiceError(errors[-1] if errors else
                     "The model returned an empty answer. Try again, or pick another model for this assistant.")


def session_turn(topic: str, transcript: List[Dict[str, str]], *, ai_name: str, style: str, role: str,
                 model: Optional[str], final: bool = False, usage: Optional[Dict[str, int]] = None) -> str:
    """The AI's next spoken line in a practice session with the user (interview, debate or lesson)."""
    split = PANEL_STYLES[style]["roles"][role]
    system = (
        f"You are {ai_name}, in a live spoken {PANEL_STYLES[style]['label'].lower()} session with the user. "
        f"Topic: {topic}\nYour part: {split['ai']}.\nThe user's part: {split['you'].lower()}.\n"
        "Speak naturally in 2 to 4 sentences and respond directly to what the user just said. "
        "No markdown, no lists, no stage directions, do not write your own name as a prefix. "
        "Reply in the language the user speaks (Hindi or Hinglish if they use it; otherwise the topic's language)."
    )
    if final:
        system += (" This is your final turn: wrap up warmly in two or three sentences"
                   + (" and give the user one specific tip to improve." if style != "teach"
                      else " with a one-line recap of what the student learned."))
    if transcript:
        lines = "\n".join(f"{'User' if t['role'] == 'user' else ai_name}: {t['text']}" for t in transcript[-12:])
        user = f"Conversation so far:\n{lines}\n\nNow it is your turn, {ai_name}."
    else:
        user = split["open"]
    return _spoken_reply([SystemMessage(content=system), HumanMessage(content=user)], model, usage)
