"""Editable Word (.docx) export for all 50 templates (python-docx, pure Python).

Every document is exactly the chosen page size (A4 210 x 297 mm by default; US Letter, US Legal, Executive) with the
margins, fonts, sizes, line height, colours, section order and hidden sections of `templates.look()` - the template
merged with the live editor's StyleConfig, the same numbers the HTML preview and the PDF use. Fonts are named as the
Office fonts the bundled preview / PDF fonts are metric-compatible with (Carlito = Calibri, Gelasio = Georgia,
Caladea = Cambria), so Word lays the text out the same way. The DOCX keeps each template's header style, heading
style, date placement and skills style. Two-column templates use one borderless two-cell table (side cell shaded
for "tint"/"solid" sidebars), top-grid templates a borderless row of cells, side-label headings a borderless
label | content table per section; everything else is plain paragraphs, the most ATS-friendly form. Pages follow
`render_pdf.paginate` (the same fit level, and an explicit page break before each page's first piece; a two-column
template gets one table per page), so Word breaks where the PDF and the preview do. Unicode text (including
non-Latin names) is kept as is.
"""

from __future__ import annotations

import io
from typing import List, Optional, Sequence, Tuple

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from src.resume_grill import render_pdf
from src.resume_grill import templates as tpl
from src.resume_grill.schema import (QA_SECTIONS, Entry, GrillResult, Resume, Section, StyleConfig, clean, contacts,
                                     visible_blocks)

MUTED = RGBColor(0x55, 0x5D, 0x66)
INK = RGBColor(0x1F, 0x23, 0x28)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
WORD_SINGLE = 1.15   # Word's "single" line is about 1.15 x the font size for Arial / Times


def _rgb(hex_color: str) -> RGBColor:
    return RGBColor.from_string(hex_color.lstrip("#").upper())


def _tint_hex(hex_color: str, amount: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "".join(f"{round(c + (255 - c) * amount):02X}" for c in (r, g, b))


# Word rejects properties in the wrong order ("unreadable content"), so new children go in schema order.
_PPR_SEQ = ["w:pStyle", "w:keepNext", "w:keepLines", "w:pageBreakBefore", "w:framePr", "w:widowControl",
            "w:numPr", "w:suppressLineNumbers", "w:pBdr", "w:shd", "w:tabs", "w:suppressAutoHyphens", "w:kinsoku",
            "w:wordWrap", "w:overflowPunct", "w:topLinePunct", "w:autoSpaceDE", "w:autoSpaceDN", "w:bidi",
            "w:adjustRightInd", "w:snapToGrid", "w:spacing", "w:ind", "w:contextualSpacing", "w:mirrorIndents",
            "w:suppressOverlap", "w:jc", "w:textDirection", "w:textAlignment", "w:textboxTightWrap",
            "w:outlineLvl", "w:divId", "w:cnfStyle", "w:rPr", "w:sectPr", "w:pPrChange"]
_TCPR_SEQ = ["w:cnfStyle", "w:tcW", "w:gridSpan", "w:hMerge", "w:vMerge", "w:tcBorders", "w:shd", "w:noWrap",
             "w:tcMar", "w:textDirection", "w:tcFitText", "w:vAlign", "w:hideMark"]
_BDR_SEQ = ["top", "left", "bottom", "right", "between", "bar"]
_TCBDR_SEQ = ["top", "start", "left", "bottom", "end", "right", "insideH", "insideV", "tl2br", "tr2bl"]


def _insert(parent, child, tag: str, seq: List[str]) -> None:
    existing = parent.find(qn(tag))
    if existing is not None:
        parent.remove(existing)
    parent.insert_element_before(child, *seq[seq.index(tag) + 1:])


def _shade(element, fill_hex: str) -> None:
    """Background shading for a paragraph (CT_P) or a table cell (CT_Tc)."""
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    if hasattr(element, "get_or_add_pPr"):
        _insert(element.get_or_add_pPr(), shd, "w:shd", _PPR_SEQ)
    else:
        _insert(element.get_or_add_tcPr(), shd, "w:shd", _TCPR_SEQ)


def _cell_border(cell, side: str, color_hex: str, size: int = 8) -> None:
    tcPr = cell._tc.get_or_add_tcPr()
    bdr = tcPr.find(qn("w:tcBorders"))
    if bdr is None:
        bdr = OxmlElement("w:tcBorders")
        _insert(tcPr, bdr, "w:tcBorders", _TCPR_SEQ)
    el = OxmlElement(f"w:{side}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(size))
    el.set(qn("w:space"), "0")
    el.set(qn("w:color"), color_hex)
    bdr.append(el)
    for child in sorted(list(bdr), key=lambda c: _TCBDR_SEQ.index(c.tag.split("}")[1])):
        bdr.append(child)


def _border(paragraph, side: str, color_hex: str, size: int = 8, space: int = 1) -> None:
    pPr = paragraph._p.get_or_add_pPr()
    bdr = pPr.find(qn("w:pBdr"))
    if bdr is None:
        bdr = OxmlElement("w:pBdr")
        _insert(pPr, bdr, "w:pBdr", _PPR_SEQ)
    el = OxmlElement(f"w:{side}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(size))
    el.set(qn("w:space"), str(space))
    el.set(qn("w:color"), color_hex)
    bdr.append(el)
    for child in sorted(list(bdr), key=lambda c: _BDR_SEQ.index(c.tag.split("}")[1])):
        bdr.append(child)  # re-append in schema order


def _spacing(paragraph, before: float = 0, after: float = 0, line: Optional[float] = None) -> None:
    pf = paragraph.paragraph_format
    pf.space_before = Pt(before)
    pf.space_after = Pt(after)
    if line:
        pf.line_spacing = line


def _run_shade(run, fill_hex: str) -> None:
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill_hex)
    run._r.get_or_add_rPr().append(shd)


class DocxWriter:
    def __init__(self, resume: Resume, template_id: str, accent: str = "", compact: bool = False,
                 style: Optional[StyleConfig] = None, fit: int = 0):
        self.resume = resume
        self.style = style
        self.t = tpl.get(template_id)
        self.look = lk = tpl.look(self.t, style, accent, compact, fit)
        self.m = tpl.Metrics(lk.margin, lk.lh, lk.gap, lk.size)
        self.acc_hex = lk.accent
        self.acc = _rgb(self.acc_hex)
        self.tint_hex = lk.tint.lstrip("#").upper()
        self.ink, self.muted = _rgb(lk.ink), _rgb(lk.muted)
        self.hc = _rgb(lk.heading_color) if lk.heading_color else None   # None: each heading style's own colour
        self.hs = lk.heading_scale
        self.font = lk.body.docx
        self.name_font = lk.name.docx
        self.head_font = lk.heading.docx
        self.size = self.m.size
        self.g = self.m.gap
        self.line = round(self.m.lh / WORD_SINGLE, 3)
        self.number = 0
        self.doc = Document()
        sec = self.doc.sections[0]
        sec.page_width, sec.page_height = Mm(lk.page_w), Mm(lk.page_h)
        margin = Mm(self.m.margin)
        sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = margin
        sec.header_distance = sec.footer_distance = Mm(min(8.0, self.m.margin / 2))
        self.text_w = sec.page_width - sec.left_margin - sec.right_margin
        normal = self.doc.styles["Normal"]
        normal.font.name = self.font
        normal.font.size = Pt(self.size)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), self.font)
        normal.paragraph_format.widow_control = True
        self.doc.core_properties.title = f"{resume.name} - Resume"
        self.doc.core_properties.author = resume.name
        self.doc.core_properties.comments = f"Made with SatyaSetu AI ResumeGrill ({lk.page_name})"
        self.light = False  # True while writing into a solid (accent) side cell

    # -- helpers -----------------------------------------------------------------------------------
    def para(self, container, align=None):
        p = container.add_paragraph()
        _spacing(p, 0, 1 * self.g, self.line)
        if align:
            p.alignment = align
        return p

    def add(self, p, text: str, bold=False, italic=False, color=None, size=None, font=None, caps=False):
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        r.font.size = Pt(size or self.size)
        r.font.name = font or self.font
        r.font.color.rgb = WHITE if self.light else (color or self.ink)
        if caps:
            r.font.all_caps = True
        return r

    def table(self, container, cols: int, widths: List[int]):
        table = container.add_table(rows=1, cols=cols)
        table.autofit = False
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for cell, w in zip(table.rows[0].cells, widths):
            cell.width = w
            _spacing(cell.paragraphs[0], 0, 0)
        return table.rows[0].cells

    # -- header ------------------------------------------------------------------------------------
    def _name(self, p, size_factor: float = 2.2) -> None:
        name = self.resume.name.upper() if self.t.caps_name else self.resume.name
        self.add(p, name, bold=True, color=self.acc, size=self.size * size_factor, font=self.name_font)

    def _contacts_line(self, container, align=None, color=None):
        color = color or self.muted
        info = contacts(self.resume)
        if not info:
            return None
        q = self.para(container, align)
        for i, c in enumerate(info):
            if i:
                self.add(q, "  |  ", color=color, size=self.size - 0.5)
            self.add(q, c.text, color=color, size=self.size - 0.5)
        return q

    def header(self, container, in_side: bool = False) -> None:
        t, p_ = self.t, self.resume.personal
        style = "left" if in_side else t.header
        if style == "sidebar":
            style = "left"
        align = {"center": WD_ALIGN_PARAGRAPH.CENTER, "boxed": WD_ALIGN_PARAGRAPH.CENTER,
                 "right": WD_ALIGN_PARAGRAPH.RIGHT}.get(style)
        name_font = self.name_font
        acc = self.acc_hex.lstrip("#")

        if style == "split":
            left, right = self.table(container, 2, [int(self.text_w * .58), int(self.text_w * .42)])
            self._name(left.paragraphs[0], 2.1)
            if clean(p_.title):
                self.add(self.para(left), clean(p_.title), color=self.muted, size=self.size + 1)
            first = True
            for c in contacts(self.resume):
                q = right.paragraphs[0] if first else self.para(right)
                first = False
                q.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                self.add(q, c.text, color=self.muted, size=self.size - 0.5)
            rule = self.para(container)
            _border(rule, "bottom", acc, 12)
            _spacing(rule, 0, 6)
            return

        if style == "monogram":
            mono_w = Mm(self.size * 1.9)
            badge, text = self.table(container, 2, [mono_w, int(self.text_w - mono_w)])
            _shade(badge._tc, acc)
            bp = badge.paragraphs[0]
            bp.alignment = WD_ALIGN_PARAGRAPH.CENTER
            self.light = True
            self.add(bp, tpl.initials(self.resume.name), bold=True, size=self.size * 1.6, font=name_font)
            self.light = False
            self._name(text.paragraphs[0], 2.0)
            text.paragraphs[0].paragraph_format.left_indent = Mm(3)
            if clean(p_.title):
                q = self.para(text)
                q.paragraph_format.left_indent = Mm(3)
                self.add(q, clean(p_.title), color=self.muted, size=self.size + 1)
            q = self._contacts_line(text)
            if q is not None:
                q.paragraph_format.left_indent = Mm(3)
            _spacing(self.para(container), 0, 4)
            return

        band = style in ("band", "tint")
        fill = acc if style == "band" else self.tint_hex
        light_before = self.light
        if style == "band":
            self.light = True
        lines = []
        p = self.para(container, align)
        lines.append(p)
        self._name(p, 1.7 if in_side else 2.2)
        if style == "band":
            p.runs[-1].font.color.rgb = WHITE
        if clean(p_.title):
            q = self.para(container, align)
            lines.append(q)
            self.add(q, clean(p_.title), color=self.muted, size=self.size + 1)
        if style == "rule_stack":
            rule = self.para(container)
            _border(rule, "bottom", acc, 24, 1)
            _spacing(rule, 0, 3)
        info = contacts(self.resume)
        if info and in_side:
            for c in info:
                self.add(self.para(container), c.text, size=self.size - 0.5)
        elif info:
            lines.append(self._contacts_line(container, align, WHITE if style == "band" else self.muted))
        for q in lines:
            if band:
                _shade(q._p, fill)
            if style == "left":
                _border(q, "left", acc, 24, 6)
            if style == "boxed":
                for side in ("top", "left", "bottom", "right"):
                    _border(q, side, acc, 10, 4)
        if style == "tint" and lines:
            _border(lines[-1], "bottom", acc, 18, 4)
        self.light = light_before
        _spacing(self.para(container), 0, 4)

    # -- sections ----------------------------------------------------------------------------------
    def heading(self, container, title: str, style: str, width) -> None:
        h = style
        p = self.para(container, WD_ALIGN_PARAGRAPH.CENTER if h == "double" else None)
        _spacing(p, 8 * self.g, 3, None)
        p.paragraph_format.keep_with_next = True
        caps = h in ("caps_rule", "plain", "bar", "band", "boxed", "double", "numbered", "tag", "rule_after",
                     "side_label")
        acc_hex = "FFFFFF" if self.light else self.acc_hex.lstrip("#")
        size = (self.size + 1.2) * self.hs
        if h == "numbered":
            self.add(p, f"{self.number:02d}   ", bold=True, color=self.acc, size=size, font=self.head_font)
        prefix = "●  " if h == "dot" else ""
        color = self.hc or (self.ink if h == "numbered" else self.acc)
        run = self.add(p, prefix + title, bold=h != "smallcaps", color=color, size=size, caps=caps,
                       font=self.head_font)
        if h == "smallcaps":
            run.font.small_caps = True
            run.font.size = Pt((self.size + 2) * self.hs)
        if h == "tag":
            run.font.color.rgb = self.acc if self.light else WHITE
            _run_shade(run, "FFFFFF" if self.light else acc_hex)
            run.text = f" {run.text} "
        if h == "rule":
            _border(p, "bottom", acc_hex, 6)
        elif h in ("caps_rule", "smallcaps"):
            _border(p, "bottom", "FFFFFF" if self.light else "2B2B2B", 10 if h == "caps_rule" else 4)
        elif h == "numbered":
            _border(p, "bottom", "FFFFFF" if self.light else "D5D9DE", 6)
        elif h == "bar":
            _border(p, "left", acc_hex, 30, 6)
        elif h == "band":
            _shade(p._p, self.tint_hex if not self.light else _tint_hex(self.acc_hex, .2))
        elif h == "boxed":
            for side in ("top", "left", "bottom", "right"):
                _border(p, side, acc_hex, 8, 2)
        elif h == "double":
            _border(p, "top", "2B2B2B", 6)
            _border(p, "bottom", "2B2B2B", 6)
        elif h == "rule_after":
            p.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.LINES)
            self.add(p, "\t", color=self.acc)
        elif h == "short":
            q = self.para(container)
            _spacing(q, 0, 2)
            self.add(q, "——", bold=True, color=self.acc, size=self.size - 1)

    def bullets(self, container, items: List[str]) -> None:
        for item in items:
            p = self.para(container)
            p.paragraph_format.left_indent = Mm(4.5)
            p.paragraph_format.first_line_indent = Mm(-3.5)
            p.paragraph_format.keep_together = True
            self.add(p, "•\t", color=self.acc)
            p.paragraph_format.tab_stops.add_tab_stop(Mm(4.5))
            self.add(p, item)

    def entry(self, container, e: Entry, width) -> None:
        dates = self.t.dates
        p = self.para(container)
        _spacing(p, 3 * self.g, 1, self.line)
        p.paragraph_format.keep_with_next = True
        if dates == "gutter" and e.date:
            self.add(p, e.date + "\t", color=self.muted, size=self.size - 0.6)
            p.paragraph_format.tab_stops.add_tab_stop(Mm(26))
            p.paragraph_format.left_indent = Mm(26)
            p.paragraph_format.first_line_indent = Mm(-26)
        if e.title:
            self.add(p, e.title, bold=True)
        if e.org:
            self.add(p, (", " if e.title else "") + e.org, italic=True)
        if e.date and dates == "inline":
            self.add(p, "  ·  " + e.date, color=self.muted, size=self.size - 0.4)
        elif e.date and dates == "right":
            p.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
            self.add(p, "\t" + e.date, color=self.muted, size=self.size - 0.4)
        elif e.date and dates == "below":
            q = self.para(container)
            q.paragraph_format.keep_with_next = True
            self.add(q, e.date, color=self.muted, size=self.size - 0.6)
        sub = " · ".join(x for x in (e.location, e.detail, e.link) if x)
        indent = Mm(26) if dates == "gutter" else None
        if sub:
            q = self.para(container)
            if indent:
                q.paragraph_format.left_indent = indent
            self.add(q, sub, color=self.muted, size=self.size - 0.4)
        start = len(container.paragraphs)
        self.bullets(container, e.bullets)
        if indent:
            for q in container.paragraphs[start:]:
                q.paragraph_format.left_indent = Mm(26 + 4.5)

    def skills(self, container, sec: Section, narrow: bool, width) -> None:
        style = self.t.skills
        if style == "compact":
            self.add(self.para(container), ", ".join(i for _, group in sec.groups for i in group))
            return
        if style == "inline":
            p = self.para(container)
            for i, (label, items) in enumerate(sec.groups):
                self.add(p, ("; " if i else "") + label + ": ", bold=True)
                self.add(p, ", ".join(items))
            return
        if style == "columns" and not narrow:
            groups = list(sec.groups)
            half = int((width - Mm(4)) / 2)
            for i in range(0, len(groups), 2):
                cells = self.table(container, 2, [half, half])
                for cell, (label, items) in zip(cells, groups[i:i + 2]):
                    self.add(cell.paragraphs[0], label, bold=True)
                    self.add(self.para(cell), ", ".join(items))
            return
        if style in ("bullets", "table", "columns") and narrow:
            for label, items in sec.groups:
                self.add(self.para(container), label, bold=True)
                if style == "bullets":
                    self.bullets(container, items)
                else:
                    self.add(self.para(container), ", ".join(items))
            return
        if style == "chips":
            for label, items in sec.groups:
                self.add(self.para(container), label, bold=True, size=self.size - 0.3)
                p = self.para(container)
                for i, item in enumerate(items):
                    r = self.add(p, f" {item} ", size=self.size - 0.6)
                    if not self.light:
                        _run_shade(r, self.tint_hex)
                    if i < len(items) - 1:
                        self.add(p, "  ")
            return
        if style == "bullets":
            for label, items in sec.groups:
                p = self.para(container)
                p.paragraph_format.left_indent = Mm(4.5)
                p.paragraph_format.first_line_indent = Mm(-3.5)
                p.paragraph_format.tab_stops.add_tab_stop(Mm(4.5))
                self.add(p, "•\t", color=self.acc)
                self.add(p, label + ": ", bold=True)
                self.add(p, ", ".join(items))
            return
        for label, items in sec.groups:  # grouped / table
            p = self.para(container)
            if style == "table":
                p.paragraph_format.tab_stops.add_tab_stop(Mm(42))
                p.paragraph_format.left_indent = Mm(42)
                p.paragraph_format.first_line_indent = Mm(-42)
                self.add(p, label + "\t", bold=True)
            else:
                self.add(p, label + ": ", bold=True)
            self.add(p, ", ".join(items))

    def section(self, container, sec: Section, width, narrow: bool = False, number: int = 0,
                cont: bool = False) -> None:
        """A section, or (`cont`) the part of it carried over from the previous page, without its heading."""
        self.number = number or self.number + 1
        style = self.t.side_heading if narrow else self.t.heading
        body, body_w = container, width
        if style == "side_label":
            label_w = int(width * 0.22)
            label, body = self.table(container, 2, [label_w, int(width - label_w)])
            if not cont:
                _cell_border(label, "top", self.acc_hex.lstrip("#"), 12)
                lp = label.paragraphs[0]
                _spacing(lp, 6 * self.g, 0)
                self.add(lp, sec.title, bold=True, color=self.hc or self.acc, size=(self.size - 0.4) * self.hs,
                         caps=True, font=self.head_font)
            _spacing(body.paragraphs[0], 4 * self.g, 0)
            body_w = int(width - label_w) - Mm(2)
        elif not cont:
            self.heading(container, sec.title, style, width)
        if sec.kind == "text":
            self.add(self.para(body), sec.text)
        elif sec.kind == "skills":
            self.skills(body, sec, narrow, body_w)
        elif sec.kind == "entries":
            for e in sec.entries:
                self.entry(body, e, body_w)
        elif sec.kind == "chips":
            self.add(self.para(body), ", ".join(sec.items) if not narrow else "  ·  ".join(sec.items))
        else:
            self.bullets(body, sec.items)

    def page_break(self) -> None:
        """Start a new page: an empty 1 pt paragraph with "page break before" (works before a table too)."""
        p = self.doc.add_paragraph()
        pf = p.paragraph_format
        pf.page_break_before = True
        pf.space_before = pf.space_after = Pt(0)
        pf.line_spacing = Pt(1)
        rpr = OxmlElement("w:rPr")
        sz = OxmlElement("w:sz")
        sz.set(qn("w:val"), "2")
        rpr.append(sz)
        _insert(p._p.get_or_add_pPr(), rpr, "w:rPr", _PPR_SEQ)

    def on_page(self, container, blocks, keys: Sequence[str], page: int, width, numbers, narrow: bool = False):
        """The pieces of `keys` the page plan puts on `page` (see templates.pieces)."""
        for key in keys:
            sec = blocks[key]
            parts = tpl.pieces(sec, self.t, narrow)
            idx = [i for i in range(len(parts)) if self.layout.page_of(key, i) == page]
            if idx:
                self.section(container, tpl.sub_section(sec, [parts[i] for i in idx]), width, narrow,
                             number=numbers[key], cont=idx[0] != 0)

    def render(self, layout=None) -> bytes:
        """`layout`: render_pdf.paginate's page plan; each of its pages starts with an explicit page break, so Word
        breaks where the PDF and the preview do."""
        t = self.t
        if layout is None:
            layout = render_pdf.paginate(self.resume, t.id, self.look.compact, self.style)
        self.layout = layout
        blocks = visible_blocks(self.resume, self.style)
        main_keys, side_keys = tpl.arrange(t, list(blocks), self.look.order)
        kind = tpl.layout_of(t, side_keys)
        sidebar = kind in ("sidebar_left", "sidebar_right")
        header_in_side = t.header == "sidebar" and sidebar
        drawn = side_keys + main_keys if kind == "top_grid" else main_keys + (side_keys if sidebar else [])
        numbers = {k: i for i, k in enumerate(drawn, 1)}
        if not header_in_side:
            self.header(self.doc)
        for page in range(1, layout.pages + 1):
            if page > 1:
                self.page_break()
            if kind == "top_grid":
                if page == 1:
                    n = len(side_keys)
                    cell_w = int(self.text_w / n)
                    cells = self.table(self.doc, n, [cell_w] * n)
                    for cell, key in zip(cells, side_keys):
                        self.section(cell, blocks[key], cell_w - Mm(3), narrow=True, number=numbers[key])
                        _cell_border(cell, "bottom", "D5D9DE", 6)
                self.on_page(self.doc, blocks, main_keys, page, self.text_w, numbers)
            elif sidebar:   # one borderless two-cell table per page
                side_w = int(self.text_w * t.side_w)
                main_w = int(self.text_w - side_w)
                left_w, right_w = (side_w, main_w) if t.layout == "sidebar_left" else (main_w, side_w)
                left, right = self.table(self.doc, 2, [left_w, right_w])
                side_cell, main_cell = (left, right) if t.layout == "sidebar_left" else (right, left)
                if t.side_fill in ("tint", "solid"):
                    _shade(side_cell._tc, self.acc_hex.lstrip("#") if t.side_fill == "solid"
                           else self.tint_hex)
                elif t.side_fill == "line":
                    _cell_border(side_cell, "right" if t.layout == "sidebar_left" else "left",
                                 self.acc_hex.lstrip("#"), 12)
                self.on_page(main_cell, blocks, main_keys, page, main_w - Mm(4), numbers)
                self.light = t.side_fill == "solid"
                if header_in_side and page == 1:
                    self.header(side_cell, in_side=True)
                self.on_page(side_cell, blocks, side_keys, page, side_w - Mm(4), numbers, narrow=True)
                self.light = False
            else:
                self.on_page(self.doc, blocks, main_keys, page, self.text_w, numbers)
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def render_resume_docx(resume: Resume, template_id: str, accent: str = "", compact: bool = False,
                       style: Optional[StyleConfig] = None) -> bytes:
    """The resume as an editable Word document in the chosen template, on the StyleConfig's page size (A4 by
    default), on the same pages as the PDF and the preview (render_pdf.paginate)."""
    layout = render_pdf.paginate(resume, template_id, compact, style)
    return DocxWriter(resume, template_id, accent, compact, style, fit=layout.fit).render(layout)


def prep_kit_markdown(result: GrillResult, notes: Sequence[Tuple[str, str]] = ()) -> str:
    """The Interview Prep Kit as Markdown, organised by section: every question, spoken answer, what it tests,
    follow-up and tip; then the Grill Assistant replies the user saved (`notes`: (request, reply) pairs)."""
    lines = ["# Interview Prep Kit", ""]
    who = " · ".join(x for x in (result.candidate_name, result.target_role, f"{result.difficulty} level") if x)
    if who:
        lines += [f"**{who}**", ""]
    counts = ", ".join(f"{s}: {n}" for s, n in result.counts().items() if n)
    lines += [f"{len(result.questions)} questions ({counts})", ""]
    if result.sections_found:
        lines += [f"Sections found in the resume: {', '.join(result.sections_found)}", ""]
    for note in result.notes:
        lines += [f"> Note: {note}", ""]
    lines += ["> Practise aloud: answer each question yourself first, then compare with the ideal answer.", ""]
    number = 0
    for section in QA_SECTIONS:
        questions = [q for q in result.questions if q.section == section]
        if not questions:
            continue
        lines += [f"## {section} ({len(questions)})", ""]
        for q in questions:
            number += 1
            lines += [f"### Q{number}. {q.question}", "", f"*{q.section} · {q.difficulty}*", "",
                      "**Ideal spoken answer**", "", q.best_answer.strip(), ""]
            if q.what_they_test:
                lines += [f"**What they test:** {q.what_they_test}", ""]
            if q.follow_up:
                lines += [f"**Likely follow-up:** {q.follow_up}", ""]
            if q.tip:
                lines += [f"**Tip:** {q.tip}", ""]
    if notes:
        lines += [f"## Saved from Grill Assistant ({len(notes)})", ""]
        for i, (request, reply) in enumerate(notes, 1):
            lines += [f"### {i}. {request.strip()}", "", reply.strip(), ""]
    return "\n".join(lines).rstrip() + "\n"
