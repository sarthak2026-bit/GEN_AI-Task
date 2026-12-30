"""Assistant mode: a general-purpose, streaming chat assistant.

Search mode runs the verified LangGraph answer engine. Assistant mode is the
open conversation partner: it writes, explains, brainstorms and codes, and its
plugins can ground a reply in web results or the knowledge base with [n] citations.
Teammates are saved Assistant configurations (persona, instructions, plugins, model).
"""

from __future__ import annotations

import io
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

logger = logging.getLogger("satyasetu.assistant")

PLUGINS: Dict[str, Dict[str, str]] = {
    "web": {"label": "Web search", "icon": ":material/travel_explore:",
            "description": "Searches DuckDuckGo for every message and cites the results [n]. Free, no key needed."},
    "knowledge": {"label": "Knowledge base", "icon": ":material/database:",
                  "description": "Adds the best-matching passages from your indexed documents (hybrid search + reranker)."},
}

ASSISTANT_SYSTEM = """You are SatyaSetu Assistant, a capable, friendly AI assistant inside the SatyaSetu AI workspace.
Today is {today}.
- Help with writing, analysis, explanations, planning, brainstorming and code. Use clear markdown:
  short paragraphs, bullet lists, tables and fenced code blocks where they help.
- Be accurate. If you are not sure, say so instead of guessing. Never invent sources, numbers or quotes.
- When numbered sources are provided, ground factual statements in them and cite like [1] or [2][3].
  If the sources do not cover something, say that, then answer from general knowledge and mark it as such.
- Reply in the language the user writes in, unless the instructions below say otherwise."""

MAX_HISTORY_MESSAGES = 12
MAX_FILE_CHARS = 20000
KNOWLEDGE_MIN_SCORE = -1.0  # cross-encoder logit; below this a passage is off-topic


def personalization(profile: Optional[Dict[str, Any]] = None, project: Optional[Dict[str, Any]] = None,
                    teammate: Optional[Dict[str, Any]] = None) -> str:
    """Instructions from the teammate, the project and the user's profile, in that order of priority."""
    parts: List[str] = []
    if teammate and teammate.get("instructions"):
        parts.append(f"You are acting as the teammate \"{teammate.get('name', 'Teammate')}\". {teammate['instructions']}")
    if project and project.get("instructions"):
        parts.append(f"Project \"{project.get('name', '')}\" instructions: {project['instructions']}")
    profile = profile or {}
    if profile.get("about"):
        parts.append(f"About the user (use to tailor examples and depth): {profile['about']}")
    if profile.get("department"):
        parts.append(f"The user works in: {profile['department']}.")
    style = profile.get("style", "Balanced")
    if style == "Concise":
        parts.append("Keep answers short: lead with the answer, at most about 120 words unless asked for more.")
    elif style == "Detailed":
        parts.append("Give thorough, well-structured answers with examples where useful.")
    language = profile.get("language", "English")
    if language and language != "Auto":
        parts.append(f"Write the answer in {language}.")
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Attachments and voice
# ---------------------------------------------------------------------------

def read_attachment(name: str, data: bytes) -> str:
    """Text of an attached PDF / text file, truncated for the prompt."""
    suffix = Path(name).suffix.lower()
    if suffix == ".pdf":
        try:
            import pymupdf as fitz  # type: ignore
        except ImportError:  # older PyMuPDF
            import fitz  # type: ignore
        with fitz.open(stream=data, filetype="pdf") as doc:
            text = "\n".join(page.get_text() for page in doc)
    else:
        text = data.decode("utf-8", errors="replace")
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > MAX_FILE_CHARS:
        text = text[:MAX_FILE_CHARS] + "\n[... truncated ...]"
    return text


# Groq's free Whisper models, most accurate first. On real Hindi, Bhojpuri and Hinglish speech large-v3 wrote the
# right words and script more often than turbo; turbo is the fallback when large-v3 errors or hits its rate limit
# (each model has its own free quota, so switching beats waiting).
WHISPER_MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")


def _auth_failure(exc: Exception) -> bool:
    low = str(exc).lower()
    return "401" in low or "invalid api key" in low or "authentication" in low


def _segment(seg: Any) -> Dict[str, Any]:
    get = seg.get if isinstance(seg, dict) else lambda k, d=None: getattr(seg, k, d)
    return {"text": str(get("text", "") or ""), "no_speech_prob": float(get("no_speech_prob", 0.0) or 0.0),
            "avg_logprob": float(get("avg_logprob", 0.0) or 0.0)}


def transcribe(audio: bytes, filename: str = "speech.wav", language: Optional[str] = None, *,
               prompt: Optional[str] = None, detail: bool = False, models: Optional[List[str]] = None) -> Any:
    """Speech to text with Groq's free Whisper endpoint.

    `language` is an ISO code that pins the recognizer ("hi", "en"); `prompt` is a short sample of the expected
    words and script (Whisper continues in the style of its prompt). Tries each model in turn and returns the text,
    or with `detail` a dict {text, segments [{text, no_speech_prob, avg_logprob}], model}.
    """
    from src.config import get_settings

    key = get_settings().groq_api_key
    if not key:
        raise RuntimeError("Voice input needs GROQ_API_KEY (Groq hosts the free Whisper model).")
    from groq import Groq

    client = Groq(api_key=key, max_retries=0, timeout=60)
    options: Dict[str, Any] = {"temperature": 0.0, "response_format": "verbose_json"}
    if language:
        options["language"] = language
    if prompt:
        options["prompt"] = prompt
    last: Optional[Exception] = None
    for model in models or WHISPER_MODELS:
        try:
            result = client.audio.transcriptions.create(file=(filename, io.BytesIO(audio).getvalue()), model=model,
                                                        **options)
        except Exception as exc:
            if _auth_failure(exc):
                raise
            logger.warning("Whisper %s failed (%s); trying the next model.", model, exc.__class__.__name__)
            last = exc
            continue
        text = (getattr(result, "text", "") or "").strip()
        if not detail:
            return text
        return {"text": text, "model": model,
                "segments": [_segment(s) for s in (getattr(result, "segments", None) or [])]}
    raise last or RuntimeError("No speech recognition model is available.")


# ---------------------------------------------------------------------------
# Grounding
# ---------------------------------------------------------------------------

def search_query(history: List[Dict[str, str]], message: str) -> str:
    """Standalone search query for a follow-up (reuses the memory agent)."""
    if not history:
        return message
    from src.agents import nodes as N
    from src.agents import prompts as P

    lines = []
    for turn in history[-4:]:
        lines += [f"User: {turn['question']}", f"Assistant: {turn['answer'][:500]}"]
    try:
        parsed, _ = N.call_llm_json(P.CONTEXTUALIZE_SYSTEM, P.CONTEXTUALIZE_USER.format(history="\n".join(lines), question=message), fast=True)
        return str((parsed or {}).get("standalone_question") or message).strip()
    except Exception:  # pragma: no cover - network errors degrade to the raw message
        return message


def gather_sources(query: str, plugins: Dict[str, bool], scope: Optional[List[str]] = None,
                   owner: Optional[str] = None) -> List[Dict[str, Any]]:
    """Run the enabled plugins and return numbered-source documents. The Knowledge base plugin reads only
    `owner`'s personal documents plus the shared ones (None, e.g. a guest = the shared documents only)."""
    docs: List[Dict[str, Any]] = []
    if plugins.get("knowledge"):
        try:
            from src.ingestion.indexer import owner_scope
            from src.retrieval.hybrid_retriever import get_retriever

            hits = get_retriever().retrieve(query, final_k=4, sources=scope or None, owners=owner_scope(owner))
            docs += [d for d in hits if d.get("scores", {}).get("rerank", 0.0) >= KNOWLEDGE_MIN_SCORE]
        except Exception as exc:
            logger.warning("Knowledge plugin failed: %s", exc)
    if plugins.get("web"):
        try:
            from src.agents.nodes import _web_documents

            docs += _web_documents(query, start_index=len(docs))
        except Exception as exc:
            logger.warning("Web plugin failed: %s", exc)
    return docs


def retrieve(history: List[Dict[str, str]], message: str, plugins: Dict[str, bool],
             scope: Optional[List[str]] = None, query: Optional[str] = None,
             owner: Optional[str] = None) -> List[Dict[str, Any]]:
    """Grounding step shared by text chat and voice: rewrite a follow-up (unless `query` is given),
    then run the enabled plugins."""
    if not any(plugins.values()):
        return []
    return gather_sources(query or search_query(history, message), plugins, scope, owner)


def _sources_block(docs: List[Dict[str, Any]]) -> str:
    from src.agents.nodes import format_context

    return format_context(docs)


def build_messages(history: List[Dict[str, str]], message: str, *, instructions: str = "",
                   docs: Optional[List[Dict[str, Any]]] = None, attachments: Optional[Dict[str, str]] = None) -> list:
    from src.memory import compress_turns

    system = ASSISTANT_SYSTEM.format(today=datetime.now().strftime("%A, %d %B %Y"))
    if instructions:
        system += "\n\nAdditional instructions:\n" + instructions
    # Long chats: older turns go as one short extractive summary (no extra call), the newest stay verbatim.
    summary, recent = compress_turns(history)
    if summary:
        system += "\n\n" + summary
    out: list = [SystemMessage(content=system)]
    for turn in recent[-MAX_HISTORY_MESSAGES // 2:]:
        out.append(HumanMessage(content=turn["question"][:4000]))
        out.append(AIMessage(content=turn["answer"][:4000]))
    user = message
    for name, text in (attachments or {}).items():
        user += f"\n\n--- Attached file: {name} ---\n{text}"
    if docs:
        user += "\n\nNumbered sources:\n" + _sources_block(docs)
    out.append(HumanMessage(content=user))
    return out


def _text(chunk: Any) -> str:
    content = getattr(chunk, "content", chunk)
    if isinstance(content, list):
        return "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content or "")


def stream_reply(messages: list, *, model: Optional[str] = None, usage: Optional[Dict[str, Any]] = None,
                 temperature: float = 0.5, task: Optional[str] = None) -> Iterator[str]:
    """Stream the assistant's reply token by token. Token usage is added to `usage` at the end, with the
    model routing notes (`usage["routing"]`, `usage["fallbacks"]`).

    `task` picks the Auto routing chain (src.config.TASKS); by default standard Q&A, which moves to the
    long-context chain by itself for long, multi-file or coding input."""
    from src.config import get_llm

    llm = get_llm(temperature=temperature, model_override=None if model in (None, "", "default") else model,
                  task=task)
    try:
        yield from _stream_counted(llm, messages, usage)
    finally:
        if usage is not None and llm.events:
            usage["routing"] = list(usage.get("routing") or []) + llm.events
            usage["fallbacks"] = int(usage.get("fallbacks") or 0) + llm.fallbacks


def _stream_counted(llm: Any, messages: list, usage: Optional[Dict[str, Any]]) -> Iterator[str]:
    total = None
    produced = []
    try:
        for chunk in llm.stream(messages):
            total = chunk if total is None else total + chunk
            text = _text(chunk)
            if text:
                produced.append(text)
                yield text
    except Exception as exc:
        from src.config import LLMConfigError, failure_kind

        # Text already shown: never splice a second answer onto it. A quota / outage error already went through
        # the whole chain, and a missing key can't be fixed by retrying: raise those as they are.
        if produced or isinstance(exc, LLMConfigError) or failure_kind(exc) is not None:
            raise
        # Graceful non-streaming fallback: a provider whose streaming broke before the first token often still
        # answers a plain request (the router tries the whole chain again, cooled-down models last).
        logger.warning("Streaming failed before the first token (%s); retrying without streaming.",
                       exc.__class__.__name__)
        total = llm.invoke(messages)
        text = _text(total)
        if text:
            produced.append(text)
            yield text
    if usage is not None:
        meta = getattr(total, "usage_metadata", None) or {}
        prompt_chars = sum(len(_text(m)) for m in messages)
        usage["llm_calls"] = usage.get("llm_calls", 0) + 1
        usage["input_tokens"] = usage.get("input_tokens", 0) + int(meta.get("input_tokens") or prompt_chars // 4)
        usage["output_tokens"] = usage.get("output_tokens", 0) + int(meta.get("output_tokens") or len("".join(produced)) // 4)


def reply(messages: list, *, model: Optional[str] = None, usage: Optional[Dict[str, Any]] = None,
          task: Optional[str] = None) -> str:
    """Non-streaming reply (automations, voice)."""
    return "".join(stream_reply(messages, model=model, usage=usage, task=task))
