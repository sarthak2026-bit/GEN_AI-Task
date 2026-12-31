"""Build the public landing site (GitHub Pages) from this folder.

    python landing/build.py --out <folder>        # e.g. a checkout of the gh-pages branch
    python landing/build.py --out <folder> --check   # validate only (HTML structure, JSON-LD, XML), write nothing

What it writes into <folder> (and nothing else; it never deletes a file, so the Google Search Console verification
file google*.html stays):
  index.html, privacy.html, terms.html, 404.html   CSS inlined (one request per page, no web fonts, no JS)
  robots.txt, sitemap.xml                            lastmod = today
  assets/icon.svg, assets/og-image.png, assets/apple-touch-icon.png, assets/style.css (legacy URL)

privacy.html / terms.html are rendered from ../PRIVACY.md and ../TERMS.md, so the public policy always matches the
app's. The images come from landing/assets (re-create them with landing/make_images.py).
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import shutil
import sys
import xml.dom.minidom
from html.parser import HTMLParser
from pathlib import Path
from typing import List

HERE = Path(__file__).resolve().parent
APP = HERE.parent
SITE = "https://sarthak2026-bit.github.io/GEN_AI-Task/"
APP_URL = "https://satyasetu-ai.streamlit.app"
REPO_URL = "https://github.com/sarthak2026-bit/GEN_AI-Task"
CONTACT = "sarthakkashyap2025@gmail.com"  # the public contact address already published in PRIVACY.md
ASSETS = ("icon.svg", "og-image.png", "apple-touch-icon.png")
PAGES = {"": "1.0", "privacy.html": "0.5", "terms.html": "0.5"}


# --- CSS ----------------------------------------------------------------------------------------------------------
def minify_css(css: str) -> str:
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    css = re.sub(r"\s+", " ", css)
    css = re.sub(r"\s*([{};,>])\s*", r"\1", css)
    css = re.sub(r":\s+", ":", css)
    return css.replace(";}", "}").strip()


# --- Markdown (the small subset PRIVACY.md / TERMS.md use) ---------------------------------------------------------
LINK_MAP = {"PRIVACY.md": "privacy.html", "TERMS.md": "terms.html"}


def inline(text: str) -> str:
    out = html.escape(text, quote=False)
    out = re.sub(r"`([^`]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![*\w])\*(?!\s)([^*]+?)\*(?!\*)", r"<em>\1</em>", out)

    def link(m: re.Match) -> str:
        label, url = m.group(1), m.group(2)
        url = LINK_MAP.get(url, url)
        attrs = ' rel="noopener"' if url.startswith("http") else ""
        return f'<a href="{html.escape(url)}"{attrs}>{label}</a>'

    return re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)


def markdown_to_html(md: str) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: List[str] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        if m := re.match(r"^(#{1,3})\s+(.*)$", line):
            level = len(m.group(1))
            out.append(f"<h{level}>{inline(m.group(2).strip())}</h{level}>")
            i += 1
            continue
        if line.lstrip().startswith("|"):
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            head, body = rows[0], [r for r in rows[1:] if not all(re.fullmatch(r":?-{3,}:?", c) for c in r)]
            th = "".join(f"<th>{inline(c)}</th>" for c in head)
            trs = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in body)
            out.append(f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table></div>')
            continue
        if re.match(r"^\s*[-*]\s+", line):
            items = []
            while i < len(lines) and re.match(r"^\s*[-*]\s+", lines[i]):
                items.append(re.sub(r"^\s*[-*]\s+", "", lines[i]))
                i += 1
            out.append("<ul>\n" + "\n".join(f"<li>{inline(t)}</li>" for t in items) + "\n</ul>")
            continue
        para = []
        while i < len(lines) and lines[i].strip() and not re.match(r"^(#{1,3}\s|\s*[-*]\s|\s*\|)", lines[i]):
            para.append(lines[i].strip())
            i += 1
        out.append("<p>" + "<br>\n".join(inline(p) for p in para) + "</p>")
    return "\n".join(out)


# --- Shared page parts --------------------------------------------------------------------------------------------
ICON_BACK = ('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
             'stroke-linejoin="round" aria-hidden="true" focusable="false"><path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/></svg>')

HEADER = f"""<a class="skip" href="#main">Skip to content</a>
<header class="site-header">
  <div class="wrap">
    <a class="brand" href="./" aria-label="SatyaSetu AI home">
      <img src="assets/icon.svg" width="32" height="32" alt="">
      SatyaSetu&nbsp;<span>AI</span>
    </a>
    <nav class="nav" aria-label="Main">
      <a class="nav-hide" href="./#features">Features</a>
      <a class="nav-hide" href="./#faq">FAQ</a>
      <a class="nav-legal" href="privacy.html">Privacy</a>
      <a class="nav-cta" href="{APP_URL}" rel="noopener">Launch app</a>
    </nav>
  </div>
</header>"""


def footer(year: int) -> str:
    return f"""<footer class="site-footer">
  <div class="wrap footer-grid">
    <div class="footer-about">
      <a class="brand" href="./"><img src="assets/icon.svg" width="32" height="32" alt="">SatyaSetu&nbsp;<span>AI</span></a>
      <p>Your free AI placement coach: ResumeGrill, an adaptive AI Interviewer, 7-language voice practice, a Personal Study KB and Image Studio, powered by 13 AI agents and self-correcting RAG.</p>
    </div>
    <nav aria-label="Product">
      <h2>Product</h2>
      <ul>
        <li><a href="{APP_URL}" rel="noopener">Live app</a></li>
        <li><a href="{REPO_URL}" rel="noopener">GitHub repository</a></li>
      </ul>
    </nav>
    <nav aria-label="Legal and contact">
      <h2>Legal</h2>
      <ul>
        <li><a href="privacy.html">Privacy Policy</a></li>
        <li><a href="terms.html">Terms of Service</a></li>
        <li><a href="mailto:{CONTACT}">{CONTACT}</a></li>
      </ul>
    </nav>
  </div>
  <div class="footer-base wrap"><p>&copy; {year} Sarthak Kashyap &middot; SatyaSetu AI is a free educational and portfolio project.</p></div>
</footer>"""


def head(title: str, description: str, path: str, css: str, robots: str = "index, follow") -> str:
    url = SITE + path
    t, d = html.escape(title), html.escape(description)
    canonical = f'<link rel="canonical" href="{url}">\n' if robots.startswith("index") else ""
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t}</title>
<meta name="description" content="{d}">
{canonical}<meta name="robots" content="{robots}">
<meta name="theme-color" content="#0B0D17">
<meta name="color-scheme" content="dark">
<link rel="icon" href="assets/icon.svg" type="image/svg+xml">
<link rel="apple-touch-icon" href="assets/apple-touch-icon.png">
<meta property="og:type" content="website">
<meta property="og:site_name" content="SatyaSetu AI">
<meta property="og:title" content="{t}">
<meta property="og:description" content="{d}">
<meta property="og:url" content="{url}">
<meta property="og:image" content="{SITE}assets/og-image.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:locale" content="en_IN">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{t}">
<meta name="twitter:description" content="{d}">
<meta name="twitter:image" content="{SITE}assets/og-image.png">
<style>{css}</style>
</head>"""


def legal_page(md_file: Path, title: str, description: str, path: str, css: str, year: int) -> str:
    body = markdown_to_html(md_file.read_text(encoding="utf-8"))
    return f"""{head(title, description, path, css)}
<body>
{HEADER}
<main id="main" class="legal">
<div class="wrap">
  <a class="back" href="./">{ICON_BACK} Back to home</a>
  <article class="doc panel">
{body}
  </article>
</div>
</main>
{footer(year)}
</body>
</html>
"""


def not_found_page(css: str, year: int) -> str:
    return f"""{head("Page not found — SatyaSetu AI", "This page does not exist.", "404.html", css, robots="noindex")}
<body>
{HEADER}
<main id="main" class="legal">
<div class="wrap">
  <article class="doc panel">
    <h1>Page not found</h1>
    <p>This page does not exist. Go to the <a href="./">SatyaSetu AI home page</a>, or open the
      <a href="{APP_URL}" rel="noopener">live app</a>.</p>
  </article>
</div>
</main>
{footer(year)}
</body>
</html>
"""


def sitemap(today: str) -> str:
    urls = "\n".join(f"  <url>\n    <loc>{SITE}{p}</loc>\n    <lastmod>{today}</lastmod>\n    <priority>{pr}</priority>\n  </url>"
                     for p, pr in PAGES.items())
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n{urls}\n</urlset>\n'


ROBOTS = f"User-agent: *\nAllow: /\n\nSitemap: {SITE}sitemap.xml\n"


def build() -> dict:
    today = dt.date.today()
    css = minify_css((HERE / "site.css").read_text(encoding="utf-8"))
    index = (HERE / "index.html").read_text(encoding="utf-8")
    index = index.replace("/*SITE_CSS*/", css).replace("<!--FOOTER-->", footer(today.year))
    return {
        "index.html": index,
        "privacy.html": legal_page(APP / "PRIVACY.md", "Privacy Policy — SatyaSetu AI",
                                   "How SatyaSetu AI handles your data: what it collects, which AI services process "
                                   "prompts, your private Knowledge Base, where data is stored and how to delete it.",
                                   "privacy.html", css, today.year),
        "terms.html": legal_page(APP / "TERMS.md", "Terms of Service — SatyaSetu AI",
                                 "Terms for using SatyaSetu AI, a free educational and portfolio AI tool: accounts, "
                                 "your content, acceptable use, fair-use limits and availability.",
                                 "terms.html", css, today.year),
        "404.html": not_found_page(css, today.year),
        "robots.txt": ROBOTS,
        "sitemap.xml": sitemap(today.isoformat()),
        "assets/style.css": css + "\n",
    }


# --- Validation ---------------------------------------------------------------------------------------------------
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "path",
        "circle", "rect"}


class Checker(HTMLParser):
    """Balanced tags, one <h1>, heading levels that never skip, alt text on every image, JSON-LD blocks."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.stack: List[str] = []
        self.errors: List[str] = []
        self.h1 = 0
        self.levels: List[int] = []
        self.jsonld: List[str] = []
        self._in_jsonld = False
        self.ids: List[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if "id" in a:
            self.ids.append(a["id"])
        if tag == "img" and "alt" not in a:
            self.errors.append(f"<img src={a.get('src')}> has no alt attribute")
        if re.fullmatch(r"h[1-6]", tag):
            level = int(tag[1])
            self.h1 += level == 1
            if self.levels and level > max(self.levels) + 1:
                self.errors.append(f"heading jumps to h{level} after h{max(self.levels)}")
            self.levels.append(level)
        if tag == "script" and a.get("type") == "application/ld+json":
            self._in_jsonld = True
            self.jsonld.append("")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID and self.stack and self.stack[-1] == tag:
            self.stack.pop()

    def handle_endtag(self, tag):
        if tag in VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}> (open: {self.stack[-3:]})")
            if tag in self.stack:
                while self.stack and self.stack.pop() != tag:
                    pass
            return
        self.stack.pop()
        if tag == "script":
            self._in_jsonld = False

    def handle_data(self, data):
        if self._in_jsonld:
            self.jsonld[-1] += data


def check(files: dict) -> List[str]:
    problems: List[str] = []
    for name, text in files.items():
        if name.endswith(".html"):
            c = Checker()
            c.feed(text)
            c.close()
            problems += [f"{name}: {e}" for e in c.errors]
            if c.stack:
                problems.append(f"{name}: unclosed tags {c.stack}")
            if c.h1 != 1:
                problems.append(f"{name}: {c.h1} <h1> elements (want exactly 1)")
            if len(set(c.ids)) != len(c.ids):
                problems.append(f"{name}: duplicate id")
            for block in c.jsonld:
                try:
                    data = json.loads(block)
                except ValueError as exc:
                    problems.append(f"{name}: JSON-LD does not parse ({exc})")
                    continue
                if data.get("@context") != "https://schema.org" or "@type" not in data:
                    problems.append(f"{name}: JSON-LD without schema.org @context / @type")
            if name == "index.html":
                types = sorted(json.loads(b)["@type"] for b in c.jsonld)
                if types != ["FAQPage", "SoftwareApplication"]:
                    problems.append(f"index.html: JSON-LD types {types}")
                for tag in ('<link rel="canonical" href="' + SITE + '">', 'property="og:title"',
                            'property="og:description"', 'property="og:image"', 'property="og:url"',
                            'name="twitter:card"', 'name="description"', APP_URL):
                    if tag not in text:
                        problems.append(f"index.html: missing {tag}")
                if re.search(r"<link[^>]+stylesheet|<script(?![^>]*ld\+json)", text):
                    problems.append("index.html: has a render-blocking stylesheet or a script")
        elif name.endswith(".xml"):
            try:
                xml.dom.minidom.parseString(text.encode("utf-8"))
            except Exception as exc:
                problems.append(f"{name}: XML does not parse ({exc})")
    if "Sitemap: " + SITE + "sitemap.xml" not in files["robots.txt"]:
        problems.append("robots.txt: no Sitemap line")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, help="target folder (e.g. a gh-pages checkout)")
    parser.add_argument("--check", action="store_true", help="validate only, write nothing")
    args = parser.parse_args()
    files = build()
    problems = check(files)
    for p in problems:
        print("PROBLEM:", p)
    if problems:
        return 1
    print(f"OK: {len(files)} files valid (HTML structure, JSON-LD, XML, SEO tags).")
    if args.check or not args.out:
        return 0
    out = args.out.resolve()
    if not out.is_dir():
        print(f"No such folder: {out}")
        return 1
    (out / "assets").mkdir(exist_ok=True)
    for name, text in files.items():
        (out / name).write_text(text, encoding="utf-8", newline="\n")
    for asset in ASSETS:
        shutil.copy2(HERE / "assets" / asset, out / "assets" / asset)
    verification = sorted(p.name for p in out.glob("google*.html"))
    print(f"Wrote {len(files) + len(ASSETS)} files to {out}. Search Console verification kept: {verification or 'none found!'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
