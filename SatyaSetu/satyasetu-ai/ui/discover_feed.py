"""Discover feeds: free news (DuckDuckGo News) and research papers (arXiv API), by topic."""

from __future__ import annotations

import logging
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

logger = logging.getLogger("satyasetu.discover")

# key -> label, icon, source ("news" query or "arxiv" category), what "Ask" should do
CATEGORIES: Dict[str, Dict[str, str]] = {
    "top": {"label": "For you", "icon": ":material/explore:", "news": "India business technology policy news"},
    "tech": {"label": "Tech & AI", "icon": ":material/memory:", "news": "artificial intelligence technology launch"},
    "finance": {"label": "Finance", "icon": ":material/show_chart:", "news": "stock market economy RBI SEBI banking"},
    "health": {"label": "Health", "icon": ":material/favorite:", "news": "health medicine research study"},
    "academic": {"label": "Academic", "icon": ":material/school:", "arxiv": "cs.AI"},
    "patents": {"label": "Patents", "icon": ":material/gavel:", "news": "patent granted filed technology"},
    "security": {"label": "Security", "icon": ":material/shield:", "news": "cybersecurity vulnerability data breach CERT-In"},
}

ARXIV_URL = "https://export.arxiv.org/api/query"
_ATOM = {"a": "http://www.w3.org/2005/Atom"}


GOOGLE_NEWS_RSS = "https://news.google.com/rss/search"


class FeedUnavailable(RuntimeError):
    """Every free news source failed (offline or rate-limited)."""


def google_news(query: str, limit: int = 12) -> List[Dict[str, Any]]:
    """Google News RSS search (free, no key). Links go through news.google.com redirects."""
    import email.utils

    import httpx

    response = httpx.get(GOOGLE_NEWS_RSS, params={"q": f"{query} when:7d", "hl": "en-IN", "gl": "IN", "ceid": "IN:en"},
                         timeout=20, follow_redirects=True)
    response.raise_for_status()
    root = ET.fromstring(response.text)
    items = []
    for item in root.iter("item"):
        url = (item.findtext("link") or "").strip()
        if not url.startswith(("http://", "https://")):
            continue
        title = (item.findtext("title") or "").strip()
        source = (item.findtext("source") or "").strip()
        if source and title.endswith(f" - {source}"):
            title = title[: -len(source) - 3]
        try:
            date = email.utils.parsedate_to_datetime(item.findtext("pubDate") or "").strftime("%Y-%m-%d")
        except (TypeError, ValueError):
            date = ""
        items.append({"title": title, "summary": "", "url": url, "source": source, "date": date, "image": ""})
        if len(items) >= limit:
            break
    return items


def news(query: str, limit: int = 12) -> List[Dict[str, Any]]:
    """DuckDuckGo News, falling back to Google News RSS when DuckDuckGo rate-limits or fails."""
    try:
        items = _ddg_news(query, limit)
        if items:
            return items
    except Exception as exc:
        logger.info("DuckDuckGo News unavailable (%s); using Google News RSS", exc.__class__.__name__)
    try:
        return google_news(query, limit)
    except Exception as exc:
        raise FeedUnavailable("The free news sources are unreachable or rate-limiting right now.") from exc


def _ddg_news(query: str, limit: int = 12) -> List[Dict[str, Any]]:
    try:
        from ddgs import DDGS
    except ImportError:
        from duckduckgo_search import DDGS
    with DDGS() as ddgs:
        hits = list(ddgs.news(query, max_results=limit, timelimit="w") or [])
    items = []
    for h in hits:
        url = h.get("url") or h.get("href") or ""
        if not url.startswith(("http://", "https://")):
            continue
        image = h.get("image") or ""
        items.append({
            "title": (h.get("title") or "").strip(),
            "summary": (h.get("body") or "").strip(),
            "url": url,
            "source": h.get("source") or "",
            "date": (h.get("date") or "")[:10],
            "image": image if image.startswith("https://") else "",
        })
    return items


def arxiv(category: str, limit: int = 12) -> List[Dict[str, Any]]:
    import httpx

    response = httpx.get(
        ARXIV_URL,
        params={"search_query": f"cat:{category}", "sortBy": "submittedDate", "sortOrder": "descending",
                "max_results": limit},
        timeout=20,
        follow_redirects=True,
    )
    response.raise_for_status()
    root = ET.fromstring(response.text)
    items = []
    for entry in root.findall("a:entry", _ATOM):
        text = lambda tag: " ".join((entry.findtext(tag, default="", namespaces=_ATOM) or "").split())  # noqa: E731
        authors = [a.findtext("a:name", default="", namespaces=_ATOM) for a in entry.findall("a:author", _ATOM)]
        url = text("a:id")
        items.append({
            "title": text("a:title"),
            "summary": text("a:summary"),
            "url": url if url.startswith(("http://", "https://")) else "",
            "source": ", ".join(authors[:3]) + (" et al." if len(authors) > 3 else ""),
            "date": text("a:published")[:10],
            "image": "",
        })
    return items


def feed(category: str, limit: int = 12) -> List[Dict[str, Any]]:
    spec = CATEGORIES[category]
    if "arxiv" in spec:
        return arxiv(spec["arxiv"], limit)
    return news(spec["news"], limit)
