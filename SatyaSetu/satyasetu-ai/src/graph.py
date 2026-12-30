"""SatyaSetu AI - compiled LangGraph StateGraph (3-tier routing, no dead ends).

    START ─┬─ (thread has history) -> contextualize ─┐
           └─────────────────────────────────────────┴─> router
    router ─┬─ Tier 1 vectorstore, quick      -> retrieve
            ├─ Tier 1 vectorstore, pro / deep -> plan -> retrieve        (multi-query search)
            ├─ Tier 2 web_search              -> web_search ─┬─ results    -> generate
            │                                                └─ 0 / error  -> direct_answer (web unavailable note)
            └─ Tier 3 direct_answer           -> direct_answer (General AI) -> END
    retrieve -> grade_documents ─┬─ >=1 relevant, quick/pro -> generate
                                 ├─ >=1 relevant, deep      -> web_augment -> generate
                                 ├─ 0 & retry < 2           -> rewrite_query -> retrieve
                                 ├─ 0 & retry >= 2          -> direct_answer ("not in your documents" note)
                                 └─ 0 & retry >= 2, KB only -> kb_not_found -> END
    generate -> hallucination_check ─┬─ grounded                 -> related -> END   (Verified grounded / Web Search)
                                     ├─ hallucinated & retry < 2 -> generate (strict, retry+1)
                                     ├─ otherwise                -> direct_answer ("not verified" note)
                                     └─ otherwise, KB only       -> kb_not_found -> END

    Toggles (`use_kb`, `use_web`; both on by default = the routing above, unchanged):
      KB only (web off)  -> router always picks vectorstore (no router call); 0 web calls (web_augment adds none);
                            nothing verified -> kb_not_found: a fixed "not in your Knowledge Base" reply, no General AI
      web only (KB off)  -> the router decides, vectorstore becomes web_search; retrieve is blocked (0 KB calls)
      both off           -> direct_answer (General AI), no router call, 0 KB and 0 web calls

    Retrieval only ever reads the asker's owner scope (`kb_owner`'s personal documents + the shared ones).
"""

from __future__ import annotations

import time
from functools import lru_cache
from typing import Any, Dict, Iterator, List, Optional

from langgraph.graph import END, START, StateGraph

from src.agents import nodes as N
from src.agents.state import AgentState, initial_state
from src.config import route_notes, usage_meter, use_model

RECURSION_LIMIT = 50


def build_graph():
    graph = StateGraph(AgentState)

    graph.add_node("contextualize", N.contextualize)
    graph.add_node("router", N.route_question)
    graph.add_node("plan", N.plan_research)
    graph.add_node("retrieve", N.retrieve)
    graph.add_node("grade_documents", N.grade_documents)
    graph.add_node("rewrite_query", N.rewrite_query)
    graph.add_node("web_search", N.web_search)
    graph.add_node("web_augment", N.web_augment)
    graph.add_node("generate", N.generate)
    graph.add_node("hallucination_check", N.check_hallucination)
    graph.add_node("related", N.suggest_related)
    graph.add_node("direct_answer", N.direct_answer)  # General AI (Tier 3 and every no-dead-end hand-off)
    graph.add_node("kb_not_found", N.kb_not_found)    # Knowledge Base only, nothing verified: honest "not found"

    graph.add_conditional_edges(START, N.decide_start, {"contextualize": "contextualize", "router": "router"})
    graph.add_edge("contextualize", "router")
    graph.add_conditional_edges(
        "router",
        N.decide_route,
        {"retrieve": "retrieve", "plan": "plan", "web_search": "web_search", "direct_answer": "direct_answer"},
    )
    graph.add_edge("plan", "retrieve")
    graph.add_edge("retrieve", "grade_documents")
    graph.add_conditional_edges(
        "grade_documents",
        N.decide_after_grading,
        {"generate": "generate", "web_augment": "web_augment", "rewrite_query": "rewrite_query",
         "direct_answer": "direct_answer", "kb_not_found": "kb_not_found"},
    )
    graph.add_edge("rewrite_query", "retrieve")
    graph.add_conditional_edges(
        "web_search", N.decide_after_web_search, {"generate": "generate", "direct_answer": "direct_answer"})
    graph.add_edge("web_augment", "generate")
    graph.add_edge("generate", "hallucination_check")
    graph.add_conditional_edges(
        "hallucination_check",
        N.decide_after_hallucination,
        {"end": "related", "regenerate": "generate", "fallback": "direct_answer", "kb_not_found": "kb_not_found"},
    )
    graph.add_edge("related", END)
    graph.add_edge("direct_answer", END)
    graph.add_edge("kb_not_found", END)
    return graph.compile()


@lru_cache(maxsize=1)
def get_graph():
    return build_graph()


def _result(state: Dict[str, Any], started: float, usage: Optional[Dict[str, int]] = None,
            model: Optional[str] = None) -> Dict[str, Any]:
    return {
        "model": model or "default",
        "usage": dict(usage or {}),
        "question": state.get("question", ""),
        "standalone_question": state.get("standalone_question", ""),
        "answer": state.get("generation", ""),
        "citations": state.get("citations", []),
        "related_questions": state.get("related_questions", []),
        "mode": state.get("mode", "quick"),
        "sub_queries": state.get("sub_queries", []),
        "route": state.get("route", ""),
        "rewritten_question": state.get("rewritten_question", ""),
        "retry_count": state.get("retry_count", 0),
        "is_grounded": state.get("is_grounded", False),
        "answer_relevant": state.get("answer_relevant", False),
        "web_searched": state.get("web_searched", False),
        "answer_type": state.get("answer_type", ""),        # verified | web | general | kb_miss
        "general_reason": state.get("general_reason", ""),  # kb_gap | kb_unverified | web_unavailable | ...
        "use_kb": state.get("use_kb", True),
        "use_web": state.get("use_web", True),
        "documents": state.get("documents", []),
        "trace": state.get("trace", []),
        "routing": list((usage or {}).get("routing") or []),  # e.g. "Auto → gpt-oss-20b (fast/control task)"
        "latency_ms": int((time.perf_counter() - started) * 1000),
    }


def run_query(
    question: str,
    *,
    mode: str = "quick",
    chat_history: Optional[List[Dict[str, str]]] = None,
    space_instructions: str = "",
    source_filter: Optional[List[str]] = None,
    model: Optional[str] = None,
    use_kb: bool = True,
    use_web: bool = True,
    kb_owner: Optional[str] = None,
) -> Dict[str, Any]:
    """Run the full self-correcting pipeline and return a JSON-serializable result.

    `use_kb` / `use_web` are the Knowledge base and Web search toggles (see the module docstring). `kb_owner` is the
    signed-in user whose personal Knowledge Base is searched (plus the shared documents); None = shared only."""
    started = time.perf_counter()
    state = initial_state(question, mode=mode, chat_history=chat_history,
                          space_instructions=space_instructions, source_filter=source_filter,
                          use_kb=use_kb, use_web=use_web, kb_owner=kb_owner)
    with use_model(model), usage_meter() as meter, route_notes():
        final = get_graph().invoke(state, config={"recursion_limit": RECURSION_LIMIT})
    return _result(final, started, meter, model)


def stream_query(
    question: str,
    *,
    mode: str = "quick",
    chat_history: Optional[List[Dict[str, str]]] = None,
    space_instructions: str = "",
    source_filter: Optional[List[str]] = None,
    model: Optional[str] = None,
    use_kb: bool = True,
    use_web: bool = True,
    kb_owner: Optional[str] = None,
) -> Iterator[Dict[str, Any]]:
    """Yield `{"node", "trace", "state"}` after each node, then `{"node": "__final__", "result": ...}`.

    `state` is the merged pipeline state after that node, so callers can tell
    which node runs next (see `src.agents.nodes.decide_*`).
    """
    started = time.perf_counter()
    init = initial_state(question, mode=mode, chat_history=chat_history,
                         space_instructions=space_instructions, source_filter=source_filter,
                         use_kb=use_kb, use_web=use_web, kb_owner=kb_owner)
    state: Dict[str, Any] = dict(init)
    meter: Dict[str, Any] = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
    notes: List[str] = []
    iterator = iter(get_graph().stream(init, config={"recursion_limit": RECURSION_LIMIT}, stream_mode="updates"))
    while True:
        # Set the model choice and meter only around each step: a context variable set
        # in a generator must not stay set while the caller's code runs between yields.
        with use_model(model), usage_meter(meter), route_notes(notes):
            try:
                chunk = next(iterator)
            except StopIteration:
                break
        for node_name, update in chunk.items():
            update = update or {}
            for key, value in update.items():
                if key == "trace":
                    state["trace"] = state.get("trace", []) + list(value)
                else:
                    state[key] = value
            yield {"node": node_name, "trace": update.get("trace", []), "state": dict(state)}
    yield {"node": "__final__", "result": _result(state, started, meter, model)}


if __name__ == "__main__":
    import json
    import sys

    q = " ".join(sys.argv[1:]) or "How many days of paid annual leave do full-time employees get?"
    print(json.dumps(run_query(q), indent=2, default=str))
