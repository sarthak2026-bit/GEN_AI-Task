"""LangGraph nodes for SatyaSetu AI.

Every node:
  * returns a partial state update (LangGraph merges it),
  * appends one or more entries to `trace` (append-only via operator.add),
  * never raises: LLM / network failures degrade gracefully and are logged in the trace.

Answer-engine behaviour:
  * Thread memory  - `contextualize` rewrites follow-ups into standalone questions.
  * 3-tier routing - Tier 1 `vectorstore` (strict, cited, verified answers from the organisation's documents),
                     Tier 2 `web_search` (live web, cited), Tier 3 `direct_answer` (General AI: general knowledge,
                     coding, writing, career, chat). No dead ends: when the documents don't cover a question, the
                     web is unavailable, or an answer cannot be verified, the General AI writer answers with an
                     honest one-line notice and the answer is labelled "General AI", never "Verified grounded".
  * Search modes   - quick (single hybrid search), pro (planner -> multi-query search),
                     deep (multi-query search + web augmentation + structured report).
  * Citations      - numbered sources [1], [2] mapped back to documents with trust labels.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from src.agents import prompts as P
from src.agents.state import AgentState
from src.config import (TASK_LONG, TASK_RAG, TASK_TRANSLATE, drain_route_notes, get_llm, get_settings,
                        record_usage)
from src.ingestion.indexer import owner_scope
from src.retrieval.hybrid_retriever import get_retriever

logger = logging.getLogger("satyasetu.agents")

MAX_CHUNK_CHARS_FOR_GRADER = 1200
EVIDENCE_PER_MODE = {"quick": None, "pro": 6, "deep": 8}  # None -> settings.rerank_top_k
SUB_QUERIES_PER_MODE = {"pro": (2, 3), "deep": (3, 5)}

ROUTES = ("vectorstore", "web_search", "direct_answer")
ROUTE_ALIASES = {"general_ai": "direct_answer", "general": "direct_answer", "direct": "direct_answer",
                 "web": "web_search", "kb": "vectorstore", "knowledge_base": "vectorstore"}
GENERAL_NOTES = {"kb_gap": P.KB_GAP_NOTE, "kb_unverified": P.KB_UNVERIFIED_NOTE,
                 "web_unavailable": P.WEB_UNAVAILABLE_NOTE, "web_unverified": P.WEB_UNVERIFIED_NOTE}
GENERAL_HISTORY_TURNS = 4
GENERAL_HISTORY_CHARS = 1500

# Keyword router, used only when the LLM router fails or returns nothing usable.
_KB_HINT_RE = re.compile(
    r"\b(?:polic(?:y|ies)|sops?|handbook|leave|payroll|reimburse\w*|appraisal|notice period|code of conduct"
    r"|compliance|kyc|aml|incident report\w*|access control|data retention|benefits?|employees?|hr"
    r"|our (?:company|organi[sz]ation|team|rules?|process)|my (?:company|organi[sz]ation|employer)"
    r"|company'?s|internal|uploaded|attached|this (?:pdf|document|file|resume|cv)|the (?:pdf|document|resume)"
    r"|resume|contract)\b",
    re.IGNORECASE,
)
_LIVE_HINT_RE = re.compile(
    r"\b(?:today|tonight|yesterday|tomorrow|latest|current(?:ly)?|right now|news|headlines?|this (?:week|month|year)"
    r"|live|score|weather|stock price|share price|price of|exchange rate|election results?|recent(?:ly)?|breaking"
    r"|trending|aaj|abhi|20[2-9]\d)\b",
    re.IGNORECASE,
)
# Indian scripts (Devanagari .. Malayalam) or an explicit translation request -> the translation chain.
_REGIONAL_RE = re.compile(r"[ऀ-ൿ]|\btranslat\w*\b|\banuvad\b|\b(?:in|into|mein|me) (?:hindi|bengali|bangla"
                          r"|marathi|tamil|telugu|kannada|malayalam|gujarati|punjabi|odia|bhojpuri|maithili)\b",
                          re.IGNORECASE)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _trace(node: str, message: str, started: Optional[float] = None, **details: Any) -> Dict[str, Any]:
    routing = drain_route_notes()  # which model answered this step's LLM calls, and any fallback
    if routing:
        details["model_routing"] = routing
    entry: Dict[str, Any] = {"node": node, "message": message, "details": details}
    if started is not None:
        entry["elapsed_ms"] = int((time.perf_counter() - started) * 1000)
    logger.info("[%s] %s", node, message)
    return entry


def _message_text(response: Any) -> str:
    content = getattr(response, "content", response)
    if isinstance(content, list):  # Gemini can return content parts
        content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
    return str(content or "")


def parse_json_response(text: str) -> Optional[Dict[str, Any]]:
    """Robustly extract the first JSON object from an LLM response."""
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        value = json.loads(cleaned)
        return value if isinstance(value, dict) else None
    except json.JSONDecodeError:
        pass
    # Scan for the first balanced {...} block (string-aware).
    start = cleaned.find("{")
    while start != -1:
        depth, in_str, escape = 0, False, False
        for i in range(start, len(cleaned)):
            ch = cleaned[i]
            if in_str:
                if escape:
                    escape = False
                elif ch == "\\":
                    escape = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = cleaned[start : i + 1]
                    for strict in (True, False):  # tolerate raw newlines inside strings
                        try:
                            value = json.loads(candidate, strict=strict)
                            if isinstance(value, dict):
                                return value
                        except json.JSONDecodeError:
                            pass
                    break
        start = cleaned.find("{", start + 1)
    return None


def call_llm_json(system: str, user: str, temperature: float = 0.0, fast: bool = False,
                  task: Optional[str] = None) -> tuple[Optional[Dict[str, Any]], str]:
    """Invoke the LLM and parse JSON. Returns (parsed_or_None, raw_text). Retries once on bad JSON.

    `fast=True` is for helper agents (routing, grading, planning, memory, follow-ups): they run on the
    fast/control chain so the main model's free-tier quota is kept for writing and verifying answers.
    `task` picks another routing chain explicitly (see src.config.TASKS).
    """
    llm = get_llm(temperature=temperature, fast=fast, task=task)
    messages = [SystemMessage(content=system), HumanMessage(content=user)]
    raw = ""
    for attempt in range(2):
        response = llm.invoke(messages)
        record_usage(response)
        raw = _message_text(response)
        parsed = parse_json_response(raw)
        if parsed is not None:
            return parsed, raw
        logger.warning("Non-JSON LLM output (attempt %d): %s", attempt + 1, raw[:200])
        messages = messages + [HumanMessage(content="Your previous reply was not valid JSON. " + P.JSON_RULES)]
    return None, raw


def _yes(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text.startswith(("yes", "true", "relevant", "grounded")):
        return True
    if text.startswith(("no", "false", "irrelevant", "not")):
        return False
    return None


def _question(state: AgentState) -> str:
    """The question the agents work on: the standalone form when thread memory rewrote it."""
    return state.get("standalone_question") or state["question"]


def heuristic_route(question: str, has_documents: bool = False) -> str:
    """Keyword fallback for the router (used only when the LLM router fails): organisation documents ->
    vectorstore, live / current facts -> web_search, everything else -> direct_answer (General AI)."""
    if _KB_HINT_RE.search(question or ""):
        return "vectorstore"
    if _LIVE_HINT_RE.search(question or ""):
        return "web_search"
    if has_documents and re.search(r"\b(?:this|these|it|summari[sz]e|document|file|pdf)\b", question or "", re.I):
        return "vectorstore"
    return "direct_answer"


def general_task(question: str, mode: str = "quick") -> str:
    """Routing task for a General AI answer: Deep Research -> long-context chain (gemini-helium first),
    translation / Indian-script messages -> translation chain (gemini-3.5-flash-lite first), everything else ->
    the standard chain (gpt-oss-120b first), which moves coding and long input to gemini-helium by itself."""
    if mode == "deep":
        return TASK_LONG
    if _REGIONAL_RE.search(question or ""):
        return TASK_TRANSLATE
    return TASK_RAG


def trust_label(meta: Dict[str, Any]) -> str:
    """Source trust label: internal documents first, then government / academic / general web."""
    if meta.get("type") != "web":
        return "Internal document"
    domain = str(meta.get("domain", "")).lower()
    if re.search(r"(\.gov(\.[a-z]{2})?|\.gov\.in|\.nic\.in|\.mil|rbi\.org\.in|sebi\.gov\.in|europa\.eu)$", domain):
        return "Government"
    if re.search(r"(\.edu|\.ac\.[a-z]{2}|\.edu\.[a-z]{2})$", domain):
        return "Academic"
    return "Web"


def source_title(doc: Dict[str, Any]) -> str:
    meta = doc.get("metadata", {})
    if meta.get("type") == "web":
        return meta.get("title") or meta.get("domain") or "Web result"
    return f"{meta.get('source', 'unknown')}, Page {meta.get('page', '?')}"


def citation_tag(doc: Dict[str, Any]) -> str:
    """Human-readable tag used in traces (not in answers)."""
    meta = doc.get("metadata", {})
    if meta.get("type") == "web":
        return f"Web: {meta.get('domain', 'web')}"
    return f"{meta.get('source', 'unknown')} p.{meta.get('page', '?')}"


def format_context(documents: List[Dict[str, Any]]) -> str:
    blocks = []
    for n, doc in enumerate(documents, start=1):
        meta = doc.get("metadata", {})
        if meta.get("type") == "web":
            header = f"[{n}] Web ({trust_label(meta)}): {meta.get('title', '')} - {meta.get('url', '')}"
        else:
            header = f"[{n}] {meta.get('source', 'unknown')}, Page {meta.get('page', '?')} (internal document)"
        blocks.append(f"{header}\n{doc['content']}")
    return "\n\n---\n\n".join(blocks)


_CITE_GROUP_RE = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")


def cited_numbers(answer: str) -> List[int]:
    """Source numbers cited in the answer, in order of first appearance ([1], [2][3], [1, 4])."""
    seen: List[int] = []
    for group in _CITE_GROUP_RE.finditer(answer or ""):
        for part in re.split(r"[,;]", group.group(1)):
            n = int(part.strip())
            if n not in seen:
                seen.append(n)
    return seen


def extract_citations(answer: str, documents: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Map [n] markers back to the numbered evidence list."""
    citations: List[Dict[str, Any]] = []
    for n in sorted(cited_numbers(answer)):
        if not 1 <= n <= len(documents):
            continue
        doc = documents[n - 1]
        meta = doc.get("metadata", {})
        is_web = meta.get("type") == "web"
        citations.append(
            {
                "index": n,
                "type": "web" if is_web else "document",
                "source": (meta.get("title") or meta.get("domain")) if is_web else meta.get("source"),
                "page": None if is_web else meta.get("page"),
                "url": meta.get("url") if is_web else None,
                "trust": trust_label(meta),
                "snippet": doc["content"][:300],
            }
        )
    return citations


# DuckDuckGo can take 10+ seconds when it throttles. Searches run on this small pool and the caller waits at most
# WEB_TIMEOUT_S: on a timeout the search counts as failed, and every caller already turns a failed / empty search
# into the honest "web search unavailable" General AI answer, so a slow web never blocks the chat. (A timed-out
# search finishes in the background and its result is dropped.)
WEB_TIMEOUT_S = 3.5
_WEB_POOL = None


def _web_pool():
    global _WEB_POOL
    if _WEB_POOL is None:
        from concurrent.futures import ThreadPoolExecutor

        _WEB_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="web-search")
    return _WEB_POOL


def _ddg_hits(query: str, max_results: int) -> List[Dict[str, Any]]:
    try:
        from ddgs import DDGS  # new package name
    except ImportError:
        from duckduckgo_search import DDGS  # classic package name
    with DDGS(timeout=int(WEB_TIMEOUT_S) + 1) as ddgs:
        return list(ddgs.text(query, max_results=max_results) or [])


def _web_documents(query: str, start_index: int = 0, timeout: Optional[float] = None) -> List[Dict[str, Any]]:
    from src import e2e_fake

    if e2e_fake.enabled():  # the offline E2E suite: no DuckDuckGo call (the web counts as unavailable)
        return []
    from concurrent.futures import TimeoutError as FutureTimeout

    future = _web_pool().submit(_ddg_hits, query, get_settings().web_search_results)
    try:
        hits = future.result(timeout=WEB_TIMEOUT_S if timeout is None else timeout)
    except FutureTimeout as exc:
        future.cancel()
        raise TimeoutError(f"web search took longer than {WEB_TIMEOUT_S if timeout is None else timeout:.1f}s") from exc
    docs: List[Dict[str, Any]] = []
    for i, hit in enumerate(hits):
        url = hit.get("href") or hit.get("url") or ""
        body = (hit.get("body") or hit.get("snippet") or "").strip()
        if not body:
            continue
        domain = urlparse(url).netloc.replace("www.", "") or "web"
        docs.append(
            {
                "id": f"web-{start_index + i}",
                "content": body,
                "metadata": {"type": "web", "source": domain, "domain": domain, "url": url,
                             "title": hit.get("title", ""), "page": None},
                "scores": {},
            }
        )
    return docs


# ---------------------------------------------------------------------------
# Nodes
# ---------------------------------------------------------------------------

def contextualize(state: AgentState) -> Dict[str, Any]:
    """Thread memory: turn a follow-up into a standalone question."""
    t0 = time.perf_counter()
    history = state.get("chat_history") or []
    question = state["question"]
    lines = []
    for turn in history[-4:]:
        lines.append(f"User: {turn.get('question', '')}")
        lines.append(f"Assistant: {str(turn.get('answer', ''))[:600]}")
    try:
        parsed, _ = call_llm_json(P.CONTEXTUALIZE_SYSTEM, P.CONTEXTUALIZE_USER.format(history="\n".join(lines), question=question), fast=True)
        standalone = str((parsed or {}).get("standalone_question", "")).strip() or question
        reasoning = (parsed or {}).get("reasoning", "")
    except Exception as exc:
        standalone, reasoning = question, f"Memory agent error ({exc.__class__.__name__}); using the question as typed."
    changed = standalone != question
    msg = f"Resolved follow-up -> {standalone!r}" if changed else "Question already stands alone"
    return {
        "standalone_question": standalone,
        "rewritten_question": standalone,
        "trace": [_trace("contextualize", msg, t0, standalone_question=standalone, turns=len(history), reasoning=reasoning)],
    }


def kb_enabled(state: AgentState) -> bool:
    return state.get("use_kb", True) is not False


def web_enabled(state: AgentState) -> bool:
    return state.get("use_web", True) is not False


def kb_only(state: AgentState) -> bool:
    """Strict "Knowledge Base only": KB on, web off. No web call and no General AI answer."""
    return kb_enabled(state) and not web_enabled(state)


def forced_route(state: AgentState) -> Optional[str]:
    """The route the user's toggles leave no choice about (None = both on, or web only: the router decides)."""
    if kb_only(state):
        return "vectorstore"
    if not kb_enabled(state) and not web_enabled(state):
        return "direct_answer"
    return None


def route_question(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    question = _question(state)
    has_documents = bool(state.get("source_filter"))
    forced = forced_route(state)
    if forced:  # no router call: the toggles decide
        why = ("Knowledge base only (web search off): searching your documents only" if forced == "vectorstore"
               else "Knowledge base and web search both off: answering with General AI")
        return {
            "route": forced,
            "rewritten_question": question,
            "trace": [_trace("router", f"Routed to '{forced}'", t0, reasoning=why, mode=state.get("mode", "quick"),
                             use_kb=kb_enabled(state), use_web=web_enabled(state))],
        }
    try:
        parsed, raw = call_llm_json(
            P.ROUTER_SYSTEM, P.ROUTER_USER.format(question=question, attached="yes" if has_documents else "no"),
            fast=True)
        route = str((parsed or {}).get("datasource", "")).strip().lower().replace(" ", "_")
        route = ROUTE_ALIASES.get(route, route)
        reasoning = (parsed or {}).get("reasoning", "")
        if route not in ROUTES:
            route = heuristic_route(question, has_documents)
            reasoning = f"Unparseable router output; keyword router picked '{route}'. Raw: {raw[:120]}"
    except Exception as exc:
        route = heuristic_route(question, has_documents)
        reasoning = f"Router error ({exc.__class__.__name__}: {exc}); keyword router picked '{route}'."
    if route == "vectorstore" and not kb_enabled(state):  # web only: the knowledge base is off
        route = "web_search"
        reasoning = f"{reasoning} Knowledge base is off, so searching the web instead.".strip()
    return {
        "route": route,
        "rewritten_question": question,
        "trace": [_trace("router", f"Routed to '{route}'", t0, reasoning=reasoning, mode=state.get("mode", "quick"))],
    }


def plan_research(state: AgentState) -> Dict[str, Any]:
    """Pro / Deep search: break the question into focused sub-queries."""
    t0 = time.perf_counter()
    question = _question(state)
    lo, hi = SUB_QUERIES_PER_MODE.get(state.get("mode", "pro"), (2, 3))
    try:
        parsed, _ = call_llm_json(P.PLANNER_SYSTEM, P.PLANNER_USER.format(question=question, min_q=lo, max_q=hi), fast=True)
        queries = [str(q).strip() for q in (parsed or {}).get("sub_queries", []) if str(q).strip()][:hi]
        reasoning = (parsed or {}).get("reasoning", "")
    except Exception as exc:
        queries, reasoning = [], f"Planner error ({exc.__class__.__name__}); searching with the question only."
    if question not in queries:
        queries = [question] + queries
    return {
        "sub_queries": queries,
        "trace": [_trace("plan", f"Planned {len(queries)} searches", t0, sub_queries=queries, reasoning=reasoning)],
    }


def retrieve(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    query = state.get("rewritten_question") or _question(state)
    sub_queries = state.get("sub_queries") or []
    sources = state.get("source_filter") or []
    final_k = EVIDENCE_PER_MODE.get(state.get("mode", "quick"))
    if not kb_enabled(state):  # hard block: the Knowledge base toggle is off
        return {"documents": [], "trace": [_trace("retrieve", "Knowledge base is off: no retrieval", t0, query=query)]}
    try:
        # Only the asker's own documents plus the shared ones (no owner = shared only).
        docs = get_retriever().retrieve(query, final_k=final_k, sub_queries=sub_queries, sources=sources,
                                        owners=owner_scope(state.get("kb_owner") or None))
        searches = len(sub_queries) or 1
        msg = f"Hybrid search over {searches} quer{'y' if searches == 1 else 'ies'} -> top-{len(docs)} after cross-encoder rerank"
        details = {
            "query": query,
            "sub_queries": sub_queries,
            "source_filter": sources,
            "chunks": [
                {"tag": citation_tag(d), "rerank": round(d["scores"].get("rerank", 0.0), 3),
                 "rrf": round(d["scores"].get("rrf", 0.0), 4)}
                for d in docs
            ],
        }
    except Exception as exc:
        docs = []
        msg = f"Retrieval failed: {exc.__class__.__name__}: {exc}"
        details = {"query": query}
        logger.exception("Retrieval failed")
    return {"documents": docs, "trace": [_trace("retrieve", msg, t0, **details)]}


def grade_documents(state: AgentState) -> Dict[str, Any]:
    """Grade every retrieved passage for relevance in a single LLM call."""
    t0 = time.perf_counter()
    question = _question(state)
    docs = state.get("documents", [])
    if not docs:
        return {"documents": [], "trace": [_trace("grade_documents", "0/0 passages graded relevant", t0, grades=[])]}
    passages = "\n\n".join(
        f"[{n}] ({citation_tag(d)})\n{d['content'][:MAX_CHUNK_CHARS_FOR_GRADER]}" for n, d in enumerate(docs, start=1)
    )
    verdicts: Dict[int, tuple[Optional[bool], str]] = {}
    try:
        parsed, _ = call_llm_json(P.GRADER_SYSTEM, P.GRADER_USER.format(question=question, passages=passages), fast=True)
        for g in (parsed or {}).get("grades", []) or []:
            try:
                verdicts[int(g.get("id"))] = (_yes(g.get("relevant")), str(g.get("reasoning", "")))
            except (TypeError, ValueError):
                continue
        failure = None if parsed else "Grader output unparseable"
    except Exception as exc:
        failure = f"Grader error ({exc.__class__.__name__})"

    relevant: List[Dict[str, Any]] = []
    grades = []
    for n, doc in enumerate(docs, start=1):
        verdict, reasoning = verdicts.get(n, (None, ""))
        if verdict is None:  # missing / unparseable grade -> trust a confident reranker
            verdict = doc.get("scores", {}).get("rerank", -10.0) > 0
            reasoning = f"{failure or 'No grade returned'}; used the cross-encoder score as tie-breaker."
        grades.append({"tag": citation_tag(doc), "relevant": "yes" if verdict else "no", "reasoning": reasoning})
        if verdict:
            relevant.append(doc)
    msg = f"{len(relevant)}/{len(docs)} passage(s) graded relevant"
    return {"documents": relevant, "trace": [_trace("grade_documents", msg, t0, grades=grades)]}


def rewrite_query(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    attempt = state.get("retry_count", 0) + 1
    previous = state.get("rewritten_question") or _question(state)
    try:
        parsed, _ = call_llm_json(
            P.REWRITER_SYSTEM,
            P.REWRITER_USER.format(question=_question(state), previous_query=previous, attempt=attempt),
            temperature=0.3,
            fast=True,
        )
        new_query = str((parsed or {}).get("rewritten_query", "")).strip() or previous
        reasoning = (parsed or {}).get("reasoning", "")
    except Exception as exc:
        new_query, reasoning = previous, f"Rewriter error ({exc.__class__.__name__}); reusing query."
    return {
        "rewritten_question": new_query,
        "sub_queries": [],  # the rewritten query replaces the plan
        "retry_count": attempt,
        "trace": [_trace("rewrite_query", f"Retry {attempt}: rewrote query -> {new_query!r}", t0, reasoning=reasoning)],
    }


def web_search(state: AgentState) -> Dict[str, Any]:
    """Tier 2: live web evidence for current / time-sensitive questions.

    With no usable result (0 hits, an error or a rate limit, common for DuckDuckGo on cloud hosts) the question
    goes to the General AI writer with an honest notice, never to an "insufficient evidence" refusal."""
    t0 = time.perf_counter()
    query = _question(state)
    docs: List[Dict[str, Any]] = []
    if not web_enabled(state):  # hard block: the Web search toggle is off (routing never comes here then)
        msg = "Web search is off: no web call"
    else:
        try:
            docs = _web_documents(query)
            msg = f"Web search returned {len(docs)} result(s)"
        except Exception as exc:
            msg = f"Web search failed: {exc.__class__.__name__}: {exc}"
            logger.warning(msg)
    update: Dict[str, Any] = {"documents": docs, "web_searched": bool(docs)}
    if not docs:
        update["general_reason"] = "web_unavailable"
        msg += " -> answering with General AI"
    update["trace"] = [_trace("web_search", msg, t0, query=query,
                              results=[f"{citation_tag(d)} ({trust_label(d['metadata'])})" for d in docs])]
    return update


def web_augment(state: AgentState) -> Dict[str, Any]:
    """Deep Research: add web sources alongside the verified internal evidence."""
    t0 = time.perf_counter()
    internal = state.get("documents", [])
    web: List[Dict[str, Any]] = []
    if not web_enabled(state):  # Knowledge Base only: Deep Research stays inside the documents
        msg = f"Web search is off: kept {len(internal)} internal passage(s), no web call"
    else:
        try:
            web = _web_documents(_question(state), start_index=len(internal))
            msg = f"Added {len(web)} web source(s) to {len(internal)} internal passage(s)"
        except Exception as exc:
            msg = f"Web augmentation skipped: {exc.__class__.__name__}: {exc}"
            logger.warning(msg)
    return {
        "documents": internal + web,
        "web_searched": bool(web),
        "trace": [_trace("web_augment", msg, t0,
                         results=[f"{citation_tag(d)} ({trust_label(d['metadata'])})" for d in web])],
    }


def generate(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    docs = state.get("documents", [])
    if not docs:
        return {
            "generation": P.FALLBACK_ANSWER,
            "citations": [],
            "trace": [_trace("generate", "No verified evidence available; skipping generation.", t0)],
        }
    system = P.GENERATOR_SYSTEM
    if state.get("mode") == "deep":
        system += P.GENERATOR_DEEP_ADDENDUM
    if state.get("space_instructions"):
        system += P.GENERATOR_SPACE_ADDENDUM.format(instructions=state["space_instructions"][:1500])
    if state.get("strict_mode"):
        feedback = next(
            (t["details"].get("unsupported_claims") for t in reversed(state.get("trace", []))
             if t.get("node") == "hallucination_check"),
            None,
        )
        system += P.GENERATOR_STRICT_ADDENDUM.format(feedback=json.dumps(feedback or "unsupported claims detected"))
    user = P.GENERATOR_USER.format(context=format_context(docs), question=_question(state))
    try:
        # Deep Research writes a structured report from many sources: the long-context chain.
        parsed, raw = call_llm_json(system, user, temperature=0.0,
                                    task=TASK_LONG if state.get("mode") == "deep" else None)
        answer = str((parsed or {}).get("answer", "")).strip() if parsed else raw.strip()
        if not answer:
            answer = raw.strip() or P.FALLBACK_ANSWER
        style = "deep-research brief" if state.get("mode") == "deep" else "answer"
        msg = f"Generated {style} ({'strict' if state.get('strict_mode') else 'standard'} grounding) from {len(docs)} source(s)"
    except Exception as exc:
        answer = P.FALLBACK_ANSWER
        msg = f"Generation failed: {exc.__class__.__name__}: {exc}"
        logger.exception("Generation failed")
    citations = extract_citations(answer, docs)
    return {
        "generation": answer,
        "citations": citations,
        "trace": [_trace("generate", msg, t0, citations=[f"[{c['index']}] {c['source']}" for c in citations])],
    }


def check_hallucination(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    docs = state.get("documents", [])
    answer = state.get("generation", "")
    retry = state.get("retry_count", 0)
    max_retries = get_settings().max_retries

    unverified_reason = "web_unverified" if state.get("route") == "web_search" else "kb_unverified"

    if not docs or answer == P.FALLBACK_ANSWER:
        return {
            "is_grounded": False,
            "answer_relevant": False,
            "hallucination_decision": "fallback",
            "general_reason": unverified_reason if docs else ("web_unavailable" if state.get("route") == "web_search"
                                                              else "kb_gap"),
            "trace": [_trace("hallucination_check", "No verifiable answer -> General AI answer with a notice", t0,
                             unsupported_claims=[])],
        }

    try:
        parsed, _ = call_llm_json(
            P.HALLUCINATION_SYSTEM,
            P.HALLUCINATION_USER.format(context=format_context(docs), question=_question(state), answer=answer),
        )
        grounded = _yes((parsed or {}).get("grounded"))
        relevant = _yes((parsed or {}).get("answers_question"))
        unsupported = (parsed or {}).get("unsupported_claims") or []
        reasoning = (parsed or {}).get("reasoning", "")
        if grounded is None:
            grounded, reasoning = False, "Verifier output unparseable; treating answer as unverified."
    except Exception as exc:
        grounded, relevant, unsupported = False, None, []
        reasoning = f"Verifier error ({exc.__class__.__name__}: {exc}); treating answer as unverified."

    update: Dict[str, Any] = {"is_grounded": bool(grounded), "answer_relevant": bool(relevant)}
    if grounded:
        all_web = all(d.get("metadata", {}).get("type") == "web" for d in docs)
        update.update(hallucination_decision="end", answer_type="web" if all_web else "verified", general_reason="")
        msg = f"Answer verified as grounded (answers question: {'yes' if relevant else 'no'})"
    elif retry < max_retries:
        update.update(hallucination_decision="regenerate", retry_count=retry + 1, strict_mode=True)
        msg = f"Hallucination detected -> regenerating with strict grounding (retry {retry + 1}/{max_retries})"
    else:
        update.update(hallucination_decision="fallback", general_reason=unverified_reason)
        msg = "Hallucination persists and retry budget exhausted -> General AI answer with a notice"
    update["trace"] = [
        _trace("hallucination_check", msg, t0, grounded=bool(grounded), answers_question=relevant,
               unsupported_claims=unsupported, reasoning=reasoning)
    ]
    return update


def suggest_related(state: AgentState) -> Dict[str, Any]:
    """Three follow-up questions to keep the research going."""
    t0 = time.perf_counter()
    questions: List[str] = []
    try:
        parsed, _ = call_llm_json(
            P.RELATED_SYSTEM,
            P.RELATED_USER.format(question=_question(state), answer=str(state.get("generation", ""))[:1500]),
            temperature=0.4,
            fast=True,
        )
        original = _question(state).strip().lower()
        for q in (parsed or {}).get("questions", []) or []:
            q = str(q).strip()
            if q and q.lower() != original and q not in questions:
                questions.append(q)
        msg = f"Suggested {len(questions[:3])} related question(s)"
    except Exception as exc:
        msg = f"Related questions skipped: {exc.__class__.__name__}"
    return {"related_questions": questions[:3], "trace": [_trace("related", msg, t0, questions=questions[:3])]}


def general_reason(state: AgentState) -> str:
    """Why the General AI writer is answering ("" = the router sent the question here)."""
    reason = state.get("general_reason") or ""
    if not reason and state.get("route") == "vectorstore":  # retrieval retries exhausted: the documents lack it
        reason = "kb_gap"
    return reason


def general_messages(state: AgentState, reason: str) -> list:
    """System prompt + the thread's earlier turns + the question as typed (so follow-ups keep their context)."""
    system = P.GENERAL_SYSTEM.format(today=datetime.now().strftime("%A, %d %B %Y"))
    if reason.startswith("kb_"):
        system += P.GENERAL_KB_GAP_ADDENDUM
    elif reason.startswith("web_"):
        system += P.GENERAL_WEB_ADDENDUM
    if state.get("space_instructions"):
        system += P.GENERAL_SPACE_ADDENDUM.format(instructions=state["space_instructions"][:1500])
    messages: list = [SystemMessage(content=system)]
    for turn in (state.get("chat_history") or [])[-GENERAL_HISTORY_TURNS:]:
        if turn.get("question"):
            messages.append(HumanMessage(content=str(turn["question"])[:GENERAL_HISTORY_CHARS]))
        if turn.get("answer"):
            messages.append(AIMessage(content=str(turn["answer"])[:GENERAL_HISTORY_CHARS]))
    messages.append(HumanMessage(content=state["question"]))
    return messages


def direct_answer(state: AgentState) -> Dict[str, Any]:
    """Tier 3, General AI: a full answer from the auto-routed model, with no retrieval and no citations.

    Reached when the router picks it (general knowledge, coding, writing, career, chat), and as the no-dead-end
    path when the documents don't cover a question, the web is unavailable or an answer could not be verified.
    Then a one-line notice comes first. Never labelled as grounded, and never cached."""
    if kb_only(state):  # strict Knowledge Base only: never a General AI answer (routing never comes here then)
        return kb_not_found(state)
    t0 = time.perf_counter()
    reason = general_reason(state)
    task = general_task(state["question"], state.get("mode", "quick"))
    try:
        response = get_llm(temperature=0.4, task=task).invoke(general_messages(state, reason))
        record_usage(response)
        body = _message_text(response).strip()
        failed = not body
        msg = "Answered with General AI" + (f" ({reason.replace('_', ' ')})" if reason else "")
    except Exception as exc:
        body, failed = "", True
        msg = f"General AI answer failed: {exc.__class__.__name__}: {exc}"
        logger.warning(msg)
    if failed:
        answer = P.MODELS_BUSY_ANSWER
    else:
        parts = []
        if reason in GENERAL_NOTES:
            parts.append(GENERAL_NOTES[reason])
        if reason.startswith("kb_"):
            parts.append(P.GENERAL_GUIDANCE_HEADING)
        answer = "\n\n".join(parts + [body])
    return {
        "generation": answer,
        "citations": [],
        "documents": [],  # nothing was verified against sources: show none, so no citation can look real
        "is_grounded": False,
        "answer_relevant": not failed,
        "web_searched": False,
        "answer_type": "general",
        "general_reason": reason,
        "trace": [_trace("direct_answer", msg, t0, general_reason=reason, task=task)],
    }


def kb_not_found(state: AgentState) -> Dict[str, Any]:
    """Strict "Knowledge Base only" (KB on, web off) with nothing verified: an honest fixed reply, no LLM call.

    Reached when retrieval retries found no relevant passage, or no answer could be verified against the passages
    that were found. Never labelled Verified grounded or Web Search, never cached, and shows no sources."""
    t0 = time.perf_counter()
    has_docs = bool(state.get("documents"))
    generation = state.get("generation") or ""
    if has_docs and generation == P.FALLBACK_ANSWER:
        # Relevant passages were found but the writer model failed (quota / outage): saying "not in your
        # Knowledge Base" would be untrue, so say the models are busy.
        reason, answer, kind = "models_busy", P.MODELS_BUSY_ANSWER, "unverified"
        msg = "Relevant passages found, but the answer writer failed (web search and General AI are off)"
    elif has_docs and generation:
        reason, answer, kind = "kb_unverified", P.KB_ONLY_UNVERIFIED_ANSWER, "kb_miss"
        msg = "No answer could be verified against your Knowledge Base (web search and General AI are off)"
    else:
        reason, answer, kind = "kb_gap", P.KB_ONLY_MISS_ANSWER, "kb_miss"
        msg = "Not found in your Knowledge Base (web search and General AI are off)"
    return {
        "generation": answer,
        "citations": [],
        "documents": [],
        "related_questions": [],
        "is_grounded": False,
        "answer_relevant": False,
        "web_searched": False,
        "answer_type": kind,
        "general_reason": "",
        "trace": [_trace("kb_not_found", msg, t0, reason=reason)],
    }


# ---------------------------------------------------------------------------
# Conditional-edge functions
# ---------------------------------------------------------------------------

def decide_start(state: AgentState) -> str:
    return "contextualize" if state.get("chat_history") else "router"


def decide_route(state: AgentState) -> str:
    route = state.get("route") or "vectorstore"
    if route == "vectorstore":
        return "plan" if state.get("mode") in ("pro", "deep") else "retrieve"
    return route


def decide_after_grading(state: AgentState) -> str:
    if state.get("documents"):
        return "web_augment" if state.get("mode") == "deep" else "generate"
    if state.get("retry_count", 0) < get_settings().max_retries:
        return "rewrite_query"
    if kb_only(state):
        return "kb_not_found"  # Knowledge Base only: an honest "not found", never General AI or the web
    return "direct_answer"  # the documents don't cover it: General AI guidance with a one-line notice


def decide_after_web_search(state: AgentState) -> str:
    return "generate" if state.get("documents") else "direct_answer"


def decide_after_hallucination(state: AgentState) -> str:
    """end -> related questions, regenerate -> generate (strict), fallback -> General AI with a notice
    (kb_not_found in Knowledge Base only mode)."""
    decision = state.get("hallucination_decision") or "fallback"
    if decision == "fallback" and kb_only(state):
        return "kb_not_found"
    return decision
