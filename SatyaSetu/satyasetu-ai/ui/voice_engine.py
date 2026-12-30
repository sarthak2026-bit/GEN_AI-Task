"""Voice mode: speech in (Groq Whisper), speech out (free Microsoft Edge neural voices via edge-tts).

* LANGUAGES / PERSONAS - seven languages (Hindi, Hinglish, English, Bhojpuri, Maithili, Bengali, Marathi), each
                 with female and male AI assistants on different models.
* listen       - recording -> transcript in the chosen language and script (quiet audio boosted, silence and
                 Whisper hallucinations rejected).
* talk_reply   - one spoken turn of a voice conversation with the chosen assistant, in the chosen language.
* translate / translate_answer - the live translator: the user speaks one language, the AI replies in another
                 (an exact translation, or an answer to the question).
* session_turn - the AI's next line in a practice session with the user: interview, debate, or a
                 lesson where the AI teaches and the user learns.
* speak        - text to MP3 bytes in the chosen voice.
"""

from __future__ import annotations

import asyncio
import io
import re
import unicodedata
import wave
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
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

# Languages for Voice mode. Speech recognition is pinned to the language the user picked:
#   whisper - Whisper's language code ("hi" for Bhojpuri and Maithili too: no dedicated recognizer, same
#             Devanagari script, closely related sound)
#   prompt  - a short sample in the expected words and script; Whisper continues in the style of its prompt, so
#             Hindi stays in Devanagari (never Urdu script) and Hinglish stays in Roman letters
#   script  - the script transcripts and replies must use (checked, and corrected if the model drifts)
# Measured on real speech (Groq, Dec 2026): Hinglish needs "en" + a Roman Hinglish prompt; without "en" Whisper
# writes the same words in Devanagari.
LANGUAGES: Dict[str, Dict[str, str]] = {
    "hi": {"label": "हिन्दी", "english": "Hindi", "whisper": "hi", "script": "Devanagari",
           "prompt": "नमस्ते। यह हिन्दी में बातचीत है, देवनागरी लिपि में लिखी गई।",
           "rule": "Reply only in simple, natural Hindi written in Devanagari script (never Urdu script). "
                   "Common English technical words may stay as they are.",
           "greeting": "नमस्ते! मैं {name} हूँ। बताइए, आज मैं आपकी क्या मदद करूँ?"},
    "hinglish": {"label": "Hinglish", "english": "Hinglish", "whisper": "en", "script": "Latin",
                 "prompt": "Hinglish conversation written in Roman/Latin script: Haan bhai, mera phone kaam nahi "
                           "kar raha, kya karun? Thoda simple tareeka batao.",
                 "rule": "Reply only in natural Hinglish: everyday Hindi mixed with common English words, written "
                         "entirely in Roman (Latin) letters, for example 'Haan, aap pehle settings kholiye'. "
                         "Never use Devanagari script.",
                 "greeting": "Namaste! Main {name} hoon. Bataiye, aaj main aapki kya madad karun?"},
    "en": {"label": "English", "english": "English", "whisper": "en", "script": "Latin",
           "prompt": "Hello, this is a conversation in English.",
           "rule": "Reply only in clear, simple English.",
           "greeting": "Hello! I'm {name}. What would you like to talk about today?"},
    "bho": {"label": "भोजपुरी", "english": "Bhojpuri", "whisper": "hi", "script": "Devanagari",
            "prompt": "प्रणाम। ई भोजपुरी में बातचीत बा, देवनागरी लिपि में। रउआ का हाल बा?",
            "rule": "Reply only in Bhojpuri (भोजपुरी) written in Devanagari script. Use real everyday Bhojpuri "
                    "words and grammar (for example हम, रउआ, बा, बानी, बाटे, का, कइसे, होई), not standard Hindi.",
            "greeting": "प्रणाम! हम {name} बानी। बताईं, रउआ के का मदद करीं?"},
    "mai": {"label": "मैथिली", "english": "Maithili", "whisper": "hi", "script": "Devanagari",
            "prompt": "प्रणाम। ई मैथिली मे गप-शप अछि, देवनागरी लिपि मे। अहाँ केहन छी?",
            "rule": "Reply only in Maithili (मैथिली) written in Devanagari script. Use real everyday Maithili "
                    "words and grammar (for example हम, अहाँ, छी, अछि, की, कोना, सकैत छी), not standard Hindi.",
            "greeting": "प्रणाम! हम {name} छी। कहू, हम अहाँक की सहायता करी?"},
    "bn": {"label": "বাংলা", "english": "Bengali", "whisper": "bn", "script": "Bengali",
           "prompt": "নমস্কার। এটি বাংলায় একটি কথোপকথন।",
           "rule": "Reply only in simple, natural Bengali written in Bengali script.",
           "greeting": "নমস্কার! আমি {name}। বলুন, আজ আমি আপনাকে কীভাবে সাহায্য করতে পারি?"},
    "mr": {"label": "मराठी", "english": "Marathi", "whisper": "mr", "script": "Devanagari",
           "prompt": "नमस्कार. हे मराठीतील संभाषण आहे, देवनागरी लिपीत.",
           "rule": "Reply only in simple, natural Marathi written in Devanagari script.",
           "greeting": "नमस्कार! मी {name}. सांगा, आज मी तुम्हाला काय मदत करू?"},
}

# Native voice per language and gender (Bhojpuri and Maithili borrow the Hindi voices; Hinglish, written in Roman
# letters, is read by the Indian English voices, which pronounce romanized Hindi naturally).
_NATIVE = {
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"), "bho": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    "mai": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"), "bn": ("bn-IN-TanishaaNeural", "bn-IN-BashkarNeural"),
    "mr": ("mr-IN-AarohiNeural", "mr-IN-ManoharNeural"), "en": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
    "hinglish": ("en-IN-NeerjaNeural", "en-IN-PrabhatNeural"),
}
# A second, distinct voice per gender: another accent for English, a pitch-shifted native voice otherwise.
_SECOND = {"en": ("en-US-AvaNeural", "en-GB-OliverNeural")}

_NAMES = {
    "hi": ("Swara", "Madhur", "Kavya", "Arjun"), "en": ("Neerja", "Prabhat", "Ava", "Oliver"),
    "hinglish": ("Riya", "Kabir", "Anaya", "Vihaan"),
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


def voice_style(lang_code: str) -> str:
    """The spoken-reply instruction, pinned to the language the user picked."""
    lang = LANGUAGES[lang_code]
    return (f"This is a live spoken conversation: your reply is read aloud. Reply concisely, naturally for voice "
            f"playback, directly answering the user's exact question in {lang['english']}. Use 1 to 4 short, "
            "natural sentences. No markdown, lists, headings, emojis, URLs or citation numbers. If numbered "
            "sources are given, use them for facts but do not read numbers like [1] aloud. "
            f"{lang['rule']} Even if the user mixes languages, answer only in {lang['english']}.")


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
    # reasoning models: never read the thinking aloud (closed or cut-off <think>, <thinking>, <reasoning> blocks)
    (re.compile(r"<(think|thinking|reasoning)>.*?(</\1>|$)", re.S | re.I), " "),
    (re.compile(r"</?(think|thinking|reasoning)>", re.I), " "),
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"^\s*(sources?|references?)\s*:.*$", re.M | re.I), ""),
    (re.compile(r"\s*\[(\d+)\]"), ""),
    (re.compile(r"\[([^\]]+)\]\([^)]+\)"), r"\1"),
    (re.compile(r"https?://\S+"), ""),
    (re.compile(r"[*_#>`|~]+"), ""),
    (re.compile(r"^\s*([-•]|\d+[.)])\s+", re.M), ""),
    (re.compile("[\U0001F300-\U0001FAFF☀-➿️‍]"), ""),  # emoji: TTS reads their names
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
    from src import e2e_fake

    if e2e_fake.enabled():  # Playwright E2E server: no call to the voice service (the text is still shown)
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


MIN_SECONDS = 0.4          # shorter than this is a mis-tap, not a question
MIN_SPEECH_SECONDS = 0.25  # at least this much voiced audio
FRAME_SECONDS = 0.03
# Voiced-frame gate (16-bit RMS). The old fixed gate (300, about -40 dBFS) rejected soft speech: real Hindi and
# English speech at -31 dBFS peak counted as silence. Now a frame is voiced when it stands out from the clip's own
# noise floor and is above the faintest level speech can have, so a quiet voice on a quiet microphone passes,
# while a muted microphone or dead silence does not.
SILENCE_RMS = 12           # every frame below this (about -69 dBFS): muted mic or dead silence
MIN_SPEECH_RMS = 40        # faintest frame that can be speech (about -58 dBFS)
FLOOR_FACTOR = 2.5         # voiced = at least 8 dB above the noise floor ...
FLOOR_CAP = 600            # ... but a frame this loud always counts (continuous speech raises the "floor")
# Soft-speech detector, for speech the gate above still misses. Measured with real Hindi and English speech made
# quiet over a laptop-mic noise floor: at -52 dBFS peak the gate counted 0 s of speech and rejected the recording,
# although Whisper transcribed it 95-99% correctly. Here only the speech band is measured (hum, rumble and hiss
# outside it are ignored) and smoothed over about 0.2 s, because syllables last that long and noise spikes do not:
# soft speech rises 1.7x above the clip's own floor, pure noise never passed 1.15x.
SPEECH_BAND = (250.0, 3800.0)  # Hz
SOFT_SMOOTH_FRAMES = 7         # x 30 ms frames
SOFT_RATIO = 1.4               # envelope / noise floor that counts as soft speech
# A clip heard only by the soft detector must also look like speech to Whisper: confident words, no "no speech"
# verdict and no phrase repeated over and over (what Whisper writes for boosted noise).
SOFT_MIN_LOGPROB = -0.5
SOFT_MAX_NO_SPEECH = 0.5
# Gain: quiet recordings are raised so their peak reaches about -3 dBFS before Whisper hears them.
TARGET_PEAK = 0.7 * 32767
MAX_GAIN = 30.0            # at most +29.5 dB

# What Whisper writes for silence, breathing or hum (checked on our own recordings): the assistant
# would otherwise answer a question nobody asked. _JUNK is never a real question; _MAYBE_JUNK only
# counts as noise when the clip has almost no speech in it.
_JUNK = {"झाल", "झाल झाल", "झाल झाल झाल", "subtitles by the amara org community", "thanks for watching",
         "thank you for watching", "thank you so much for watching", "please subscribe", "सब्सक्राइब करें",
         "like and subscribe", "please like and subscribe", "please like share and subscribe",
         "हमारे चैनल को सब्सक्राइब करें", "देखने के लिए धन्यवाद", "transcribed by", "subtitles by",
         "ご視聴ありがとうございました", "продолжение следует"}
_MAYBE_JUNK = {"thank you", "thanks", "you", "bye", "ok", "okay", "धन्यवाद", "शुक्रिया", "hmm", "हम्म"}
# Whisper's own silence rule, per segment: very likely no speech AND low confidence in the words.
NO_SPEECH_PROB = 0.6
LOW_LOGPROB = -1.0


def _norm(text: str) -> str:
    """Lowercase, punctuation to spaces (Unicode-aware: keeps Devanagari vowel signs), single spaces."""
    return " ".join("".join(" " if unicodedata.category(ch).startswith("P") else ch
                            for ch in (text or "").lower()).split())


def _pcm(data: bytes) -> Optional[Tuple[np.ndarray, int]]:
    """Mono float samples (16-bit scale) and sample rate of a 16-bit PCM WAV, or None for anything else."""
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            width, channels, rate = w.getsampwidth(), w.getnchannels(), w.getframerate()
            raw = w.readframes(w.getnframes())
    except Exception:
        return None
    if width != 2 or not rate:
        return None
    samples = np.frombuffer(raw[: len(raw) - len(raw) % 2], dtype="<i2").astype(np.float64)
    if channels > 1:
        samples = samples[: len(samples) - len(samples) % channels].reshape(-1, channels).mean(axis=1)
    return samples, rate


def _frame_rms(samples: np.ndarray, rate: int) -> np.ndarray:
    step = max(1, int(rate * FRAME_SECONDS))
    usable = len(samples) - len(samples) % step
    if usable <= 0:
        return np.zeros(0)
    frames = samples[:usable].reshape(-1, step)
    return np.sqrt((frames * frames).mean(axis=1))


def _soft_voiced(samples: np.ndarray, rate: int) -> float:
    """Seconds where the smoothed speech-band level stands SOFT_RATIO above the clip's own noise floor."""
    step = max(1, int(rate * FRAME_SECONDS))
    usable = len(samples) - len(samples) % step
    if usable < step * SOFT_SMOOTH_FRAMES:
        return 0.0
    window = np.hanning(step)
    spectrum = np.abs(np.fft.rfft(samples[:usable].reshape(-1, step) * window, axis=1)) ** 2
    freqs = np.fft.rfftfreq(step, 1.0 / rate)
    band = spectrum[:, (freqs >= SPEECH_BAND[0]) & (freqs <= SPEECH_BAND[1])].sum(axis=1)
    envelope = np.sqrt(np.convolve(band, np.ones(SOFT_SMOOTH_FRAMES) / SOFT_SMOOTH_FRAMES, mode="same"))
    floor = float(np.percentile(envelope, 15))
    if floor <= 0:
        return 0.0
    return int((envelope >= floor * SOFT_RATIO).sum()) * step / rate


def audio_stats(data: bytes) -> Optional[Dict[str, float]]:
    """Loudness facts of a 16-bit PCM WAV (what st.audio_input records). None if the bytes are not one.

    seconds, voiced (seconds of speech-like frames), soft_voiced (seconds of soft speech, speech band only),
    peak, floor (noise level), loudest (loudest frame RMS).
    """
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            rate, frames, width = w.getframerate(), w.getnframes(), w.getsampwidth()
    except Exception:
        return None
    decoded = _pcm(data)
    if decoded is None:
        return {"seconds": frames / rate if rate else 0.0, "voiced": -1.0, "soft_voiced": -1.0, "peak": -1.0,
                "floor": -1.0, "loudest": -1.0}
    samples, rate = decoded
    samples = samples - samples.mean() if len(samples) else samples  # remove a DC offset (cheap mics)
    rms = _frame_rms(samples, rate)
    if not len(rms):
        return {"seconds": len(samples) / rate, "voiced": 0.0, "soft_voiced": 0.0, "peak": 0.0, "floor": 0.0,
                "loudest": 0.0}
    floor = float(np.percentile(rms, 15))
    gate = max(MIN_SPEECH_RMS, min(floor * FLOOR_FACTOR, FLOOR_CAP))
    voiced = int((rms >= gate).sum()) * max(1, int(rate * FRAME_SECONDS)) / rate
    return {"seconds": len(samples) / rate, "voiced": voiced, "soft_voiced": _soft_voiced(samples, rate),
            "peak": float(np.abs(samples).max()), "floor": floor, "loudest": float(rms.max())}


def normalize(data: bytes) -> Tuple[bytes, float]:
    """(WAV bytes, gain) with a quiet recording raised towards -3 dBFS, as mono 16-bit at the same rate.

    The gain is measured on the 99.9th percentile of the waveform, so one click cannot block it, and the result
    is clipped to the 16-bit range. Loud recordings and non-WAV data come back unchanged with gain 1.0.
    """
    decoded = _pcm(data)
    if decoded is None:
        return data, 1.0
    samples, rate = decoded
    if not len(samples):
        return data, 1.0
    samples = samples - samples.mean()
    level = float(np.percentile(np.abs(samples), 99.9)) or float(np.abs(samples).max())
    if level <= 0 or level >= TARGET_PEAK:
        return data, 1.0
    gain = min(TARGET_PEAK / level, MAX_GAIN)
    if gain < 1.2:  # within 1.6 dB of the target: leave it alone
        return data, 1.0
    boosted = np.clip(samples * gain, -32768, 32767).astype("<i2")
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(boosted.tobytes())
    return out.getvalue(), gain


def check_recording(data: bytes) -> Dict[str, float]:
    """Raise VoiceError for an empty, too short or silent recording; return its stats otherwise.

    Speech counts when the loudness gate hears it, or when only the soft-speech detector does; then
    stats["soft"] is 1.0 and `listen` asks Whisper's answer to pass `soft_transcript_ok` too."""
    if not data:
        raise VoiceError("The recording is empty. Tap the microphone, speak, then tap it again to stop.")
    stats = audio_stats(data) or {"seconds": -1.0, "voiced": -1.0, "soft_voiced": -1.0, "peak": -1.0,
                                  "floor": -1.0, "loudest": -1.0}
    if 0 <= stats["seconds"] < MIN_SECONDS:
        raise VoiceError("The recording is too short. Hold on a moment after tapping the microphone, "
                         "then say your full question.")
    loud_ok = not (0 <= stats["voiced"] < MIN_SPEECH_SECONDS)
    soft_ok = stats.get("soft_voiced", -1.0) >= MIN_SPEECH_SECONDS
    if 0 <= stats["loudest"] < SILENCE_RMS or not (loud_ok or soft_ok):
        raise VoiceError("I couldn't hear any speech. Check that the right microphone is selected and allowed "
                         "in your browser, then speak a little closer to it.")
    stats["soft"] = 0.0 if loud_ok else 1.0
    # Seconds of speech, whichever detector heard it (clean_transcript uses it to spot "thank you" from silence).
    stats["speech_seconds"] = max(stats["voiced"], stats.get("soft_voiced", -1.0))
    return stats


def _repetitive(text: str) -> bool:
    """True when the text is one short phrase said over and over ('प्रश्न प्रश्न प्रश्न', 'X, X')."""
    words = _norm(text).split()
    if len(words) < 2:
        return False
    for size in range(1, len(words) // 2 + 1):
        if len(words) % size == 0 and words == words[:size] * (len(words) // size):
            return True
    return len(set(words)) <= max(1, len(words) // 4)


def soft_transcript_ok(raw: Any, text: str) -> bool:
    """For a clip only the soft detector heard: does Whisper's answer look like real words, not boosted noise?
    Measured: soft speech came back with avg_logprob -0.1 to -0.25 and no-speech 0; noise with -0.4 to -1.4,
    repeated phrases or stock lines. A plain string (no segment detail) only gets the repetition check."""
    if _repetitive(text):
        return False
    segments = raw.get("segments") if isinstance(raw, dict) else None
    if not segments:
        return True
    words = [max(1, len(s.get("text", "").split())) for s in segments]
    logprob = sum(s.get("avg_logprob", 0.0) * w for s, w in zip(segments, words)) / sum(words)
    no_speech = max(s.get("no_speech_prob", 0.0) for s in segments)
    return logprob >= SOFT_MIN_LOGPROB and no_speech <= SOFT_MAX_NO_SPEECH


_JUNK_KEYS = {_norm(j) for j in _JUNK}
_MAYBE_JUNK_KEYS = {_norm(j) for j in _MAYBE_JUNK}


def clean_transcript(text: str, stats: Optional[Dict[str, float]] = None) -> str:
    """'' when the transcript is noise: no letters, or a known silence phrase from a near-silent clip."""
    text = (text or "").strip()
    if not any(ch.isalpha() for ch in text):
        return ""
    key = _norm(text)
    if key in _JUNK_KEYS:
        return ""
    stats = stats or {}
    if key in _MAYBE_JUNK_KEYS and stats.get("speech_seconds", stats.get("voiced", -1.0)) < 0.35:
        return ""
    return text


def drop_silent_segments(result: Any) -> str:
    """Transcript text without the segments Whisper itself marks as silence (high no-speech probability AND low
    word confidence), and without known silence phrases. A plain string passes through unchanged."""
    if not isinstance(result, dict):
        return str(result or "")
    segments = result.get("segments") or []
    if not segments:
        return str(result.get("text") or "")
    kept = [s["text"] for s in segments
            if not (s.get("no_speech_prob", 0.0) > NO_SPEECH_PROB and s.get("avg_logprob", 0.0) < LOW_LOGPROB)
            and _norm(s["text"]) not in _JUNK_KEYS]
    if len(kept) == len(segments):
        return str(result.get("text") or "")
    return " ".join(t.strip() for t in kept if t.strip())


def _script_of(ch: str) -> str:
    name = unicodedata.name(ch, "")
    for script in ("DEVANAGARI", "BENGALI", "ARABIC", "LATIN", "GURMUKHI", "GUJARATI", "TAMIL", "TELUGU"):
        if name.startswith(script):
            return script.capitalize()
    return "Other"


def script_share(text: str, script: str) -> float:
    """Share of the letters in `text` written in `script` (1.0 when there are no letters)."""
    letters = [ch for ch in text or "" if ch.isalpha()]
    if not letters:
        return 1.0
    return sum(_script_of(ch) == script for ch in letters) / len(letters)


SCRIPT_OK = 0.6  # Hindi may keep a few English words in Latin letters; below this the script has drifted


def _rewrite_in_script(text: str, lang_code: str, *, translate: bool) -> str:
    """Ask the fast model to put `text` into the language's script. '' if it cannot."""
    lang = LANGUAGES[lang_code]
    if translate:
        task = (f"Rewrite the text in {lang['english']}, written in {lang['script']} script, keeping the meaning, "
                "tone and length. Output only the rewritten text.")
    else:
        task = (f"Transliterate the text into {lang['script']} script for {lang['english']}. Keep exactly the same "
                "words; do not translate, add or remove anything. Output only the transliterated text.")
    try:
        from src.config import TASK_TRANSLATE, get_llm

        out = chat_engine._text(get_llm(temperature=0.0, task=TASK_TRANSLATE).invoke(
            [SystemMessage(content=task), HumanMessage(content=text)])).strip()
    except Exception:  # offline or quota: keep what we have
        return ""
    out = speakable(out, limit=4000) if out else ""
    return out if out and script_share(out, lang["script"]) >= SCRIPT_OK else ""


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


def _transcribe(audio: bytes, filename: str, language: Optional[str], prompt: Optional[str],
                models: Optional[List[str]] = None) -> Any:
    try:
        return chat_engine.transcribe(audio, filename, language=language, prompt=prompt, detail=True,
                                      **({"models": models} if models else {}))
    except VoiceError:
        raise
    except Exception as exc:
        raise VoiceError(_friendly(exc, "listen")) from exc


def listen(audio: bytes, lang: str = "", filename: str = "speech.wav") -> str:
    """Recording -> clean transcript in the chosen language's script. Raises VoiceError with a user-facing
    message; never returns noise.

    `lang` is a LANGUAGES code ("hi", "hinglish", "en", "bho", ...), a bare Whisper code, or "" to let Whisper
    detect the language (practice sessions). Steps: reject silence (soft speech still counts) -> raise a quiet
    recording's volume -> Whisper pinned to the language with a script hint -> drop silence segments and known
    hallucinations (and, for soft speech, words Whisper is unsure of) -> if the script drifted (Urdu letters for
    Hindi, Devanagari for Hinglish), ask the other Whisper model, then transliterate as a last resort.
    Voice chat, placement practice and the Live Translator all listen through here.
    """
    if lang == AUTO_LANG:  # the Live Translator's Custom source: any language, Whisper detects it
        lang = ""
    stats = check_recording(audio)
    boosted, stats["gain"] = normalize(audio)
    cfg = LANGUAGES.get(lang)
    language = (cfg["whisper"] if cfg else lang) or None
    prompt = cfg["prompt"] if cfg else None
    raw = _transcribe(boosted, filename, language, prompt)
    text = clean_transcript(drop_silent_segments(raw), stats)
    if text and stats.get("soft") and not soft_transcript_ok(raw, text):
        text = ""  # boosted noise, not words: never translate or answer it
    if not text:
        raise VoiceError("I didn't catch any words. Speak a little louder or closer to the microphone and "
                         "try again.")
    if cfg and lang != "en" and script_share(text, cfg["script"]) < SCRIPT_OK:
        used = raw.get("model") if isinstance(raw, dict) else None
        others = [m for m in chat_engine.WHISPER_MODELS if m != used]
        try:
            second = clean_transcript(drop_silent_segments(_transcribe(boosted, filename, language, prompt, others)),
                                      stats) if others else ""
        except VoiceError:
            second = ""
        if second and script_share(second, cfg["script"]) >= SCRIPT_OK:
            return second
        return _rewrite_in_script(text, lang, translate=False) or text
    return text


# ---------------------------------------------------------------------------
# Answer: the same grounding and model path as the text chat (Assistant mode)
# ---------------------------------------------------------------------------

def english_search_query(turns: List[Dict[str, str]], message: str, lang: str = "") -> str:
    """Standalone English search query, used only inside the search step. The embedder and reranker are English
    models, so a Hindi, Hinglish or Maithili question would otherwise match nothing in the knowledge base.
    Hinglish is plain ASCII, so the chosen language (not the characters) decides whether to translate."""
    query = chat_engine.search_query(turns, message)
    if all(ord(ch) < 128 for ch in query) and lang in ("", "en"):
        return query
    try:
        from src.config import TASK_TRANSLATE, get_llm

        out = get_llm(temperature=0.0, task=TASK_TRANSLATE).invoke([
            SystemMessage(content="Translate the user's question into a short English search query. "
                                  "Reply with the query only, no quotes or explanation."),
            HumanMessage(content=query)])
        english = chat_engine._text(out).strip().strip('"').splitlines()[0].strip() if chat_engine._text(out) else ""
        return english or query
    except Exception:  # offline or quota: search with the original words
        return query


def ensure_language(answer: str, lang: str) -> str:
    """The answer in the chosen language's script: models sometimes slip into English (for a Hindi user) or into
    Devanagari (for a Hinglish user). A drifted answer is rewritten once by the fast model; if that fails the
    original answer is kept, since a reply in the wrong script beats no reply."""
    cfg = LANGUAGES.get(lang)
    if not cfg or not answer or script_share(answer, cfg["script"]) >= SCRIPT_OK:
        return answer
    # Hinglish in Devanagari is the same words in another script; anything else drifted into another language.
    fixed = _rewrite_in_script(answer, lang, translate=not (lang == "hinglish"
                                                             and script_share(answer, "Devanagari") >= SCRIPT_OK))
    return fixed or answer


def talk_reply(turns: List[Dict[str, str]], message: str, *, model: Optional[str], instructions: str = "",
               usage: Optional[Dict[str, int]] = None, plugins: Optional[Dict[str, bool]] = None,
               scope: Optional[List[str]] = None, lang: str = "", source_lang: str = "",
               progress: Optional[Callable[[str], None]] = None,
               owner: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """One spoken reply and the sources it used. `turns` are earlier {question, answer} pairs.

    Runs exactly what the text chat runs - chat_engine.retrieve -> build_messages -> stream_reply - with a
    spoken-style instruction on top. Search uses an English query internally; the reply stays in `lang`
    (a LANGUAGES code). `source_lang` is the language the question is in when it differs from the reply's (the
    live translator). An empty answer is retried once on the default model chain. `progress` is told
    "searching" and "thinking" as each step starts (the Voice page's orb follows it).
    """
    plugins = plugins or {}
    if any(plugins.values()) and progress:
        progress("searching")
    query = english_search_query(turns, message, source_lang or lang) if any(plugins.values()) else None
    docs = chat_engine.retrieve(turns, message, plugins, scope, query=query, owner=owner)  # owner's KB + shared
    if progress:
        progress("thinking")
    style = voice_style(lang) if lang in LANGUAGES else SPOKEN_STYLE
    messages = chat_engine.build_messages(turns, message, docs=docs,
                                          instructions=(style + "\n\n" + instructions).strip())
    return ensure_language(_spoken_reply(messages, model, usage, task=reply_task(lang)), lang), docs


def reply_task(lang: str) -> Optional[str]:
    """Auto routing for a spoken reply: regional languages (Hindi, Hinglish, Bhojpuri, ...) use the translation /
    regional-language chain; English keeps the default (standard Q&A) chain."""
    from src.config import TASK_TRANSLATE

    return TASK_TRANSLATE if lang in LANGUAGES and lang != "en" else None


def _spoken_reply(messages: list, model: Optional[str], usage: Optional[Dict[str, Any]],
                  task: Optional[str] = None) -> str:
    """Speakable model reply; an error or empty answer is retried once on the default model chain."""
    tried: List[Optional[str]] = [model] + ([None] if model not in (None, "", "default") else [])
    errors: List[str] = []
    for candidate in tried:
        try:
            answer = speakable(chat_engine.reply(messages, model=candidate, usage=usage, task=task), limit=1500)
        except Exception as exc:
            errors.append(_friendly(exc, "answer"))
            continue
        if answer:
            return answer
    raise VoiceError(errors[-1] if errors else
                     "The model returned an empty answer. Try again, or pick another model for this assistant.")


# ---------------------------------------------------------------------------
# Live translator: the user speaks one language, the AI replies aloud in another
# ---------------------------------------------------------------------------

TRANSLATOR_MODES = {"translate": "Translate only", "answer": "Translate & answer"}

# "Custom" in the translator's "Your language" picker: the user may speak any language (or a mix), unknown in
# advance. Whisper detects it and the model is told to detect it too. Only ever a source, never a reply language.
AUTO_LANG = "auto"
AUTO_LABEL = "Custom · any language"
SOURCE_LANGUAGES = (AUTO_LANG, *LANGUAGES)


def source_name(code: str) -> str:
    """How a translator source language reads in a sentence: "any language" for Custom, else its English name."""
    return "any language" if code == AUTO_LANG else LANGUAGES[code]["english"]


def translator_voice(lang: str, gender: str = "female") -> str:
    """The native edge-tts voice for the target language (Bhojpuri and Maithili use the Hindi voices)."""
    female, male = _NATIVE.get(lang, _NATIVE["en"])
    return male if gender == "male" else female


def translation_system(src: str, tgt: str) -> str:
    """Instruction for an exact, interpreter-style translation from `src` (a LANGUAGES code, or AUTO_LANG for any
    language) into `tgt` (a LANGUAGES code)."""
    t = LANGUAGES[tgt]
    rule = t["rule"].replace("Reply only in", "Write the translation only in", 1)
    said = (f"in {LANGUAGES[src]['english']}" if src != AUTO_LANG else
            "in whatever language they spoke: it can be any language or a mix of languages, so detect it yourself. "
            f"If it is already in {t['english']}, repeat it as it is")
    return (f"You are a live speech interpreter. The user's message is exactly what a person just said "
            f"{said}. Translate it into {t['english']}, faithfully: keep the exact meaning, tone, person "
            "and tense, and keep names and numbers. Never answer, reply to, explain or comment on it, even when it "
            "is a question or a request: only translate it. "
            f"{rule} Output only the {t['english']} translation as plain spoken text: no quotes, labels, notes, "
            "alternatives, transliteration or markdown.")


def translate(text: str, src: str, tgt: str, *, model: Optional[str],
              usage: Optional[Dict[str, int]] = None) -> str:
    """`text` (spoken in `src`) translated into `tgt`, as speakable plain text in the target's script.

    A translation that drifted into another script is rewritten once (ensure_language)."""
    from src.config import TASK_TRANSLATE

    messages = [SystemMessage(content=translation_system(src, tgt)), HumanMessage(content=text)]
    return ensure_language(_spoken_reply(messages, model, usage, task=TASK_TRANSLATE), tgt)


def translate_answer(turns: List[Dict[str, str]], message: str, *, src: str, tgt: str, model: Optional[str],
                     instructions: str = "", usage: Optional[Dict[str, int]] = None,
                     plugins: Optional[Dict[str, bool]] = None,
                     progress: Optional[Callable[[str], None]] = None,
                     owner: Optional[str] = None) -> Tuple[str, List[Dict[str, Any]]]:
    """Understand `message` (in `src`, or any language for AUTO_LANG) and answer it in `tgt`, grounded like Talk
    when plugins are on."""
    t = LANGUAGES[tgt]["english"]
    if src == AUTO_LANG:
        bridge = (f"The user may speak any language (or a mix), but wants to hear the reply in {t}. Detect the "
                  f"language of the question, understand it and answer it directly in {t} only. Do not repeat or "
                  "translate the question; answer it.")
    else:
        s = LANGUAGES[src]["english"]
        bridge = (f"The user speaks {s}, but wants to hear the reply in {t}. Understand the question in {s} and "
                  f"answer it directly in {t} only. Do not repeat or translate the question; answer it.")
    return talk_reply(turns, message, model=model, instructions=(bridge + "\n\n" + instructions).strip(),
                      usage=usage, plugins=plugins, lang=tgt, source_lang=src, progress=progress, owner=owner)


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
