"""Selectable-text PDF renderer for all 50 templates (A4, US Letter, US Legal, Executive), and the Prep Kit PDF.

Pure Python (fpdf2, already a dependency), so it runs on Streamlit Community Cloud with no system libraries. Text is
real text, so ATS parsers and copy/paste read it: the PDF core fonts (Helvetica / Times / Courier, cp1252) or the
bundled OFL fonts in ui/static/fonts (Carlito, Gelasio, Caladea; embedded as subsets). Page size, margins, fonts,
sizes, colours, section order and hidden sections come from `templates.look()` - the template merged with the live
editor's StyleConfig - which the HTML preview and the DOCX use too. Every page is exactly the chosen size (A4
210 x 297 mm by default); "compact" gently tightens spacing for a one-page fit.

A small layout engine sits on top of fpdf2:
  * `Run` / `_wrap_runs`: word-wrapping of mixed bold / italic / coloured / linked text;
  * `Column`: one column of the page with its own cursor and page index. Each column breaks onto the next page by
    itself, so a two-column template flows its main column and its side column independently, and long resumes
    continue cleanly on page 2+;
  * `ResumeWriter.block`: each piece of a section (an entry, a list item, a skill group, a paragraph) is measured on
    a scratch page and kept on one page when it fits on one; a heading stays with its first piece. Only a piece
    taller than a whole page is split, and then never leaving a single line alone (orphan / widow control);
  * `paginate`: the page count, page-fit tightening and page breaks (auto, a target of 1-4 pages, sections that
    start a new page), with the page of every piece, which the HTML preview and the DOCX follow.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from fpdf import FPDF

from src.resume_grill import templates as tpl
from src.resume_grill.schema import (MAX_PAGES, QA_SECTIONS, Entry, GrillResult, Resume, Section, StyleConfig,
                                     clamp_pages, clean, contacts, visible_blocks)

PAGE_W, PAGE_H = tpl.A4_W_MM, tpl.A4_H_MM  # A4, mm (the Prep Kit; resumes use the Look's page size)
PT = 0.3528                                # mm per point
logging.getLogger("fontTools").setLevel(logging.WARNING)   # fpdf2 subsets each embedded TTF; skip its INFO log
FONT_DIR = Path(__file__).resolve().parents[2] / "ui" / "static" / "fonts"
FONT_FALLBACK = {"Carlito": "Helvetica", "Gelasio": "Times", "Caladea": "Times"}   # if a TTF file is missing
INK = (31, 35, 40)
MUTED = (85, 93, 102)
WHITE = (255, 255, 255)
LINE = (213, 217, 222)

# Characters outside cp1252 that resumes often contain, mapped to close equivalents.
_REPLACE = {
    "₹": "Rs. ", "‐": "-", "‑": "-", "‒": "-", "−": "-", " ": " ", " ": " ",
    " ": " ", "​": "", "→": "->", "←": "<-", "≤": "<=", "≥": ">=", "≈": "~",
    "✓": "", "✔": "", "●": "•", "▪": "•", "◦": "•", "‣": "•",
    "★": "*", "×": "x", "∞": "inf",
}


def safe(text: str) -> str:
    """Text the core fonts can draw: known symbols mapped, accents kept where cp1252 has them, the rest stripped
    (non-Latin scripts cannot be drawn by the core fonts; the DOCX export keeps them)."""
    text = "".join(_REPLACE.get(ch, ch) for ch in str(text or ""))
    out = []
    for ch in text:
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            base = unicodedata.normalize("NFKD", ch).encode("cp1252", "ignore").decode("cp1252")
            out.append(base)
    return re.sub(r"[ \t]+", " ", "".join(out))


def drawable(text: str) -> bool:
    """False when `text` has letters `safe()` would have to drop (a non-Latin script such as Devanagari)."""
    for ch in str(text or ""):
        if ch in _REPLACE or not unicodedata.category(ch).startswith("L"):
            continue
        try:
            ch.encode("cp1252")
        except UnicodeEncodeError:
            if not unicodedata.normalize("NFKD", ch).encode("cp1252", "ignore"):
                return False
    return True


def _rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _tint(rgb: Tuple[int, int, int], amount: float) -> Tuple[int, int, int]:
    return tuple(round(c + (255 - c) * amount) for c in rgb)  # type: ignore[return-value]


@dataclass
class Run:
    text: str
    style: str = ""          # "", "B", "I", "BI"
    color: Tuple[int, int, int] = INK
    size: float = 10.0
    family: str = "Helvetica"
    link: str = ""
    spacing: float = 0.0     # character spacing (caps headings)


class Doc(FPDF):
    def __init__(self, footer_text: str = "", size: Tuple[float, float] = (PAGE_W, PAGE_H)):
        super().__init__(orientation="portrait", unit="mm", format=size)
        self.core_fonts_encoding = "cp1252"
        self.set_auto_page_break(False)
        self.c_margin = 0
        self.footer_text = footer_text
        self.on_new_page = None  # callback(page_no) for sidebar fills
        self.fonts_added: Dict[str, str] = {}

    def footer(self) -> None:
        if not self.footer_text:
            return
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*MUTED)
        self.set_xy(0, self.h - 10)
        self.cell(self.w, 4, safe(f"{self.footer_text}  ·  Page {self.page_no()}"), align="C")

    def new_page(self) -> None:
        self.add_page()
        if self.on_new_page:
            self.on_new_page(self.page)

    def family(self, spec: "tpl.FontSpec") -> str:
        """The fpdf family to draw `spec` with: a core font, or a bundled TTF registered once (all four styles)."""
        if not spec.ttf:
            return spec.pdf
        if spec.pdf in self.fonts_added:
            return self.fonts_added[spec.pdf]
        files = {st: FONT_DIR / f"{spec.pdf}-{name}.ttf" for st, name in
                 (("", "Regular"), ("B", "Bold"), ("I", "Italic"), ("BI", "BoldItalic"))}
        if all(f.is_file() for f in files.values()):
            for st, f in files.items():
                self.add_font(spec.pdf, st, str(f))
            self.fonts_added[spec.pdf] = spec.pdf
        else:
            self.fonts_added[spec.pdf] = FONT_FALLBACK.get(spec.pdf, "Helvetica")
        return self.fonts_added[spec.pdf]

    def use(self, run: Run) -> None:
        self.set_font(run.family, run.style, run.size)
        self.set_text_color(*run.color)
        self.set_char_spacing(run.spacing)


def _width(pdf: Doc, run: Run, text: str) -> float:
    pdf.use(run)
    return pdf.get_string_width(text)


def _wrap_runs(pdf: Doc, runs: Sequence[Run], first_w: float, rest_w: float) -> List[List[Tuple[str, Run]]]:
    """Word-wrap styled runs into lines of (text, run) pieces. Over-long words (URLs) are split by character."""
    words: List[Tuple[str, Run, bool]] = []   # (word, run, space_before)
    pending_space = False
    for run in runs:
        for tok in re.findall(r"\S+|\s+", safe(run.text)):
            if tok.isspace():
                pending_space = True
                continue
            words.append((tok, run, pending_space))
            pending_space = False
    lines: List[List[Tuple[str, Run]]] = []
    cur: List[Tuple[str, Run]] = []
    cur_w, limit = 0.0, first_w
    for word, run, space in words:
        sp = _width(pdf, run, " ") if (space and cur) else 0.0
        ww = _width(pdf, run, word)
        if cur and cur_w + sp + ww > limit:
            lines.append(cur)
            cur, cur_w, limit, sp = [], 0.0, rest_w, 0.0
        if ww > limit:  # hard split a long token
            chunk = ""
            for ch in word:
                if _width(pdf, run, chunk + ch) + cur_w + sp > limit and (chunk or cur):
                    cur.append(((" " if sp else "") + chunk, run))
                    lines.append(cur)
                    cur, cur_w, limit, sp, chunk = [], 0.0, rest_w, 0.0, ""
                chunk += ch
            word, ww = chunk, _width(pdf, run, chunk)
        cur.append(((" " if sp else "") + word, run))
        cur_w += sp + ww
    if cur:
        lines.append(cur)
    return lines


def _line_width(pdf: Doc, line: List[Tuple[str, Run]]) -> float:
    return sum(_width(pdf, run, text) for text, run in line)


class Column:
    """One vertical column with its own cursor; breaks onto later pages on its own."""

    def __init__(self, pdf: Doc, x: float, w: float, y: float, top_next: float, bottom: float,
                 fg: Tuple[int, int, int] = INK, muted: Tuple[int, int, int] = MUTED, lhf: float = 1.3):
        self.pdf, self.x, self.w, self.y = pdf, x, w, y
        self.page = pdf.page
        self.top_next, self.bottom = top_next, bottom
        self.fg, self.muted = fg, muted
        self.lhf = lhf  # line height as a multiple of the font size

    def child(self, x: float, w: float, **kw) -> "Column":
        """A column at the same page and height (a label column, a table cell, the body beside a date)."""
        col = Column(self.pdf, x, w, self.y, self.top_next, self.bottom, kw.get("fg", self.fg),
                     kw.get("muted", self.muted), self.lhf)
        col.page = self.page
        return col

    def sync(self, *others: "Column") -> None:
        """Move this column's cursor to the lowest point reached by `others` (page first, then height)."""
        page, y = max((c.page, c.y) for c in others)
        self.page, self.y = page, y

    def activate(self) -> None:
        self.pdf.page = self.page

    def break_page(self) -> None:
        self.page += 1
        while len(self.pdf.pages) < self.page:
            self.pdf.page = len(self.pdf.pages)
            self.pdf.new_page()
        self.pdf.page = self.page
        self.y = self.top_next

    def ensure(self, h: float) -> None:
        """Make room for h mm: move to the next page (creating it if needed) when this one is full."""
        if self.y + h <= self.bottom + 1e-6:
            self.activate()
            return
        self.break_page()

    def line_h(self, size: float) -> float:
        return size * PT * self.lhf

    def write(self, runs: Sequence[Run], *, indent: float = 0.0, first_w: Optional[float] = None,
              align: str = "L", lh: Optional[float] = None, gutter_mark=None,
              on_first: Optional[Callable[[float, float], None]] = None) -> None:
        """Wrapped text; `first_w` narrows only the first line (room for a right-aligned date); `on_first(y, lh)`
        draws something beside the first line (a bullet, a date) once its page and height are final."""
        runs = [r for r in runs if r.text]
        if not runs:
            return
        size = max(r.size for r in runs)
        lh = lh or self.line_h(size)
        width = self.w - indent
        lines = _wrap_runs(self.pdf, runs, first_w if first_w is not None else width, width)
        n = len(lines)
        room = max(0, int((self.bottom - self.y) / lh + 1e-6))
        split_at = -1
        if n > room:
            page_lines = int((self.bottom - self.top_next) / lh + 1e-6)
            if (n <= 4 or room < 2) and n <= page_lines:
                self.break_page()                 # short paragraph / orphan: start it on the next page
            elif n - room == 1:
                split_at = room - 1 if room - 1 >= 2 else 0   # widow: carry two lines over, not one
                if split_at == 0:
                    self.break_page()
                    split_at = -1
        for i, line in enumerate(lines):
            if i == split_at:
                self.break_page()
            self.ensure(lh)
            if i == 0 and on_first:
                on_first(self.y, lh)
            total = _line_width(self.pdf, line)
            x = self.x + indent
            if align == "C":
                x = self.x + indent + (width - total) / 2
            elif align == "R":
                x = self.x + self.w - total
            for text, run in line:
                self.pdf.use(run)
                w = self.pdf.get_string_width(text)
                self.pdf.set_xy(x, self.y)
                self.pdf.cell(w, lh, text, link=run.link or "")
                x += w
            if gutter_mark:
                gutter_mark(self.y, lh)
            self.y += lh
        self.pdf.set_char_spacing(0)

    def right_text(self, run: Run, y: float, lh: float) -> None:
        self.pdf.use(run)
        text = safe(run.text)
        w = self.pdf.get_string_width(text)
        self.pdf.set_xy(self.x + self.w - w, y)
        self.pdf.cell(w, lh, text)

    def gap(self, h: float) -> None:
        self.y += h


# --------------------------------------------------------------------------------------------------------
# Resume rendering
# --------------------------------------------------------------------------------------------------------

class ResumeWriter:
    """Draws one resume. Each piece of a section (`templates.pieces`: an entry, a list item, a skill group, a
    paragraph) is kept on one page when it fits on one, and a heading stays with its first piece. The page each
    piece starts on is recorded in `plan` (section key -> page per piece), which the HTML preview and the DOCX
    follow. `fit` is a `templates.FIT_STEPS` level, `breaks` the sections that must start a new page."""

    def __init__(self, resume: Resume, template_id: str, accent: str = "", compact: bool = False,
                 style: Optional[StyleConfig] = None, fit: int = 0, breaks: Sequence[str] = ()):
        self.resume = resume
        self.style = style
        self.t = tpl.get(template_id)
        self.look = lk = tpl.look(self.t, style, accent, compact, fit)
        self.breaks = set(breaks)
        self.plan: Dict[str, List[int]] = {}
        self.starts: Dict[str, Tuple[str, int, float]] = {}   # key -> (column, page, y) where the section starts
        self.forced: List[str] = []                            # breaks that really started a new page
        self.main_top = 0.0                                    # where the main column starts on page 1
        self.last_fill = 1.0                                   # share of the last page's height in use
        self.m = tpl.Metrics(lk.margin, lk.lh, lk.gap, lk.size)
        self.pw, self.ph = lk.page_w, lk.page_h
        self.acc = _rgb(lk.accent)
        self.tint = _rgb(lk.tint)
        self.tint2 = _rgb(lk.tint2)
        self.ink, self.muted = _rgb(lk.ink), _rgb(lk.muted)
        self.hc = _rgb(lk.heading_color) if lk.heading_color else None   # None: each heading style's own colour
        self.hs = lk.heading_scale
        self.size = self.m.size
        self.margin = self.m.margin
        self.g = self.m.gap          # vertical rhythm multiplier
        self.number = 0              # section counter for "numbered" headings
        self.pdf = Doc(size=(self.pw, self.ph))
        self.font = self.pdf.family(lk.body)
        self.name_font = self.pdf.family(lk.name)
        self.head_font = self.pdf.family(lk.heading)
        self.scratch = Doc(size=(self.pw, self.ph))   # blocks are drawn here first to measure their height
        for spec in (lk.body, lk.name, lk.heading):
            self.scratch.family(spec)
        self.scratch.add_page()
        self.pdf.set_title(safe(f"{resume.name} - Resume"))
        self.pdf.set_author(safe(resume.name))
        self.pdf.set_creator("SatyaSetu AI ResumeGrill")
        self.pdf.set_subject(safe(clean(resume.personal.title) or "Resume"))
        self.pages = 0

    # -- text helpers ----------------------------------------------------------------------------
    def run(self, text: str, style: str = "", color=None, size: Optional[float] = None, link: str = "",
            family: Optional[str] = None, spacing: float = 0.0) -> Run:
        return Run(text, style, color or self.col.fg, size or self.size, family or self.font, link, spacing)

    def column(self, x: float, w: float, y: float, top_next: float, bottom: float, fg=None, muted=None) -> Column:
        return Column(self.pdf, x, w, y, top_next, bottom, fg or self.ink, muted or self.muted, self.m.lh)

    @property
    def lh(self) -> float:
        return self.size * PT * self.m.lh

    # -- keep-together blocks ---------------------------------------------------------------------
    def measure(self, like: Column, draw: Callable[[Column], None]) -> float:
        """Height (mm) of what `draw` puts in a column as wide as `like`, drawn on the scratch page."""
        real_pdf, real_col = self.pdf, getattr(self, "col", like)
        probe = Column(self.scratch, like.x, like.w, 0.0, 0.0, 1e9, like.fg, like.muted, like.lhf)
        probe.page = self.scratch.page
        self.pdf = self.scratch
        try:
            draw(probe)
        finally:
            self.pdf, self.col = real_pdf, real_col
        return probe.y

    def block(self, col: Column, draw: Callable[[Column], None]) -> Tuple[int, float]:
        """Draw a block that is kept on one page: when it does not fit below but fits on a fresh page, it starts on
        the next page (a block taller than a page flows on, split by `Column.write`). Returns (page, y) of its top."""
        h = self.measure(col, draw)
        if h <= col.bottom - col.top_next + 1e-6 and col.y + h > col.bottom + 1e-6:
            col.break_page()
        col.activate()
        start = (col.page, col.y)
        draw(col)
        return start

    # -- header ----------------------------------------------------------------------------------
    def _contact_runs(self, color, sep: str = "  |  ") -> List[Run]:
        runs: List[Run] = []
        for i, c in enumerate(contacts(self.resume)):
            if i:
                runs.append(self.run(sep, color=_tint(color, 0.45), size=self.size - 0.5))
            runs.append(self.run(c.text, color=color, size=self.size - 0.5, link=c.url))
        return runs

    def _name_runs(self, color) -> List[Run]:
        name = self.resume.name.upper() if self.t.caps_name else self.resume.name
        size = self.size * (2.0 if self.t.caps_name else 2.25)
        return [Run(name, "B", color, size, self.name_font, spacing=0.6 if self.t.caps_name else 0.0)]

    def _title_runs(self, color) -> List[Run]:
        title = clean(self.resume.personal.title)
        return [Run(title, "", color, self.size + 1.2, self.font)] if title else []

    def _stack(self, col: Column, align: str, name_color, fg, contact_color, indent: float = 0.0) -> None:
        col.write(self._name_runs(name_color), align=align, indent=indent)
        col.gap(0.6)
        col.write(self._title_runs(fg), align=align, indent=indent)
        col.gap(0.6)
        col.write(self._contact_runs(contact_color), align=align, indent=indent)

    def header(self, col: Column) -> None:
        """Draw the name block at the top of page 1 across `col` (full width)."""
        self.col = col
        style = self.t.header
        pdf = self.pdf
        pad = self.margin
        if style in ("band", "tint"):
            # Measure first, then paint the band behind the text.
            fg = WHITE if style == "band" else self.ink
            name_color = WHITE if style == "band" else self.acc
            start = col.y
            h = 0.0
            for runs in (self._name_runs(name_color), self._title_runs(fg), self._contact_runs(fg)):
                if runs:
                    size = max(r.size for r in runs)
                    h += len(_wrap_runs(pdf, runs, col.w, col.w)) * col.line_h(size) + 0.6
            band_h = start + h + pad * 0.5
            pdf.set_fill_color(*(self.acc if style == "band" else self.tint))
            pdf.rect(0, 0, self.pw, band_h, style="F")
            if style == "tint":
                pdf.set_fill_color(*self.acc)
                pdf.rect(0, band_h - 0.9, self.pw, 0.9, style="F")
            col.y = start + 1.5
            self._stack(col, "L", name_color, fg, fg if style == "band" else self.muted)
            col.y = band_h + 5.0
            return
        if style == "split":
            left_w = col.w * 0.58
            left = col.child(col.x, left_w)
            left.write(self._name_runs(self.acc))
            left.gap(0.6)
            left.write(self._title_runs(self.muted))
            right = col.child(col.x + left_w + 4, col.w - left_w - 4)
            self.col = right
            for c in contacts(self.resume):
                right.write([self.run(c.text, color=self.muted, size=self.size - 0.5, link=c.url)], align="R")
            self.col = col
            col.y = max(left.y, right.y) + 1.6
            pdf.set_draw_color(*self.acc)
            pdf.set_line_width(0.6)
            pdf.line(col.x, col.y, col.x + col.w, col.y)
            col.y += 4.5
            return
        if style == "monogram":
            side = self.size * 1.75
            start = col.y
            mono = tpl.initials(self.resume.name)
            if mono:
                pdf.set_fill_color(*self.acc)
                pdf.rect(col.x, start, side, side, style="F", round_corners=True, corner_radius=1.2)
                run = Run(mono, "B", WHITE, self.size * 1.55, self.name_font, spacing=0.3)
                w = _width(pdf, run, mono)
                pdf.use(run)
                pdf.set_xy(col.x + (side - w) / 2, start + (side - run.size * PT) / 2)
                pdf.cell(w, run.size * PT, mono)
                pdf.set_char_spacing(0)
            text = col.child(col.x + (side + 4.5 if mono else 0), col.w - (side + 4.5 if mono else 0))
            self._stack(text, "L", self.acc, self.muted, self.muted)
            col.y = max(text.y, start + side) + 4.0
            return
        if style == "rule_stack":
            col.write(self._name_runs(self.acc))
            col.gap(0.6)
            col.write(self._title_runs(self.muted))
            col.gap(1.4)
            pdf.set_fill_color(*self.acc)
            pdf.rect(col.x, col.y, col.w, 1.1, style="F")
            col.gap(2.6)
            col.write(self._contact_runs(self.muted))
            col.y += 4.0
            return
        if style == "boxed":
            start = col.y
            inner = col.child(col.x + 4, col.w - 8)
            inner.y = start + 3.2
            self._stack(inner, "C", self.acc, self.muted, self.muted)
            end = inner.y + 2.4
            pdf.set_draw_color(*self.acc)
            pdf.set_line_width(0.45)
            pdf.rect(col.x, start, col.w, end - start, round_corners=True, corner_radius=1.0)
            col.y = end + 4.5
            return
        align = {"center": "C", "right": "R"}.get(style, "L")
        start = col.y
        indent = 3.2 if style == "left" else 0.0
        self._stack(col, align, self.acc, self.muted, self.muted, indent)
        if style == "left":
            pdf.set_fill_color(*self.acc)
            pdf.rect(col.x, start, 1.2, col.y - start, style="F")
        col.y += 4.0

    def side_header(self, col: Column) -> None:
        """Name block inside a solid side column (Accent Sidebar Pro, Designer Portfolio)."""
        self.col = col
        name = self._name_runs(col.fg)
        for r in name:
            r.size = self.size * 1.75
        col.write(name)
        col.gap(0.6)
        col.write(self._title_runs(col.fg))
        col.gap(1.5)
        for c in contacts(self.resume):
            col.write([self.run(c.text, color=col.fg, size=self.size - 0.6, link=c.url)])
        col.gap(3.5)

    # -- sections --------------------------------------------------------------------------------
    def heading(self, title: str, style: str, number: int) -> None:
        col, pdf, h = self.col, self.pdf, style
        size = (self.size + 1.4) * self.hs
        lh = size * PT * 1.3
        col.ensure(lh + 3 + self.lh * 2)  # never strand a heading at the foot of a page
        light = col.fg == WHITE
        acc = WHITE if light else self.acc
        dark = WHITE if light else (43, 43, 43)
        caps = h in ("caps_rule", "plain", "bar", "band", "boxed", "double", "smallcaps", "numbered", "tag",
                     "rule_after")
        text = title.upper() if caps else title
        spacing = 0.5 if h in ("caps_rule", "bar", "band", "boxed", "double", "numbered", "tag", "rule_after") \
            else 1.2 if h == "plain" else 0.0
        color = acc if (light or not self.hc) else self.hc
        run = Run(text, "B", color, size - (1.3 if caps else 0) * self.hs, self.head_font, spacing=spacing)
        if h == "smallcaps":
            run = Run(text, "", color, size - 0.4 * self.hs, self.head_font, spacing=0.5)
        x0, y0 = col.x, col.y
        tw = _width(pdf, run, safe(text))
        if h == "band":
            pdf.set_fill_color(*(self.tint if not light else _tint(self.acc, .2)))
            pdf.rect(x0, y0, col.w, lh + 1.2, style="F")
            col.y += 0.6
            col.write([run], indent=2.0, lh=lh)
            col.y += 0.6
        elif h == "bar":
            pdf.set_fill_color(*acc)
            pdf.rect(x0, y0 + 0.4, 1.3, lh - 0.8, style="F")
            col.write([run], indent=3.2, lh=lh)
        elif h == "boxed":
            pdf.set_draw_color(*acc)
            pdf.set_line_width(0.35)
            pdf.rect(x0, y0, min(tw + 5, col.w), lh + 1.2)
            col.y += 0.6
            col.write([run], indent=2.5, lh=lh)
            col.y += 0.6
        elif h == "tag":
            pdf.set_fill_color(*(WHITE if light else self.acc))
            pdf.rect(x0, y0, min(tw + 4.4, col.w), lh + 0.8, style="F", round_corners=True, corner_radius=0.8)
            run.color = self.acc if light else WHITE
            col.y += 0.4
            col.write([run], indent=2.2, lh=lh)
            col.y += 0.4
        elif h == "dot":
            pdf.set_fill_color(*acc)
            d = size * PT * 0.55
            pdf.ellipse(x0, y0 + (lh - d) / 2, d, d, style="F")
            col.write([run], indent=d + 1.8, lh=lh)
        elif h == "double":
            pdf.set_draw_color(*dark)
            pdf.set_line_width(0.3)
            pdf.line(x0, y0, x0 + col.w, y0)
            col.y += 0.6
            col.write([run], align="C", lh=lh)
            pdf.line(x0, col.y + 0.3, x0 + col.w, col.y + 0.3)
            col.y += 0.6
        elif h == "numbered":
            num = Run(f"{number:02d}   ", "B", acc, run.size, self.head_font)
            run.color = WHITE if light else (self.hc or self.ink)
            col.write([num, run], lh=lh)
            pdf.set_draw_color(*(LINE if not light else _tint(self.acc, .4)))
            pdf.set_line_width(0.25)
            pdf.line(col.x, col.y + 0.3, col.x + col.w, col.y + 0.3)
            col.y += 0.6
        elif h == "rule_after":
            col.write([run], lh=lh)
            if tw + 4 < col.w:
                pdf.set_draw_color(*acc)
                pdf.set_line_width(0.3)
                pdf.line(x0 + tw + 2.5, col.y - lh / 2, x0 + col.w, col.y - lh / 2)
        else:
            col.write([run], lh=lh)
        if h in ("rule", "caps_rule", "smallcaps"):
            pdf.set_draw_color(*(acc if h == "rule" else dark if h == "caps_rule" else (136, 136, 136)))
            pdf.set_line_width(0.45 if h == "caps_rule" else 0.3 if h == "rule" else 0.2)
            pdf.line(col.x, col.y + 0.3, col.x + col.w, col.y + 0.3)
            col.y += 0.6
        elif h == "short":
            pdf.set_fill_color(*acc)
            pdf.rect(col.x, col.y + 0.2, 9, 0.9, style="F")
            col.y += 1.2
        col.gap(1.5 * max(self.g, 0.75))

    def bullets(self, items: Sequence[str], indent: float = 0.0, mark=None) -> None:
        col = self.col
        bullet_color = col.fg if col.fg == WHITE else self.acc

        def glyph(y: float, h: float, x=None) -> None:
            self.pdf.use(Run("•", "B", bullet_color, self.size, self.font))
            self.pdf.set_xy(col.x + indent + 0.8, y)
            self.pdf.cell(2.5, h, "•")

        for item in items:
            col.write([self.run(item)], indent=indent + 3.8, gutter_mark=mark, on_first=glyph)

    def chips(self, items: Sequence[str]) -> None:
        col, pdf = self.col, self.pdf
        size = self.size - 1.0
        h = size * PT * 1.75
        x = col.x
        col.ensure(h)
        solid = col.fg == WHITE
        for item in items:
            run = Run(safe(item), "", col.fg, size, self.font)
            w = _width(pdf, run, run.text) + 3.6
            w = min(w, col.w)
            if x + w > col.x + col.w + 0.01:
                x = col.x
                col.y += h + 1.2
                col.ensure(h)
            pdf.set_fill_color(*(_tint(self.acc, .25) if solid else self.tint))
            pdf.set_draw_color(*(_tint(self.acc, .45) if solid else self.tint2))
            pdf.set_line_width(0.2)
            pdf.rect(x, col.y, w, h, style="DF", round_corners=True, corner_radius=h / 2.2)
            pdf.use(run)
            pdf.set_xy(x + 1.8, col.y)
            pdf.cell(w - 3.6, h, run.text)
            x += w + 1.4
        col.y += h + 1.4

    def skills(self, sec: Section, narrow: bool, full: Optional[Section] = None) -> None:
        """`sec` may hold only some groups (one page's piece); `full` is the whole section (label widths)."""
        style, col = self.t.skills, self.col
        full = full or sec
        if style == "compact":
            col.write([self.run(", ".join(i for _, group in sec.groups for i in group))])
            return
        if style == "chips":
            for label, items in sec.groups:
                col.write([self.run(label, "B", size=self.size - 0.4)])
                col.gap(0.6)
                self.chips(items)
            return
        if style == "columns" and not narrow:
            half = (col.w - 6) / 2
            groups = list(sec.groups)
            for i in range(0, len(groups), 2):
                col.ensure(self.lh * 2)
                cells = []
                for j, (label, items) in enumerate(groups[i:i + 2]):
                    cell = col.child(col.x + j * (half + 6), half)
                    self.col = cell
                    cell.write([self.run(label, "B")])
                    cell.write([self.run(", ".join(items))])
                    cells.append(cell)
                self.col = col
                col.sync(*cells)
                col.gap(1.0)
            return
        if style == "table" and not narrow:
            label_run = lambda s: self.run(s, "B")  # noqa: E731
            lw = min(max(_width(self.pdf, label_run(lbl), safe(lbl)) for lbl, _ in full.groups) + 4, col.w * 0.36)
            for label, items in sec.groups:
                col.ensure(self.lh)
                label_col = col.child(col.x, lw - 2)
                label_col.write([label_run(label)])
                sub = col.child(col.x + lw, col.w - lw)
                sub.write([self.run(", ".join(items))])
                col.sync(label_col, sub)
                col.gap(0.6)
            return
        if style == "inline":
            runs: List[Run] = []
            for i, (label, items) in enumerate(sec.groups):
                runs += [self.run(("; " if i else "") + label + ": ", "B"), self.run(", ".join(items))]
            col.write(runs)
            return
        if style == "bullets" or (style in ("table", "columns") and narrow):
            if narrow:
                for label, items in sec.groups:
                    col.write([self.run(label, "B", size=self.size - 0.3)])
                    self.bullets(items)
                    col.gap(0.8)
            else:
                acc = self.acc

                def glyph(y: float, h: float) -> None:
                    self.pdf.use(Run("•", "B", acc, self.size, self.font))
                    self.pdf.set_xy(col.x + 0.8, y)
                    self.pdf.cell(2.5, h, "•")

                for label, items in sec.groups:
                    col.write([self.run(label + ": ", "B"), self.run(", ".join(items))], indent=3.8, on_first=glyph)
            return
        for label, items in sec.groups:  # grouped
            col.write([self.run(label + ": ", "B"), self.run(", ".join(items))])
            col.gap(0.4)

    def entry(self, e: Entry) -> None:
        col, pdf = self.col, self.pdf
        lh = self.lh
        head: List[Run] = []
        if e.title:
            head.append(self.run(e.title, "B"))
        if e.org:
            head.append(self.run((", " if e.title else "") + e.org, "I"))
        sub = " · ".join(x for x in (e.location, e.detail, e.link) if x)
        col.ensure(lh * (2 if (sub or e.bullets) else 1))
        if self.t.dates == "gutter":
            gw = 22.0
            body = col.child(col.x + gw + 2.5, col.w - gw - 2.5)
            line_x = col.x + gw + 0.3
            mark = None
            if self.t.timeline:
                def mark(y: float, h: float) -> None:
                    pdf.set_fill_color(*self.tint2)
                    pdf.rect(line_x - 0.35, y, 0.7, h, style="F")

            def first(y: float, h: float) -> None:  # the date (and timeline dot) beside the first line
                if e.date:
                    date_col = body.child(col.x, gw - 1.5)
                    date_col.y = y
                    date_col.write([self.run(e.date, color=col.muted, size=self.size - 0.8)])
                if self.t.timeline:
                    pdf.set_fill_color(*self.acc)
                    pdf.ellipse(line_x - 1.1, y + h / 2 - 1.1, 2.2, 2.2, style="F")

            outer = self.col
            self.col = body
            if head:
                body.write(head, gutter_mark=mark, on_first=first)
            elif e.date or self.t.timeline:
                body.ensure(lh)
                first(body.y, lh)
            if sub:
                body.write([self.run(sub, color=col.muted, size=self.size - 0.4)], gutter_mark=mark)
            self.bullets(e.bullets, mark=mark)
            self.col = outer
            col.page, col.y = body.page, body.y
            return
        if self.t.dates in ("inline", "below"):
            if e.date and self.t.dates == "inline":
                head.append(self.run("  ·  " + e.date, color=col.muted, size=self.size - 0.4))
            col.write(head)
            if e.date and self.t.dates == "below":
                col.write([self.run(e.date, color=col.muted, size=self.size - 0.6)])
        else:
            date_w = 0.0
            date_run = None
            if e.date:
                date_run = self.run(e.date, color=col.muted, size=self.size - 0.4)
                date_w = _width(pdf, date_run, safe(e.date)) + 3
            if head:
                col.write(head, first_w=col.w - date_w,
                          on_first=(lambda y, h: col.right_text(date_run, y, h)) if date_run else None)
            elif date_run:
                col.ensure(lh)
                col.right_text(date_run, col.y, lh)
                col.y += lh
        if sub:
            col.write([self.run(sub, color=col.muted, size=self.size - 0.4)])
        self.bullets(e.bullets)

    def piece(self, sec: Section, piece, col: Column, narrow: bool) -> None:
        """Draw one piece of a section (see templates.pieces) at the cursor of `col`."""
        self.col = col
        if sec.kind == "text":
            col.write([self.run(sec.text)])
        elif sec.kind == "skills":
            self.skills(tpl.sub_section(sec, [piece]), narrow, full=sec)
        elif sec.kind == "entries":
            self.entry(piece)
        elif sec.kind == "chips":
            if narrow or self.t.skills == "chips":
                self.chips(sec.items)
                col.y -= 1.4
            else:
                col.write([self.run(", ".join(sec.items))])
        else:
            self.bullets([piece])
        self.col = col

    def section(self, sec: Section, col: Column, narrow: bool = False, where: str = "main") -> None:
        self.number += 1
        number = self.number
        style = self.t.side_heading if narrow else self.t.heading
        if sec.key in self.breaks and where != "grid" and col.y > col.top_next + 0.5:
            col.break_page()                  # the user (or the page planner) starts this section on a new page
            self.forced.append(sec.key)
        parts = tpl.pieces(sec, self.t, narrow)
        between = 1.3 * self.g if sec.kind == "entries" else 0.0
        pages: List[int] = []
        body = col
        if style == "side_label":
            label_w = col.w * 0.22
            probe = col.child(col.x + label_w + 4, col.w - label_w - 4)
            need = max(self.lh * 3, self.measure(probe, lambda c: self.piece(sec, parts[0], c, narrow)) + 1.2)
            if need <= col.bottom - col.top_next and col.y + need > col.bottom:
                col.break_page()
            col.ensure(self.lh * 3)
            self.starts[sec.key] = (where, col.page, col.y)
            self.pdf.set_fill_color(*self.acc)
            self.pdf.rect(col.x, col.y, label_w, 0.7, style="F")
            label = col.child(col.x, label_w - 1)
            label.y += 1.6
            label.write([Run(sec.title.upper(), "B", self.hc or self.acc, (self.size - 0.6) * self.hs, self.head_font,
                             spacing=0.6)])
            body = col.child(col.x + label_w + 4, col.w - label_w - 4)
            body.y += 1.2
            pages.append(body.page)
            self.piece(sec, parts[0], body, narrow)
        else:
            def head(c: Column) -> None:
                self.col = c
                self.heading(sec.title, style, number)
                self.piece(sec, parts[0], c, narrow)

            page, y = self.block(col, head)
            self.starts[sec.key] = (where, page, y)
            pages.append(page)
        for part in parts[1:]:
            body.gap(between)
            page, _ = self.block(body, lambda c, p=part: self.piece(sec, p, c, narrow))
            pages.append(page)
        self.plan[sec.key] = pages
        if body is not col:
            col.sync(body, label)
        col.gap(3.6 * self.g)
        self.col = col

    # -- page -----------------------------------------------------------------------------------
    def render(self) -> bytes:
        pdf, t, m = self.pdf, self.t, self.margin
        blocks = visible_blocks(self.resume, self.style)
        main_keys, side_keys = tpl.arrange(t, list(blocks), self.look.order)
        layout = tpl.layout_of(t, side_keys)
        content_w = self.pw - 2 * m
        bottom = self.ph - m
        two = layout in ("sidebar_left", "sidebar_right")
        side_w = content_w * t.side_w if two else 0.0
        gap = 6.0
        main_w = content_w - side_w - (gap if two else 0)
        side_x = m if t.layout == "sidebar_left" else m + main_w + gap
        main_x = m + side_w + gap if t.layout == "sidebar_left" else m
        fill = t.side_fill if two else "none"
        header_in_side = t.header == "sidebar" and two
        side_fg = WHITE if fill == "solid" else self.ink
        side_muted = _tint(self.acc, .75) if fill == "solid" else self.muted
        state = {"first_top": m}

        def paint_side(page_no: int) -> None:
            if fill in ("none", "line"):
                top = state["first_top"] if page_no == 1 else m
                x = side_x + side_w + gap / 2 if t.layout == "sidebar_left" else side_x - gap / 2
                pdf.set_draw_color(*(LINE if fill == "none" else self.acc))
                pdf.set_line_width(0.25 if fill == "none" else 0.5)
                pdf.line(x, top, x, bottom)
                return
            pad = 3.5
            if fill == "solid":  # full bleed to the page edge on its side
                x0 = 0 if t.layout == "sidebar_left" else side_x - pad
                x1 = side_x + side_w + pad if t.layout == "sidebar_left" else self.pw
                top = 0 if (page_no > 1 or header_in_side) else state["first_top"] - pad
                pdf.set_fill_color(*self.acc)
                pdf.rect(x0, top, x1 - x0, self.ph - top, style="F")
            else:
                top = (state["first_top"] if page_no == 1 else m) - pad
                pdf.set_fill_color(*self.tint)
                pdf.rect(side_x - pad, top, side_w + 2 * pad, bottom - top + pad, style="F",
                         round_corners=True, corner_radius=1.5)

        pdf.add_page()
        full = self.column(m, content_w, m, m, bottom)
        if not header_in_side:
            self.header(full)
        state["first_top"] = full.y
        if two:
            paint_side(1)
        pdf.on_new_page = paint_side if two else None

        if layout == "top_grid":
            n = len(side_keys)
            cell_gap = 5.0
            cell_w = (content_w - cell_gap * (n - 1)) / n
            cells = []
            for i, key in enumerate(side_keys):
                cell = full.child(m + i * (cell_w + cell_gap), cell_w)
                self.section(blocks[key], cell, narrow=True, where="grid")
                cells.append(cell)
            full.sync(*cells)
            full.y -= 3.6 * self.g - 1.0
            full.ensure(6)
            pdf.set_draw_color(*LINE)
            pdf.set_line_width(0.25)
            pdf.line(m, full.y, m + content_w, full.y)
            full.y += 4.0
            main = full.child(m, content_w)
            self.main_top = main.y if main.page == 1 else m
            columns = [main]
            for key in main_keys:
                self.section(blocks[key], main)
        else:
            main = self.column(main_x, main_w, full.y, m, bottom)
            self.main_top = main.y
            columns = [main]
            for key in main_keys:
                self.section(blocks[key], main)
            if two:
                inset = 3.5 if fill == "solid" else 0.0
                side = self.column(side_x + inset, side_w - inset, full.y + (2.0 if fill in ("tint", "solid") else 0),
                                   m + 2, bottom, side_fg, side_muted)
                side.page = 1
                pdf.page = 1
                if header_in_side:
                    self.side_header(side)
                for key in side_keys:
                    self.section(blocks[key], side, narrow=True, where="side")
                columns.append(side)
        pdf.page = len(pdf.pages)
        self.pages = len(pdf.pages)
        if self.pages > 1:   # how much of the last page is used (the tallest column on it)
            fills = [(c.y - c.top_next) / max(1.0, c.bottom - c.top_next) for c in columns if c.page == self.pages]
            self.last_fill = max(fills) if fills else 0.0
        return bytes(pdf.output())

    def split_candidates(self) -> List[str]:
        """Main-column sections that could start a new page (not already first on theirs), best first: on the
        fullest page, nearest the middle of its content, so an added page splits the resume evenly."""
        bottom = self.ph - self.margin
        span = bottom - self.margin
        scored = []
        for key, (where, page, y) in self.starts.items():
            top = self.main_top if page == 1 else self.margin
            if where != "main" or key in self.breaks or y <= top + 1.0:
                continue
            end = bottom if page < self.pages else self.margin + self.last_fill * span
            scored.append((-(end - top), abs(y - (top + end) / 2), key))
        return [key for *_, key in sorted(scored)]


# --------------------------------------------------------------------------------------------------------
# Pagination: page count, page-fit tightening and page breaks, shared by the PDF, the HTML preview and the DOCX
# --------------------------------------------------------------------------------------------------------

NEAR_EMPTY = 0.35   # a last page filled less than this (auto mode, not made by a page break) is tightened away


@dataclass
class Pagination:
    """How a resume is laid out on pages. Every renderer draws with `fit` and `breaks`, and the HTML preview and the
    DOCX put each section piece on the page `plan` gives it (key -> page per piece, see templates.pieces)."""
    pages: int
    fit: int                          # templates.FIT_STEPS level used (0 = the user's own spacing)
    breaks: Tuple[str, ...]           # sections that start a new page: the user's, then any added ones
    plan: Dict[str, Tuple[int, ...]]
    natural: int                      # pages at the user's spacing with only the user's breaks
    target: Optional[int]             # the page count asked for (None = auto)
    overflow: bool                    # the content needs more pages than `target`, even at the tightest fit
    can_add: bool                     # one more page can be made (a section can still start a new page)
    last_fill: float = 1.0            # share of the last page's height in use (1.0 for a single page)

    def page_of(self, key: str, index: int = 0) -> int:
        pages = self.plan.get(key) or (1,)
        return pages[min(index, len(pages) - 1)]


_CACHE: "OrderedDict[str, Pagination]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_SIZE = 96


def _writer(resume: Resume, template_id: str, compact: bool, style: Optional[StyleConfig], fit: int,
            breaks: Sequence[str]) -> ResumeWriter:
    writer = ResumeWriter(resume, template_id, "", compact, style, fit=fit, breaks=breaks)
    writer.render()
    return writer


def paginate(resume: Resume, template_id: str, compact: bool = False,
             style: Optional[StyleConfig] = None) -> Pagination:
    """Lay the resume out on pages (cached per resume / template / style):

    * auto (no target): its natural length; a nearly empty last page that no page break made is removed by
      tightening the spacing a little (templates.FIT_STEPS), never by dropping text;
    * a target below the auto count: the gentlest further fit level that meets it; if even the tightest does not,
      the fewest pages it can make, with `overflow` set (the UI says so; no text is ever removed);
    * a target above it: at the auto spacing, sections start new pages (the split nearest the middle of the
      fullest page first) until the target is met or no section is left to move;
    * the user's `page_break_before` sections always start a new page."""
    key = hashlib.sha1(json.dumps([resume.to_dict(), template_id, bool(compact), style.to_dict() if style else None],
                                  sort_keys=True, default=str).encode()).hexdigest()
    with _CACHE_LOCK:
        if key in _CACHE:
            _CACHE.move_to_end(key)
            return _CACHE[key]
    target = clamp_pages(style.target_pages) if style else None
    manual = tuple(dict.fromkeys(style.page_break_before)) if style else ()
    base = _writer(resume, template_id, compact, style, 0, manual)
    # Auto: the natural layout, unless its last page is nearly empty and no page break made it; then the gentlest
    # fit level that drops that page. This is also what + Add Page / - Remove Page start from.
    auto = base
    if base.pages > len(base.forced) + 1 and base.last_fill < NEAR_EMPTY:
        for fit in range(1, len(tpl.FIT_STEPS)):
            trial = _writer(resume, template_id, compact, style, fit, manual)
            if trial.pages < base.pages:
                auto = trial
                break
    chosen, breaks = auto, list(manual)
    if target is not None and target < auto.pages:
        for fit in range(auto.look.fit + 1, len(tpl.FIT_STEPS)):
            trial = _writer(resume, template_id, compact, style, fit, manual)
            if trial.pages < chosen.pages:
                chosen = trial
            if trial.pages <= target:
                break
    elif target is not None and target > auto.pages:
        fit = auto.look.fit   # keep the spacing the user saw; sections move to the new pages
        for _ in range(2 * MAX_PAGES):
            if chosen.pages >= target:
                break
            trials = []
            for cand in chosen.split_candidates()[:4]:
                trial = _writer(resume, template_id, compact, style, fit, breaks + [cand])
                if trial.pages <= target:
                    trials.append((trial, cand))
                    if trial.pages > chosen.pages:
                        break
            if not trials:
                break
            # A split that adds a page, else the first that still fits (it moves content on; the next adds one).
            trial, cand = max(trials, key=lambda tc: tc[0].pages)
            chosen, breaks = trial, breaks + [cand]
    pages = chosen.pages
    result = Pagination(
        pages=pages, fit=chosen.look.fit, breaks=tuple(breaks), plan={k: tuple(v) for k, v in chosen.plan.items()},
        natural=base.pages, target=target, overflow=target is not None and pages > target,
        can_add=pages < MAX_PAGES and bool(chosen.split_candidates()), last_fill=chosen.last_fill)
    with _CACHE_LOCK:
        _CACHE[key] = result
        while len(_CACHE) > _CACHE_SIZE:
            _CACHE.popitem(last=False)
    return result


def render_resume_pdf(resume: Resume, template_id: str, accent: str = "", compact: bool = False,
                      style: Optional[StyleConfig] = None) -> bytes:
    """The resume as PDF bytes in the chosen template, on the StyleConfig's page size (A4 by default), laid out on
    the pages `paginate` chose (the same ones the preview and the DOCX show)."""
    layout = paginate(resume, template_id, compact, style)
    return ResumeWriter(resume, template_id, accent, compact, style, fit=layout.fit, breaks=layout.breaks).render()


def count_pages(resume: Resume, template_id: str, compact: bool = False, style: Optional[StyleConfig] = None) -> int:
    """How many pages (of the StyleConfig's page size) the PDF of this resume takes: drives the page indicator and
    the preview's sheets."""
    return paginate(resume, template_id, compact, style).pages


# --------------------------------------------------------------------------------------------------------
# Interview Prep Kit PDF
# --------------------------------------------------------------------------------------------------------

SECTION_COLORS = {
    "Skills": (31, 81, 48), "Projects": (55, 48, 163), "Experience": (31, 58, 95),
    "Technical": (122, 31, 43), "HR & Behavioral": (51, 65, 85),
}


def render_prep_kit_pdf(result: GrillResult, notes: Sequence[Tuple[str, str]] = ()) -> bytes:
    """A printable A4 study sheet, organised by section: every question with its spoken answer, what it tests, the
    follow-up and tips; then the Grill Assistant replies the user saved (`notes`: (request, reply) pairs)."""
    pdf = Doc(footer_text="ResumeGrill Interview Prep Kit")
    pdf.set_title("Interview Prep Kit")
    pdf.set_creator("SatyaSetu AI ResumeGrill")
    m = 16.0
    pdf.add_page()
    col = Column(pdf, m, PAGE_W - 2 * m, m, m, PAGE_H - 16, lhf=1.36)
    accent = (55, 48, 163)
    col.write([Run("Interview Prep Kit", "B", accent, 20)])
    who = " · ".join(x for x in (result.candidate_name, result.target_role, f"{result.difficulty} level") if x)
    col.write([Run(who, "", MUTED, 10.5)])
    col.gap(1)
    counts = ", ".join(f"{s}: {n}" for s, n in result.counts().items() if n)
    col.write([Run(f"{len(result.questions)} questions  ·  {counts}", "", MUTED, 9.5)])
    if result.sections_found:
        col.write([Run("Sections found in the resume: " + ", ".join(result.sections_found), "", MUTED, 9.5)])
    for note in result.notes:
        col.write([Run("Note: " + note, "I", MUTED, 9.5)])
    col.gap(2)
    col.write([Run("How to use: read each question aloud, answer it yourself first, then compare with the ideal "
                   "answer. Speak it in your own words; never claim numbers you cannot back up.", "I", MUTED, 9.5)])
    col.gap(4)
    number = 0
    for section in QA_SECTIONS:
        questions = [q for q in result.questions if q.section == section]
        if not questions:
            continue
        color = SECTION_COLORS.get(section, accent)
        col.ensure(40)
        pdf.set_fill_color(*_tint(color, .88))
        pdf.rect(m, col.y, PAGE_W - 2 * m, 9, style="F")
        col.y += 1.6
        col.write([Run(f"{section.upper()}  ({len(questions)})", "B", color, 12, spacing=0.4)], indent=3)
        col.gap(4)
        for q in questions:
            number += 1
            col.ensure(30)
            col.write([Run(f"Q{number}.  ", "B", color, 11), Run(f"{q.section}  ·  {q.difficulty}", "B", color, 9)])
            pdf.set_draw_color(*_tint(color, .6))
            pdf.set_line_width(0.25)
            pdf.line(m, col.y + 0.4, PAGE_W - m, col.y + 0.4)
            col.gap(1.6)
            col.write([Run(q.question, "B", INK, 10.5)])
            col.gap(1.2)
            col.write([Run("Ideal spoken answer", "B", color, 9)])
            for para in [p for p in q.best_answer.split("\n") if p.strip()]:
                col.write([Run(para.strip(), "", INK, 10)])
                col.gap(0.8)
            if q.what_they_test:
                col.write([Run("What they test: ", "B", INK, 9.5), Run(q.what_they_test, "", MUTED, 9.5)])
            if q.follow_up:
                col.write([Run("Likely follow-up: ", "B", INK, 9.5), Run(q.follow_up, "", MUTED, 9.5)])
            if q.tip:
                col.write([Run("Tip: ", "B", INK, 9.5), Run(q.tip, "I", MUTED, 9.5)])
            col.gap(5)
    if notes:
        color = (15, 118, 110)
        col.ensure(40)
        pdf.set_fill_color(*_tint(color, .88))
        pdf.rect(m, col.y, PAGE_W - 2 * m, 9, style="F")
        col.y += 1.6
        col.write([Run(f"SAVED FROM GRILL ASSISTANT  ({len(notes)})", "B", color, 12, spacing=0.4)], indent=3)
        col.gap(4)
        for i, (request, reply) in enumerate(notes, 1):
            col.ensure(24)
            col.write([Run(f"{i}.  ", "B", color, 10.5), Run(request.strip(), "B", INK, 10.5)])
            col.gap(1.2)
            if not drawable(reply) or not drawable(request):
                col.write([Run("This reply is in a script the PDF fonts cannot draw (e.g. Devanagari). It is kept in "
                               "full in the Markdown Prep Kit.", "I", MUTED, 9.5)])
                col.gap(4)
                continue
            for para in [p for p in reply.split("\n") if p.strip()]:
                col.write([Run(para.strip().lstrip("#").strip(), "", INK, 10)])
                col.gap(0.8)
            col.gap(4)
    return bytes(pdf.output())
