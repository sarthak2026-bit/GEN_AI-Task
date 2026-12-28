"""Editable Word (.docx) export for all 25 templates (python-docx, pure Python).

The DOCX keeps each template's font, accent, header style, heading style, date alignment, skills style and section
order. Two-column templates use one borderless two-cell table (side cell shaded for "tint"/"solid" sidebars), which
Word and Google Docs edit naturally; every other template is plain paragraphs, the most ATS-friendly form.
Unicode text (including non-Latin names) is kept as is.
"""

from __future__ import annotations

import io
from typing import List, Optional

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

from src.resume_grill import templates as tpl
from src.resume_grill.schema import Entry, GrillResult, Resume, Section, build_blocks, clean, contacts

FONTS = {"sans": "Arial", "serif": "Times New Roman"}
MUTED = RGBColor(0x55, 0x5D, 0x66)
INK = RGBColor(0x1F, 0x23, 0x28)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)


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


class DocxWriter:
    def __init__(self, resume: Resume, template_id: str, accent: str = ""):
        self.resume = resume
        self.t = tpl.get(template_id)
        self.acc_hex = tpl.accent_for(self.t, accent)
        self.acc = _rgb(self.acc_hex)
        self.font = FONTS[self.t.font]
        self.size = self.t.size
        self.doc = Document()
        sec = self.doc.sections[0]
        sec.page_width, sec.page_height = Mm(210), Mm(297)
        margin = Mm(12 if self.size <= 9.5 else 14)
        sec.left_margin = sec.right_margin = sec.top_margin = sec.bottom_margin = margin
        self.text_w = sec.page_width - sec.left_margin - sec.right_margin
        normal = self.doc.styles["Normal"]
        normal.font.name = self.font
        normal.font.size = Pt(self.size)
        normal.element.rPr.rFonts.set(qn("w:eastAsia"), self.font)
        self.doc.core_properties.title = f"{resume.name} - Resume"
        self.doc.core_properties.author = resume.name
        self.doc.core_properties.comments = "Made with SatyaSetu AI ResumeGrill"
        self.light = False  # True while writing into a solid (accent) side cell

    # -- helpers -----------------------------------------------------------------------------------
    def para(self, container, align=None):
        p = container.add_paragraph()
        _spacing(p, 0, 1, 1.1)
        if align:
            p.alignment = align
        return p

    def add(self, p, text: str, bold=False, italic=False, color=None, size=None, font=None, caps=False):
        r = p.add_run(text)
        r.bold, r.italic = bold, italic
        r.font.size = Pt(size or self.size)
        r.font.name = font or self.font
        r.font.color.rgb = WHITE if self.light else (color or INK)
        if caps:
            r.font.all_caps = True
        return r

    # -- header ------------------------------------------------------------------------------------
    def header(self, container, in_side: bool = False) -> None:
        t, p_ = self.t, self.resume.personal
        style = "left" if in_side else t.header
        align = WD_ALIGN_PARAGRAPH.CENTER if style == "center" else None
        name_font = FONTS[t.name_font]
        band = style in ("band", "tint")
        fill = self.acc_hex.lstrip("#") if style == "band" else _tint_hex(self.acc_hex, .88)
        light_before = self.light
        if style == "band":
            self.light = True

        if style == "split":
            table = container.add_table(rows=1, cols=2)
            table.alignment = WD_TABLE_ALIGNMENT.CENTER
            left, right = table.rows[0].cells
            left.width, right.width = int(self.text_w * .58), int(self.text_w * .42)
            p = left.paragraphs[0]
            self.add(p, self.resume.name, bold=True, color=self.acc, size=self.size * 2.1, font=name_font)
            if clean(p_.title):
                self.add(self.para(left), clean(p_.title), color=MUTED, size=self.size + 1)
            first = True
            for c in contacts(self.resume):
                q = right.paragraphs[0] if first else self.para(right)
                first = False
                q.alignment = WD_ALIGN_PARAGRAPH.RIGHT
                self.add(q, c.text, color=MUTED, size=self.size - 0.5)
            rule = self.para(container)
            _border(rule, "bottom", self.acc_hex.lstrip("#"), 12)
            _spacing(rule, 0, 6)
            return

        name = self.resume.name.upper() if t.caps_name else self.resume.name
        p = self.para(container, align)
        if band:
            _shade(p._p, fill)
        size = self.size * (1.7 if in_side else 2.2)
        self.add(p, name, bold=True, color=None if style == "band" else self.acc, size=size, font=name_font)
        if style == "left":
            _border(p, "left", self.acc_hex.lstrip("#"), 24, 6)
        if clean(p_.title):
            q = self.para(container, align)
            if band:
                _shade(q._p, fill)
            self.add(q, clean(p_.title), color=MUTED, size=self.size + 1)
            if style == "left":
                _border(q, "left", self.acc_hex.lstrip("#"), 24, 6)
        info = contacts(self.resume)
        if info:
            if in_side:
                for c in info:
                    self.add(self.para(container), c.text, size=self.size - 0.5)
            else:
                q = self.para(container, align)
                if band:
                    _shade(q._p, fill)
                for i, c in enumerate(info):
                    if i:
                        self.add(q, "  |  ", color=MUTED, size=self.size - 0.5)
                    self.add(q, c.text, color=MUTED, size=self.size - 0.5)
                if style == "left":
                    _border(q, "left", self.acc_hex.lstrip("#"), 24, 6)
                if style == "tint":
                    _border(q, "bottom", self.acc_hex.lstrip("#"), 18, 4)
        self.light = light_before
        _spacing(self.para(container), 0, 4)

    # -- sections ----------------------------------------------------------------------------------
    def heading(self, container, title: str) -> None:
        h = self.t.heading
        p = self.para(container, WD_ALIGN_PARAGRAPH.CENTER if h == "double" else None)
        _spacing(p, 8, 3)
        p.paragraph_format.keep_with_next = True
        caps = h in ("caps_rule", "plain", "bar", "band", "boxed", "double")
        acc_hex = "FFFFFF" if self.light else self.acc_hex.lstrip("#")
        prefix = "●  " if h == "dot" else ""
        run = self.add(p, prefix + title, bold=h != "smallcaps", color=self.acc, size=self.size + 1.2, caps=caps)
        if h == "smallcaps":
            run.font.small_caps = True
            run.font.size = Pt(self.size + 2)
        if h == "rule":
            _border(p, "bottom", acc_hex, 6)
        elif h in ("caps_rule", "smallcaps"):
            _border(p, "bottom", "FFFFFF" if self.light else "2B2B2B", 10 if h == "caps_rule" else 4)
        elif h == "bar":
            _border(p, "left", acc_hex, 30, 6)
        elif h == "band":
            _shade(p._p, _tint_hex(self.acc_hex, .86) if not self.light else _tint_hex(self.acc_hex, .2))
        elif h == "boxed":
            for side in ("top", "left", "bottom", "right"):
                _border(p, side, acc_hex, 8, 2)
        elif h == "double":
            _border(p, "top", "2B2B2B", 6)
            _border(p, "bottom", "2B2B2B", 6)
        elif h == "short":
            q = self.para(container)
            _spacing(q, 0, 2)
            self.add(q, "——", bold=True, color=self.acc, size=self.size - 1)

    def bullets(self, container, items: List[str]) -> None:
        for item in items:
            p = self.para(container)
            p.paragraph_format.left_indent = Mm(4.5)
            p.paragraph_format.first_line_indent = Mm(-3.5)
            self.add(p, "•\t", color=self.acc)
            p.paragraph_format.tab_stops.add_tab_stop(Mm(4.5))
            self.add(p, item)

    def entry(self, container, e: Entry, width) -> None:
        dates = self.t.dates
        p = self.para(container)
        _spacing(p, 3, 1)
        p.paragraph_format.keep_with_next = True
        if dates == "gutter" and e.date:
            self.add(p, e.date + "\t", color=MUTED, size=self.size - 0.6)
            p.paragraph_format.tab_stops.add_tab_stop(Mm(26))
            p.paragraph_format.left_indent = Mm(26)
            p.paragraph_format.first_line_indent = Mm(-26)
        if e.title:
            self.add(p, e.title, bold=True)
        if e.org:
            self.add(p, (", " if e.title else "") + e.org, italic=True)
        if e.date and dates == "inline":
            self.add(p, "  ·  " + e.date, color=MUTED, size=self.size - 0.4)
        elif e.date and dates == "right":
            p.paragraph_format.tab_stops.add_tab_stop(width, WD_TAB_ALIGNMENT.RIGHT)
            self.add(p, "\t" + e.date, color=MUTED, size=self.size - 0.4)
        sub = " · ".join(x for x in (e.location, e.detail, e.link) if x)
        indent = Mm(26) if dates == "gutter" else None
        if sub:
            q = self.para(container)
            if indent:
                q.paragraph_format.left_indent = indent
            self.add(q, sub, color=MUTED, size=self.size - 0.4)
        start = len(container.paragraphs)
        self.bullets(container, e.bullets)
        if indent:
            for q in container.paragraphs[start:]:
                q.paragraph_format.left_indent = Mm(26 + 4.5)

    def skills(self, container, sec: Section, in_side: bool) -> None:
        style = self.t.skills
        if style == "inline":
            p = self.para(container)
            for i, (label, items) in enumerate(sec.groups):
                self.add(p, ("; " if i else "") + label + ": ", bold=True)
                self.add(p, ", ".join(items))
            return
        if style == "bullets" and in_side:
            for label, items in sec.groups:
                self.add(self.para(container), label, bold=True)
                self.bullets(container, items)
            return
        if style == "chips":
            for label, items in sec.groups:
                self.add(self.para(container), label, bold=True, size=self.size - 0.3)
                p = self.para(container)
                for i, item in enumerate(items):
                    r = self.add(p, f" {item} ", size=self.size - 0.6)
                    if not self.light:
                        shd = OxmlElement("w:shd")
                        shd.set(qn("w:val"), "clear")
                        shd.set(qn("w:fill"), _tint_hex(self.acc_hex, .88))
                        r._r.get_or_add_rPr().append(shd)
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
            if style == "table" and not in_side:
                p.paragraph_format.tab_stops.add_tab_stop(Mm(42))
                p.paragraph_format.left_indent = Mm(42)
                p.paragraph_format.first_line_indent = Mm(-42)
                self.add(p, label + "\t", bold=True)
            else:
                self.add(p, label + ": ", bold=True)
            self.add(p, ", ".join(items))

    def section(self, container, sec: Section, width, in_side: bool = False) -> None:
        self.heading(container, sec.title)
        if sec.kind == "text":
            self.add(self.para(container), sec.text)
        elif sec.kind == "skills":
            self.skills(container, sec, in_side)
        elif sec.kind == "entries":
            for e in sec.entries:
                self.entry(container, e, width)
        elif sec.kind == "chips":
            self.add(self.para(container), ", ".join(sec.items) if not in_side else "  ·  ".join(sec.items))
        else:
            self.bullets(container, sec.items)

    def render(self) -> bytes:
        t = self.t
        blocks = build_blocks(self.resume)
        main_keys, side_keys = tpl.arrange(t, list(blocks))
        header_in_side = t.header == "sidebar" and bool(side_keys)
        if not header_in_side:
            self.header(self.doc)
        if side_keys:
            table = self.doc.add_table(rows=1, cols=2)
            table.autofit = False
            side_w = int(self.text_w * t.side_w)
            main_w = int(self.text_w - side_w)
            left, right = table.rows[0].cells
            side_cell, main_cell = (left, right) if t.layout == "sidebar_left" else (right, left)
            side_cell.width, main_cell.width = side_w, main_w
            if t.side_fill != "none":
                _shade(side_cell._tc, self.acc_hex.lstrip("#") if t.side_fill == "solid"
                       else _tint_hex(self.acc_hex, .9))
            # main column
            first = main_cell.paragraphs[0]
            _spacing(first, 0, 0)
            for key in main_keys:
                self.section(main_cell, blocks[key], main_w - Mm(4))
            # side column
            self.light = t.side_fill == "solid"
            _spacing(side_cell.paragraphs[0], 0, 0)
            if header_in_side:
                self.header(side_cell, in_side=True)
            for key in side_keys:
                self.section(side_cell, blocks[key], side_w - Mm(4), in_side=True)
            self.light = False
        else:
            for key in main_keys:
                self.section(self.doc, blocks[key], self.text_w)
        buf = io.BytesIO()
        self.doc.save(buf)
        return buf.getvalue()


def render_resume_docx(resume: Resume, template_id: str, accent: str = "") -> bytes:
    return DocxWriter(resume, template_id, accent).render()


def prep_kit_markdown(result: GrillResult) -> str:
    """The Interview Prep Kit as Markdown: every question, spoken answer, what it tests, follow-up and tip."""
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
    for i, q in enumerate(result.questions, 1):
        lines += [f"## Q{i}. {q.question}", "", f"*{q.section} · {q.difficulty}*", "", "**Ideal spoken answer**",
                  "", q.best_answer.strip(), ""]
        if q.what_they_test:
            lines += [f"**What they test:** {q.what_they_test}", ""]
        if q.follow_up:
            lines += [f"**Likely follow-up:** {q.follow_up}", ""]
        if q.tip:
            lines += [f"**Tip:** {q.tip}", ""]
    return "\n".join(lines).rstrip() + "\n"
