"""Evaluation: RAGAS benchmark of Naive RAG vs Hybrid RAG vs SatyaSetu AI."""

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

import satya_ui as ui
from src.config import get_settings

if not ui.is_admin():  # the page is only registered for admins; this guards direct imports too
    st.error("Only workspace admins can open Evaluation.", icon=":material/lock:")
    st.stop()

settings = get_settings()

QUALITY_METRICS = {
    "faithfulness": ("Faithfulness", "RAGAS: share of answer claims supported by the retrieved context."),
    "answer_relevancy": ("Answer relevancy", "RAGAS: how directly the answer addresses the question."),
    "context_precision": ("Context precision", "RAGAS: whether relevant passages are ranked above irrelevant ones."),
    "context_recall": ("Context recall", "RAGAS: share of the ground truth covered by the retrieved context."),
    "answer_token_recall": ("Answer token recall", "Share of ground-truth key terms and numbers present in the answer."),
    "gold_source_hit": ("Gold page hit", "Share of questions where the exact source page was among the evidence."),
    "has_citation": ("Cited answers", "Share of answers that contain an inline page citation."),
}
SYSTEM_ORDER = ["Naive RAG", "Hybrid RAG", "SatyaSetu AI"]


@st.cache_data(show_spinner=False, max_entries=4)
def load_results(_mtime: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    summary = pd.read_csv(settings.results_dir / "benchmark_summary.csv")
    detail_path = settings.results_dir / "benchmark_results.csv"
    detail = pd.read_csv(detail_path) if detail_path.exists() else pd.DataFrame()
    return summary, detail


@st.cache_data(show_spinner=False)
def load_eval_dataset(_mtime: float) -> pd.DataFrame:
    return pd.DataFrame(json.loads(settings.eval_dataset_path.read_text(encoding="utf-8")))


st.title("Evaluation", icon=":material/science:", anchor=False)
st.caption("The same 15 questions with ground truth, answered by three systems and scored by RAGAS with an LLM judge.")

summary_path = settings.results_dir / "benchmark_summary.csv"
if not summary_path.exists():
    with st.container(border=True):
        st.markdown("**No benchmark results yet**")
        st.markdown(
            "Run the benchmark from the project folder. It answers every question with Naive RAG, Hybrid RAG and "
            "the full SatyaSetu pipeline, then scores them with RAGAS. Results appear here automatically."
        )
        st.code(
            "python -m src.evaluation.benchmark --limit 5      # quick run\n"
            "python -m src.evaluation.benchmark                # full 15-question run\n"
            "python -m src.evaluation.benchmark --skip-ragas   # lexical metrics only, no judge LLM",
            language="bash",
        )
        st.caption("Free-tier rate limits apply: a full run makes roughly 300-400 LLM calls.")
else:
    summary, detail = load_results(summary_path.stat().st_mtime)
    summary["order"] = summary["system"].map({s: i for i, s in enumerate(SYSTEM_ORDER)})
    summary = summary.sort_values("order").drop(columns="order")
    metrics = [m for m in QUALITY_METRICS if m in summary.columns and summary[m].notna().any()]
    ours = summary[summary["system"] == "SatyaSetu AI"]
    baselines = summary[summary["system"] != "SatyaSetu AI"]

    if not ours.empty and metrics:
        st.subheader("SatyaSetu AI scorecard", anchor=False)
        st.caption("Deltas compare against the best baseline for each metric.")
        with st.grid(4, gap="medium", min_column_width=140):  # 2 columns on a phone
            for m in metrics:
                label, help_text = QUALITY_METRICS[m]
                value = float(ours.iloc[0][m])
                best = baselines[m].max() if not baselines.empty else None
                delta = None if best is None or pd.isna(best) else round((value - float(best)) * 100, 1)
                st.metric(
                    label,
                    f"{value:.2f}",
                    delta=f"{delta:+.1f} pts" if delta else (0 if delta == 0 else None),
                    delta_description="vs best baseline" if delta is not None else None,
                    border=True,
                    height="stretch",
                    help=help_text,
                )

    chart_col, latency_col = st.columns([3, 1], gap="medium")
    with chart_col.container(border=True, height="stretch"):
        st.markdown("**Quality by system**")
        st.caption("Scores from 0 to 1; higher is better.")
        wide = (
            summary.set_index("system")[metrics].T.rename(index=lambda m: QUALITY_METRICS[m][0]).reset_index(names="metric")
        )
        st.echarts_chart(
            {
                "legend": {"top": 0},
                "tooltip": {"trigger": "axis", "valueFormatter": "%.3f"},
                "grid": {"left": 8, "right": 8, "top": 36, "bottom": 8, "containLabel": True},
                "dataset": {"source": wide},
                "xAxis": {"type": "category", "axisLabel": {"interval": 0, "width": 90, "overflow": "break"}},
                "yAxis": {"type": "value", "min": 0, "max": 1},
                "series": [{"type": "bar", "name": s, "encode": {"x": "metric", "y": s}} for s in wide.columns[1:]],
            },
            height=340,
            key="eval_quality",
            alt="Quality metrics for Naive RAG, Hybrid RAG and SatyaSetu AI side by side",
        )
    with latency_col.container(border=True, height="stretch"):
        st.markdown("**Latency**")
        st.caption("Mean seconds per question.")
        if "latency_s" in summary.columns:
            st.echarts_chart(
                {
                    "tooltip": {"trigger": "axis", "valueFormatter": "%.1f s"},
                    "grid": {"left": 8, "right": 8, "top": 8, "bottom": 8, "containLabel": True},
                    "dataset": {"source": summary[["system", "latency_s"]]},
                    "xAxis": {"type": "category", "axisLabel": {"interval": 0, "width": 70, "overflow": "break"}},
                    "yAxis": {"type": "value"},
                    "series": [{"type": "bar", "name": "Latency", "encode": {"x": "system", "y": "latency_s"}}],
                },
                height=340,
                key="eval_latency",
                alt="Mean latency per system; the agentic pipeline trades time for verification",
            )

    if not detail.empty:
        with st.container(border=True):
            with st.container(horizontal=True, vertical_alignment="center"):
                st.markdown("**Per-question results**")
                system = st.segmented_control(
                    "System", SYSTEM_ORDER, default="SatyaSetu AI", required=True, key="eval_system", label_visibility="collapsed"
                )
            view = detail[detail["system"] == system].drop(columns=["system", "contexts"], errors="ignore")
            score_cols = {
                m: st.column_config.ProgressColumn(QUALITY_METRICS[m][0], min_value=0, max_value=1, format="%.2f")
                for m in QUALITY_METRICS
                if m in view.columns
            }
            st.dataframe(
                view,
                hide_index=True,
                column_config={
                    "id": st.column_config.TextColumn("ID", width="small"),
                    "question": st.column_config.TextColumn("Question", width="large"),
                    "ground_truth": st.column_config.TextColumn("Ground truth", width="large"),
                    "answer": st.column_config.TextColumn("Answer", width="large"),
                    "self_corrections": st.column_config.NumberColumn("Self-corrections"),
                    "latency_s": st.column_config.NumberColumn("Latency", format="%.1f s"),
                    "error": st.column_config.TextColumn("Error"),
                    **score_cols,
                },
                alt=f"Per-question answers and scores for {system}",
            )
    st.caption(f"Source: {summary_path}")

if settings.eval_dataset_path.exists():
    with st.expander("Evaluation dataset", icon=":material/dataset:"):
        st.dataframe(
            load_eval_dataset(settings.eval_dataset_path.stat().st_mtime),
            hide_index=True,
            column_order=["id", "category", "question", "ground_truth", "expected_behavior", "source", "page"],
            column_config={
                "id": st.column_config.TextColumn("ID", width="small"),
                "category": st.column_config.TextColumn("Category", help="grounded_fact: one fact on one page · "
                                                        "cross_doc: needs both documents · web_fallback: needs the web · "
                                                        "ambiguous: vague wording · false_premise: hallucination trap"),
                "expected_behavior": st.column_config.TextColumn("Expected behaviour"),
                "question": st.column_config.TextColumn("Question", width="large"),
                "ground_truth": st.column_config.TextColumn("Ground truth", width="large"),
                "source": st.column_config.TextColumn("Source"),
                "page": st.column_config.NumberColumn("Page", width="small"),
            },
            alt="Evaluation questions by category, with ground-truth answers and gold source pages",
        )
