"""HTML/CSS renderer: the live A4 resume preview and the gallery's mini thumbnails, for all 50 templates.

The preview is one white sheet per page of the chosen size (A4 210 x 297 mm by default, ratio 1 : 1.4142; US
Letter, Legal, Executive) scaled to the width of its column: every length inside it is in millimetres of that page
expressed as container-query units (`--u` = 1 mm of the sheet = 100cqw / page width in mm), and font sizes are the
PDF's point sizes converted the same way. So the preview keeps the PDF's proportions at any width, from a 360 px
phone to a full-size dialog, with no sideways scrolling. Which section pieces go on which sheet comes from the PDF's
page plan (`render_pdf.paginate`), so the sheets break where the downloaded PDF and Word file do.

The paper is white with dark text in both the app's light and dark themes (every colour inside it is set with
!important so the app theme can't leak in). All CSS is scoped to `.rg-wrap` / `.rg-thumb`.
"""

from __future__ import annotations

from html import escape
from typing import Dict, List, Optional

from src.resume_grill import render_pdf
from src.resume_grill import templates as tpl
from src.resume_grill.schema import Entry, Resume, Section, StyleConfig, clean, contacts, visible_blocks

LINE = "#d5d9de"


def _tint(hex_color: str, amount: float) -> str:
    """Mix a hex colour with white (amount 0 = colour, 1 = white)."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    mix = [round(c + (255 - c) * amount) for c in (r, g, b)]
    return "#" + "".join(f"{c:02x}" for c in mix)


def _e(text: str) -> str:
    return escape(text or "", quote=True)


# --------------------------------------------------------------------------------------------------------
# CSS
# --------------------------------------------------------------------------------------------------------

BASE_CSS = """
.rg-wrap { container-type: inline-size; width: 100%; max-width: 820px; margin: 0 auto; }
.rg-wrap.rg-wide { max-width: none; }
.rg-banner { display: flex; justify-content: center; margin: 0 0 .5rem; }
.rg-banner span { font: 600 .78rem/1.2 system-ui, sans-serif; color: #7a4b00 !important; background: #fff4d6 !important;
  border: 1px solid #f0d59a; border-radius: 1rem; padding: .3rem .75rem; text-align: center; }
.rg-sheets { display: flex; flex-direction: column; gap: 14px; }
.rg-pnum { font: 600 .72rem/1.2 system-ui, sans-serif; color: #8a929c !important; text-align: center;
  margin: 0 0 -8px; letter-spacing: .02em; }
.rg-paper { --u: calc(100cqw / var(--pw)); --pad: calc(var(--m) * var(--u)); --page: calc(var(--ph) * var(--u));
  background: #ffffff !important; color: var(--ink) !important;
  box-shadow: 0 1px 3px rgba(0,0,0,.2), 0 10px 28px rgba(0,0,0,.14); border-radius: 2px;
  width: 100%; min-height: var(--page); padding: var(--pad);
  font-size: calc(var(--fs) * .3528 * var(--u)); line-height: var(--lh); overflow-wrap: anywhere;
  word-break: normal; box-sizing: border-box; text-align: left; position: relative; }
.rg-paper * { box-sizing: border-box; color: inherit !important; font-family: inherit; margin: 0; padding: 0;
  letter-spacing: normal; }
.rg-paper a { text-decoration: none; }
.rg-paper ul { margin: .2em 0 0 1.15em !important; padding: 0 !important; list-style: disc; font-size: inherit !important; }
.rg-paper li { margin: 0 !important; padding-left: .1em !important; font-size: inherit !important;  /* PDF: no gap */
  line-height: inherit !important; }
.rg-paper li::marker { color: var(--acc); }
.rg-name { font-size: 2.2em; font-weight: 700; line-height: 1.1; color: var(--acc) !important; }
.rg-caps .rg-name { text-transform: uppercase; letter-spacing: .06em; font-size: 1.95em; }
.rg-title-line { font-size: 1.1em; margin-top: .2em; color: __MUTED__ !important; }
.rg-contacts { margin-top: .45em; font-size: .93em; color: __MUTED__ !important; display: flex; flex-wrap: wrap;
  gap: .1em .55em; }
.rg-contacts span + span::before { content: "|"; margin-right: .55em; color: #b0b6bd !important; }
.rg-head { margin-bottom: calc(1em * var(--dg)); }
.rg-hd-center .rg-head { text-align: center; }
.rg-hd-center .rg-contacts { justify-content: center; }
.rg-hd-right .rg-head { text-align: right; }
.rg-hd-right .rg-contacts { justify-content: flex-end; }
.rg-hd-split .rg-head { display: flex; justify-content: space-between; gap: 1.2em; align-items: flex-end;
  border-bottom: 2px solid var(--acc); padding-bottom: .7em; }
.rg-hd-split .rg-contacts { flex-direction: column; align-items: flex-end; gap: .05em; margin-top: 0; }
.rg-hd-split .rg-contacts span + span::before { content: none; }
.rg-hd-band .rg-head { background: var(--acc) !important; margin: calc(-1 * var(--pad)) calc(-1 * var(--pad)) 1.1em;
  padding: calc(var(--pad) * .85) var(--pad) calc(var(--pad) * .7); }
.rg-hd-band .rg-head * { color: #ffffff !important; }
.rg-hd-band .rg-contacts span + span::before { color: rgba(255,255,255,.6) !important; }
.rg-hd-tint .rg-head { background: var(--tint) !important; margin: calc(-1 * var(--pad)) calc(-1 * var(--pad)) 1.1em;
  padding: calc(var(--pad) * .85) var(--pad) calc(var(--pad) * .6); border-bottom: 3px solid var(--acc); }
.rg-hd-left .rg-head { border-left: 4px solid var(--acc); padding-left: .8em; }
.rg-hd-boxed .rg-head { border: 1.5px solid var(--acc); padding: .75em 1em; border-radius: 3px; text-align: center; }
.rg-hd-boxed .rg-contacts { justify-content: center; }
.rg-hrule { height: .32em; background: var(--acc) !important; margin: .5em 0 .4em; }
.rg-hd-rule_stack .rg-contacts { margin-top: 0; }
.rg-hd-monogram .rg-head { display: flex; gap: 1em; align-items: center; }
.rg-paper .rg-mono { width: 3.7em; height: 3.7em; flex: none; background: var(--acc) !important;
  color: #ffffff !important; display: grid; place-items: center; font-weight: 700; font-size: 1.2em;
  border-radius: 4px; letter-spacing: .05em; }
.rg-hd-monogram .rg-head-text { min-width: 0; }
/* Two columns with the PDF's geometry (render_pdf.ResumeWriter.render): the side column is side_w of the content
   width, 6 mm from the main one, and its text box is exactly as wide as the PDF's; a fill or rule is drawn outside
   the text box, so the preview wraps every line where the PDF does. A sidebar sheet is a flex column so the side
   column reaches the page bottom, like the PDF's fill. */
.rg-grid { display: grid; gap: calc(6 * var(--u)); align-items: start; }
.rg-paper.rg-l-sidebar_left, .rg-paper.rg-l-sidebar_right { display: flex; flex-direction: column; }
.rg-l-sidebar_left .rg-grid, .rg-l-sidebar_right .rg-grid { flex: 1 0 auto; }
.rg-l-sidebar_left .rg-side, .rg-l-sidebar_right .rg-side { align-self: stretch; }
.rg-l-sidebar_left .rg-grid { grid-template-columns: var(--side) minmax(0, 1fr); }
.rg-l-sidebar_right .rg-grid { grid-template-columns: minmax(0, 1fr) var(--side); }
.rg-l-sidebar_left .rg-side { order: 0; } .rg-l-sidebar_left .rg-main { order: 1; }
.rg-l-sidebar_right .rg-side { order: 1; } .rg-l-sidebar_right .rg-main { order: 0; }  /* side in the narrow column */
/* Tint: a rounded panel 3.5 mm around the text box, from 3.5 mm above the columns to 3.5 mm below the content
   area; the text starts 2 mm below the main column's top. */
.rg-sf-tint .rg-side { background: var(--tint) !important; border-radius: calc(1.5 * var(--u));
  margin: calc(-3.5 * var(--u)); padding: calc(5.5 * var(--u)) calc(3.5 * var(--u)) calc(3.5 * var(--u)); }
/* Solid: full bleed to the page edge on its side and to the page bottom (and to the page top when nothing is above
   the columns); the text is inset 3.5 mm on the outer side. */
.rg-sf-solid .rg-side { background: var(--acc) !important; border-radius: 0;
  margin: calc(-3.5 * var(--u)) 0 calc(-1 * var(--pad)); padding: calc(5.5 * var(--u)) 0 var(--pad); }
.rg-sf-solid.rg-l-sidebar_left .rg-side { margin-left: calc(-1 * var(--pad)); margin-right: calc(-3.5 * var(--u));
  padding-left: calc(var(--pad) + 3.5 * var(--u)); padding-right: calc(3.5 * var(--u)); }
.rg-sf-solid.rg-l-sidebar_right .rg-side { margin-left: calc(-3.5 * var(--u)); margin-right: calc(-1 * var(--pad));
  padding-left: calc(7 * var(--u)); padding-right: var(--pad); }
.rg-sf-solid.rg-gridtop .rg-side { margin-top: calc(-1 * var(--pad)); padding-top: calc(var(--pad) + 2 * var(--u)); }
.rg-sf-solid .rg-side, .rg-sf-solid .rg-side * { color: #ffffff !important; }
.rg-sf-solid .rg-side li::marker { color: #ffffff; }
.rg-sf-solid .rg-side .rg-chip { background: rgba(255,255,255,.16) !important; border-color: rgba(255,255,255,.4); }
.rg-sf-solid .rg-side .rg-name { font-size: 1.6em; }
.rg-sf-solid .rg-side .rg-contacts { flex-direction: column; }
.rg-sf-solid .rg-side .rg-contacts span + span::before { content: none; }
.rg-sf-solid .rg-side .rg-sec.rg-hs-tag > .rg-h { background: #ffffff !important; color: var(--acc) !important; }
/* None / line: a rule in the middle of the 6 mm gap, the text box keeps the full side width. */
.rg-sf-none.rg-l-sidebar_left .rg-side, .rg-sf-line.rg-l-sidebar_left .rg-side {
  margin-right: calc(-3 * var(--u)); padding-right: calc(3 * var(--u)); }
.rg-sf-none.rg-l-sidebar_right .rg-side, .rg-sf-line.rg-l-sidebar_right .rg-side {
  margin-left: calc(-3 * var(--u)); padding-left: calc(3 * var(--u)); }
.rg-sf-none.rg-l-sidebar_left .rg-side { border-right: 1px solid __LINE__; padding-right: calc(3 * var(--u) - 1px); }
.rg-sf-none.rg-l-sidebar_right .rg-side { border-left: 1px solid __LINE__; padding-left: calc(3 * var(--u) - 1px); }
.rg-sf-line.rg-l-sidebar_left .rg-side { border-right: 1.5px solid var(--acc);
  padding-right: calc(3 * var(--u) - 1.5px); }
.rg-sf-line.rg-l-sidebar_right .rg-side { border-left: 1.5px solid var(--acc);
  padding-left: calc(3 * var(--u) - 1.5px); }
.rg-topgrid { display: grid; gap: 1.3em; margin-bottom: calc(1em * var(--dg)); padding-bottom: .8em;
  border-bottom: 1px solid __LINE__; }
.rg-sec { margin-top: calc(.95em * var(--dg)); break-inside: avoid-page; }
.rg-main > .rg-sec:first-child, .rg-side > .rg-sec:first-child, .rg-cell > .rg-sec:first-child { margin-top: 0; }
.rg-h { font-weight: 700; font-size: calc(1.08em * var(--hs)); color: var(--hc) !important; margin-bottom: .45em;
  font-family: var(--hf) !important; }
.rg-hs-rule > .rg-h { border-bottom: 1px solid var(--acc); padding-bottom: .15em; }
.rg-hs-caps_rule > .rg-h { text-transform: uppercase; letter-spacing: .08em; font-size: calc(1em * var(--hs));
  border-bottom: 1.5px solid #2b2b2b; padding-bottom: .15em; }
.rg-sf-solid .rg-side .rg-hs-caps_rule > .rg-h { border-bottom-color: #ffffff; }
.rg-hs-smallcaps > .rg-h { font-variant: small-caps; letter-spacing: .05em; font-size: calc(1.16em * var(--hs)); font-weight: 400;
  border-bottom: .5px solid #888; padding-bottom: .1em; }
.rg-hs-plain > .rg-h { text-transform: uppercase; letter-spacing: .14em; font-size: calc(.9em * var(--hs)); }
.rg-hs-bar > .rg-h { border-left: 4px solid var(--acc); padding-left: .5em; text-transform: uppercase;
  letter-spacing: .06em; font-size: calc(.98em * var(--hs)); }
.rg-hs-band > .rg-h { background: var(--tint) !important; padding: .22em .55em; text-transform: uppercase;
  letter-spacing: .06em; font-size: calc(.95em * var(--hs)); border-radius: 2px; }
.rg-hs-boxed > .rg-h { border: 1.2px solid var(--acc); padding: .18em .55em; display: inline-block;
  text-transform: uppercase; letter-spacing: .07em; font-size: calc(.92em * var(--hs)); }
.rg-hs-dot > .rg-h::before { content: ""; display: inline-block; width: .55em; height: .55em; border-radius: 50%;
  background: var(--acc); margin-right: .5em; vertical-align: .08em; }
.rg-hs-short > .rg-h::after { content: ""; display: block; width: 2.4em; height: 3px; background: var(--acc);
  margin-top: .18em; border-radius: 2px; }
.rg-hs-double > .rg-h { text-transform: uppercase; letter-spacing: .06em; font-size: calc(.98em * var(--hs));
  border-top: 1px solid #2b2b2b; border-bottom: 1px solid #2b2b2b; padding: .1em 0; text-align: center; }
.rg-hs-numbered > .rg-h { display: flex; gap: .6em; align-items: baseline; text-transform: uppercase;
  letter-spacing: .06em; font-size: calc(.98em * var(--hs)); color: var(--hci) !important; border-bottom: 1px solid __LINE__;
  padding-bottom: .15em; }
.rg-paper .rg-num { color: var(--acc) !important; font-weight: 700; }
.rg-sf-solid .rg-side .rg-num { color: #ffffff !important; }
.rg-paper .rg-hs-tag > .rg-h { display: inline-block; background: var(--acc) !important; color: #ffffff !important;
  padding: .12em .6em; border-radius: 3px; text-transform: uppercase; letter-spacing: .06em; font-size: calc(.9em * var(--hs)); }
.rg-hs-rule_after > .rg-h { display: flex; align-items: center; gap: .6em; text-transform: uppercase;
  letter-spacing: .07em; font-size: calc(.95em * var(--hs)); }
.rg-hs-rule_after > .rg-h::after { content: ""; flex: 1; height: 1px; background: var(--acc); }
.rg-main > .rg-hs-side_label { display: grid; grid-template-columns: 24% minmax(0, 1fr); gap: 0 1.1em; }
.rg-main > .rg-hs-side_label > .rg-h { text-transform: uppercase; letter-spacing: .08em; font-size: calc(.86em * var(--hs));
  margin: 0; padding-top: .1em; border-top: 2px solid var(--acc); }
.rg-main > .rg-hs-side_label > .rg-body { min-width: 0; }
.rg-main > .rg-hs-side_label > .rg-h-cont { border-top: 0; }
.rg-entry { margin-top: calc(.5em * var(--dg)); }
.rg-entry:first-child { margin-top: 0; }
.rg-row { display: flex; justify-content: space-between; gap: .9em; align-items: baseline; }
.rg-row .rg-lead { min-width: 0; }
.rg-t { font-weight: 700; }
.rg-org { font-style: italic; }
.rg-date { white-space: nowrap; color: __MUTED__ !important; font-size: .94em; flex: none; }
.rg-sub { color: __MUTED__ !important; font-size: .95em; }
.rg-d-inline .rg-row, .rg-d-below .rg-row { display: block; }
.rg-d-inline .rg-date::before { content: " \\00b7  "; }
.rg-d-below .rg-date { display: block; font-size: .92em; }
.rg-gut { display: grid; grid-template-columns: 6.4em minmax(0, 1fr); gap: .9em; position: relative; }
.rg-gut .rg-gdate { color: __MUTED__ !important; font-size: .9em; padding-top: .1em; }
.rg-timeline .rg-gut .rg-gbody { border-left: 2px solid var(--tint2); padding-left: .9em; position: relative;
  padding-bottom: .2em; }
.rg-timeline .rg-gut .rg-gbody::before { content: ""; position: absolute; left: -.42em; top: .35em; width: .7em;
  height: .7em; border-radius: 50%; background: var(--acc); }
.rg-skill-row { margin: .12em 0; }
.rg-skill-row b, .rg-skill-table b, .rg-skill-cols b { font-weight: 700; }
.rg-skill-table { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: .15em .9em; }
.rg-skill-cols { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: .35em 1.4em; }
.rg-chips { display: flex; flex-wrap: wrap; gap: .3em .35em; }
.rg-chip { border: 1px solid var(--tint2); background: var(--tint) !important; border-radius: 1em;
  padding: .05em .6em; font-size: .92em; }
.rg-sglabel { font-weight: 700; font-size: .93em; margin-top: .35em; }
.rg-sglabel:first-child { margin-top: 0; }
.rg-side .rg-skill-table, .rg-cell .rg-skill-table, .rg-side .rg-skill-cols, .rg-cell .rg-skill-cols {
  grid-template-columns: minmax(0, 1fr); gap: 0; }
.rg-side .rg-skill-table b, .rg-cell .rg-skill-table b { margin-top: .3em; }
""".replace("__MUTED__", "var(--muted)").replace("__LINE__", LINE)


# --------------------------------------------------------------------------------------------------------
# Building blocks
# --------------------------------------------------------------------------------------------------------

def _name_block(resume: Resume) -> str:
    p = resume.personal
    out = f'<div class="rg-name">{_e(resume.name)}</div>' if resume.name else ""
    if clean(p.title):
        out += f'<div class="rg-title-line">{_e(clean(p.title))}</div>'
    return out


def _contacts(resume: Resume) -> str:
    info = contacts(resume)
    if not info:
        return ""
    return '<div class="rg-contacts">' + "".join(f"<span>{_e(c.text)}</span>" for c in info) + "</div>"


def _header(resume: Resume, style: str) -> str:
    if style == "split":
        return f"<div>{_name_block(resume)}</div>{_contacts(resume)}"
    if style == "rule_stack":
        return _name_block(resume) + '<div class="rg-hrule"></div>' + _contacts(resume)
    if style == "monogram":
        mono = tpl.initials(resume.name)
        badge = f'<div class="rg-mono">{_e(mono)}</div>' if mono else ""
        return f'{badge}<div class="rg-head-text">{_name_block(resume)}{_contacts(resume)}</div>'
    return _name_block(resume) + _contacts(resume)


def _entry(e: Entry, t: tpl.Template) -> str:
    lead = ""
    if e.title:
        lead += f'<span class="rg-t">{_e(e.title)}</span>'
    if e.org:
        lead += (", " if e.title else "") + f'<span class="rg-org">{_e(e.org)}</span>'
    sub = [x for x in (e.location, e.detail, e.link) if x]
    bullets = "".join(f"<li>{_e(b)}</li>" for b in e.bullets)
    if t.dates == "gutter":
        body = (f'<div class="rg-lead">{lead}</div>'
                + (f'<div class="rg-sub">{_e(" · ".join(sub))}</div>' if sub else "")
                + (f"<ul>{bullets}</ul>" if bullets else ""))
        return (f'<div class="rg-entry rg-gut"><div class="rg-gdate">{_e(e.date)}</div>'
                f'<div class="rg-gbody">{body}</div></div>')
    date = f'<span class="rg-date">{_e(e.date)}</span>' if e.date else ""
    body = f'<div class="rg-row"><span class="rg-lead">{lead}</span>{date}</div>'
    if sub:
        body += f'<div class="rg-sub">{_e(" · ".join(sub))}</div>'
    if bullets:
        body += f"<ul>{bullets}</ul>"
    return f'<div class="rg-entry">{body}</div>'


def _skills(sec: Section, t: tpl.Template, narrow: bool) -> str:
    style = t.skills
    if style == "compact":
        items = [i for _, group in sec.groups for i in group]
        return f'<div class="rg-skill-row">{_e(", ".join(items))}</div>'
    if style == "chips":
        out = []
        for label, items in sec.groups:
            chips = "".join(f'<span class="rg-chip">{_e(i)}</span>' for i in items)
            out.append(f'<div class="rg-sglabel">{_e(label)}</div><div class="rg-chips">{chips}</div>')
        return "".join(out)
    if style == "table":
        cells = "".join(f"<b>{_e(label)}</b><span>{_e(', '.join(items))}</span>" for label, items in sec.groups)
        return f'<div class="rg-skill-table">{cells}</div>'
    if style == "columns":
        cells = "".join(f"<div><b>{_e(label)}</b><div>{_e(', '.join(items))}</div></div>"
                        for label, items in sec.groups)
        return f'<div class="rg-skill-cols">{cells}</div>'
    if style == "inline":
        rows = "; ".join(f"<b>{_e(label)}:</b> {_e(', '.join(items))}" for label, items in sec.groups)
        return f'<div class="rg-skill-row">{rows}</div>'
    if style == "bullets":
        if narrow:
            return "".join(f'<div class="rg-sglabel">{_e(label)}</div><ul>'
                           + "".join(f"<li>{_e(i)}</li>" for i in items) + "</ul>" for label, items in sec.groups)
        return "<ul>" + "".join(f"<li><b>{_e(label)}:</b> {_e(', '.join(items))}</li>"
                                for label, items in sec.groups) + "</ul>"
    return "".join(f'<div class="rg-skill-row"><b>{_e(label)}:</b> {_e(", ".join(items))}</div>'
                   for label, items in sec.groups)


def _section(sec: Section, t: tpl.Template, number: int, narrow: bool = False, cont: bool = False) -> str:
    """One section (or, with `cont`, the rest of a section carried over from the previous page: no heading)."""
    if sec.kind == "text":
        body = f"<div>{_e(sec.text)}</div>"
    elif sec.kind == "skills":
        body = _skills(sec, t, narrow)
    elif sec.kind == "entries":
        body = "".join(_entry(e, t) for e in sec.entries)
    elif sec.kind == "chips":
        if narrow or t.skills == "chips":
            body = '<div class="rg-chips">' + "".join(f'<span class="rg-chip">{_e(i)}</span>'
                                                      for i in sec.items) + "</div>"
        else:
            body = f"<div>{_e(', '.join(sec.items))}</div>"
    else:
        body = "<ul>" + "".join(f"<li>{_e(i)}</li>" for i in sec.items) + "</ul>"
    style = t.side_heading if narrow else t.heading
    if cont:
        label = '<div class="rg-h rg-h-cont" aria-hidden="true"></div>' if style == "side_label" else ""
        return (f'<div class="rg-sec rg-hs-{style}" data-sec="{_e(sec.key)}" data-cont="1">{label}'
                f'<div class="rg-body">{body}</div></div>')
    num = f'<span class="rg-num">{number:02d}</span>' if style == "numbered" else ""
    return (f'<div class="rg-sec rg-hs-{style}" data-sec="{_e(sec.key)}"><div class="rg-h">{num}'
            f'<span>{_e(sec.title)}</span></div><div class="rg-body">{body}</div></div>')


def _on_page(blocks: Dict[str, Section], keys: List[str], t: tpl.Template, layout, page: int,
             numbers: Dict[str, int], narrow: bool = False) -> str:
    """The pieces of `keys` that the page plan puts on `page`, as sections (carried-over parts without heading)."""
    out = []
    for key in keys:
        sec = blocks[key]
        parts = tpl.pieces(sec, t, narrow)
        idx = [i for i in range(len(parts)) if layout.page_of(key, i) == page]
        if idx:
            out.append(_section(tpl.sub_section(sec, [parts[i] for i in idx]), t, numbers[key], narrow,
                                cont=idx[0] != 0))
    return "".join(out)


FONT_URL = "app/static/fonts"   # ui/static/fonts, served by Streamlit (server.enableStaticServing)


def font_faces(*specs: tpl.FontSpec) -> str:
    """@font-face rules for the bundled OFL fonts among `specs` (the same files the PDF embeds)."""
    out = []
    for spec in dict.fromkeys(s for s in specs if s.ttf):
        for style, weight, italic in (("Regular", 400, "normal"), ("Bold", 700, "normal"),
                                      ("Italic", 400, "italic"), ("BoldItalic", 700, "italic")):
            out.append(f"@font-face {{ font-family: '{spec.pdf}'; src: url('{FONT_URL}/{spec.pdf}-{style}.ttf') "
                       f"format('truetype'); font-weight: {weight}; font-style: {italic}; font-display: swap; }}")
    return "\n".join(out)


def render_resume(resume: Resume, template_id: str, accent: str = "", *, compact: bool = False,
                  pages: Optional[int] = None, banner: str = "", style: Optional[StyleConfig] = None,
                  layout: Optional["render_pdf.Pagination"] = None) -> str:
    """The resume as an HTML fragment (style + one white sheet per page) for st.html.

    `layout`: the page plan from `render_pdf.paginate` (computed when not given): its fit level and the page of every
    section piece, so each sheet holds exactly what that PDF page holds. `compact`: the "Compact 1-Page Fit"
    spacing, `banner`: an optional label shown above the sheets (e.g. the dummy-preview notice), `style`: the live
    editor's StyleConfig (page size, margins, fonts, sizes, colours, section order, hidden sections, target pages,
    page breaks). `pages` is an older argument and is ignored: the plan decides."""
    del pages
    layout = layout or render_pdf.paginate(resume, template_id, compact, style)
    t = tpl.get(template_id)
    lk = tpl.look(t, style, accent, compact, layout.fit)
    acc = lk.accent
    blocks: Dict[str, Section] = visible_blocks(resume, style)
    main_keys, side_keys = tpl.arrange(t, list(blocks), lk.order)
    layout_kind = tpl.layout_of(t, side_keys)
    sidebar = layout_kind in ("sidebar_left", "sidebar_right")
    classes = ["rg-paper", f"rg-hd-{t.header}", f"rg-d-{t.dates}", f"rg-l-{layout_kind}",
               f"rg-sf-{t.side_fill if sidebar else 'none'}", f"rg-t-{t.id}", f"rg-page-{lk.page.lower()}"]
    if lk.compact:
        classes.append("rg-compact")
    if t.caps_name:
        classes.append("rg-caps")
    if t.timeline:
        classes.append("rg-timeline")
    css_vars = (f"--acc:{acc};--tint:{lk.tint};--tint2:{lk.tint2};--ink:{lk.ink};--muted:{lk.muted};"
                f"--hc:{lk.heading_color or acc};--hci:{lk.heading_color or lk.ink};--hs:{lk.heading_scale};"
                f"--hf:{lk.heading.css.replace(chr(39), chr(34))};--pw:{lk.page_w};--ph:{lk.page_h};"
                f"--fs:{lk.size};--m:{lk.margin};--lh:{lk.lh};--dg:{round(lk.gap, 3)};--pages:{layout.pages};"
                f"--side:{round(t.side_w * 100)}%;font-family:{lk.body.css.replace(chr(39), chr(34))};")
    name_css = (f"{font_faces(lk.body, lk.name, lk.heading)}\n"
                f".rg-t-{t.id} .rg-name, .rg-t-{t.id} .rg-mono {{ font-family: {lk.name.css}; }}")

    header_in_side = t.header == "sidebar" and sidebar
    head_html = "" if header_in_side else _header(resume, "left" if t.header == "sidebar" else t.header)
    head = f'<div class="rg-head">{head_html}</div>' if head_html else ""
    # Section numbers ("numbered" headings) in the order the PDF draws the sections.
    drawn = side_keys + main_keys if layout_kind == "top_grid" else main_keys + (side_keys if sidebar else [])
    numbers = {k: i for i, k in enumerate(drawn, 1)}
    sheets = []
    for page in range(1, layout.pages + 1):
        if layout_kind == "top_grid":
            grid = ""
            if page == 1:
                cells = "".join(f'<div class="rg-cell">{_section(blocks[k], t, numbers[k], narrow=True)}</div>'
                                for k in side_keys)
                grid = (f'<div class="rg-topgrid" style="grid-template-columns:repeat({len(side_keys)},'
                        f'minmax(0,1fr))">{cells}</div>')
            body = f'{grid}<div class="rg-main">{_on_page(blocks, main_keys, t, layout, page, numbers)}</div>'
        elif sidebar:
            main = _on_page(blocks, main_keys, t, layout, page, numbers)
            side_head = (f'<div class="rg-sec">{_name_block(resume)}{_contacts(resume)}</div>'
                         if header_in_side and page == 1 else "")
            side = side_head + _on_page(blocks, side_keys, t, layout, page, numbers, narrow=True)
            body = f'<div class="rg-grid"><div class="rg-side">{side}</div><div class="rg-main">{main}</div></div>'
        else:
            body = f'<div class="rg-main">{_on_page(blocks, main_keys, t, layout, page, numbers)}</div>'
        label = f"page {page} of {layout.pages}"
        pnum = (f'<div class="rg-pnum" aria-hidden="true">Page {page} of {layout.pages}</div>'
                if layout.pages > 1 else "")
        # The columns start at the page's top margin (no header above them): a solid sidebar bleeds to the top edge.
        gridtop = " rg-gridtop" if sidebar and (page > 1 or not head) else ""
        sheets.append(f'{pnum}<div class="{" ".join(classes)}{gridtop}" style="{_e(css_vars)}" role="document" '
                      f'data-page="{page}" aria-label="Resume preview: {_e(t.name)}, {_e(lk.page_name)}, {label}">'
                      f'{head if page == 1 else ""}{body}</div>')
    top = f'<div class="rg-banner"><span>{_e(banner)}</span></div>' if banner else ""
    return (f"<style>{BASE_CSS}\n{name_css}</style>"
            f'<div class="rg-wrap">{top}<div class="rg-sheets" data-pages="{layout.pages}">{"".join(sheets)}</div>'
            f'</div>')


# --------------------------------------------------------------------------------------------------------
# Gallery thumbnails: an abstract mini A4 page per template, pure HTML/CSS (no image, no PDF render)
# --------------------------------------------------------------------------------------------------------

THUMB_CSS = """
.rg-thumb { background: #ffffff !important; border-radius: 3px; border: 1px solid #d5d9de; width: 100%;
  aspect-ratio: 210 / 297; padding: 8% 9%; overflow: hidden; display: flex; flex-direction: column; gap: 4px;
  box-sizing: border-box; }
.rg-thumb * { box-sizing: border-box; }
.rg-thumb .l { height: 3px; border-radius: 2px; background: #c9ced4; flex: none; }
.rg-thumb .nm { height: 6px; border-radius: 2px; width: 46%; flex: none; }
.rg-thumb .hd { display: flex; flex-direction: column; gap: 3px; flex: none; }
.rg-thumb .cols { display: flex; gap: 6px; flex: 1; min-height: 0; }
.rg-thumb .col { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.rg-thumb .h { height: 4px; width: 38%; border-radius: 1px; margin-top: 2px; flex: none; }
.rg-thumb .chip { display: inline-block; height: 5px; width: 14px; border-radius: 3px; margin-right: 2px; }
"""


def _lines(widths: List[int], color: str = "#c9ced4") -> str:
    return "".join(f'<div class="l" style="width:{w}%;background:{color}"></div>' for w in widths)


def _thumb_heading(style: str, acc: str, light: bool = False, n: int = 1) -> str:
    color = "#ffffff" if light else acc
    if style == "numbered":
        return (f'<div style="display:flex;gap:3px;align-items:center;margin-top:2px"><div style="width:7%;height:4px;'
                f'background:{color}"></div><div style="width:30%;height:3px;background:#555d66"></div></div>')
    if style == "rule_after":
        return (f'<div style="display:flex;gap:3px;align-items:center;margin-top:2px"><div style="width:28%;'
                f'height:4px;background:{color}"></div><div style="flex:1;height:1px;background:{color}"></div></div>')
    css = {
        "rule": f"width:100%;height:2px;background:{color};margin-top:3px",
        "caps_rule": "width:100%;height:2px;background:#2b2b2b;margin-top:3px",
        "smallcaps": "width:100%;height:1px;background:#888;margin-top:3px",
        "double": "width:100%;height:4px;border-top:1px solid #2b2b2b;border-bottom:1px solid #2b2b2b;margin-top:3px",
        "band": f"width:100%;height:6px;background:{_tint(acc, .82)}",
        "boxed": f"width:34%;height:7px;border:1.2px solid {color}",
        "bar": f"width:34%;height:5px;background:{color};border-left:3px solid {color}",
        "dot": f"width:30%;height:4px;background:{color};border-radius:3px",
        "short": f"width:16%;height:3px;background:{color}",
        "plain": f"width:30%;height:3px;background:{color};opacity:.7",
        "tag": f"width:30%;height:7px;background:{color};border-radius:2px",
        "side_label": f"width:18%;height:2px;background:{color}",
    }[style]
    return f'<div class="h" style="{css}"></div>'


def _thumb_body(t: tpl.Template, acc: str, light: bool = False, rows: int = 4, narrow: bool = False) -> str:
    line = "rgba(255,255,255,.55)" if light else "#c9ced4"
    style = t.side_heading if narrow else t.heading
    out = ""
    for i in range(rows):
        if style == "side_label":  # label column + content
            out += (f'<div style="display:flex;gap:4px;margin-top:2px"><div style="width:20%">'
                    f'{_thumb_heading(style, acc, light)}</div><div style="flex:1;display:flex;flex-direction:column;'
                    f'gap:3px">{_lines([94, 78], line)}</div></div>')
            continue
        out += _thumb_heading(style, acc, light, i + 1)
        if t.skills in ("chips",) and i == 1:
            out += "<div>" + "".join(f'<span class="chip" style="background:{_tint(acc, .75)}"></span>'
                                     for _ in range(4)) + "</div>"
        elif t.skills == "columns" and i == 1 and not narrow:
            out += (f'<div style="display:flex;gap:5px"><div style="flex:1">{_lines([90, 70], line)}</div>'
                    f'<div style="flex:1">{_lines([86, 64], line)}</div></div>')
        elif t.dates == "gutter":
            gut = "border-left:2px solid " + _tint(acc, .6) if t.timeline else ""
            out += (f'<div style="display:flex;gap:4px"><div style="width:18%">{_lines([90], line)}</div>'
                    f'<div style="flex:1;{gut};padding-left:3px">{_lines([92, 80], line)}</div></div>')
        else:
            out += _lines([96, 84, 70][: 2 if i else 3], line)
    return out


def thumbnail(template_id: str, accent: str = "") -> str:
    """A small abstract A4 page of one template: header style, columns / grid, headings, chips, dates."""
    t = tpl.get(template_id)
    acc = tpl.accent_for(t, accent)
    align = {"center": "center", "boxed": "center", "right": "flex-end"}.get(t.header, "flex-start")
    name = f'<div class="nm" style="background:{acc};align-self:{align}"></div>'
    sub = f'<div class="l" style="width:62%;align-self:{align}"></div>'
    bleed = "margin:-9% -10% 2px;padding:9% 10% 6%"
    if t.header == "band":
        head = (f'<div class="hd" style="background:{acc};{bleed}"><div class="nm" style="background:#fff"></div>'
                f'<div class="l" style="width:60%;background:rgba(255,255,255,.6)"></div></div>')
    elif t.header == "tint":
        head = f'<div class="hd" style="background:{_tint(acc, .88)};{bleed};border-bottom:2px solid {acc}">{name}{sub}</div>'
    elif t.header == "split":
        head = (f'<div class="hd" style="flex-direction:row;justify-content:space-between;border-bottom:2px solid '
                f'{acc};padding-bottom:4px"><div style="width:50%">{name.replace("46%", "90%")}</div>'
                f'<div style="width:30%">{_lines([100, 80])}</div></div>')
    elif t.header == "monogram":
        head = (f'<div class="hd" style="flex-direction:row;gap:5px;align-items:center"><div style="width:16%;'
                f'aspect-ratio:1;background:{acc};border-radius:2px"></div><div style="flex:1;display:flex;'
                f'flex-direction:column;gap:3px">{name.replace("46%", "60%")}{_lines([80])}</div></div>')
    elif t.header == "rule_stack":
        head = (f'<div class="hd">{name}{sub}<div style="height:3px;background:{acc}"></div>'
                f'{_lines([70])}</div>')
    elif t.header == "boxed":
        head = f'<div class="hd" style="border:1.2px solid {acc};padding:4px">{name}{sub}</div>'
    elif t.header == "sidebar":
        head = ""
    else:
        border = f"border-left:3px solid {acc};padding-left:4px;" if t.header == "left" else ""
        head = f'<div class="hd" style="{border}">{name}{sub}</div>'

    if t.two_column:
        solid = t.side_fill == "solid"
        fill = {"tint": _tint(acc, .9), "solid": acc}.get(t.side_fill, "transparent")
        side_inner = ""
        if t.header == "sidebar":
            side_inner = ('<div class="nm" style="background:#fff;width:80%"></div>'
                          + _lines([70, 60], "rgba(255,255,255,.6)"))
        side_inner += _thumb_body(t, acc, light=solid, rows=3, narrow=True)
        edge = "border-right" if t.layout == "sidebar_left" else "border-left"
        border = {"none": f"{edge}:1px solid #d5d9de;", "line": f"{edge}:1.5px solid {acc};"}.get(t.side_fill, "")
        side = (f'<div class="col" style="width:{round(t.side_w * 100)}%;background:{fill};{border}'
                f'padding:4px;border-radius:2px">{side_inner}</div>')
        main = f'<div class="col" style="flex:1">{_thumb_body(t, acc, rows=5)}</div>'
        cols = side + main if t.layout == "sidebar_left" else main + side
        body = f'<div class="cols">{cols}</div>'
    elif t.grid:
        cells = "".join(f'<div class="col" style="flex:1">{_thumb_body(t, acc, rows=1, narrow=True)}</div>'
                        for _ in range(3))
        body = (f'<div class="cols" style="flex:none;border-bottom:1px solid #d5d9de;padding-bottom:4px">{cells}</div>'
                f'<div class="col" style="flex:1">{_thumb_body(t, acc, rows=4)}</div>')
    else:
        body = f'<div class="col" style="flex:1">{_thumb_body(t, acc, rows=6)}</div>'
    return f'<div class="rg-thumb" aria-hidden="true">{head}{body}</div>'
