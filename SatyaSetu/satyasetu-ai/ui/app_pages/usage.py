"""Usage: your questions, tokens and latency over time (persisted per account)."""

from __future__ import annotations

import pandas as pd
import streamlit as st

import quota_view
import satya_ui as ui

st.title("Usage", anchor=False)
st.caption("Your activity across Search, Assistant, Automations, VaaniSetu and Image Studio. Token counts come "
           "from the model provider "
           "(estimated when a provider does not report them).")
quota_view.pool_meter()  # admins only: today's shared free pool across the whole app

def usage_mode(row: pd.Series) -> str:
    """Readable mode for the "By mode" chart. VaaniSetu rows log their mode as voice-<lang>, session-<style> or
    translate[-answer]-<src>-<tgt>, and Image Studio logs the aspect ratio: neither is a search mode."""
    mode = row.get("mode")
    mode = mode if isinstance(mode, str) and mode else "assistant"
    if row.get("kind") == "voice":
        part = ("Live Translator" if mode.startswith("translate") else
                "Placement & Practice Panel" if mode.startswith("session-") else "AI Voice Chat")
        return f"VaaniSetu · {part}"
    if row.get("kind") == "image":
        return "Image Studio"
    return ui.mode_label(mode)


rows = ui.lib().usage()
if not rows:
    st.info("No usage yet. Ask something on the Ask page.", icon=":material/data_usage:")
    st.stop()

df = pd.DataFrame(rows)
df["time"] = pd.to_datetime(df["time"], errors="coerce")
df = df.dropna(subset=["time"])
for col in ("input_tokens", "output_tokens", "llm_calls", "latency_ms", "fallbacks"):
    # Image rows carry no token counts: a missing column becomes zeros (df.get(col, 0) would be a scalar).
    df[col] = pd.to_numeric(df[col] if col in df else pd.Series(0, index=df.index), errors="coerce").fillna(0).astype(int)
# Model routing notes ("Auto → gpt-oss-120b (standard RAG / Q&A)"); rows from before Auto routing have none.
df["routing"] = (df["routing"] if "routing" in df else pd.Series("", index=df.index)).fillna("").astype(str)
df["tokens"] = df["input_tokens"] + df["output_tokens"]
df["day"] = df["time"].dt.date.astype(str)
df["what"] = df["kind"].map({"search": "Search", "assistant": "Assistant", "automation": "Automation", "voice": "VaaniSetu", "image": "Image Studio", "resume_grill": "ResumeGrill", "interview": "AI Interviewer"}).fillna("Other")

days = st.segmented_control("Period", [7, 30, 90], default=30, required=True, format_func=lambda d: f"{d} days",
                            label_visibility="collapsed")
cutoff = pd.Timestamp.now() - pd.Timedelta(days=days)
period = df[df["time"] >= cutoff]
if period.empty:
    st.info(f"No activity in the last {days} days.", icon=":material/data_usage:")
    st.stop()

grounded = period["grounded"].dropna() if "grounded" in period else pd.Series(dtype=bool)
# One row on a laptop, two columns on a phone.
with st.grid(6, min_column_width=140, gap="medium"):
    card = {"border": True, "height": "stretch"}  # equal heights in a row
    st.metric("Questions", f"{len(period):,}", **card)
    st.metric("Tokens", f"{int(period['tokens'].sum()):,}", **card,
              help="Input + output tokens across every LLM call (agents, grading, verification).")
    st.metric("LLM calls", f"{int(period['llm_calls'].sum()):,}", **card)
    st.metric("Median latency", f"{period['latency_ms'].median() / 1000:.1f}s", **card)
    st.metric("Grounded searches", f"{grounded.astype(bool).mean():.0%}" if len(grounded) else "-", **card)
    st.metric("Model fallbacks", f"{int(period['fallbacks'].sum()):,}", **card,
              help="Times a model hit a rate or token limit, a quota, a timeout or an outage and the next "
                   "free model answered instead.")

daily = (period.groupby(["day", "what"]).size().unstack(fill_value=0).reset_index())
series = [c for c in daily.columns if c != "day"]
with st.container(border=True):
    st.markdown("**Questions per day**")
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis"},
            "legend": {"top": 0},
            "grid": {"left": 40, "right": 16, "top": 36, "bottom": 30},
            "xAxis": {"type": "category", "data": daily["day"].tolist()},
            "yAxis": {"type": "value", "minInterval": 1},
            "series": [{"name": s, "type": "bar", "stack": "q", "data": daily[s].tolist()} for s in series],
        },
        height=280, key="usage_daily", alt=f"Questions per day over the last {days} days, by kind",
    )

tokens_col, mix_col = st.columns([3, 2], gap="medium")
with tokens_col.container(border=True, height="stretch"):
    st.markdown("**Tokens per day**")
    tokens = period.groupby("day")[["input_tokens", "output_tokens"]].sum().reset_index()
    st.echarts_chart(
        {
            "tooltip": {"trigger": "axis"},
            "legend": {"top": 0},
            "grid": {"left": 56, "right": 16, "top": 36, "bottom": 30},
            "xAxis": {"type": "category", "data": tokens["day"].tolist()},
            "yAxis": {"type": "value"},
            "series": [
                {"name": "Input", "type": "line", "smooth": True, "areaStyle": {}, "data": tokens["input_tokens"].tolist()},
                {"name": "Output", "type": "line", "smooth": True, "areaStyle": {}, "data": tokens["output_tokens"].tolist()},
            ],
        },
        height=260, key="usage_tokens", alt="Input and output tokens per day",
    )
with mix_col.container(border=True, height="stretch"):
    st.markdown("**By mode**")
    mix = period.apply(usage_mode, axis=1).value_counts().reset_index()
    mix.columns = ["mode", "questions"]
    st.echarts_chart(
        {
            "tooltip": {"trigger": "item"},
            "series": [{"type": "pie", "radius": ["45%", "75%"],
                        "data": [{"name": r.mode, "value": int(r.questions)} for r in mix.itertuples()]}],
        },
        height=260, key="usage_modes", alt="Share of questions by mode",
    )

with st.expander("Activity log"):
    st.dataframe(
        period.sort_values("time", ascending=False)[["time", "what", "mode", "model", "llm_calls", "tokens", "latency_ms",
                                                     "fallbacks", "routing"]],
        hide_index=True,
        column_config={
            "time": st.column_config.DatetimeColumn("Time", format="DD MMM HH:mm"),
            "what": "Kind", "mode": "Mode",
            "model": "Model",
            "llm_calls": st.column_config.NumberColumn("LLM calls"),
            "tokens": st.column_config.NumberColumn("Tokens", format="%d"),
            "latency_ms": st.column_config.NumberColumn("Latency (ms)", format="%d"),
            "fallbacks": st.column_config.NumberColumn("Fallbacks", format="%d"),
            "routing": st.column_config.TextColumn("Model routing", width="large"),
        },
        alt="Activity log: one row per question with its model, model routing, tokens and latency",
    )
