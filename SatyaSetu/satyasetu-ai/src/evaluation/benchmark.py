"""Benchmark: Naive RAG vs Hybrid RAG vs SatyaSetu AI, scored with RAGAS.

    Naive RAG    : dense-only Qdrant top-4 -> single LLM call
    Hybrid RAG   : Dense + BM25 -> RRF top-12 -> Cross-Encoder top-4 -> single LLM call
    SatyaSetu AI : full self-correcting LangGraph (router, grader, rewriter, web fallback,
                   hallucination checker)

Usage (from the project root):
    python -m src.evaluation.benchmark                    # all 33 questions, all systems
    python -m src.evaluation.benchmark --limit 5          # quick run
    python -m src.evaluation.benchmark --category grounded_fact   # the original 15 single-fact questions
    python -m src.evaluation.benchmark --category false_premise,ambiguous

Question categories (data/eval_dataset.json, written by scripts/generate_sample_data.py):
    grounded_fact  one fact on one page          cross_doc      needs both documents
    web_fallback   needs public web facts        ambiguous      vague wording, several readings
    false_premise  hallucination traps: the question assumes something the documents contradict or never say
    python -m src.evaluation.benchmark --skip-ragas       # only cheap lexical/retrieval metrics

Outputs (in ./results):
    benchmark_results.csv   per-question answers, contexts and scores
    benchmark_summary.csv   mean score per system
    benchmark_summary.md    markdown table (paste into README)
    benchmark_by_category.csv / .md   mean score per system and question category
    benchmark_runs.jsonl    raw runs as a Hugging Face `datasets` export
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sys
import time
from pathlib import Path
from typing import Callable, Dict, List

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
from langchain_core.messages import HumanMessage, SystemMessage  # noqa: E402

from src.config import get_embedder, get_eval_llm, get_llm, get_settings  # noqa: E402
from src.graph import run_query  # noqa: E402
from src.ingestion.indexer import tokenize  # noqa: E402
from src.retrieval.hybrid_retriever import get_retriever  # noqa: E402

logger = logging.getLogger("satyasetu.benchmark")

SYSTEMS = {"naive": "Naive RAG", "hybrid": "Hybrid RAG", "satyasetu": "SatyaSetu AI"}

BASELINE_SYSTEM_PROMPT = (
    "You are a helpful enterprise assistant. Answer the question using the context below. "
    "Cite sources inline like [file.pdf, Page N]. If the context is insufficient, say so."
)


# ---------------------------------------------------------------------------
# Systems under test
# ---------------------------------------------------------------------------

def _context_text(docs: List[Dict]) -> str:
    return "\n\n".join(f"[{d['metadata'].get('source')}, Page {d['metadata'].get('page')}]\n{d['content']}" for d in docs)


def _single_shot_answer(question: str, docs: List[Dict]) -> str:
    llm = get_llm(temperature=0.0)
    response = llm.invoke(
        [
            SystemMessage(content=BASELINE_SYSTEM_PROMPT),
            HumanMessage(content=f"Context:\n{_context_text(docs)}\n\nQuestion: {question}"),
        ]
    )
    content = response.content
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return str(content).strip()


def run_naive(question: str) -> Dict:
    docs = get_retriever().dense_search(question, k=get_settings().rerank_top_k)
    return {"answer": _single_shot_answer(question, docs), "docs": docs, "retry_count": 0, "is_grounded": None}


def run_hybrid(question: str) -> Dict:
    docs = get_retriever().retrieve(question)
    return {"answer": _single_shot_answer(question, docs), "docs": docs, "retry_count": 0, "is_grounded": None}


def run_satyasetu(question: str) -> Dict:
    result = run_query(question)
    return {
        "answer": result["answer"],
        "docs": result["documents"],
        "retry_count": result["retry_count"],
        "is_grounded": result["is_grounded"],
    }


RUNNERS: Dict[str, Callable[[str], Dict]] = {"naive": run_naive, "hybrid": run_hybrid, "satyasetu": run_satyasetu}


# ---------------------------------------------------------------------------
# Cheap, deterministic metrics (always computed)
# ---------------------------------------------------------------------------

def answer_token_recall(answer: str, ground_truth: str) -> float:
    """Share of ground-truth content tokens (incl. numbers) present in the answer."""
    gt = set(tokenize(ground_truth))
    if not gt:
        return 0.0
    ans = set(tokenize(answer))
    return round(len(gt & ans) / len(gt), 4)


def gold_refs(item: Dict) -> List[Dict]:
    """The pages a good answer should draw on: `gold_refs`, else the single `source`/`page` of older datasets."""
    refs = item.get("gold_refs")
    if refs is None:
        refs = [{"source": item.get("source"), "page": item.get("page")}]
    return [r for r in refs if r.get("source") and r.get("page") is not None]


def source_hit(docs: List[Dict], refs: List[Dict]) -> float:
    """Share of the gold (source, page) pairs found among the contexts used for the answer.

    NaN when the question has no gold page (web-only or "not in the documents" questions), so it is left out of
    the averages instead of counting as a miss.
    """
    if not refs:
        return float("nan")
    seen = {(d.get("metadata", {}).get("source"), int(d.get("metadata", {}).get("page") or 0)) for d in docs}
    return round(sum((r["source"], int(r["page"])) in seen for r in refs) / len(refs), 4)


# Accept numbered citations ([1], [1, 3]) and the legacy "[file.pdf, Page N]" form.
_CITE_RE = re.compile(r"\[(?:\d+(?:\s*,\s*\d+)*|[^\[\]]+?\.pdf,\s*Page\s*\d+)\]", re.IGNORECASE)


def has_citation(answer: str) -> float:
    return 1.0 if _CITE_RE.search(answer or "") else 0.0


# ---------------------------------------------------------------------------
# RAGAS
# ---------------------------------------------------------------------------

def ragas_scores(rows: List[Dict]) -> pd.DataFrame:
    """Score rows with RAGAS (faithfulness, answer relevancy, context precision, context recall)."""
    from ragas import EvaluationDataset, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import Faithfulness, LLMContextPrecisionWithReference, LLMContextRecall, ResponseRelevancy
    from ragas.run_config import RunConfig

    dataset = EvaluationDataset.from_list(
        [
            {
                "user_input": r["question"],
                "response": r["answer"],
                "retrieved_contexts": r["contexts"] or ["(no context retrieved)"],
                "reference": r["ground_truth"],
            }
            for r in rows
        ]
    )
    judge = LangchainLLMWrapper(get_eval_llm())
    embeddings = LangchainEmbeddingsWrapper(get_embedder())
    metrics = [
        Faithfulness(),
        ResponseRelevancy(strictness=1),
        LLMContextPrecisionWithReference(),
        LLMContextRecall(),
    ]
    result = evaluate(
        dataset=dataset,
        metrics=metrics,
        llm=judge,
        embeddings=embeddings,
        run_config=RunConfig(max_workers=2, timeout=180, max_retries=6, max_wait=60),
        raise_exceptions=False,
        show_progress=True,
    )
    df = result.to_pandas()
    rename = {
        "answer_relevancy": "answer_relevancy",
        "llm_context_precision_with_reference": "context_precision",
        "context_recall": "context_recall",
        "faithfulness": "faithfulness",
    }
    keep = [c for c in df.columns if c in rename]
    return df[keep].rename(columns=rename)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _fmt(value) -> str:
    try:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return "n/a"
        return f"{float(value):.3f}"
    except (TypeError, ValueError):
        return str(value)


def to_markdown(summary: pd.DataFrame) -> str:
    cols = list(summary.columns)
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, row in summary.iterrows():
        lines.append("| " + " | ".join(str(row[c]) if c in ("system", "category") else _fmt(row[c]) for c in cols) + " |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="SatyaSetu AI RAGAS benchmark")
    parser.add_argument("--limit", type=int, default=0, help="Evaluate only the first N questions")
    parser.add_argument("--category", default="", help="Comma-separated categories to run, e.g. grounded_fact")
    parser.add_argument("--systems", default="naive,hybrid,satyasetu", help="Comma-separated: naive,hybrid,satyasetu")
    parser.add_argument("--skip-ragas", action="store_true", help="Skip RAGAS (no judge-LLM calls)")
    parser.add_argument("--sleep", type=float, default=1.5, help="Seconds to pause between questions (free-tier rate limits)")
    args = parser.parse_args()

    settings = get_settings()
    if not settings.eval_dataset_path.exists():
        print("Eval dataset missing. Run: python scripts/generate_sample_data.py", file=sys.stderr)
        return 1
    items = json.loads(settings.eval_dataset_path.read_text(encoding="utf-8"))
    for item in items:
        item.setdefault("category", "grounded_fact")
    if args.category:
        wanted = {c.strip() for c in args.category.split(",") if c.strip()}
        items = [i for i in items if i["category"] in wanted]
    if args.limit:
        items = items[: args.limit]
    systems = [s.strip() for s in args.systems.split(",") if s.strip() in RUNNERS]

    rows: List[Dict] = []
    for key in systems:
        print(f"\n=== Running {SYSTEMS[key]} on {len(items)} question(s) ===")
        for item in items:
            t0 = time.perf_counter()
            try:
                out = RUNNERS[key](item["question"])
                error = ""
            except Exception as exc:
                out = {"answer": "", "docs": [], "retry_count": 0, "is_grounded": None}
                error = f"{exc.__class__.__name__}: {exc}"
            latency = round(time.perf_counter() - t0, 2)
            rows.append(
                {
                    "system": SYSTEMS[key],
                    "id": item["id"],
                    "category": item["category"],
                    "question": item["question"],
                    "ground_truth": item["ground_truth"],
                    "answer": out["answer"],
                    "contexts": [d["content"] for d in out["docs"]],
                    "answer_token_recall": answer_token_recall(out["answer"], item["ground_truth"]),
                    "gold_source_hit": source_hit(out["docs"], gold_refs(item)),
                    "has_citation": has_citation(out["answer"]),
                    "self_corrections": out["retry_count"],
                    "latency_s": latency,
                    "error": error,
                }
            )
            print(f"  [{item['id']}] {item['category']:<13} {latency:>5}s  "
                  f"recall={rows[-1]['answer_token_recall']:.2f}  hit={_fmt(rows[-1]['gold_source_hit'])}  {error}")
            time.sleep(args.sleep)

    df = pd.DataFrame(rows)

    if not args.skip_ragas:
        print("\n=== Scoring with RAGAS (judge: %s) ===" % (settings.eval_llm_model if settings.llm_provider != "gemini" else settings.gemini_model))
        scored = []
        for system_name in df["system"].unique():
            subset = df[df["system"] == system_name]
            try:
                scores = ragas_scores(subset.to_dict("records"))
                scores.index = subset.index
                scored.append(scores)
            except Exception as exc:
                print(f"  RAGAS failed for {system_name}: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        if scored:
            df = df.join(pd.concat(scored), how="left")

    out_dir = settings.results_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    export = df.copy()
    export["contexts"] = export["contexts"].apply(lambda c: json.dumps(c, ensure_ascii=False))
    export.to_csv(out_dir / "benchmark_results.csv", index=False)

    try:
        from datasets import Dataset

        Dataset.from_pandas(export, preserve_index=False).to_json(str(out_dir / "benchmark_runs.jsonl"))
    except Exception as exc:  # datasets export is a convenience only
        logger.warning("datasets export skipped: %s", exc)

    metric_cols = [c for c in ["faithfulness", "answer_relevancy", "context_precision", "context_recall",
                               "answer_token_recall", "gold_source_hit", "has_citation", "latency_s"] if c in df.columns]
    summary = df.groupby("system", sort=False)[metric_cols].mean(numeric_only=True).reset_index()
    summary.to_csv(out_dir / "benchmark_summary.csv", index=False)
    md = to_markdown(summary)
    (out_dir / "benchmark_summary.md").write_text(md + "\n", encoding="utf-8")
    by_category = df.groupby(["system", "category"], sort=False)[metric_cols].mean(numeric_only=True).reset_index()
    by_category.to_csv(out_dir / "benchmark_by_category.csv", index=False)
    (out_dir / "benchmark_by_category.md").write_text(to_markdown(by_category) + "\n", encoding="utf-8")

    print("\n=== SatyaSetu AI Benchmark Summary ===")
    print(md)
    print(f"\nSaved: {out_dir / 'benchmark_results.csv'}\n       {out_dir / 'benchmark_summary.csv'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
