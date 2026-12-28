"""Selectable-text PDF renderer for all 25 templates, and the Interview Prep Kit PDF.

Pure Python (fpdf2, already a dependency), so it runs on Streamlit Community Cloud with no system libraries. Text is
real text in the standard PDF core fonts (Helvetica / Times, cp1252), so ATS parsers and copy/paste read it.

A small layout engine sits on top of fpdf2:
  * `Run` / `_wrap_runs`: word-wrapping of mixed bold / italic / coloured / linked text;
  * `Column`: one column of the page with its own cursor and page index. Each column breaks onto the next page by
    itself, so a two-column template flows its main column and its side column independently, and long resumes
    continue cleanly on page 2+ (headings are never left alone at the bottom of a page).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from fpdf import FPDF

from src.resume_grill import templates as tpl
from src.resume_grill.schema import Entry, GrillResult, Resume, Section, build_blocks, clean, contacts

PAGE_W, PAGE_H = 210.0, 297.0  # A4, mm
PT = 0.3528                     # mm per point
FAMILY = {"sans": "Helvetica", "serif": "Times"}
INK = (31, 35, 40)
MUTED = (85, 93, 102)
WHITE = (255, 255, 255)

# Characters outside cp1252 that resumes often contain, mapped to close equivalents.
_REPLACE = {
    "₹": "Rs. ", "‐": "-", "‑": "-", "‒": "-", "−": "-", " ": " ", " ": " ",
    " ": " ", "​": "", "→": "->", "←": "<-", "≤": "<=", "≥": ">=", "≈": "~",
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
    def __init__(self, footer_text: str = ""):
        super().__init__(unit="mm", format="A4")
        self.core_fonts_encoding = "cp1252"
        self.set_auto_page_break(False)
        self.c_margin = 0
        self.footer_text = footer_text
        self.on_new_page = None  # callback(page_no) for sidebar fills

    def footer(self) -> None:
        if not self.footer_text:
            return
        self.set_font("Helvetica", "", 8)
        self.set_text_color(*MUTED)
        self.set_xy(0, PAGE_H - 10)
        self.cell(PAGE_W, 4, safe(f"{self.footer_text}  ·  Page {self.page_no()}"), align="C")

    def new_page(self) -> None:
        self.add_page()
        if self.on_new_page:
            self.on_new_page(self.page)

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
                 fg: Tuple[int, int, int] = INK, muted: Tuple[int, int, int] = MUTED):
        self.pdf, self.x, self.w, self.y = pdf, x, w, y
        self.page = pdf.page
        self.top_next, self.bottom = top_next, bottom
        self.fg, self.muted = fg, muted

    def activate(self) -> None:
        self.pdf.page = self.page

    def ensure(self, h: float) -> None:
        """Make room for h mm: move to the next page (creating it if needed) when this one is full."""
        if self.y + h <= self.bottom:
            self.activate()
            return
        self.page += 1
        while len(self.pdf.pages) < self.page:
            self.pdf.page = len(self.pdf.pages)
            self.pdf.new_page()
        self.pdf.page = self.page
        self.y = self.top_next

    def write(self, runs: Sequence[Run], *, indent: float = 0.0, first_w: Optional[float] = None,
              align: str = "L", lh: Optional[float] = None, gutter_mark=None) -> None:
        """Wrapped text; `first_w` narrows only the first line (room for a right-aligned date)."""
        if not runs:
            return
        size = max(r.size for r in runs)
        lh = lh or size * PT * 1.38
        width = self.w - indent
        lines = _wrap_runs(self.pdf, runs, first_w if first_w is not None else width, width)
        for line in lines:
            self.ensure(lh)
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
    def __init__(self, resume: Resume, template_id: str, accent: str = ""):
        self.resume = resume
        self.t = tpl.get(template_id)
        self.acc = _rgb(tpl.accent_for(self.t, accent))
        self.tint = _tint(self.acc, 0.9)
        self.tint2 = _tint(self.acc, 0.72)
        self.font = FAMILY[self.t.font]
        self.name_font = FAMILY[self.t.name_font]
        self.size = self.t.size
        self.margin = 12.0 if self.size <= 9.5 else 14.0
        self.pdf = Doc()
        self.pdf.set_title(safe(f"{resume.name} - Resume"))
        self.pdf.set_author(safe(resume.name))
        self.pdf.set_creator("SatyaSetu AI ResumeGrill")
        self.pdf.set_subject(safe(clean(resume.personal.title) or "Resume"))

    # -- text helpers ----------------------------------------------------------------------------
    def run(self, text: str, style: str = "", color=None, size: Optional[float] = None, link: str = "",
            family: Optional[str] = None, spacing: float = 0.0) -> Run:
        return Run(text, style, color or self.col.fg, size or self.size, family or self.font, link, spacing)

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

    def header(self, col: Column) -> None:
        """Draw the name block at the top of page 1 across `col` (full width)."""
        self.col = col
        style = self.t.header
        pdf = self.pdf
        if style in ("band", "tint"):
            # Measure first, then paint the band behind the text.
            fg = WHITE if style == "band" else INK
            name_color = WHITE if style == "band" else self.acc
            start = col.y
            probe = Column(pdf, col.x, col.w, start, 0, PAGE_H)
            h = 0.0
            for runs in (self._name_runs(name_color), self._title_runs(fg), self._contact_runs(fg)):
                if runs:
                    size = max(r.size for r in runs)
                    h += len(_wrap_runs(pdf, runs, probe.w, probe.w)) * size * PT * 1.38 + 0.8
            top = 0.0
            band_h = start + h + 7.0
            pdf.set_fill_color(*(self.acc if style == "band" else self.tint))
            pdf.rect(0, top, PAGE_W, band_h, style="F")
            if style == "tint":
                pdf.set_fill_color(*self.acc)
                pdf.rect(0, band_h - 0.9, PAGE_W, 0.9, style="F")
            col.y = start + 2.5
            col.write(self._name_runs(name_color))
            col.gap(0.8)
            col.write(self._title_runs(fg))
            col.gap(0.8)
            col.write(self._contact_runs(fg if style == "band" else MUTED))
            col.y = band_h + 5.0
            return
        if style == "split":
            left_w = col.w * 0.58
            left = Column(pdf, col.x, left_w, col.y, 0, PAGE_H)
            left.write(self._name_runs(self.acc))
            left.gap(0.6)
            left.write(self._title_runs(MUTED))
            right = Column(pdf, col.x + left_w + 4, col.w - left_w - 4, col.y, 0, PAGE_H)
            self.col = right
            for c in contacts(self.resume):
                right.write([self.run(c.text, color=MUTED, size=self.size - 0.5, link=c.url)], align="R")
            self.col = col
            col.y = max(left.y, right.y) + 1.6
            pdf.set_draw_color(*self.acc)
            pdf.set_line_width(0.6)
            pdf.line(col.x, col.y, col.x + col.w, col.y)
            col.y += 4.5
            return
        align = "C" if style == "center" else "L"
        start = col.y
        indent = 3.2 if style == "left" else 0.0
        col.write(self._name_runs(self.acc), align=align, indent=indent)
        col.gap(0.6)
        col.write(self._title_runs(MUTED), align=align, indent=indent)
        col.gap(0.6)
        col.write(self._contact_runs(MUTED), align=align, indent=indent)
        if style == "left":
            pdf.set_fill_color(*self.acc)
            pdf.rect(col.x, start, 1.2, col.y - start, style="F")
        col.y += 4.0

    def side_header(self, col: Column) -> None:
        """Name block inside a solid side column (Accent Sidebar Pro)."""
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
    def heading(self, title: str) -> None:
        col, pdf, h = self.col, self.pdf, self.t.heading
        size = self.size + 1.4
        lh = size * PT * 1.45
        col.ensure(lh + 3 + self.size * PT * 1.38 * 2)  # never strand a heading at the foot of a page
        acc = col.fg if col.fg == WHITE else self.acc
        dark = col.fg if col.fg == WHITE else (43, 43, 43)
        caps = h in ("caps_rule", "plain", "bar", "band", "boxed", "double", "smallcaps")
        text = title.upper() if caps else title
        spacing = 0.5 if h in ("caps_rule", "bar", "band", "boxed", "double") else 1.2 if h == "plain" else 0.0
        run = Run(text, "B", acc, size - (1.3 if caps else 0), self.font, spacing=spacing)
        if h == "smallcaps":
            run = Run(text, "", acc, size - 0.4, self.font, spacing=0.5)
        x0, y0 = col.x, col.y
        tw = _width(pdf, run, safe(text))
        if h == "band":
            pdf.set_fill_color(*(_tint(self.acc, .86) if col.fg != WHITE else _tint(self.acc, .2)))
            pdf.rect(x0, y0, col.w, lh + 1.2, style="F")
            col.y += 0.6
            col.write([run], indent=2.0)
            col.y += 0.6
        elif h == "bar":
            pdf.set_fill_color(*acc)
            pdf.rect(x0, y0 + 0.4, 1.3, lh - 0.8, style="F")
            col.write([run], indent=3.2)
        elif h == "boxed":
            pdf.set_draw_color(*acc)
            pdf.set_line_width(0.35)
            pdf.rect(x0, y0, tw + 5, lh + 1.2)
            col.y += 0.6
            col.write([run], indent=2.5)
            col.y += 0.6
        elif h == "dot":
            pdf.set_fill_color(*acc)
            d = size * PT * 0.55
            pdf.ellipse(x0, y0 + (lh - d) / 2, d, d, style="F")
            col.write([run], indent=d + 1.8)
        elif h == "double":
            pdf.set_draw_color(*dark)
            pdf.set_line_width(0.3)
            pdf.line(x0, y0, x0 + col.w, y0)
            col.y += 0.6
            col.write([run], align="C")
            pdf.line(x0, col.y + 0.3, x0 + col.w, col.y + 0.3)
            col.y += 0.6
        else:
            col.write([run])
        if h in ("rule", "caps_rule", "smallcaps"):
            pdf.set_draw_color(*(acc if h == "rule" else dark if h == "caps_rule" else (136, 136, 136)))
            pdf.set_line_width(0.45 if h == "caps_rule" else 0.3 if h == "rule" else 0.2)
            pdf.line(col.x, col.y + 0.3, col.x + col.w, col.y + 0.3)
            col.y += 0.6
        elif h == "short":
            pdf.set_fill_color(*acc)
            pdf.rect(col.x, col.y + 0.2, 9, 0.9, style="F")
            col.y += 1.2
        col.gap(1.8)

    def bullets(self, items: Sequence[str], indent: float = 0.0, mark=None) -> None:
        col = self.col
        lh = self.size * PT * 1.38
        for item in items:
            col.ensure(lh)
            bullet_color = col.fg if col.fg == WHITE else self.acc
            self.pdf.use(Run("•", "B", bullet_color, self.size, self.font))
            self.pdf.set_xy(col.x + indent + 0.8, col.y)
            self.pdf.cell(2.5, lh, "•")
            col.write([self.run(item)], indent=indent + 3.8, gutter_mark=mark)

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

    def skills(self, sec: Section, in_side: bool) -> None:
        style, col = self.t.skills, self.col
        if style == "chips":
            for label, items in sec.groups:
                col.write([self.run(label, "B", size=self.size - 0.4)])
                col.gap(0.6)
                self.chips(items)
            return
        if style == "table" and not in_side:
            label_run = lambda s: self.run(s, "B")  # noqa: E731
            lw = min(max(_width(self.pdf, label_run(lbl), safe(lbl)) for lbl, _ in sec.groups) + 4, col.w * 0.36)
            for label, items in sec.groups:
                col.ensure(self.size * PT * 1.38)
                label_col = Column(self.pdf, col.x, lw - 2, col.y, col.top_next, col.bottom, col.fg, col.muted)
                label_col.page = col.page
                label_col.write([label_run(label)])
                sub = Column(self.pdf, col.x + lw, col.w - lw, col.y, col.top_next, col.bottom, col.fg, col.muted)
                sub.page = col.page
                sub.write([self.run(", ".join(items))])
                same_page = label_col.page == sub.page
                col.page, col.y = sub.page, max(sub.y, label_col.y) if same_page else sub.y
                col.gap(0.6)
            return
        if style == "inline":
            runs: List[Run] = []
            for i, (label, items) in enumerate(sec.groups):
                runs += [self.run(("; " if i else "") + label + ": ", "B"), self.run(", ".join(items))]
            col.write(runs)
            return
        if style == "bullets" or (style == "table" and in_side):
            if in_side:
                for label, items in sec.groups:
                    col.write([self.run(label, "B", size=self.size - 0.3)])
                    self.bullets(items)
                    col.gap(0.8)
            else:
                lh = self.size * PT * 1.38
                for label, items in sec.groups:
                    col.ensure(lh)
                    self.pdf.use(Run("•", "B", self.acc, self.size, self.font))
                    self.pdf.set_xy(col.x + 0.8, col.y)
                    self.pdf.cell(2.5, lh, "•")
                    col.write([self.run(label + ": ", "B"), self.run(", ".join(items))], indent=3.8)
            return
        for label, items in sec.groups:  # grouped
            col.write([self.run(label + ": ", "B"), self.run(", ".join(items))])
            col.gap(0.4)

    def entry(self, e: Entry) -> None:
        col, pdf = self.col, self.pdf
        lh = self.size * PT * 1.38
        head: List[Run] = []
        if e.title:
            head.append(self.run(e.title, "B"))
        if e.org:
            head.append(self.run((", " if e.title else "") + e.org, "I"))
        sub = " · ".join(x for x in (e.location, e.detail, e.link) if x)
        col.ensure(lh * (2 if (sub or e.bullets) else 1))
        if self.t.dates == "gutter":
            gw = 22.0
            body = Column(pdf, col.x + gw + 2.5, col.w - gw - 2.5, col.y, col.top_next, col.bottom, col.fg,
                          col.muted)
            body.page = col.page
            line_x = col.x + gw + 0.3
            if e.date:
                date_col = Column(pdf, col.x, gw - 1.5, col.y, col.top_next, col.bottom, col.fg, col.muted)
                date_col.page = col.page
                date_col.write([self.run(e.date, color=col.muted, size=self.size - 0.8)])
            mark = None
            if self.t.timeline:
                pdf.set_fill_color(*self.acc)
                pdf.ellipse(line_x - 1.1, col.y + lh / 2 - 1.1, 2.2, 2.2, style="F")

                def mark(y: float, h: float) -> None:
                    pdf.set_fill_color(*self.tint2)
                    pdf.rect(line_x - 0.35, y, 0.7, h, style="F")
            outer = self.col
            self.col = body
            if head:
                body.write(head, gutter_mark=mark)
            if sub:
                body.write([self.run(sub, color=col.muted, size=self.size - 0.4)], gutter_mark=mark)
            self.bullets(e.bullets, mark=mark)
            self.col = outer
            col.page, col.y = body.page, body.y
            col.gap(1.6)
            return
        if self.t.dates == "inline":
            if e.date:
                head.append(self.run("  ·  " + e.date, color=col.muted, size=self.size - 0.4))
            col.write(head)
        else:
            date_w = 0.0
            if e.date:
                date_run = self.run(e.date, color=col.muted, size=self.size - 0.4)
                date_w = _width(pdf, date_run, safe(e.date)) + 3
                col.ensure(lh)
                col.right_text(date_run, col.y, lh)
            if head:
                col.write(head, first_w=col.w - date_w)
            elif e.date:
                col.y += lh
        if sub:
            col.write([self.run(sub, color=col.muted, size=self.size - 0.4)])
        self.bullets(e.bullets)
        col.gap(1.6)

    def section(self, sec: Section, col: Column, in_side: bool = False) -> None:
        self.col = col
        self.heading(sec.title)
        if sec.kind == "text":
            col.write([self.run(sec.text)])
        elif sec.kind == "skills":
            self.skills(sec, in_side)
        elif sec.kind == "entries":
            for e in sec.entries:
                self.entry(e)
            col.y -= 1.6
        elif sec.kind == "chips":
            if in_side or self.t.skills == "chips":
                self.chips(sec.items)
                col.y -= 1.4
            else:
                col.write([self.run(", ".join(sec.items))])
        else:
            self.bullets(sec.items)
        col.gap(4.2)

    # -- page -----------------------------------------------------------------------------------
    def render(self) -> bytes:
        pdf, t, m = self.pdf, self.t, self.margin
        blocks = build_blocks(self.resume)
        main_keys, side_keys = tpl.arrange(t, list(blocks))
        content_w = PAGE_W - 2 * m
        bottom = PAGE_H - m
        two = bool(side_keys)
        side_w = content_w * t.side_w if two else 0.0
        gap = 6.0
        main_w = content_w - side_w - (gap if two else 0)
        side_x = m if t.layout == "sidebar_left" else m + main_w + gap
        main_x = m + side_w + gap if t.layout == "sidebar_left" else m
        fill = t.side_fill if two else "none"
        header_in_side = t.header == "sidebar" and two
        side_fg = WHITE if fill == "solid" else INK
        side_muted = _tint(self.acc, .75) if fill == "solid" else MUTED
        state = {"first_top": m}

        def paint_side(page_no: int) -> None:
            if fill == "none":
                if two:  # thin divider between columns
                    top = state["first_top"] if page_no == 1 else m
                    x = side_x + side_w + gap / 2 if t.layout == "sidebar_left" else side_x - gap / 2
                    pdf.set_draw_color(213, 217, 222)
                    pdf.set_line_width(0.25)
                    pdf.line(x, top, x, bottom)
                return
            pad = 3.5
            if fill == "solid":  # full bleed to the page edge on its side
                x0 = 0 if t.layout == "sidebar_left" else side_x - pad
                x1 = side_x + side_w + pad if t.layout == "sidebar_left" else PAGE_W
                top = 0 if (page_no > 1 or header_in_side) else state["first_top"] - pad
                pdf.set_fill_color(*self.acc)
                pdf.rect(x0, top, x1 - x0, PAGE_H - top, style="F")
            else:
                top = (state["first_top"] if page_no == 1 else m) - pad
                pdf.set_fill_color(*self.tint)
                pdf.rect(side_x - pad, top, side_w + 2 * pad, bottom - top + pad, style="F",
                         round_corners=True, corner_radius=1.5)

        pdf.add_page()
        full = Column(pdf, m, content_w, m, m, bottom)
        if not header_in_side:
            self.header(full)
        state["first_top"] = full.y
        if two:
            paint_side(1)
        pdf.on_new_page = paint_side if two else None

        pad_in = 3.5 if fill != "none" else 0.0
        main = Column(pdf, main_x, main_w, full.y, m, bottom)
        for key in main_keys:
            self.section(blocks[key], main)
        if two:
            side = Column(pdf, side_x + (pad_in if fill == "solid" else 0), side_w - (pad_in if fill == "solid" else 0),
                          full.y + (2.0 if fill != "none" else 0), m + 2, bottom, side_fg, side_muted)
            side.page = 1
            pdf.page = 1
            if header_in_side:
                self.side_header(side)
            for key in side_keys:
                self.section(blocks[key], side, in_side=True)
        pdf.page = len(pdf.pages)
        return bytes(pdf.output())


def render_resume_pdf(resume: Resume, template_id: str, accent: str = "") -> bytes:
    """The resume as PDF bytes in the chosen template."""
    return ResumeWriter(resume, template_id, accent).render()


# --------------------------------------------------------------------------------------------------------
# Interview Prep Kit PDF
# --------------------------------------------------------------------------------------------------------

SECTION_COLORS = {
    "Skills": (31, 81, 48), "Projects": (55, 48, 163), "Experience": (31, 58, 95),
    "Technical": (122, 31, 43), "HR & Behavioral": (51, 65, 85),
}


def render_prep_kit_pdf(result: GrillResult) -> bytes:
    """A printable study sheet: every question with its spoken answer, what it tests, the follow-up and tips."""
    pdf = Doc(footer_text="ResumeGrill Interview Prep Kit")
    pdf.set_title("Interview Prep Kit")
    pdf.set_creator("SatyaSetu AI ResumeGrill")
    m = 16.0
    pdf.add_page()
    col = Column(pdf, m, PAGE_W - 2 * m, m, m, PAGE_H - 16)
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
    for i, q in enumerate(result.questions, 1):
        color = SECTION_COLORS.get(q.section, accent)
        col.ensure(30)
        y0 = col.y
        col.write([Run(f"Q{i}.  ", "B", color, 11), Run(f"{q.section}  ·  {q.difficulty}", "B", color, 9)])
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
        del y0
    return bytes(pdf.output())
