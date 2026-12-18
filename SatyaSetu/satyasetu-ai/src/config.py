"""SatyaSetu AI - central configuration.

Loads settings from `.env` (or the process environment / Streamlit secrets),
and exposes lazily-built singletons for the LLM, embedding model, reranker and
Qdrant client so heavy models are loaded only once per process.
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator, List, Optional

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env", override=False)

APP_NAME = "SatyaSetu AI"
APP_SLUG = "satyasetu-ai"
APP_TAGLINE = "Bridging Enterprise Knowledge with Zero-Hallucination Truth."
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


@lru_cache(maxsize=16)
def _build_groq(model: str, api_key: str, temperature: float):
    from langchain_groq import ChatGroq

    return ChatGroq(model=model, api_key=api_key, temperature=temperature, max_retries=3, timeout=60)


@lru_cache(maxsize=16)
def _build_gemini(model: str, api_key: str, temperature: float):
    from langchain_google_genai import ChatGoogleGenerativeAI

    return ChatGoogleGenerativeAI(
        model=model, google_api_key=api_key, temperature=temperature, max_retries=3, timeout=60
    )


def llm_status() -> dict:
    """Human-readable summary of which providers are usable."""
    s = get_settings()
    return {
        "provider": s.llm_provider,
        "groq_ready": bool(s.groq_api_key),
        "gemini_ready": bool(s.google_api_key),
        "groq_model": s.groq_model,
        "gemini_model": s.gemini_model,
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
    {"id": "gemini-3.5-flash", "provider": "gemini", "label": "Gemini 3.5 Flash", "note": "Long context (Google)"},
    {"id": "gemini-3.5-flash-lite", "provider": "gemini", "label": "Gemini 3.5 Flash-Lite", "note": "Fast, generous free quota (Google)"},
]

_MODEL_OVERRIDE: ContextVar[Optional[str]] = ContextVar("satyasetu_model_override", default=None)
_USAGE_METER: ContextVar[Optional[dict]] = ContextVar("satyasetu_usage_meter", default=None)


def model_info(model_id: Optional[str]) -> dict:
    return next((m for m in MODEL_CATALOG if m["id"] == model_id), MODEL_CATALOG[0])


_live_groq: dict = {"at": 0.0, "ids": None}


def _groq_live_ids(api_key: str) -> Optional[set]:
    """Model ids the Groq account can use right now (cached 1 hour; None if the check fails)."""
    import time

    if _live_groq["ids"] is not None and time.time() - _live_groq["at"] < 3600:
        return _live_groq["ids"]
    try:
        from groq import Groq

        ids = {m.id for m in Groq(api_key=api_key, timeout=10).models.list().data}
    except Exception as exc:  # offline or API change: show the whole catalog
        logger.info("Could not list Groq models: %s", exc)
        return None
    _live_groq.update(at=time.time(), ids=ids)
    return ids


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


def get_llm(temperature: float = 0.0, model_override: Optional[str] = None, fast: bool = False):
    """Return the configured chat model.

    `LLM_PROVIDER=groq` (default) uses Groq and, if a Google key is present,
    falls back to Gemini automatically on errors (rate limits, outages).
    `LLM_PROVIDER=gemini` does the reverse. A model picked with `use_model()`
    becomes the primary, with the other provider still as the fallback.
    `fast=True` (helper agents) uses FAST_MODEL on Groq unless the user picked a model.
    """
    s = get_settings()
    chosen = model_override or _MODEL_OVERRIDE.get()
    chosen_provider = model_info(chosen)["provider"] if chosen else None
    default_groq = s.fast_model if fast and s.fast_model else s.groq_model
    groq_model = chosen if chosen_provider == "groq" else default_groq
    gemini_model = chosen if chosen_provider == "gemini" else s.gemini_model
    builders = []
    if s.groq_api_key:
        builders.append(("groq", lambda: _build_groq(groq_model, s.groq_api_key, temperature)))
    if s.google_api_key:
        builders.append(("gemini", lambda: _build_gemini(gemini_model, s.google_api_key, temperature)))

    if not builders:
        raise LLMConfigError(
            "No LLM API key configured. Add GROQ_API_KEY (free at https://console.groq.com/keys) "
            "or GOOGLE_API_KEY (free at https://aistudio.google.com/apikey) to your .env file."
        )

    preferred = chosen_provider if chosen_provider in ("groq", "gemini") else s.llm_provider
    if preferred == "gemini":
        builders.sort(key=lambda b: 0 if b[0] == "gemini" else 1)
    else:
        builders.sort(key=lambda b: 0 if b[0] == "groq" else 1)

    primary = builders[0][1]()
    fallbacks = [b[1]() for b in builders[1:]]
    return primary.with_fallbacks(fallbacks) if fallbacks else primary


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
