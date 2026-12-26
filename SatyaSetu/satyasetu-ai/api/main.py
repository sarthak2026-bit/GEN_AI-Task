"""SatyaSetu AI API - FastAPI service.

Run:  uvicorn api.main:app --host 0.0.0.0 --port 8000
Docs: http://localhost:8000/docs
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402
from fastapi.concurrency import run_in_threadpool  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.config import APP_NAME, APP_TAGLINE, APP_VERSION, get_settings, llm_status  # noqa: E402
from src.graph import run_query  # noqa: E402
from src.ingestion.indexer import index_directory, index_files, index_stats, reset_index  # noqa: E402

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB per file

app = FastAPI(
    title=f"{APP_NAME} API",
    description=f"{APP_TAGLINE} Self-correcting multi-agent enterprise RAG (LangGraph + Hybrid Search).",
    version=APP_VERSION,
)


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
    general_reason: str = ""   # why General AI answered: kb_gap | kb_unverified | web_unavailable | web_unverified
    latency_ms: int
    trace: Optional[List[Dict[str, Any]]] = None
    documents: Optional[List[Dict[str, Any]]] = None


@app.get("/health")
def health() -> Dict[str, Any]:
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


@app.post("/ingest")
async def ingest(
    files: Optional[List[UploadFile]] = File(None, description="PDF files to index (omit to index data/raw_pdfs)"),
    reset: bool = Form(False, description="Wipe the index before ingesting"),
) -> Dict[str, Any]:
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


@app.post("/ask", response_model=AskResponse)
async def ask(request: AskRequest) -> AskResponse:
    status = llm_status()
    if not (status["groq_ready"] or status["gemini_ready"]):
        raise HTTPException(
            status_code=503,
            detail="No LLM API key configured. Set GROQ_API_KEY (or GOOGLE_API_KEY) in .env and restart.",
        )
    result = await run_in_threadpool(
        lambda: run_query(
            request.question,
            mode=request.mode,
            chat_history=[t.model_dump() for t in request.history],
            space_instructions=request.space_instructions,
            source_filter=request.sources or None,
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
        trace=result["trace"] if request.include_trace else None,
        documents=result["documents"] if request.include_documents else None,
    )


@app.get("/")
def root() -> Dict[str, str]:
    return {"app": APP_NAME, "tagline": APP_TAGLINE, "docs": "/docs", "health": "/health"}
