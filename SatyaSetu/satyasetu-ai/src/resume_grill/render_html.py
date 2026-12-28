"""HTML/CSS renderer: the live resume preview and the gallery's mini thumbnails, for all 25 templates.

The preview is a white "paper" sheet with dark text in both the app's light and dark themes (every colour inside
it is set with !important so the app theme can't leak in). All CSS is scoped to `.rg-paper` / `.rg-thumb`. Two-column
templates stack into one column when the preview itself is narrower than 440px (a container query on the preview,
not the screen), which keeps phones free of sideways scrolling while a laptop's half-width column keeps the layout.
"""

from __future__ import annotations

from html import escape
from typing import Dict, List

from src.resume_grill import templates as tpl
from src.resume_grill.schema import Entry, Resume, Section, build_blocks, clean, contacts

FONTS = {
    "sans": "'Helvetica Neue', Helvetica, Arial, sans-serif",
    "serif": "'Times New Roman', Times, Georgia, serif",
}
INK = "#1f2328"
MUTED = "#555d66"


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
.rg-wrap { container-type: inline-size; width: 100%; max-width: 860px; margin: 0 auto; }
.rg-paper { background: #ffffff !important; color: __INK__ !important; border-radius: 6px;
  box-shadow: 0 1px 3px rgba(0,0,0,.18), 0 8px 24px rgba(0,0,0,.12); padding: 34px 36px 40px;
  font-size: calc(var(--fs) * 1.3px); line-height: 1.38; overflow-wrap: anywhere; word-break: normal;
  box-sizing: border-box; width: 100%; text-align: left; }
.rg-paper * { box-sizing: border-box; color: inherit !important; font-family: inherit; margin: 0; padding: 0;
  letter-spacing: normal; }
.rg-paper a { text-decoration: none; }
.rg-paper ul { margin: .2em 0 0 1.15em !important; padding: 0 !important; list-style: disc; font-size: inherit !important; }
.rg-paper li { margin: .1em 0 !important; padding-left: .1em !important; font-size: inherit !important;
  line-height: inherit !important; }
.rg-paper li::marker { color: var(--acc); }
.rg-name { font-size: 2.15em; font-weight: 700; line-height: 1.1; color: var(--acc) !important; }
.rg-caps .rg-name { text-transform: uppercase; letter-spacing: .06em; font-size: 1.9em; }
.rg-title-line { font-size: 1.08em; margin-top: .2em; color: __MUTED__ !important; }
.rg-contacts { margin-top: .45em; font-size: .92em; color: __MUTED__ !important; display: flex; flex-wrap: wrap;
  gap: .1em .55em; }
.rg-contacts span + span::before { content: "|"; margin-right: .55em; color: #b0b6bd !important; }
.rg-head { margin-bottom: 1em; }
.rg-hd-center .rg-head { text-align: center; }
.rg-hd-center .rg-contacts { justify-content: center; }
.rg-hd-split .rg-head { display: flex; justify-content: space-between; gap: 1.2em; align-items: flex-end;
  border-bottom: 2px solid var(--acc); padding-bottom: .7em; }
.rg-hd-split .rg-contacts { flex-direction: column; align-items: flex-end; gap: .05em; margin-top: 0; }
.rg-hd-split .rg-contacts span + span::before { content: none; }
.rg-hd-band .rg-head { background: var(--acc); margin: -34px -36px 1.1em; padding: 26px 36px 20px; }
.rg-hd-band .rg-head * { color: #ffffff !important; }
.rg-hd-band .rg-contacts span + span::before { color: rgba(255,255,255,.6) !important; }
.rg-hd-tint .rg-head { background: var(--tint); margin: -34px -36px 1.1em; padding: 24px 36px 18px;
  border-bottom: 3px solid var(--acc); }
.rg-hd-left .rg-head { border-left: 4px solid var(--acc); padding-left: .8em; }
.rg-grid { display: grid; gap: 1.6em; align-items: start; }
.rg-l-sidebar_left .rg-grid { grid-template-columns: var(--side) minmax(0, 1fr); }
.rg-l-sidebar_right .rg-grid { grid-template-columns: minmax(0, 1fr) var(--side); }
.rg-l-sidebar_left .rg-side { order: 0; } .rg-l-sidebar_left .rg-main { order: 1; }
.rg-sf-tint .rg-side { background: var(--tint); padding: 1em .95em; border-radius: 4px; }
.rg-sf-solid .rg-side { background: var(--acc); padding: 1.2em 1em; border-radius: 4px; }
.rg-sf-solid .rg-side, .rg-sf-solid .rg-side * { color: #ffffff !important; }
.rg-sf-solid .rg-side li::marker { color: #ffffff; }
.rg-sf-solid .rg-side .rg-chip { background: rgba(255,255,255,.16) !important; border-color: rgba(255,255,255,.4); }
.rg-sf-solid .rg-side .rg-name { font-size: 1.6em; }
.rg-sf-solid .rg-side .rg-contacts { flex-direction: column; }
.rg-sf-solid .rg-side .rg-contacts span + span::before { content: none; }
.rg-sf-none.rg-l-sidebar_left .rg-side { border-right: 1px solid #d5d9de; padding-right: 1.1em; }
.rg-sf-none.rg-l-sidebar_right .rg-side { border-left: 1px solid #d5d9de; padding-left: 1.1em; }
.rg-sec { margin-top: .95em; break-inside: avoid-page; }
.rg-sec:first-child { margin-top: 0; }
.rg-h { font-weight: 700; font-size: 1.08em; color: var(--acc) !important; margin-bottom: .45em; }
.rg-hs-rule .rg-h { border-bottom: 1px solid var(--acc); padding-bottom: .15em; }
.rg-hs-caps_rule .rg-h { text-transform: uppercase; letter-spacing: .08em; font-size: 1em;
  border-bottom: 1.5px solid #2b2b2b; padding-bottom: .15em; }
.rg-hs-smallcaps .rg-h { font-variant: small-caps; letter-spacing: .05em; font-size: 1.16em;
  border-bottom: .5px solid #888; padding-bottom: .1em; }
.rg-hs-plain .rg-h { text-transform: uppercase; letter-spacing: .14em; font-size: .9em; }
.rg-hs-bar .rg-h { border-left: 4px solid var(--acc); padding-left: .5em; text-transform: uppercase;
  letter-spacing: .06em; font-size: .98em; }
.rg-hs-band .rg-h { background: var(--tint); padding: .22em .55em; text-transform: uppercase; letter-spacing: .06em;
  font-size: .95em; border-radius: 2px; }
.rg-hs-boxed .rg-h { border: 1.2px solid var(--acc); padding: .18em .55em; display: inline-block;
  text-transform: uppercase; letter-spacing: .07em; font-size: .92em; }
.rg-hs-dot .rg-h::before { content: ""; display: inline-block; width: .55em; height: .55em; border-radius: 50%;
  background: var(--acc); margin-right: .5em; vertical-align: .08em; }
.rg-hs-short .rg-h::after { content: ""; display: block; width: 2.4em; height: 3px; background: var(--acc);
  margin-top: .18em; border-radius: 2px; }
.rg-hs-double .rg-h { text-transform: uppercase; letter-spacing: .06em; font-size: .98em;
  border-top: 1px solid #2b2b2b; border-bottom: 1px solid #2b2b2b; padding: .1em 0; text-align: center; }
.rg-entry { margin-top: .5em; }
.rg-entry:first-of-type { margin-top: 0; }
.rg-row { display: flex; justify-content: space-between; gap: .9em; align-items: baseline; }
.rg-row .rg-lead { min-width: 0; }
.rg-t { font-weight: 700; }
.rg-org { font-style: italic; }
.rg-date { white-space: nowrap; color: __MUTED__ !important; font-size: .94em; flex: none; }
.rg-sub { color: __MUTED__ !important; font-size: .95em; }
.rg-d-inline .rg-row { display: block; }
.rg-d-inline .rg-date::before { content: " \\00b7  "; }
.rg-gut { display: grid; grid-template-columns: 6.4em minmax(0, 1fr); gap: .9em; position: relative; }
.rg-gut .rg-gdate { color: __MUTED__ !important; font-size: .9em; padding-top: .1em; }
.rg-timeline .rg-gut .rg-gbody { border-left: 2px solid var(--tint2); padding-left: .9em; position: relative;
  padding-bottom: .2em; }
.rg-timeline .rg-gut .rg-gbody::before { content: ""; position: absolute; left: -.42em; top: .35em; width: .7em;
  height: .7em; border-radius: 50%; background: var(--acc); }
.rg-skill-row { margin: .12em 0; }
.rg-skill-row b { font-weight: 700; }
.rg-skill-table { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: .15em .9em; }
.rg-skill-table b { font-weight: 700; }
.rg-chips { display: flex; flex-wrap: wrap; gap: .3em .35em; }
.rg-chip { border: 1px solid var(--tint2); background: var(--tint) !important; border-radius: 1em;
  padding: .05em .6em; font-size: .92em; }
.rg-sglabel { font-weight: 700; font-size: .93em; margin-top: .35em; }
.rg-sglabel:first-child { margin-top: 0; }
.rg-side .rg-skill-table { grid-template-columns: minmax(0, 1fr); gap: 0; }
.rg-side .rg-skill-table b { margin-top: .3em; }
@container (max-width: 440px) {
  .rg-paper { padding: 20px 18px 24px; font-size: calc(var(--fs) * 1.2px); }
  .rg-hd-band .rg-head, .rg-hd-tint .rg-head { margin: -20px -18px 1em; padding: 18px 18px 14px; }
  .rg-grid { grid-template-columns: minmax(0, 1fr) !important; }
  .rg-main { order: 0 !important; }
  .rg-side { order: 1 !important; border: none !important; padding-left: 0; padding-right: 0; }
  .rg-sf-tint .rg-side, .rg-sf-solid .rg-side { padding: .9em; }
  .rg-hd-split .rg-head { display: block; }
  .rg-hd-split .rg-contacts { flex-direction: row; align-items: flex-start; flex-wrap: wrap; margin-top: .4em; }
  .rg-row { display: block; }
  .rg-date { display: block; white-space: normal; }
  .rg-gut { grid-template-columns: minmax(0, 1fr); gap: .1em; }
  .rg-skill-table { grid-template-columns: minmax(0, 1fr); }
}
""".replace("__INK__", INK).replace("__MUTED__", MUTED)


# --------------------------------------------------------------------------------------------------------
# Building blocks
# --------------------------------------------------------------------------------------------------------

def _header(resume: Resume) -> str:
    p = resume.personal
    parts = []
    if resume.name:
        parts.append(f'<div class="rg-name">{_e(resume.name)}</div>')
    if clean(p.title):
        parts.append(f'<div class="rg-title-line">{_e(clean(p.title))}</div>')
    info = contacts(resume)
    if info:
        spans = "".join(f"<span>{_e(c.text)}</span>" for c in info)
        parts.append(f'<div class="rg-contacts">{spans}</div>')
    return "".join(parts)


def _split_header(resume: Resume) -> str:
    p = resume.personal
    left = (f'<div class="rg-name">{_e(resume.name)}</div>' if resume.name else "") + (
        f'<div class="rg-title-line">{_e(clean(p.title))}</div>' if clean(p.title) else "")
    info = contacts(resume)
    right = ('<div class="rg-contacts">' + "".join(f"<span>{_e(c.text)}</span>" for c in info) + "</div>"
             if info else "")
    return f"<div>{left}</div>{right}"


def _entry(e: Entry, t: tpl.Template) -> str:
    lead = ""
    if e.title:
        lead += f'<span class="rg-t">{_e(e.title)}</span>'
    if e.org:
        lead += (", " if e.title else "") + f'<span class="rg-org">{_e(e.org)}</span>'
    sub = [x for x in (e.location, e.detail, e.link) if x]
    bullets = "".join(f"<li>{_e(b)}</li>" for b in e.bullets)
    body = ""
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


def _skills(sec: Section, t: tpl.Template, in_side: bool) -> str:
    style = t.skills
    if style == "chips":
        out = []
        for label, items in sec.groups:
            chips = "".join(f'<span class="rg-chip">{_e(i)}</span>' for i in items)
            out.append(f'<div class="rg-sglabel">{_e(label)}</div><div class="rg-chips">{chips}</div>')
        return "".join(out)
    if style == "table":
        cells = "".join(f"<b>{_e(label)}</b><span>{_e(', '.join(items))}</span>" for label, items in sec.groups)
        return f'<div class="rg-skill-table">{cells}</div>'
    if style == "inline":
        rows = "; ".join(f"<b>{_e(label)}:</b> {_e(', '.join(items))}" for label, items in sec.groups)
        return f'<div class="rg-skill-row">{rows}</div>'
    if style == "bullets":
        if in_side:
            return "".join(f'<div class="rg-sglabel">{_e(label)}</div><ul>'
                           + "".join(f"<li>{_e(i)}</li>" for i in items) + "</ul>" for label, items in sec.groups)
        return "<ul>" + "".join(f"<li><b>{_e(label)}:</b> {_e(', '.join(items))}</li>"
                                for label, items in sec.groups) + "</ul>"
    return "".join(f'<div class="rg-skill-row"><b>{_e(label)}:</b> {_e(", ".join(items))}</div>'
                   for label, items in sec.groups)


def _section(sec: Section, t: tpl.Template, in_side: bool = False) -> str:
    if sec.kind == "text":
        body = f"<div>{_e(sec.text)}</div>"
    elif sec.kind == "skills":
        body = _skills(sec, t, in_side)
    elif sec.kind == "entries":
        body = "".join(_entry(e, t) for e in sec.entries)
    elif sec.kind == "chips":
        if in_side or t.skills == "chips":
            body = '<div class="rg-chips">' + "".join(f'<span class="rg-chip">{_e(i)}</span>'
                                                      for i in sec.items) + "</div>"
        else:
            body = f"<div>{_e(', '.join(sec.items))}</div>"
    else:
        body = "<ul>" + "".join(f"<li>{_e(i)}</li>" for i in sec.items) + "</ul>"
    return f'<div class="rg-sec" data-sec="{_e(sec.key)}"><div class="rg-h">{_e(sec.title)}</div>{body}</div>'


def render_resume(resume: Resume, template_id: str, accent: str = "") -> str:
    """The resume as an HTML fragment (style + paper) for st.html."""
    t = tpl.get(template_id)
    acc = tpl.accent_for(t, accent)
    blocks: Dict[str, Section] = build_blocks(resume)
    main_keys, side_keys = tpl.arrange(t, list(blocks))
    layout = t.layout if side_keys else "single"
    classes = ["rg-paper", f"rg-hd-{t.header}", f"rg-hs-{t.heading}", f"rg-d-{t.dates}", f"rg-l-{layout}",
               f"rg-sf-{t.side_fill if side_keys else 'none'}", f"rg-t-{t.id}"]
    if t.caps_name:
        classes.append("rg-caps")
    if t.timeline:
        classes.append("rg-timeline")
    style = (f"--acc:{acc};--tint:{_tint(acc, .9)};--tint2:{_tint(acc, .7)};--fs:{t.size};"
             f"--side:{round(t.side_w * 100)}%;font-family:{FONTS[t.font]};")
    name_css = f".rg-t-{t.id} .rg-name {{ font-family: {FONTS[t.name_font]}; }}"

    header_in_side = t.header == "sidebar" and bool(side_keys)
    head_html = _split_header(resume) if t.header == "split" else _header(resume)
    head = f'<div class="rg-head">{head_html}</div>' if head_html and not header_in_side else ""
    main = "".join(_section(blocks[k], t) for k in main_keys)
    if side_keys:
        side_head = f'<div class="rg-sec">{_header(resume)}</div>' if header_in_side else ""
        side = side_head + "".join(_section(blocks[k], t, in_side=True) for k in side_keys)
        body = f'<div class="rg-grid"><div class="rg-side">{side}</div><div class="rg-main">{main}</div></div>'
    else:
        body = f'<div class="rg-main">{main}</div>'
    return (f"<style>{BASE_CSS}\n{name_css}</style>"
            f'<div class="rg-wrap"><div class="{" ".join(classes)}" style="{style}" role="document" '
            f'aria-label="Resume preview: {_e(t.name)}">{head}{body}</div></div>')


# --------------------------------------------------------------------------------------------------------
# Gallery thumbnails: an abstract mini page per template, pure HTML/CSS
# --------------------------------------------------------------------------------------------------------

THUMB_CSS = """
.rg-thumb { background: #ffffff !important; border-radius: 4px; border: 1px solid #d5d9de; height: 132px;
  padding: 9px 10px; overflow: hidden; display: flex; flex-direction: column; gap: 4px; box-sizing: border-box; }
.rg-thumb * { box-sizing: border-box; }
.rg-thumb .l { height: 3px; border-radius: 2px; background: #c9ced4; }
.rg-thumb .nm { height: 6px; border-radius: 2px; width: 46%; }
.rg-thumb .hd { display: flex; flex-direction: column; gap: 3px; }
.rg-thumb .cols { display: flex; gap: 6px; flex: 1; min-height: 0; }
.rg-thumb .col { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.rg-thumb .h { height: 4px; width: 38%; border-radius: 1px; margin-top: 2px; }
.rg-thumb .chip { display: inline-block; height: 5px; width: 14px; border-radius: 3px; margin-right: 2px; }
"""


def _lines(widths: List[int], color: str = "#c9ced4") -> str:
    return "".join(f'<div class="l" style="width:{w}%;background:{color}"></div>' for w in widths)


def _thumb_heading(t: tpl.Template, acc: str, light: bool = False) -> str:
    color = "#ffffff" if light else acc
    style = {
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
    }[t.heading]
    return f'<div class="h" style="{style}"></div>'


def _thumb_body(t: tpl.Template, acc: str, light: bool = False, rows: int = 3) -> str:
    line = "rgba(255,255,255,.55)" if light else "#c9ced4"
    out = ""
    for i in range(rows):
        out += _thumb_heading(t, acc, light)
        if t.skills == "chips" and i == 1:
            out += "<div>" + "".join(f'<span class="chip" style="background:{_tint(acc, .75)}"></span>'
                                     for _ in range(4)) + "</div>"
        elif t.dates == "gutter":
            gut = "border-left:2px solid " + _tint(acc, .6) if t.timeline else ""
            out += (f'<div style="display:flex;gap:4px"><div style="width:18%">{_lines([90], line)}</div>'
                    f'<div style="flex:1;{gut};padding-left:3px">{_lines([92, 80], line)}</div></div>')
        else:
            out += _lines([96, 84, 70][: 2 if i else 3], line)
    return out


def thumbnail(template_id: str, accent: str = "") -> str:
    """A small abstract preview of one template (header style, columns, headings, chips, timeline)."""
    t = tpl.get(template_id)
    acc = tpl.accent_for(t, accent)
    align = "center" if t.header == "center" else "flex-start"
    name = f'<div class="nm" style="background:{acc};align-self:{align}"></div>'
    sub = f'<div class="l" style="width:62%;align-self:{align}"></div>'
    if t.header == "band":
        head = (f'<div class="hd" style="background:{acc};margin:-9px -10px 2px;padding:9px 10px">'
                f'<div class="nm" style="background:#fff"></div><div class="l" style="width:60%;'
                f'background:rgba(255,255,255,.6)"></div></div>')
    elif t.header == "tint":
        head = (f'<div class="hd" style="background:{_tint(acc, .88)};margin:-9px -10px 2px;padding:9px 10px;'
                f'border-bottom:2px solid {acc}">{name}{sub}</div>')
    elif t.header == "split":
        head = (f'<div class="hd" style="flex-direction:row;justify-content:space-between;border-bottom:2px solid '
                f'{acc};padding-bottom:4px"><div style="width:50%">{name.replace("46%", "90%")}</div>'
                f'<div style="width:30%">{_lines([100, 80])}</div></div>')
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
        side_inner += _thumb_body(t, acc, light=solid, rows=2)
        border = "" if t.side_fill != "none" else "border-left:1px solid #d5d9de;border-right:1px solid #d5d9de;"
        side = (f'<div class="col" style="width:{round(t.side_w * 100)}%;background:{fill};{border}'
                f'padding:4px;border-radius:2px">{side_inner}</div>')
        main = f'<div class="col" style="flex:1">{_thumb_body(t, acc)}</div>'
        cols = side + main if t.layout == "sidebar_left" else main + side
        body = f'<div class="cols">{cols}</div>'
    else:
        body = f'<div class="col" style="flex:1">{_thumb_body(t, acc)}</div>'
    return f'<div class="rg-thumb" aria-hidden="true">{head}{body}</div>'
