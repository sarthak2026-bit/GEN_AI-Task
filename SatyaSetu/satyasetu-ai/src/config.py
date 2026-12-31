"""SatyaSetu AI - central configuration.

Loads settings from `.env` (or the process environment / Streamlit secrets),
and exposes lazily-built singletons for the LLM, embedding model, reranker and
Qdrant client so heavy models are loaded only once per process.
"""

from __future__ import annotations

import logging
import os
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from langchain_core.runnables import Runnable

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)

APP_NAME = "SatyaSetu AI"
APP_SLUG = "satyasetu-ai"
APP_TAGLINE = "Your Free AI Placement Coach — Build Resumes, Conquer Interviews & Boost Your Communication"
APP_VERSION = "1.0.0"

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("satyasetu")

# Quiet down noisy third-party loggers.
for _noisy in ("httpx", "httpx2", "httpcore", "urllib3", "sentence_transformers", "primp", "huggingface_hub"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


def _resolve_path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of runtime settings (re-read on every `get_settings()`)."""

    llm_provider: str
    groq_api_key: str
    groq_model: str
    google_api_key: str
    gemini_model: str
    eval_llm_model: str
    fast_model: str
    embedding_model: str
    reranker_model: str
    qdrant_path: Path
    qdrant_url: str
    qdrant_api_key: str
    collection_name: str
    bm25_path: Path
    raw_pdf_dir: Path
    user_pdf_dir: Path      # personal Knowledge Base PDFs: <user_pdf_dir>/<user id>/<file name>
    eval_dataset_path: Path
    results_dir: Path
    chunk_size: int
    chunk_overlap: int
    fusion_top_k: int
    rerank_top_k: int
    max_retries: int
    web_search_results: int
    hf_token: str
    image_model: str
    image_backup: bool = True  # free Pollinations.ai backup when Hugging Face fails
    pollinations_key: str = ""  # optional free key from enter.pollinations.ai: no watermark, fewer waits
    gemini_long_model: str = "gemini-helium"  # Auto routing: long context, coding and deep analysis
    qwen_model: str = "qwen/qwen3.8-27b"  # Auto routing: translation backup ("" leaves it out)
    long_context_chars: int = 12_000  # Auto routing: input above this many characters is "long context"
    gemini_spare_model: str = "gemini-4-hydrogen"  # free spare at the end of the RAG / long chains ("" = skip)
    # Optional OpenAI-compatible free fallbacks: each one joins the chains only when its key is set.
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    openrouter_api_key: str = ""
    sambanova_api_key: str = ""
    cohere_api_key: str = ""  # optional reranker (src/retrieval/cohere_rerank.py)


def _optional_env(name: str) -> str:
    """An optional key from the environment; a template placeholder ("your-...", "replace-...") counts as unset."""
    value = os.getenv(name, "").strip()
    return "" if value.lower().startswith(("your", "replace")) else value


def get_settings() -> Settings:
    """Read settings from the environment (cheap; call freely)."""
    return Settings(
        llm_provider=os.getenv("LLM_PROVIDER", "groq").strip().lower(),
        groq_api_key=os.getenv("GROQ_API_KEY", "").strip(),
        groq_model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b").strip(),
        google_api_key=(os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
        eval_llm_model=os.getenv("EVAL_LLM_MODEL", "openai/gpt-oss-20b").strip(),
        fast_model=os.getenv("FAST_MODEL", "openai/gpt-oss-20b").strip(),
        embedding_model=os.getenv("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5").strip(),
        reranker_model=os.getenv("RERANKER_MODEL", "cross-encoder/ms-marco-MiniLM-L-6-v2").strip(),
        qdrant_path=_resolve_path(os.getenv("QDRANT_PATH", "qdrant_db")),
        qdrant_url=os.getenv("QDRANT_URL", "").strip(),
        qdrant_api_key=os.getenv("QDRANT_API_KEY", "").strip(),
        collection_name=os.getenv("QDRANT_COLLECTION", "satyasetu_docs").strip(),
        bm25_path=_resolve_path(os.getenv("BM25_PATH", "qdrant_db/bm25_index.pkl")),
        raw_pdf_dir=_resolve_path(os.getenv("RAW_PDF_DIR", "data/raw_pdfs")),
        user_pdf_dir=_resolve_path(os.getenv("USER_PDF_DIR", "data/user_pdfs")),
        eval_dataset_path=_resolve_path(os.getenv("EVAL_DATASET_PATH", "data/eval_dataset.json")),
        results_dir=_resolve_path(os.getenv("RESULTS_DIR", "results")),
        chunk_size=int(os.getenv("CHUNK_SIZE", "512")),
        chunk_overlap=int(os.getenv("CHUNK_OVERLAP", "64")),
        fusion_top_k=int(os.getenv("FUSION_TOP_K", "12")),
        rerank_top_k=int(os.getenv("RERANK_TOP_K", "4")),
        max_retries=int(os.getenv("MAX_RETRIES", "2")),
        web_search_results=int(os.getenv("WEB_SEARCH_RESULTS", "4")),
        hf_token=(os.getenv("HF_TOKEN") or os.getenv("HUGGINGFACEHUB_API_TOKEN") or "").strip(),
        image_model=os.getenv("IMAGE_MODEL", "black-forest-labs/FLUX.1-schnell").strip(),
        image_backup=os.getenv("IMAGE_BACKUP", "pollinations").strip().lower() not in ("off", "0", "false", "no", ""),
        pollinations_key=os.getenv("POLLINATIONS_API_KEY", "").strip(),
        gemini_long_model=os.getenv("GEMINI_LONG_MODEL", "gemini-helium").strip(),
        qwen_model=os.getenv("QWEN_MODEL", "qwen/qwen3.8-27b").strip(),
        long_context_chars=int(os.getenv("LONG_CONTEXT_CHARS", "12000")),
        gemini_spare_model=os.getenv("GEMINI_SPARE_MODEL", "gemini-4-hydrogen").strip(),
        cloudflare_account_id=_optional_env("CLOUDFLARE_ACCOUNT_ID"),
        cloudflare_api_token=_optional_env("CLOUDFLARE_API_TOKEN"),
        openrouter_api_key=_optional_env("OPENROUTER_API_KEY"),
        sambanova_api_key=_optional_env("SAMBANOVA_API_KEY"),
        cohere_api_key=_optional_env("COHERE_API_KEY"),
    )


class ImageConfigError(RuntimeError):
    """Raised when image generation is used without a Hugging Face token."""


def require_hf_token() -> str:
    """The Hugging Face token for image generation, or a clear error explaining how to get one."""
    token = get_settings().hf_token
    if not token:
        raise ImageConfigError(
            "Image generation needs a free Hugging Face token. Create one at "
            "https://huggingface.co/settings/tokens (type: Fine-grained, with 'Make calls to Inference "
            "Providers' enabled) and add HF_TOKEN=hf_... to the .env file, then restart the app."
        )
    return token


# ---------------------------------------------------------------------------
# LLM factory
# ---------------------------------------------------------------------------

class LLMConfigError(RuntimeError):
    """Raised when no usable LLM provider/key is configured."""


# One quick retry per model: on a lasting 429 / 503 it is faster to move to the next model in the routing
# chain (see RoutedLLM) than to wait out several back-offs on the same one.
def _new_groq(model: str, api_key: str, temperature: float):
    from src import e2e_fake

    if e2e_fake.enabled():  # Playwright E2E server only (temp SQLite DB + flag): offline, no quota
        return e2e_fake.FakeChatModel(model=model)
    from langchain_groq import ChatGroq

    return ChatGroq(model=model, api_key=api_key, temperature=temperature, max_retries=1, timeout=60)


def _new_gemini(model: str, api_key: str, temperature: float):
    from src import e2e_fake

    if e2e_fake.enabled():
        return e2e_fake.FakeChatModel(model=model)
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model, google_api_key=api_key, temperature=temperature, max_retries=1, timeout=60
    )


# The app's own keys: one client per (model, key, temperature) for the whole process. A user's own key (BYOK) uses
# the _new_* builders directly, so it is never kept in this cache after their request.
_build_groq = lru_cache(maxsize=32)(_new_groq)
_build_gemini = lru_cache(maxsize=32)(_new_gemini)


# Optional OpenAI-compatible free providers. Each one is a fallback slot: it joins the end of the routing chains
# ONLY when its env var(s) / secrets are set, and is silently left out otherwise (no error, no warning). Model ids
# in the chains carry the provider as a prefix ("cloudflare:@cf/openai/gpt-oss-120b"), so `_model_provider` can
# tell them apart from the Groq / Gemini ids. Order of use: Cloudflare, SambaNova, then OpenRouter (lowest daily
# cap, and some :free hosts may log prompts, see PRIVACY.md).
OPTIONAL_PROVIDERS: Dict[str, Dict[str, Any]] = {
    "cloudflare": {
        "label": "Cloudflare Workers AI", "env": ("CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"),
        "base_url": "https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1",
        "signup": "https://dash.cloudflare.com (Workers AI, free daily neurons)",
        "models": {"fast": "@cf/google/gemma-4-26b-a4b-it", "translate": "@cf/qwen/qwen3.8-27b",
                   "rag": "@cf/openai/gpt-oss-120b", "long": "@cf/openai/gpt-oss-120b"},
    },
    "sambanova": {
        "label": "SambaNova Cloud (free tier)", "env": ("SAMBANOVA_API_KEY",),
        "base_url": "https://api.sambanova.ai/v1", "signup": "https://cloud.sambanova.ai",
        "models": {"fast": "gemma-4-31B-it", "translate": "gemma-4-31B-it", "rag": "gpt-oss-120b",
                   "long": "gpt-oss-120b"},
    },
    "openrouter": {
        "label": "OpenRouter (:free models)", "env": ("OPENROUTER_API_KEY",),
        "base_url": "https://openrouter.ai/api/v1", "signup": "https://openrouter.ai/keys",
        "models": {"fast": "google/gemma-4-31b-it:free", "translate": "google/gemma-4-31b-it:free",
                   "rag": "nvidia/nemotron-3-ultra-550b-a55b:free", "long": "nvidia/nemotron-3-ultra-550b-a55b:free"},
    },
}


def optional_provider_key(provider: str, settings: Optional["Settings"] = None) -> str:
    """The API key of an optional provider, or "" when it is not (fully) configured."""
    s = settings or get_settings()
    if provider == "cloudflare":
        return s.cloudflare_api_token if (s.cloudflare_account_id and s.cloudflare_api_token) else ""
    if provider == "sambanova":
        return s.sambanova_api_key
    if provider == "openrouter":
        return s.openrouter_api_key
    return ""


def optional_provider_status(settings: Optional["Settings"] = None) -> List[Dict[str, Any]]:
    """One row per optional provider for the Plugins page: label, env vars, ready (key set), models. Never the key."""
    s = settings or get_settings()
    rows = []
    for name, info in OPTIONAL_PROVIDERS.items():
        rows.append({"id": name, "label": info["label"], "env": list(info["env"]), "signup": info["signup"],
                     "ready": bool(optional_provider_key(name, s)),
                     "models": list(dict.fromkeys(info["models"].values()))})
    return rows


@lru_cache(maxsize=32)
def _build_openai_compat(provider: str, model: str, api_key: str, base_url: str, temperature: float):
    from src import e2e_fake

    if e2e_fake.enabled():
        return e2e_fake.FakeChatModel(model=model)
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:  # pragma: no cover - listed in requirements.txt
        raise LLMConfigError(f"{provider} needs the langchain-openai package: pip install langchain-openai") from exc
    return ChatOpenAI(model=model, api_key=api_key, base_url=base_url, temperature=temperature, max_retries=1,
                      timeout=60)


def llm_status() -> dict:
    """Human-readable summary of which providers are usable."""
    s = get_settings()
    return {
        "provider": s.llm_provider,
        "groq_ready": bool(s.groq_api_key),
        "gemini_ready": bool(s.google_api_key),
        "groq_model": s.groq_model,
        "gemini_model": s.gemini_model,
        "optional_ready": [p for p in OPTIONAL_PROVIDERS if optional_provider_key(p, s)],
    }


# ---------------------------------------------------------------------------
# Model catalog, per-request model choice and token metering
# ---------------------------------------------------------------------------

# Free-tier models users can pick in the UI. "default" follows GROQ_MODEL / GEMINI_MODEL.
MODEL_CATALOG: List[dict] = [
    {"id": "default", "provider": "auto", "label": "Auto", "note": "Best available model, with automatic fallback"},
    {"id": "openai/gpt-oss-120b", "provider": "groq", "label": "GPT-OSS 120B", "note": "Strongest reasoning (Groq)"},
    {"id": "openai/gpt-oss-20b", "provider": "groq", "label": "GPT-OSS 20B", "note": "Light and fast (Groq)"},
    {"id": "qwen/qwen3.8-27b", "provider": "groq", "label": "Qwen 3.8 27B", "note": "Multilingual, strong at code (Groq)"},
    {"id": "gemini-helium", "provider": "gemini", "label": "Gemini Helium", "note": "Long context, free tier (Google)"},
    {"id": "gemini-3.5-flash-lite", "provider": "gemini", "label": "Gemini 3.5 Flash-Lite", "note": "Fast, generous free quota (Google)"},
]

_MODEL_OVERRIDE: ContextVar[Optional[str]] = ContextVar("satyasetu_model_override", default=None)
_USAGE_METER: ContextVar[Optional[dict]] = ContextVar("satyasetu_usage_meter", default=None)
# Bring your own key (BYOK): a user's own free Groq / Gemini key for this browser session only. While it is set, every
# LLM call in the context uses ONLY these keys (never the app's), so it neither spends nor counts against the app's
# shared free pool. Held in memory only (st.session_state -> this ContextVar); never logged, cached or stored.
_USER_KEYS: ContextVar[Optional[Dict[str, str]]] = ContextVar("satyasetu_user_keys", default=None)
# Quota governor AMBER mode: answer-writing calls use the light chain (src/quota_governor.py).
_CONSERVE: ContextVar[bool] = ContextVar("satyasetu_conserve", default=False)
BYOK_PROVIDERS = ("groq", "gemini")


def clean_user_keys(keys: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """{"groq": ..., "gemini": ...} with only non-empty keys, or None."""
    out = {p: str((keys or {}).get(p) or "").strip() for p in BYOK_PROVIDERS}
    out = {p: k for p, k in out.items() if k}
    return out or None


def set_request_policy(*, user_keys: Optional[Dict[str, Any]] = None, conserve: bool = False) -> None:
    """Set this run's BYOK keys and conserve flag (the UI calls it at the start of every script run; worker threads
    started with `contextvars.copy_context()` inherit it)."""
    _USER_KEYS.set(clean_user_keys(user_keys))
    _CONSERVE.set(bool(conserve))


def set_conserve(flag: bool) -> None:
    _CONSERVE.set(bool(flag))


def user_keys_active() -> bool:
    return bool(_USER_KEYS.get())


@contextmanager
def use_user_keys(keys: Optional[Dict[str, Any]]) -> Iterator[None]:
    """Route every `get_llm()` call in this context through the user's own keys only (BYOK)."""
    token = _USER_KEYS.set(clean_user_keys(keys))
    try:
        yield
    finally:
        _USER_KEYS.reset(token)


@contextmanager
def conserving(flag: bool = True) -> Iterator[None]:
    token = _CONSERVE.set(bool(flag))
    try:
        yield
    finally:
        _CONSERVE.reset(token)


def scrub_keys(text: Any) -> str:
    """Text with the active BYOK keys replaced by ***: for anything logged or shown from a provider error."""
    out = str(text)
    for key in (_USER_KEYS.get() or {}).values():
        if key:
            out = out.replace(key, "***")
    return out


def byok_key_problem(provider: str, key: str) -> Optional[str]:
    """Why a pasted key cannot be a free Groq / Gemini key, or None. Format only: no network call."""
    key = (key or "").strip()
    if provider not in BYOK_PROVIDERS:
        return "Choose Groq or Gemini."
    if not key:
        return "Paste a key first."
    if any(c.isspace() for c in key) or len(key) < 20 or len(key) > 200:
        return "That does not look like an API key."
    if provider == "groq" and not key.startswith("gsk_"):
        return "Groq keys start with gsk_ (console.groq.com/keys)."
    if provider == "gemini" and not key.startswith("AIza"):
        return "Gemini keys start with AIza (aistudio.google.com/apikey)."
    return None


def _count_pool_tokens(tokens: int) -> None:
    """Tokens one call used on the app's keys go to the quota governor's daily pool (BYOK calls never do)."""
    if tokens <= 0 or _USER_KEYS.get():
        return
    try:
        from src import quota_governor

        quota_governor.add_tokens(tokens)
    except Exception as exc:  # counting must never break an answer
        logger.debug("Pool token count skipped: %s", exc)


def _message_tokens(message: Any) -> int:
    usage = getattr(message, "usage_metadata", None) or {}
    try:
        total = int(usage.get("total_tokens") or 0) or (int(usage.get("input_tokens") or 0)
                                                         + int(usage.get("output_tokens") or 0))
    except (TypeError, ValueError, AttributeError):
        total = 0
    return total


def _estimate_tokens(*texts: str) -> int:
    return sum(len(t or "") for t in texts) // 4 + 1


def model_info(model_id: Optional[str]) -> dict:
    return next((m for m in MODEL_CATALOG if m["id"] == model_id), MODEL_CATALOG[0])


LIVE_MODELS_TTL = 3600     # s: a good Groq model list is reused this long
LIVE_MODELS_RETRY = 300    # s: after a failed check, wait this long before asking Groq again
LIVE_MODELS_TIMEOUT = 5    # s: never hold a page run longer than this
_live_groq: dict = {"at": 0.0, "ids": None, "checked": 0.0, "busy": False}
_live_lock = threading.Lock()


def _fetch_groq_ids(api_key: str) -> Optional[set]:
    """One call to Groq's model list; records the result (or the failure) for every session of this process."""
    import time

    try:
        from groq import Groq

        ids: Optional[set] = {m.id for m in Groq(api_key=api_key, timeout=LIVE_MODELS_TIMEOUT,
                                                   max_retries=0).models.list().data}
    except Exception as exc:  # offline, rate-limited or an API change: show the whole catalog
        logger.info("Could not list Groq models: %s", exc.__class__.__name__)
        ids = None
    with _live_lock:
        _live_groq.update(checked=time.time(), busy=False)
        if ids is not None:
            _live_groq.update(at=time.time(), ids=ids)
    return ids


def _groq_live_ids(api_key: str) -> Optional[set]:
    """Model ids the Groq account can use right now, or None (unknown: show the whole catalog).

    Page runs call this on every rerun, so it must almost never wait on the network: a good list is reused for
    LIVE_MODELS_TTL, a failed check is not repeated for LIVE_MODELS_RETRY (it once made every rerun of the Ask page
    wait on Groq), only one check runs at a time per process, and a stale list is refreshed in the background
    while the old one is still shown. Only the very first check of a process waits (at most LIVE_MODELS_TIMEOUT)."""
    import time

    from src import e2e_fake

    if e2e_fake.enabled():  # the E2E server never calls Groq: show the whole catalog
        return None
    now = time.time()
    with _live_lock:
        ids = _live_groq["ids"]
        if ids is not None and now - _live_groq["at"] < LIVE_MODELS_TTL:
            return ids
        if _live_groq["busy"] or now - _live_groq["checked"] < LIVE_MODELS_RETRY:
            return ids  # a check is running, or one just failed: the last good list (or None)
        _live_groq["busy"] = True
    if ids is not None:  # stale: keep showing it, refresh it without making this run wait
        threading.Thread(target=_fetch_groq_ids, args=(api_key,), name="groq-models", daemon=True).start()
        return ids
    return _fetch_groq_ids(api_key)


def available_models() -> List[dict]:
    """Catalog models whose provider has a key (Groq models also checked against the live model list)."""
    s = get_settings()
    ready = {"auto": bool(s.groq_api_key or s.google_api_key), "groq": bool(s.groq_api_key),
             "gemini": bool(s.google_api_key)}
    live = _groq_live_ids(s.groq_api_key) if s.groq_api_key else None
    return [m for m in MODEL_CATALOG
            if ready[m["provider"]] and (m["provider"] != "groq" or live is None or m["id"] in live)]


@contextmanager
def use_model(model_id: Optional[str]) -> Iterator[None]:
    """Route every `get_llm()` call in this context (and its worker threads) to `model_id`."""
    token = _MODEL_OVERRIDE.set(None if model_id in (None, "", "default") else model_id)
    try:
        yield
    finally:
        _MODEL_OVERRIDE.reset(token)


@contextmanager
def usage_meter(meter: Optional[dict] = None) -> Iterator[dict]:
    """Count LLM calls and tokens made inside this context (worker threads included).

    Pass an earlier meter to keep adding to it (e.g. across the steps of a generator).
    """
    meter = meter if meter is not None else {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
    token = _USAGE_METER.set(meter)
    try:
        yield meter
    finally:
        _USAGE_METER.reset(token)


def record_usage(response: Any) -> None:
    """Add a LangChain message's token usage to the active meter (no-op without one)."""
    meter = _USAGE_METER.get()
    if meter is None:
        return
    usage = getattr(response, "usage_metadata", None) or {}
    meter["llm_calls"] += 1
    meter["input_tokens"] += int(usage.get("input_tokens") or 0)
    meter["output_tokens"] += int(usage.get("output_tokens") or 0)


def usage_fields(usage: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Usage counters ready to store in a usage row: numbers as int, routing notes joined into one line."""
    out: Dict[str, Any] = {}
    for key, value in (usage or {}).items():
        if isinstance(value, (list, tuple)):
            out[key] = "; ".join(str(v) for v in value)
        else:
            try:
                out[key] = int(value)
            except (TypeError, ValueError):
                out[key] = str(value)
    return out


# ---------------------------------------------------------------------------
# Auto model routing and automatic fallback
#
# Every LLM call has a task. With the model picker on "Auto" the task picks a chain of free models; the
# first one whose provider has a key answers, and any error (429 rate or token limit, quota, 503, timeout,
# outage) moves the call to the next model in the chain. A model picked by hand goes first, and the chain
# behind it is used only when that model hits a quota / 429 / 503 / timeout (or no longer exists).
# ---------------------------------------------------------------------------

TASK_FAST = "fast"            # routing, grading, query rewrite, JSON checks, follow-ups
TASK_TRANSLATE = "translate"  # translation and concise regional-language voice replies
TASK_RAG = "rag"              # standard RAG and general Q&A (the default)
TASK_LONG = "long"            # long context, several documents, coding, deep analysis
TASKS = (TASK_FAST, TASK_TRANSLATE, TASK_RAG, TASK_LONG)
TASK_REASONS = {
    TASK_FAST: "fast/control task",
    TASK_TRANSLATE: "translation / regional-language reply",
    TASK_RAG: "standard RAG / Q&A",
    TASK_LONG: "long context / deep analysis",
}

_ROUTE_NOTES: ContextVar[Optional[list]] = ContextVar("satyasetu_route_notes", default=None)
_ATTACHMENT_MARK = "--- Attached file:"  # chat_engine.build_messages puts this before every attached file
# A school class ("Class X", "Class XII (CBSE)", "class 12", "Class 10th") is education, never code.
_SCHOOL_CLASS = r"class\s+(?:[ivxlc]+|\d{1,2})(?:st|nd|rd|th)?\b"
# Code-shaped lines. Python keywords are lower-case, so these are matched case-sensitively: a resume line or an
# education entry that starts with "Class" / "Import" is plain English.
_CODE_LINE_RE = re.compile(
    r"^\s*def\s+[A-Za-z_]\w*\s*\("                                   # def name(
    r"|^\s*class\s+(?![ivxlcIVXLC]+\b)[A-Za-z_]\w*\s*(?:\([^)]*\))?\s*[:{]"  # class Name: / class Name(Base): / {
    r"|^\s*import\s+[A-Za-z_][\w.]*(?:\s+as\s+\w+)?\s*$"             # import os / import numpy as np
    r"|^\s*from\s+[A-Za-z_][\w.]*\s+import\s+[\w*]",                  # from x import y
    re.MULTILINE,
)
_CODE_RE = re.compile(
    r"```|\bfunction\s*\w*\s*\(|Traceback \(most recent call last\)"
    r"|\bSELECT\b.+\bFROM\b"
    r"|\b(?:write|debug|fix|refactor|optimi[sz]e|review|explain|implement)\b[^.?!\n]{0,40}\b(?:code|script|function"
    rf"|program|regex|query|bug|(?!{_SCHOOL_CLASS})class|algorithm|python|java|javascript|typescript|golang|rust"
    r"|kotlin|c\+\+|sql)(?!\w)",
    re.IGNORECASE | re.MULTILINE,
)


def looks_like_code(text: str) -> bool:
    """True for a coding request or pasted code (fences, tracebacks, def / class / import lines, "fix this
    Python function"). Everyday and educational words ("Class XII (CBSE)", "class 12", "class of employees",
    "import duties") are not code."""
    return bool(_CODE_RE.search(text or "") or _CODE_LINE_RE.search(text or ""))


@contextmanager
def route_notes(notes: Optional[list] = None) -> Iterator[list]:
    """Collect the routing notes of the LLM calls made in this context, for the agent trace."""
    notes = notes if notes is not None else []
    token = _ROUTE_NOTES.set(notes)
    try:
        yield notes
    finally:
        _ROUTE_NOTES.reset(token)


def drain_route_notes() -> List[str]:
    """Routing notes recorded since the last call (the agent trace attaches them to the step that ran)."""
    notes = _ROUTE_NOTES.get()
    if not notes:
        return []
    out = list(notes)
    notes.clear()
    return out


def _split_optional(model_id: str) -> Tuple[Optional[str], str]:
    """("cloudflare", "@cf/openai/gpt-oss-120b") for a prefixed optional-provider id, (None, id) otherwise."""
    head, sep, rest = model_id.partition(":")
    if sep and head in OPTIONAL_PROVIDERS:
        return head, rest
    return None, model_id


def _model_provider(model_id: str) -> str:
    optional, _ = _split_optional(model_id)
    if optional:
        return optional
    info = next((m for m in MODEL_CATALOG if m["id"] == model_id), None)
    if info and info["provider"] in ("groq", "gemini"):
        return info["provider"]
    return "gemini" if model_id.startswith(("gemini", "gemma")) else "groq"


def short_model(model_id: str) -> str:
    """Display name for routing notes: openai/gpt-oss-120b -> gpt-oss-120b; an optional provider's model gets its
    provider after an @ (cloudflare:@cf/openai/gpt-oss-120b -> gpt-oss-120b@cloudflare)."""
    optional, bare = _split_optional(model_id)
    name = bare.rsplit("/", 1)[-1]
    if optional:
        return f"{name.removesuffix(':free')}@{optional}"
    return name


def task_chain(task: str, settings: Optional[Settings] = None) -> List[str]:
    """The ordered fallback chain of model ids for a task (before dropping providers without a key).

    Built-in free providers first (Groq, Google), then the free Gemini spare for answer-writing tasks, then every
    optional OpenAI-compatible provider whose key is configured (OPTIONAL_PROVIDERS); unconfigured ones are left out
    here already, so they never show up in a plan or a note."""
    s = settings or get_settings()
    chains = {
        TASK_FAST: [s.fast_model, s.gemini_model, s.gemini_long_model],
        TASK_TRANSLATE: [s.gemini_model, s.qwen_model, s.gemini_long_model, s.groq_model],
        TASK_RAG: [s.groq_model, s.gemini_long_model, s.gemini_model, s.gemini_spare_model],
        TASK_LONG: [s.gemini_long_model, s.groq_model, s.gemini_model, s.gemini_spare_model],
    }
    chain = list(dict.fromkeys(m for m in chains[task] if m))
    if s.llm_provider == "gemini":  # LLM_PROVIDER=gemini keeps its meaning: Google models are tried first
        chain.sort(key=lambda m: _model_provider(m) != "gemini")
    for name, info in OPTIONAL_PROVIDERS.items():
        if optional_provider_key(name, s) and info["models"].get(task):
            chain.append(f"{name}:{info['models'][task]}")
    return list(dict.fromkeys(chain))


# ---------------------------------------------------------------------------
# Circuit breaker: a model that just answered 429 / 503 (or timed out, or no longer exists) is skipped for a short
# cooldown, so the next requests go straight to a healthy model instead of waiting on the downed one again. While a
# model cools down it moves to the END of every plan (still a last resort, never dropped), and the routing note says
# so. Process-wide, thread-safe; a success clears the model's cooldown.
# ---------------------------------------------------------------------------

COOLDOWN_SECONDS: Dict[str, float] = {
    "rate-limited": 45.0, "token quota used up": 90.0, "overloaded": 30.0, "timed out": 30.0, "unreachable": 30.0,
    "model unavailable": 600.0,
}
_cooldowns: Dict[str, Tuple[float, str]] = {}
_cooldown_lock = threading.Lock()


def _now() -> float:
    import time

    return time.monotonic()


def cool_down(model_id: str, kind: Optional[str], now: Optional[float] = None) -> bool:
    """Start (or extend) a model's cooldown after a failure of this kind. False for kinds that don't cool down
    (a request too large for one model says nothing about the next request)."""
    seconds = COOLDOWN_SECONDS.get(kind or "")
    if not seconds:
        return False
    until = (now if now is not None else _now()) + seconds
    with _cooldown_lock:
        old = _cooldowns.get(model_id)
        _cooldowns[model_id] = (max(until, old[0]) if old else until, str(kind))
    logger.info("Circuit breaker: skipping %s for %.0fs (%s)", model_id, seconds, kind)
    return True


def cooling(model_id: str, now: Optional[float] = None) -> Optional[str]:
    """Why a model is cooling down right now ("rate-limited", ...), or None when it is healthy."""
    t = now if now is not None else _now()
    with _cooldown_lock:
        entry = _cooldowns.get(model_id)
        if entry and entry[0] <= t:
            del _cooldowns[model_id]
            entry = None
    return entry[1] if entry else None


def clear_cooldown(model_id: str) -> None:
    with _cooldown_lock:
        _cooldowns.pop(model_id, None)


def reset_cooldowns() -> None:
    """Forget every cooldown (tests, or the System page)."""
    with _cooldown_lock:
        _cooldowns.clear()


def cooldown_status(now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """{model id: {reason, seconds_left}} for every model cooling down now."""
    t = now if now is not None else _now()
    with _cooldown_lock:
        return {m: {"reason": why, "seconds_left": round(until - t)} for m, (until, why) in _cooldowns.items()
                if until > t}


def _messages_text(messages: Any) -> Tuple[str, str]:
    """(all text, text of the last user message) of a chat input: a string, a prompt value or messages."""
    if isinstance(messages, str):
        return messages, messages
    if hasattr(messages, "to_messages"):
        messages = messages.to_messages()
    parts: List[str] = []
    last_user = ""
    for m in messages or []:
        if isinstance(m, dict):  # {"role": "user", "content": "..."}
            role, content = m.get("role"), m.get("content")
        elif isinstance(m, (tuple, list)) and len(m) == 2:  # ("human", "text") shorthand
            role, content = m
        else:
            role, content = getattr(m, "type", None), getattr(m, "content", m)
        if isinstance(content, list):
            content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
        text = str(content or "")
        parts.append(text)
        if role in ("human", "user"):
            last_user = text
    return "\n".join(parts), last_user or (parts[-1] if parts else "")


def classify_task(messages: Any, task: str, settings: Optional[Settings] = None) -> Tuple[str, str]:
    """(task, reason) for one call. Standard RAG / Q&A moves to the long-context chain for a big input,
    several attached documents or a coding request; other tasks keep their own chain."""
    if task != TASK_RAG:
        return task, TASK_REASONS[task]
    s = settings or get_settings()
    text, last_user = _messages_text(messages)
    if len(text) > s.long_context_chars:
        return TASK_LONG, f"long context, {len(text):,} chars"
    if last_user.count(_ATTACHMENT_MARK) >= 2:
        return TASK_LONG, "multi-document input"
    if looks_like_code(last_user):
        return TASK_LONG, "coding task"
    return TASK_RAG, TASK_REASONS[TASK_RAG]


def _error_chain(exc: BaseException) -> List[BaseException]:
    seen: List[BaseException] = []
    while exc is not None and exc not in seen and len(seen) < 6:
        seen.append(exc)
        exc = exc.__cause__ or exc.__context__  # type: ignore[assignment]
    return seen


def _status_code(errors: List[BaseException]) -> Optional[int]:
    for err in errors:
        for value in (getattr(err, "status_code", None), getattr(err, "code", None),
                      getattr(getattr(err, "response", None), "status_code", None)):
            if isinstance(value, int) and 100 <= value < 600:
                return value
    return None


def failure_kind(exc: BaseException) -> Optional[str]:
    """Why a model call failed, when another model could succeed: a rate or token limit, a used-up quota,
    an overloaded or unreachable provider, a timeout, or a model that no longer exists. None otherwise
    (a bad request, a rejected key, a bug)."""
    errors = _error_chain(exc)
    status = _status_code(errors)
    text = " ".join(f"{type(e).__name__} {e}" for e in errors).lower()
    if status == 413 or any(k in text for k in ("context_length", "context length", "maximum context",
                                                 "request too large", "too many tokens", "reduce the length")):
        return "token limit"
    if status == 429 or any(k in text for k in ("rate limit", "rate_limit", "ratelimit", "quota", "resource_exhausted",
                                                 "resource exhausted", "too many requests")):
        return "token quota used up" if "token" in text else "rate-limited"
    if status in (500, 502, 503, 504, 529) or any(k in text for k in ("overloaded", "high demand", "unavailable",
                                                                       "bad gateway", "internal server error")):
        return "overloaded"
    if status == 408 or any(isinstance(e, TimeoutError) for e in errors) or any(
            k in text for k in ("timeout", "timed out", "deadline exceeded")):
        return "timed out"
    if "connect" in text or "network" in text:
        return "unreachable"
    if status == 404 or any(k in text for k in ("model_not_found", "decommissioned", "does not exist", "not found")):
        return "model unavailable"
    return None


class RoutedLLM(Runnable):
    """A chat model that routes each call through a task's chain of free models with automatic fallback.

    Drop-in for the LangChain chat models `get_llm()` used to return: `invoke` and `stream` take the same
    input and give the same message / chunks. A stream falls back only before its first chunk (after that
    the user has already seen text from one model). `events` holds the routing notes of the calls made with
    this instance; they also go to the active usage meter (`usage["routing"]`, `usage["fallbacks"]`) and to
    the agent trace (`route_notes`).
    """

    def __init__(self, *, task: str, temperature: float = 0.0, chosen: Optional[str] = None, note: str = ""):
        self.task = task
        self.temperature = temperature
        self.chosen = chosen
        self._active_chosen = chosen  # the pick this call honours (conserve mode may pause a heavy pick)
        self.note = note  # e.g. why a picked model was ignored
        self.events: List[str] = []
        self.fallbacks = 0
        self.last_model: Optional[str] = None

    def __repr__(self) -> str:
        return f"RoutedLLM(task={self.task!r}, chosen={self.chosen!r})"

    # -- planning -----------------------------------------------------------------------------------------
    def plan(self, messages: Any = None) -> Tuple[str, str, List[Tuple[str, str]]]:
        """(task, reason, [(model id, provider), ...]) for one call, keeping only providers that have a key."""
        s = get_settings()
        task, reason = classify_task(messages, self.task, s) if messages is not None else (self.task, TASK_REASONS[self.task])
        user_keys = _USER_KEYS.get()
        chosen = self.chosen
        if user_keys:  # BYOK: only the user's own keys, never the app's (optional providers are app keys too)
            keys = {"groq": user_keys.get("groq", ""), "gemini": user_keys.get("gemini", "")}
            reason += "; your own key"
        else:
            keys = {"groq": s.groq_api_key, "gemini": s.google_api_key,
                    **{name: optional_provider_key(name, s) for name in OPTIONAL_PROVIDERS}}
            if _CONSERVE.get():
                # Quota governor AMBER: answer-writing calls use the light chain (long-context work keeps its
                # chain: the light models' context windows are smaller). A heavy picked model waits for GREEN.
                if task == TASK_RAG:
                    task, reason = TASK_FAST, "conserving the free pool"
                light = {s.fast_model, s.gemini_model}
                if chosen and chosen not in light and task != TASK_LONG:
                    reason += f"; picked {short_model(chosen)} paused while the free pool is conserved"
                    chosen = None
        order = ([chosen] if chosen else []) + task_chain(task, s)
        models = [(m, _model_provider(m)) for m in dict.fromkeys(order)]
        usable = [(m, p) for m, p in models if keys.get(p)]
        if not usable:
            if user_keys:
                raise LLMConfigError("Your own API key has no model for this request. Add a Groq or Gemini key in "
                                     "Plugins → Use my own free API key, or clear it to use the shared models.")
            raise LLMConfigError(
                "No LLM API key configured. Add GROQ_API_KEY (free at https://console.groq.com/keys) "
                "or GOOGLE_API_KEY (free at https://aistudio.google.com/apikey) to your .env file."
            )
        if chosen and usable[0][0] != chosen:
            reason += f"; picked {short_model(chosen)} has no API key"
        self._active_chosen = chosen
        # Circuit breaker: models cooling down after a 429 / 503 go to the end (a last resort, never dropped).
        now = _now()
        cold = [(m, p, cooling(m, now)) for m, p in usable]
        healthy = [(m, p) for m, p, why in cold if not why]
        if healthy and len(healthy) < len(usable):
            skipped = [(m, p, why) for m, p, why in cold if why]
            reason += "; skipped " + ", ".join(f"{short_model(m)} (cooling down: {why})" for m, _, why in skipped)
            usable = healthy + [(m, p) for m, p, _ in skipped]
        if self.note:
            reason += f"; {self.note}"
        return task, reason, usable

    def _model(self, model: str, provider: str):
        s = get_settings()
        user_keys = _USER_KEYS.get()
        if user_keys:  # built fresh, never cached: the user's key must not outlive their session in a cache
            if provider == "gemini":
                return _new_gemini(model, user_keys["gemini"], self.temperature)
            return _new_groq(model, user_keys["groq"], self.temperature)
        if provider == "gemini":
            return _build_gemini(model, s.google_api_key, self.temperature)
        if provider in OPTIONAL_PROVIDERS:
            _, bare = _split_optional(model)
            base = OPTIONAL_PROVIDERS[provider]["base_url"].format(account=s.cloudflare_account_id)
            return _build_openai_compat(provider, bare, optional_provider_key(provider, s), base, self.temperature)
        return _build_groq(model, s.groq_api_key, self.temperature)

    @staticmethod
    def _note_failure(model: str, exc: Exception) -> None:
        cool_down(model, failure_kind(exc))

    def _can_fall_back(self, index: int, model: str, exc: Exception) -> bool:
        # The model the user picked falls back only on a quota / limit / outage error; Auto picks on any error.
        if index == 0 and self._active_chosen and model == self._active_chosen:
            return failure_kind(exc) is not None
        return True

    # -- recording ----------------------------------------------------------------------------------------
    def _record(self, model: str, index: int, reason: str, failures: List[Tuple[str, Exception]]) -> None:
        if failures:
            why = ", ".join(f"{short_model(m)} {failure_kind(e) or 'error: ' + type(e).__name__}" for m, e in failures)
            event = f"Fallback → {short_model(model)} ({why})"
        elif self._active_chosen and model == self._active_chosen:
            event = f"Manual → {short_model(model)}"
        else:
            event = f"Auto → {short_model(model)} ({reason})"
        self._emit(event, len(failures))
        self.last_model = model

    def _emit(self, event: str, fallbacks: int) -> None:
        logger.info("LLM routing: %s", event)
        self.events.append(event)
        self.fallbacks += fallbacks
        meter = _USAGE_METER.get()
        if meter is not None:
            meter.setdefault("routing", []).append(event)
            meter["fallbacks"] = int(meter.get("fallbacks") or 0) + fallbacks
        notes = _ROUTE_NOTES.get()
        if notes is not None:
            notes.append(event)

    def _give_up(self, failures: List[Tuple[str, Exception]], exhausted: bool) -> None:
        why = ", ".join(f"{short_model(m)} {failure_kind(e) or 'error: ' + type(e).__name__}" for m, e in failures)
        label = "All models failed" if exhausted else "Stopped, not a quota or outage error"
        self._emit(f"{label} ({why})", max(len(failures) - 1, 0))

    # -- Runnable interface -------------------------------------------------------------------------------
    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        task, reason, models = self.plan(input)
        failures: List[Tuple[str, Exception]] = []
        for index, (model, provider) in enumerate(models):
            try:
                result = self._model(model, provider).invoke(input, config, **kwargs)
            except Exception as exc:
                self._note_failure(model, exc)
                last = index == len(models) - 1
                if last or not self._can_fall_back(index, model, exc):
                    failures.append((model, exc))
                    self._give_up(failures, exhausted=last)
                    raise
                logger.warning("LLM %s failed (%s): %s", model, failure_kind(exc) or type(exc).__name__,
                               scrub_keys(str(exc)[:200]))
                failures.append((model, exc))
                continue
            clear_cooldown(model)
            self._record(model, index, reason, failures)
            _count_pool_tokens(_message_tokens(result) or _estimate_tokens(_messages_text(input)[0],
                                                                           str(getattr(result, "content", ""))))
            return result
        raise LLMConfigError("No model was tried.")  # pragma: no cover - plan() never returns an empty list

    def stream(self, input: Any, config: Any = None, **kwargs: Any) -> Iterator[Any]:
        task, reason, models = self.plan(input)
        failures: List[Tuple[str, Exception]] = []
        for index, (model, provider) in enumerate(models):
            started = False
            reported, text = 0, []
            try:
                for chunk in self._model(model, provider).stream(input, config, **kwargs):
                    if not started:
                        started = True
                        clear_cooldown(model)
                        self._record(model, index, reason, failures)
                    reported += _message_tokens(chunk)
                    text.append(str(getattr(chunk, "content", "") or ""))
                    yield chunk
            except Exception as exc:
                self._note_failure(model, exc)
                if started:  # text was already shown: switching models now would mix two answers
                    raise
                last = index == len(models) - 1
                if last or not self._can_fall_back(index, model, exc):
                    failures.append((model, exc))
                    self._give_up(failures, exhausted=last)
                    raise
                logger.warning("LLM %s failed (%s): %s", model, failure_kind(exc) or type(exc).__name__,
                               scrub_keys(str(exc)[:200]))
                failures.append((model, exc))
                continue
            if not started:  # an empty stream is still an answer from this model
                self._record(model, index, reason, failures)
            _count_pool_tokens(reported or _estimate_tokens(_messages_text(input)[0], "".join(text)))
            return


def get_llm(temperature: float = 0.0, model_override: Optional[str] = None, fast: bool = False,
            task: Optional[str] = None) -> RoutedLLM:
    """The chat model for one kind of work, with Auto routing and automatic fallback (see RoutedLLM).

    `task` is one of TASKS; without it `fast=True` means TASK_FAST (helper agents) and anything else
    TASK_RAG, which moves to TASK_LONG by itself for long, multi-document or coding input. A model picked
    in the UI (`model_override`, or `use_model()` around the call) goes first. A saved pick that is no
    longer in MODEL_CATALOG is treated as Auto. Raises LLMConfigError when no provider has a key.
    """
    task = task or (TASK_FAST if fast else TASK_RAG)
    if task not in TASKS:
        raise ValueError(f"Unknown LLM task {task!r}; use one of {TASKS}.")
    s = get_settings()
    if not (_USER_KEYS.get() or s.groq_api_key or s.google_api_key
            or any(optional_provider_key(p, s) for p in OPTIONAL_PROVIDERS)):
        raise LLMConfigError(
            "No LLM API key configured. Add GROQ_API_KEY (free at https://console.groq.com/keys) "
            "or GOOGLE_API_KEY (free at https://aistudio.google.com/apikey) to your .env file."
        )
    chosen = model_override or _MODEL_OVERRIDE.get()
    note = ""
    if chosen in ("", "default"):
        chosen = None
    elif chosen and model_info(chosen)["id"] != chosen:
        note, chosen = f"saved model {chosen} is no longer offered", None
    llm = RoutedLLM(task=task, temperature=temperature, chosen=chosen, note=note)
    return llm


def get_eval_llm():
    """Judge LLM for RAGAS. Uses a higher-quota model on Groq to respect free-tier limits."""
    s = get_settings()
    if s.llm_provider == "gemini" and s.google_api_key:
        return _build_gemini(s.gemini_model, s.google_api_key, 0.0)
    if s.groq_api_key:
        return _build_groq(s.eval_llm_model, s.groq_api_key, 0.0)
    if s.google_api_key:
        return _build_gemini(s.gemini_model, s.google_api_key, 0.0)
    raise LLMConfigError("No API key configured for the evaluation judge LLM.")


# ---------------------------------------------------------------------------
# Embeddings (BAAI/bge-small-en-v1.5) - exposed as a LangChain Embeddings object
# ---------------------------------------------------------------------------

BGE_QUERY_INSTRUCTION = "Represent this sentence for searching relevant passages: "

try:
    from langchain_core.embeddings import Embeddings as _LCEmbeddings
except Exception:  # pragma: no cover - langchain-core is a hard dependency
    _LCEmbeddings = object  # type: ignore[assignment,misc]


class BGEEmbeddings(_LCEmbeddings):  # type: ignore[misc]
    """Thin LangChain-compatible wrapper over a SentenceTransformer bge model."""

    def __init__(self, model_name: str):
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.model = SentenceTransformer(model_name, device="cpu")
        dim_fn = getattr(self.model, "get_embedding_dimension", None) or self.model.get_sentence_embedding_dimension
        self.dimension = int(dim_fn())

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        vectors = self.model.encode(
            list(texts), batch_size=32, normalize_embeddings=True, show_progress_bar=False
        )
        return vectors.tolist()

    def embed_query(self, text: str) -> List[float]:
        prefix = BGE_QUERY_INSTRUCTION if "bge" in self.model_name.lower() else ""
        vector = self.model.encode(prefix + text, normalize_embeddings=True, show_progress_bar=False)
        return vector.tolist()


_model_lock = threading.Lock()


@lru_cache(maxsize=1)
def _embedder_cached(model_name: str) -> BGEEmbeddings:
    logger.info("Loading embedding model %s ...", model_name)
    return BGEEmbeddings(model_name)


def get_embedder() -> BGEEmbeddings:
    with _model_lock:
        return _embedder_cached(get_settings().embedding_model)


@lru_cache(maxsize=1)
def _reranker_cached(model_name: str):
    from sentence_transformers import CrossEncoder

    logger.info("Loading cross-encoder reranker %s ...", model_name)
    return CrossEncoder(model_name, device="cpu", max_length=512)


def get_reranker():
    with _model_lock:
        return _reranker_cached(get_settings().reranker_model)


# ---------------------------------------------------------------------------
# Qdrant client (embedded local mode by default; server mode if QDRANT_URL set)
# ---------------------------------------------------------------------------

_qdrant_client = None
_qdrant_lock = threading.Lock()


class VectorStoreLockedError(RuntimeError):
    """The embedded Qdrant folder is locked by another process."""


def qdrant_is_remote() -> bool:
    """True when QDRANT_URL points at a Qdrant server (e.g. a free Qdrant Cloud cluster) shared by every replica."""
    return bool(get_settings().qdrant_url)


def qdrant_describe() -> str:
    """Where the vectors live, without the API key: 'Qdrant Cloud (host)', 'Qdrant server (host)' or the local path."""
    s = get_settings()
    if not s.qdrant_url:
        return f"embedded Qdrant ({s.qdrant_path.name}/ on this server's disk)"
    from urllib.parse import urlparse

    host = urlparse(s.qdrant_url if "://" in s.qdrant_url else f"https://{s.qdrant_url}").hostname or s.qdrant_url
    return f"{'Qdrant Cloud' if host.endswith('cloud.qdrant.io') else 'Qdrant server'} ({host})"


def get_qdrant_client():
    """Process-wide Qdrant client.

    Remote mode (`QDRANT_URL` + `QDRANT_API_KEY`, e.g. a free Qdrant Cloud cluster): every app replica shares the
    same vectors, and they survive restarts. Local mode (`QDRANT_PATH`, the default) holds a file lock, so exactly
    one client per process is created and shared between the indexer and the retriever.
    """
    global _qdrant_client
    with _qdrant_lock:
        if _qdrant_client is None:
            from qdrant_client import QdrantClient

            s = get_settings()
            if s.qdrant_url:
                logger.info("Connecting to %s", qdrant_describe())
                _qdrant_client = QdrantClient(url=s.qdrant_url, api_key=s.qdrant_api_key or None,
                                              timeout=int(os.getenv("QDRANT_TIMEOUT", "30")), prefer_grpc=False)
            else:
                s.qdrant_path.mkdir(parents=True, exist_ok=True)
                logger.info("Opening embedded Qdrant at %s", s.qdrant_path)
                try:
                    _qdrant_client = QdrantClient(path=str(s.qdrant_path))
                except RuntimeError as exc:
                    if "already accessed" in str(exc):
                        raise VectorStoreLockedError(
                            f"The embedded vector store at {s.qdrant_path} is open in another process "
                            "(for example the FastAPI service or a second Streamlit app). Stop that process, "
                            "or run a Qdrant server and set QDRANT_URL so several processes can share it."
                        ) from exc
                    raise
        return _qdrant_client


def reset_qdrant_client() -> None:
    """Close and forget the process-wide client (tests, or after changing QDRANT_URL)."""
    global _qdrant_client
    with _qdrant_lock:
        if _qdrant_client is not None:
            try:
                _qdrant_client.close()
            except Exception:  # noqa: BLE001 - closing is best effort
                pass
        _qdrant_client = None
