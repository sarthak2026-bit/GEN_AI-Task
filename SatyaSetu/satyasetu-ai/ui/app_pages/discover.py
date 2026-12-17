"""Discover: fresh news and research by topic, one click from a cited answer."""

from __future__ import annotations

from typing import Any, Dict, List

import streamlit as st

import discover_feed as feed
import satya_ui as ui

st.title("Discover", anchor=False)
st.caption("Fresh stories and papers by topic. Ask about any of them to get a cited answer in a new session.")


@st.cache_data(ttl=1800, show_spinner=False)
def load(category: str) -> List[Dict[str, Any]]:
    return feed.feed(category)


def ask_about(item: Dict[str, Any], category: str) -> None:
    kind = "paper" if category == "academic" else "story"
    ui.queue_prompt(
        f"Explain this {kind} and why it matters: \"{item['title']}\" ({item['url']})",
        kind="search", mode="quick", new=True,
    )
    st.session_state.goto_ask = True


if st.session_state.pop("goto_ask", False):
    st.switch_page("app_pages/assistant.py")

categories = list(feed.CATEGORIES)
st.session_state.setdefault("discover_category", "top")
category = st.segmented_control(
    "Topic", categories, key="discover_category", required=True, label_visibility="collapsed",
    format_func=lambda c: f"{feed.CATEGORIES[c]['icon']} {feed.CATEGORIES[c]['label']}",
)

with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
    source = "arXiv (newest submissions)" if category == "academic" else "DuckDuckGo News / Google News (past week)"
    st.caption(f"Source: {source} · refreshed every 30 minutes", width="content")
    if st.button("Refresh", icon=":material/refresh:", type="tertiary"):
        load.clear()

try:
    with st.spinner("Loading stories..."):
        items = load(category)
except Exception as exc:
    message = str(exc) if isinstance(exc, feed.FeedUnavailable) else "The feed could not be loaded."
    st.warning(f"{message} Discover needs internet access; free news sources also throttle bursts of requests, "
               "so try **Refresh** in a minute.", icon=":material/cloud_off:", title="Could not load this feed")
    st.stop()

if not items:
    st.info("Nothing new in this topic right now.", icon=":material/inbox:")
    st.stop()

lead, rest = items[0], items[1:]
with st.container(border=True):
    if lead.get("image"):
        st.image(lead["image"], width="stretch")
    st.markdown(f"### [{ui.escape_md(lead['title'])}]({lead['url']})")
    st.caption(" · ".join(x for x in (lead.get("source"), lead.get("date")) if x))
    st.markdown(ui.escape_md(ui._snippet(lead.get("summary", ""), 420)))
    st.button("Ask about this", icon=":material/travel_explore:", type="primary", key="ask_lead",
              on_click=ask_about, args=(lead, category))

grid = st.columns(2, gap="medium")
for i, item in enumerate(rest):
    with grid[i % 2].container(border=True, height="stretch"):
        if item.get("image"):
            st.image(item["image"], width="stretch")
        st.markdown(f"**[{ui.escape_md(item['title'])}]({item['url']})**")
        st.caption(" · ".join(x for x in (item.get("source"), item.get("date")) if x))
        st.markdown(f":gray[{ui.escape_md(ui._snippet(item.get('summary', ''), 200))}]")
        st.button("Ask about this", icon=":material/travel_explore:", type="tertiary", key=f"ask_{i}",
                  on_click=ask_about, args=(item, category))
