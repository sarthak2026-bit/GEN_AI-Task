"""SatyaSetu AI API - FastAPI service.

Run:  uvicorn api.main:app --host 0.0.0.0 --port 8000
Docs: http://localhost:8000/docs

Ready for a separate (static) frontend, e.g. on Cloudflare Pages (docs/SCALING_10K_FREE.md):
  * GET /healthz: cheap liveness + readiness (status, version, uptime). No secrets, no index or model load.
  * CORS from CORS_ORIGINS (comma-separated origins). Unset = no cross-origin access. Never credentials.
  * Every response carries X-Request-Id (the caller's, if it is a safe token, else a new one) and
    X-Response-Time-Ms.
  * POST /ask: per-client fair use (API_RATE_LIMIT_PER_MINUTE) and the shared daily quota governor
    (src/quota_governor.py), like the Streamlit app. Refusals are 429 with Retry-After. A caller with the admin
    key (X-API-Key = API_ADMIN_KEY) is unlimited.
  * POST /ingest (writes and can wipe the shared index): needs X-API-Key = API_ADMIN_KEY; without that setting
    it is accepted only from this machine (loopback).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import APIRouter, FastAPI, File, Form, HTTPException, Request, UploadFile  # noqa: E402
from fastapi.concurrency import run_in_threadpool  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.config import APP_NAME, APP_TAGLINE, APP_VERSION, get_settings, llm_status  # noqa: E402
from src.graph import run_query  # noqa: E402
from src.ingestion.indexer import index_directory, index_files, index_stats, reset_index  # noqa: E402

log = logging.getLogger("satyasetu.api")

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB per file
STARTED_AT = time.time()
REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")
LOOPBACK = {"127.0.0.1", "::1", "localhost"}


# --- Settings read per request (so tests and a restart-free env change both work) --------------------------------
def cors_origins() -> List[str]:
    """CORS_ORIGINS: comma-separated origins (https://app.example.com,https://satyasetu.pages.dev); "*" = any
    origin (still without credentials). Unset or empty = no cross-origin access."""
    raw = os.getenv("CORS_ORIGINS", "")
    return [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def admin_key() -> str:
    return os.getenv("API_ADMIN_KEY", "").strip()


def has_admin_key(request: Request) -> bool:
    expected = admin_key()
    given = request.headers.get("x-api-key", "")
    return bool(expected) and hmac.compare_digest(given.encode("utf-8"), expected.encode("utf-8"))


def client_ip(request: Request) -> str:
    """The caller's address. Behind a trusted proxy or CDN (API_TRUST_PROXY=1) the first X-Forwarded-For hop,
    else the socket peer (an untrusted X-Forwarded-For header is ignored: anyone can send one)."""
    if os.getenv("API_TRUST_PROXY", "").strip() == "1":
        forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def client_id(request: Request) -> str:
    """A stable, non-reversible id for rate limits and the daily quota: never the raw IP address."""
    return "api-" + hashlib.sha256(client_ip(request).encode("utf-8")).hexdigest()[:16]


# --- Models -------------------------------------------------------------------------------------------------------
class Turn(BaseModel):
    question: str = Field(..., max_length=2000)
    answer: str = Field("", max_length=8000)


class AskRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, examples=["How many days of earned leave do I get?"])
    mode: Literal["quick", "pro", "deep"] = Field(
        "quick", description="quick = single search; pro = planned multi-query search; deep = multi-query + web research report"
    )
    history: List[Turn] = Field(default_factory=list, max_length=20,
                                description="Earlier turns of this thread, oldest first (used for follow-up questions)")
    space_instructions: str = Field("", max_length=2000, description="Custom instructions of the Space this thread belongs to")
    sources: Optional[List[str]] = Field(None, description="Restrict retrieval to these indexed file names")
    use_kb: bool = Field(True, description="Knowledge base on (the shared documents; the API has no personal "
                                           "Knowledge Bases). With use_web false: strict Knowledge Base only (no web "
                                           "call, no General AI; an honest 'not found' reply when the documents "
                                           "don't cover it)")
    use_web: bool = Field(True, description="Web search on. False = no DuckDuckGo call")
    include_trace: bool = Field(True, description="Include the agent reasoning trace in the response")
    include_documents: bool = Field(False, description="Include the verified evidence chunks in the response")


class AskResponse(BaseModel):
    question: str
    standalone_question: str
    mode: str
    answer: str
    citations: List[Dict[str, Any]]
    related_questions: List[str]
    sub_queries: List[str]
    route: str
    rewritten_question: str
    retry_count: int
    is_grounded: bool
    web_searched: bool
    answer_type: str = ""      # verified (knowledge base) | web (web search) | general (General AI)
                               #   | kb_miss (Knowledge Base only, not found in the documents)
    general_reason: str = ""   # why General AI answered: kb_gap | kb_unverified | web_unavailable | web_unverified
    latency_ms: int
    trace: Optional[List[Dict[str, Any]]] = None
    documents: Optional[List[Dict[str, Any]]] = None


router = APIRouter()


# --- Health -------------------------------------------------------------------------------------------------------
@router.get("/healthz")
def healthz() -> Dict[str, Any]:
    """Liveness + readiness for load balancers, keep-alive pings and a static frontend. Cheap: no model, index or
    network call, and no secret (only whether a provider key is set, never the key)."""
    status = llm_status()
    llm_ready = bool(status["groq_ready"] or status["gemini_ready"])
    index_ready = get_settings().bm25_path.exists()
    return {
        "status": "ok",
        "app": APP_NAME,
        "version": APP_VERSION,
        "uptime_s": int(time.time() - STARTED_AT),
        "ready": llm_ready,
        "checks": {"llm_configured": llm_ready, "index_present": index_ready},
    }


@router.get("/health")
def health() -> Dict[str, Any]:
    """Detailed health (loads the shared index stats)."""
    stats = index_stats()
    status = llm_status()
    return {
        "status": "ok",
        "app": APP_NAME,
        "tagline": APP_TAGLINE,
        "version": APP_VERSION,
        "llm": status,
        "llm_ready": status["groq_ready"] or status["gemini_ready"],
        "index": stats,
    }


# --- Ingest (admin) -----------------------------------------------------------------------------------------------
def require_admin(request: Request) -> None:
    if admin_key():
        if not has_admin_key(request):
            raise HTTPException(status_code=401, detail="This endpoint needs the X-API-Key header (API_ADMIN_KEY).")
        return
    if client_ip(request) not in LOOPBACK:
        raise HTTPException(status_code=403, detail="Indexing is only allowed from this machine. Set API_ADMIN_KEY "
                                                    "and send it as X-API-Key to allow it remotely.")


@router.post("/ingest")
async def ingest(
    request: Request,
    files: Optional[List[UploadFile]] = File(None, description="PDF files to index (omit to index data/raw_pdfs)"),
    reset: bool = Form(False, description="Wipe the index before ingesting"),
) -> Dict[str, Any]:
    require_admin(request)
    settings = get_settings()
    saved: List[Path] = []
    for upload in files or []:
        name = Path(upload.filename or "").name  # strip any client-supplied directories
        if not name.lower().endswith(".pdf"):
            raise HTTPException(status_code=400, detail=f"Only PDF files are supported (got '{name}').")
        data = await upload.read()
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"'{name}' exceeds the 50 MB limit.")
        if not data.startswith(b"%PDF"):
            raise HTTPException(status_code=400, detail=f"'{name}' is not a valid PDF file.")
        settings.raw_pdf_dir.mkdir(parents=True, exist_ok=True)
        target = settings.raw_pdf_dir / name
        target.write_bytes(data)
        saved.append(target)

    if reset:
        await run_in_threadpool(reset_index)
    summary = await run_in_threadpool(index_files, saved) if saved else await run_in_threadpool(index_directory)
    if not summary["chunks"]:
        raise HTTPException(status_code=422, detail="No extractable text found. Are the PDFs scanned images?")
    return {"status": "indexed", **summary, "index": index_stats()}


# --- Ask ----------------------------------------------------------------------------------------------------------
def admit_question(request: Request) -> None:
    """Fair use before the pipeline spends any model quota: the per-client per-minute limit, then the shared daily
    pool (GREEN / AMBER / RED, guest allowance). Raises 429 with Retry-After. AMBER turns on conservation (lighter
    models) for this request; the admin key skips both limits (still counted in the pool)."""
    from src import quota_governor as qg
    from src.cache import redis_layer
    from src.config import set_request_policy

    who = client_id(request)
    set_request_policy(user_keys=None, conserve=False)
    if has_admin_key(request):
        qg.admit(who, qg.ROLE_ADMIN)
        return
    allowed, retry_after = redis_layer.hit(f"api:{who}", _int_env("API_RATE_LIMIT_PER_MINUTE", 10), 60)
    if not allowed:
        raise HTTPException(status_code=429, detail=f"Too many questions. Wait about {retry_after} seconds.",
                            headers={"Retry-After": str(int(retry_after))})
    decision = qg.admit(who, qg.ROLE_GUEST)
    if not decision.allowed:
        raise HTTPException(status_code=429, detail=decision.message,
                            headers={"Retry-After": str(int(decision.resets_in))})
    set_request_policy(user_keys=None, conserve=decision.conserve)


@router.post("/ask", response_model=AskResponse)
async def ask(request: Request, body: AskRequest) -> AskResponse:
    status = llm_status()
    if not (status["groq_ready"] or status["gemini_ready"]):
        raise HTTPException(
            status_code=503,
            detail="No LLM API key configured. Set GROQ_API_KEY (or GOOGLE_API_KEY) in .env and restart.",
        )
    admit_question(request)
    result = await run_in_threadpool(  # copies the context: this request's conservation reaches the pipeline
        lambda: run_query(
            body.question,
            mode=body.mode,
            chat_history=[t.model_dump() for t in body.history],
            space_instructions=body.space_instructions,
            source_filter=body.sources or None,
            use_kb=body.use_kb,
            use_web=body.use_web,
        )
    )
    return AskResponse(
        question=result["question"],
        standalone_question=result["standalone_question"],
        mode=result["mode"],
        answer=result["answer"],
        citations=result["citations"],
        related_questions=result["related_questions"],
        sub_queries=result["sub_queries"],
        route=result["route"],
        rewritten_question=result["rewritten_question"],
        retry_count=result["retry_count"],
        is_grounded=result["is_grounded"],
        web_searched=result["web_searched"],
        answer_type=result.get("answer_type", ""),
        general_reason=result.get("general_reason", ""),
        latency_ms=result["latency_ms"],
        trace=result["trace"] if body.include_trace else None,
        documents=result["documents"] if body.include_documents else None,
    )


@router.get("/")
def root() -> Dict[str, str]:
    return {"app": APP_NAME, "tagline": APP_TAGLINE, "docs": "/docs", "health": "/health", "healthz": "/healthz"}


# --- App ----------------------------------------------------------------------------------------------------------
def create_app() -> FastAPI:
    """Build the API. CORS is read from CORS_ORIGINS here (once per app)."""
    api = FastAPI(
        title=f"{APP_NAME} API",
        description=f"{APP_TAGLINE} Self-correcting multi-agent enterprise RAG (LangGraph + Hybrid Search).",
        version=APP_VERSION,
    )

    @api.middleware("http")
    async def request_id_and_timing(request: Request, call_next):
        given = request.headers.get("x-request-id", "")
        request_id = given if REQUEST_ID_RE.match(given) else uuid.uuid4().hex
        start = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - start) * 1000
        response.headers["X-Request-Id"] = request_id
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
        response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
        return response

    origins = cors_origins()
    if origins:  # added last = outermost: preflight answers and error responses get CORS headers too
        api.add_middleware(
            CORSMiddleware,
            allow_origins=["*"] if "*" in origins else origins,
            allow_credentials=False,  # the API uses no cookies; never "*" with credentials
            allow_methods=["GET", "POST", "OPTIONS"],
            allow_headers=["Content-Type", "X-Request-Id", "X-API-Key"],
            expose_headers=["X-Request-Id", "X-Response-Time-Ms", "Retry-After"],
            max_age=600,
        )
    if not admin_key():
        log.info("API_ADMIN_KEY is not set: /ingest accepts requests from this machine only.")
    api.include_router(router)
    return api


app = create_app()
