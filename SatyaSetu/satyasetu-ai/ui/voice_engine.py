"""Voice mode: speech in (Groq Whisper), speech out (free Microsoft Edge neural voices via edge-tts).

* LANGUAGES / PERSONAS - six languages, each with female and male AI assistants on different models.
* talk_reply   - one spoken turn of a voice conversation with the chosen assistant.
* session_turn - the AI's next line in a practice session with the user: interview, debate, or a
                 lesson where the AI teaches and the user learns.
* speak        - text to MP3 bytes in the chosen voice.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Dict, List, Optional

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
LANGUAGES: Dict[str, Dict[str, str]] = {
    "hi": {"label": "हिन्दी", "english": "Hindi", "whisper": "hi",
           "rule": "Reply only in simple, natural Hindi written in Devanagari script.",
           "greeting": "नमस्ते! मैं {name} हूँ। बताइए, आज मैं आपकी क्या मदद करूँ?"},
    "en": {"label": "English", "english": "English", "whisper": "en",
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
    (re.compile(r"```.*?```", re.S), " "),
    (re.compile(r"\[(\d+)\]"), ""),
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


def talk_reply(turns: List[Dict[str, str]], message: str, *, model: Optional[str], instructions: str = "",
               usage: Optional[Dict[str, int]] = None) -> str:
    """One spoken Assistant reply. `turns` are earlier {question, answer} pairs."""
    messages = chat_engine.build_messages(turns, message, instructions=(SPOKEN_STYLE + "\n\n" + instructions).strip())
    return speakable(chat_engine.reply(messages, model=model, usage=usage), limit=1500)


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
    return speakable(chat_engine.reply([SystemMessage(content=system), HumanMessage(content=user)],
                                       model=model, usage=usage), limit=1500)
