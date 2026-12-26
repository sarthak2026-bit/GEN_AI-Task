"""Shared LangGraph state for SatyaSetu AI."""

from __future__ import annotations

import operator
from typing import Annotated, Any, Dict, List, Optional, TypedDict

SEARCH_MODES = ("quick", "pro", "deep")


class AgentState(TypedDict, total=False):
    # Core fields
    question: str                      # the user's question as typed (never mutated)
    standalone_question: str           # question rewritten to stand alone, using thread memory
    rewritten_question: str            # current search query (rewritten on retries)
    documents: List[Dict[str, Any]]    # verified evidence: {"id","content","metadata","scores"}
    generation: str                    # final / current answer (numbered citations: [1], [2])
    citations: List[Dict[str, Any]]    # [{"index","source","page","snippet","type","trust","url"}]
    route: str                         # vectorstore (Tier 1) | web_search (Tier 2) | direct_answer (Tier 3, General AI)
    retry_count: int                   # shared self-correction budget (max 2)
    is_grounded: bool                  # outcome of the hallucination guard
    trace: Annotated[List[Dict[str, Any]], operator.add]  # append-only reasoning log

    # Answer-engine controls
    mode: str                          # quick | pro (multi-query) | deep (multi-query + web report)
    chat_history: List[Dict[str, str]] # earlier turns in this thread: [{"question","answer"}]
    sub_queries: List[str]             # planner output for pro / deep search
    space_instructions: str            # custom instructions from the active Space
    source_filter: List[str]           # restrict retrieval to these documents (empty = all)
    related_questions: List[str]       # follow-up suggestions after the answer

    # Control fields
    strict_mode: bool                  # regenerate with stricter grounding instructions
    hallucination_decision: str        # end | regenerate | fallback
    answer_relevant: bool              # answer addresses the question
    web_searched: bool                 # web results are part of the evidence

    # How the final answer was produced (drives the UI badge; only "verified" answers are cached)
    answer_type: str                   # verified (KB, checked) | web (web, checked) | general (General AI) | "" (not yet)
    general_reason: str                # why General AI answered: "" (routed there) | kb_gap | kb_unverified
                                       #   | web_unavailable | web_unverified


def initial_state(
    question: str,
    *,
    mode: str = "quick",
    chat_history: Optional[List[Dict[str, str]]] = None,
    space_instructions: str = "",
    source_filter: Optional[List[str]] = None,
) -> AgentState:
    question = question.strip()
    return AgentState(
        question=question,
        standalone_question=question,
        rewritten_question=question,
        documents=[],
        generation="",
        citations=[],
        route="",
        retry_count=0,
        is_grounded=False,
        trace=[],
        mode=mode if mode in SEARCH_MODES else "quick",
        chat_history=list(chat_history or [])[-4:],
        sub_queries=[],
        space_instructions=space_instructions.strip(),
        source_filter=list(source_filter or []),
        related_questions=[],
        strict_mode=False,
        hallucination_decision="",
        answer_relevant=False,
        web_searched=False,
        answer_type="",
        general_reason="",
    )
