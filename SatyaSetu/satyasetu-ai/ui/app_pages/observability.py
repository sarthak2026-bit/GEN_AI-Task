"""Observability: latency, grounding and per-agent timing for this session's questions."""

from __future__ import annotations

import pandas as pd
import streamlit as st

import satya_ui as ui

st.title("Observability", icon=":material/monitoring:", anchor=False)
st.caption("Live telemetry for every question asked in this browser session.")

log = ui.query_log()
if not log:
    with st.container(border=True, horizontal_alignment="center"):
        st.space("small")
        st.markdown(":material/insights: **No questions yet**", text_alignment="center")
        st.caption("Ask the assistant a few questions and their latency, routing and grounding show up here.", text_alignment="center")
        st.page_link("app_pages/assistant.py", label="Open the assistant", icon=":material/forum:")
        st.space("small")
    st.stop()

df = pd.DataFrame(log)
df["latency_s"] = df["latency_ms"] / 1000
df["query"] = [f"Q{i}" for i in range(1, len(df) + 1)]
n = len(df)
p50, p95 = df["latency_s"].quantile(0.5), df["latency_s"].quantile(0.95)
grounded_rate = df["grounded"].mean()

with st.grid(5, gap="medium", min_column_width=140):  # 2 columns on a phone
    st.metric("Questions", n, border=True, height="stretch", icon=":material/forum:", chart_data=df["evidence"].tolist(), chart_type="bar",
              help="Sparkline: evidence passages used per question")
    st.metric("Grounded answers", f"{grounded_rate:.0%}", border=True, height="stretch", icon=":material/verified:",
              help="Share of answers the hallucination guard verified as fully grounded")
    st.metric("Median latency", f"{p50:.1f}s", border=True, height="stretch", icon=":material/timer:",
              chart_data=df["latency_s"].tolist(), chart_type="line", help="Sparkline: latency per question")
    st.metric("p95 latency", f"{p95:.1f}s", border=True, height="stretch", icon=":material/speed:")
    st.metric("Self-corrections", int(df["self_corrections"].sum()), border=True, height="stretch", icon=":material/autorenew:",
              help="Query rewrites plus strict regenerations across all questions")

latency_col, route_col = st.columns([3, 2], gap="medium")
with latency_col.container(border=True, height="stretch"):
    st.markdown("**Latency per question**")
    st.caption("Total pipeline time, including every agent call.")
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "valueFormatter": "%.2f s"},
            "grid": {"left": 8, "right": 16, "top": 16, "bottom": 8, "containLabel": True},
            "dataset": {"source": df[["query", "latency_s"]]},
            "xAxis": {"type": "category"},
            "yAxis": {"type": "value", "name": "seconds"},
            "series": [
                {
                    "type": "bar",
                    "name": "Latency",
                    "encode": {"x": "query", "y": "latency_s"},
                    "markLine": {"data": [{"type": "average", "name": "Average"}]},
                }
            ],
        },
        height=280,
        key="obs_latency",
        alt=f"Latency per question, median {p50:.1f} seconds",
    )

with route_col.container(border=True, height="stretch"):
    st.markdown("**Routing mix**")
    st.caption("Where the router sent each question.")
    routes = df["route"].value_counts().rename_axis("route").reset_index(name="questions")
    st.echarts_chart(
        {
            "tooltip": {"trigger": "item"},
            "legend": {"bottom": 0},
            "dataset": {"source": routes},
            "series": [
                {
                    "type": "pie",
                    "radius": ["45%", "70%"],
                    "center": ["50%", "45%"],
                    "label": {"formatter": "{d}%"},
                    "encode": {"itemName": "route", "value": "questions"},
                }
            ],
        },
        height=280,
        key="obs_routes",
        alt=f"Routing mix, mostly {routes.iloc[0]['route']}",
    )

with st.container(border=True):
    st.markdown("**Where the time goes**")
    st.caption("Average milliseconds spent in each agent per question.")
    node_ms = pd.DataFrame(df["node_ms"].tolist()).fillna(0)
    timing = (
        node_ms.mean()
        .rename(index=lambda k: ui.NODES.get(k, (k, ""))[0])
        .sort_values()
        .rename_axis("agent")
        .reset_index(name="avg_ms")
    )
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis", "valueFormatter": "%,d ms"},
            "grid": {"left": 8, "right": 24, "top": 8, "bottom": 8, "containLabel": True},
            "dataset": {"source": timing},
            "xAxis": {"type": "value"},
            "yAxis": {"type": "category"},
            "series": [{"type": "bar", "name": "Average time", "encode": {"x": "avg_ms", "y": "agent"},
                        "label": {"show": True, "position": "right", "formatter": "%,d ms"}}],
        },
        height=60 + 30 * len(timing),
        key="obs_timing",
        alt=f"Average time per agent, slowest is {timing.iloc[-1]['agent']}",
    )

with st.container(border=True):
    with st.container(horizontal=True, vertical_alignment="center"):
        st.markdown("**Query log**")
        st.download_button(
            "Export CSV",
            df.drop(columns=["node_ms", "query"]).to_csv(index=False),
            file_name="satyasetu-query-log.csv",
            mime="text/csv",
            icon=":material/download:",
            type="tertiary",
            on_click="ignore",
        )
    st.dataframe(
        df[["time", "question", "mode", "route", "grounded", "self_corrections", "web_fallback", "citations", "latency_s"]].iloc[::-1],
        hide_index=True,
        column_config={
            "time": st.column_config.DatetimeColumn("Time", format="HH:mm:ss"),
            "question": st.column_config.TextColumn("Question", width="large"),
            "mode": st.column_config.TextColumn("Mode"),
            "route": st.column_config.TextColumn("Route"),
            "grounded": st.column_config.CheckboxColumn("Grounded"),
            "self_corrections": st.column_config.NumberColumn("Self-corrections"),
            "web_fallback": st.column_config.CheckboxColumn("Web fallback"),
            "citations": st.column_config.NumberColumn("Citations"),
            "latency_s": st.column_config.NumberColumn("Latency", format="%.2f s"),
        },
        alt="Every question asked this session with its route, grounding and latency",
    )
