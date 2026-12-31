"""ResumeGrill: pick one of 50 ATS-friendly templates, customise it in a split-screen live editor (text, sections,
page size, margins, fonts, sizes, colours) with an exact preview of the PDF / Word pages, then grill any resume -
built here or uploaded - section by section, and practise with the Grill Assistant chat.

Tabs:
  * Templates: category pills, search and mini thumbnails of all 50; the chosen one is shown at once, filled with a
    labelled fictional profile ("Dummy Preview — Your data replaces this") until the user has data of their own.
  * Edit & Customize: left, "Content & Sections" (every text field, section order ↑ ↓, hide / restore, rename,
    delete with undo, custom sections, AI polish) and "Design & Layout" (template switch, page size, margins, compact
    fit, fonts, sizes, colours with a readability check, reset); right, the sticky live preview with the page-fit
    estimate, Dummy / My data, zoom, downloads and "Grill This Resume →". Below 992 px wide, an Edit / Live Preview
    switch shows one side at a time. Above both sides, the page bar: the page count ("1 A4 page · auto"),
    - Remove Page (disabled at 1 page; drops the user's page breaks first, then tightens the spacing, never deletes
    text, and shows a notice if the content still needs more pages) and + Add Page (up to 4: a section near the
    middle of the fullest page starts the new one). Each section's ⋮ menu has "Start on a new page". The preview
    shows one white sheet per PDF page (render_pdf.paginate is the one page plan for the preview, PDF and DOCX).
  * Resume Grill: one pipeline for a built and an uploaded resume (src/resume_grill/griller.py), then "Interview
    Questions" and "Ask Grill Assistant (Chat)" (src/resume_grill/assistant.py).

Every design choice is one StyleConfig (src/resume_grill/schema.py) passed to the HTML preview, the PDF and the DOCX,
so all three agree. Everything lives in st.session_state (guests included): uploads are read from memory, exports
are built in memory, the grill runs on a background thread that only touches the in-memory job, the chat history is
session-only, and nothing is written to disk or to the database except the usual usage row for signed-in accounts.
"""

from __future__ import annotations

import copy
import hashlib
import time
from functools import partial
from typing import Any, Dict, List, Optional, Tuple

import streamlit as st

import satya_ui as ui
from src.resume_grill import assistant, griller, parser, render_docx, render_html, render_pdf
from src.resume_grill import templates as tpl
from src.resume_grill.schema import (MAX_PAGES, QA_SECTIONS, SKILL_GROUPS, SECTION_TITLES, GrillResult, InterviewQA,
                                     Resume, StyleConfig, build_blocks, clean, resume_to_text, visible_blocks)

ss = st.session_state
TEMPLATES_TAB, EDITOR, GRILL = "Templates", "Edit & Customize", "Resume Grill"
CONTENT, DESIGN = "Content & Sections", "Design & Layout"
QUESTIONS, CHAT = "Interview Questions", "Ask Grill Assistant (Chat)"
MV_EDIT, MV_PREVIEW = "Edit", "Live Preview"
ZOOMS = ["Fit width", "85%", "100%"]
DEFAULT_ACCENT = "Template default"
TEMPLATE_MARGIN = "Template"
ALL = "All"
CATEGORY_SHORT = {ALL: f"All {len(tpl.TEMPLATES)}",
                  **dict(zip(tpl.CATEGORIES, ["ATS & Classic", "Tech", "Business", "Creative", "Academic & Freshers"]))}
PV_DUMMY, PV_MINE = "Dummy preview", "My data"
DIFFS = [ALL, "Easy", "Medium", "Hard"]
PAGE_SIZE = 30            # question cards shown before "Show more"
POLL_S = 1.0              # how often the results refresh while questions are being written
MM_PX = 96 / 25.4         # CSS pixels per millimetre (the page at its real size)

# Repeatable entries: kind -> (Resume field, rows of fields, add label, title field)
ENTRY_KINDS: Dict[str, Dict[str, Any]] = {
    "edu": {"field": "education", "add": "Add education", "title": "degree", "name": "Education",
            "rows": [["degree", "institute"], ["location", "score"], ["start", "end"], ["coursework"]]},
    "proj": {"field": "projects", "add": "Add project", "title": "title", "name": "Project",
             "rows": [["title", "tech"], ["link"], ["start", "end"], ["bullets"]]},
    "exp": {"field": "experience", "add": "Add internship or job", "title": "role", "name": "Experience",
            "rows": [["role", "company"], ["location"], ["start", "end"], ["bullets"]]},
    "cert": {"field": "certifications", "add": "Add certification", "title": "name", "name": "Certification",
             "rows": [["name", "issuer"], ["date", "link"]]},
    "ach": {"field": "achievements", "add": "Add achievement", "title": "title", "name": "Achievement",
            "rows": [["title", "date"], ["detail"]]},
    "cus": {"field": "custom_sections", "add": "Add Custom Section", "title": "heading", "name": "Custom section",
            "rows": [["heading"], ["items"]]},
}
LABELS = {
    "degree": "Degree or class", "institute": "Institute", "location": "Location", "score": "CGPA or percentage",
    "start": "Start", "end": "End (or Present)", "coursework": "Relevant coursework", "title": "Title",
    "tech": "Tech stack", "link": "Live or GitHub link", "bullets": "Bullet points (one per line)",
    "role": "Role", "company": "Company", "name": "Certificate or course", "issuer": "Issued by",
    "date": "Date", "detail": "Details", "heading": "Section heading", "items": "Entries (one per line)",
}
PLACEHOLDERS = {
    "degree": "B.Tech in Computer Science", "institute": "IIT Delhi", "score": "CGPA 8.4/10",
    "start": "Aug 2021", "end": "May 2025", "tech": "Python, FastAPI, PostgreSQL", "link": "github.com/you/project",
    "role": "Software Engineering Intern", "heading": "Publications, Open Source, Volunteer Work...",
    "bullets": "Built ...\nImplemented ...", "items": "One entry per line",
}
TEXTAREAS = {"bullets", "items"}
PERSONAL = [("full_name", "Full name (required)"), ("title", "Target title"), ("email", "Email"),
            ("phone", "Phone"), ("location", "Location"), ("linkedin", "LinkedIn"), ("github", "GitHub"),
            ("website", "Portfolio or website")]
# Where each built-in section's text lives in the form (for Delete / Undo).
SECTION_STATE = {"summary": ("rg_summary",), "skills": ("rg_sk_",), "leadership": ("rg_lead",),
                 "languages": ("rg_langs",), "interests": ("rg_interests",)}
SECTION_KIND = {"education": "edu", "experience": "exp", "projects": "proj", "certifications": "cert",
                "achievements": "ach"}
# Design widgets: key -> (StyleConfig field, label, (min, max), step, help)
STYLE_SLIDERS: Dict[str, Tuple[str, str, Tuple[float, float], float, str]] = {
    "rg_st_body": ("body_pt", "Body text size (pt)", tpl.BODY_PT_RANGE, 0.5,
                   "9.5-11 pt reads best on paper and in ATS parsers."),
    "rg_st_hscale": ("heading_scale", "Heading size (× template)", tpl.HEADING_SCALE_RANGE, 0.05, ""),
    "rg_st_lh": ("line_height", "Line height", tpl.LINE_HEIGHT_RANGE, 0.01, ""),
    "rg_st_gap": ("section_gap_pt", "Space between sections (pt)", tpl.SECTION_GAP_RANGE, 0.5, ""),
}
COLOR_KEYS = {"rg_st_acc": ("accent_color", "Accent / primary"), "rg_st_hc": ("heading_color", "Headings"),
              "rg_st_ink": ("body_color", "Body text"), "rg_st_tint": ("tint_color", "Sidebar / header tint")}
# The resume form (cleared by "Reset Content"), and the page's settings (kept by it).
FORM_PREFIXES = ("rg_p_", "rg_summary", "rg_sk_", "rg_lead", "rg_langs", "rg_interests", "rg_title_",
                 *(f"rg_{k}_" for k in ENTRY_KINDS))
SETTING_PREFIXES = ("rg_accent", "rg_cat", "rg_tsearch", "rg_pv_mode", "rg_compact", "rg_role", "rg_jd", "rg_level",
                    "rg_src", "rg_paste", "rg_practice", "rg_filter", "rg_qdiff", "rg_qsearch", "rg_inc_", "rg_n_",
                    "rg_tab", "rg_etab", "rg_gtab", "rg_st_", "rg_zoom", "rg_mview", "rg_tpick")
# Widget keys kept across page switches (Streamlit drops a widget's state when its page or tab is not shown).
KEEP_PREFIXES = FORM_PREFIXES + SETTING_PREFIXES
BUTTON_PREFIXES = ("rg_del_", "rg_ai_", "rg_add_", "rg_b_")   # buttons: their state can never be set
VIEW_KEYS = ("rg_tab", "rg_etab", "rg_gtab", "rg_mview")   # the switches that show or hide widget groups

PAGE_CSS = """<style>
.st-key-rg_gallery [data-testid="stCaptionContainer"] p { line-height: 1.3; }
/* Template gallery: an auto-fit grid of equal cards (1 column on a 360px phone, 2 on phones from 390px and on
   tablets, 3 on laptops, 4 on wide monitors), each card's Preview button on one line across the row. In rem, so a
   larger base font gets fewer, still readable, columns. */
.st-key-rg_gallery { display: grid !important; grid-template-columns: repeat(auto-fill, minmax(min(100%, 11.5rem), 1fr));
  align-content: start; align-items: stretch; }
.st-key-rg_gallery > [data-testid="stLayoutWrapper"] { width: auto !important; min-width: 0 !important;
  max-width: none !important; }
.st-key-rg_gallery [class*="st-key-rg_card_"] { width: 100% !important; height: 100%; }
.st-key-rg_gallery [class*="st-key-rg_card_"] > :last-child { margin-top: auto; }
.st-key-rg_gallery .rg-thumb { max-width: 13rem; margin-inline: auto; }
/* Category pills wrap onto a second line instead of running off their strip mid-word. */
.st-key-rg_cat [data-testid="stButtonGroup"] > div:last-child { flex-wrap: wrap; overflow-x: visible; row-gap: .4rem; }
.st-key-rg_colors [data-testid="stColorPicker"] button, .st-key-rg_colors [data-testid="stColorPickerBlock"] {
  min-width: 40px; min-height: 40px; }  /* full-size touch targets */
.rg-zoom { overflow-x: auto; max-width: 100%; }
.rg-zoom-in { margin: 0 auto; }
/* Split-screen editor: the preview column stays in view while the editor column scrolls (desktop). */
@media (min-width: 992px) {
  .st-key-rg_mview_bar { display: none !important; }
  [data-testid="stColumn"]:has(> div > .st-key-rg_ed_right), [data-testid="stColumn"]:has(.st-key-rg_ed_right) {
    position: sticky; top: 4.5rem; align-self: flex-start; max-height: calc(100vh - 5.5rem); overflow-y: auto;
    overscroll-behavior: contain; }
}
/* Below 992 px: one side at a time (Edit / Live Preview), each full width. */
@media (max-width: 991.98px) {
  [data-testid="stHorizontalBlock"]:has(.st-key-rg_ed_left):has(.st-key-rg_ed_right) { flex-direction: column; }
  [data-testid="stHorizontalBlock"]:has(.st-key-rg_ed_left):has(.st-key-rg_ed_right) > [data-testid="stColumn"] {
    width: 100% !important; flex: 1 1 100% !important; min-width: 0; }
}
/* Page bar on phones: the page count on its own line, then Remove Page and Add Page side by side, equal width. */
@media (max-width: 767.98px) {
  .st-key-rg_pagebar { display: grid !important; grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: .5rem !important; align-items: center; }
  .st-key-rg_pagebar > * { width: auto !important; min-width: 0 !important; max-width: none !important;
    flex: none !important; }
  .st-key-rg_pagebar > :first-child { grid-column: 1 / -1; }
  .st-key-rg_pagebar button { width: 100%; min-height: 40px; }
}
/* Grill Assistant: glass chat bubbles that read well in both themes. */
.st-key-rg_chat_log [data-testid="stChatMessage"] { background: rgba(127,127,127,.07); border: 1px solid
  rgba(127,127,127,.22); border-radius: 14px; padding: .65rem .8rem; backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px); }
.st-key-rg_chat_log [data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
  background: rgba(99,102,241,.10); border-color: rgba(99,102,241,.30); }
.st-key-rg_chat_log { overflow-wrap: anywhere; }
</style>"""


# --------------------------------------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------------------------------------

def _keep(key: str) -> bool:
    return key.startswith(KEEP_PREFIXES) and not key.startswith(BUTTON_PREFIXES)


def _new_ids() -> Dict[str, List[str]]:
    return {"edu": [ui.new_id()], "proj": [ui.new_id()], "exp": [ui.new_id()], "cert": [], "ach": [], "cus": []}


def init_state() -> None:
    ss.setdefault("rg_ids", _new_ids())
    ss.setdefault("rg_template", tpl.DEFAULT_ID)
    saved = ss.setdefault("rg_saved", {})
    # A tab or view switch re-creates widgets that were not shown in the last run. Streamlit may still hold
    # their value on the server while the browser rebuilds them empty, so write every kept value back
    # (this sends it to the browser). The switch widgets themselves keep their new value.
    # The switches flag themselves in a callback (view_switched): an unrendered switch's value can't be trusted.
    switched = ss.pop("rg_switched", False)
    for key, value in saved.items():  # bring back values Streamlit dropped while another page or tab was open
        if key not in ss or (switched and key not in VIEW_KEYS):
            ss[key] = value
    if ss.get("rg_tab") not in (TEMPLATES_TAB, EDITOR, GRILL):   # also the older "Resume Builder" tab name
        ss.rg_tab = TEMPLATES_TAB
    if ss.get("rg_cat") not in (ALL, *tpl.CATEGORIES):
        ss.rg_cat = tpl.get(ss.rg_template).category
    if ss.get("rg_pv_mode") not in (PV_DUMMY, PV_MINE):
        ss.rg_pv_mode = PV_MINE if ss.get("rg_generated") else PV_DUMMY
    for key, value in (("rg_tsearch", ""), ("rg_accent", DEFAULT_ACCENT), ("rg_compact", False),
                       ("rg_level", "Balanced"), ("rg_src", "Upload a file"), ("rg_filter", ALL), ("rg_qdiff", ALL),
                       ("rg_qsearch", ""), ("rg_practice", False), ("rg_show", PAGE_SIZE), ("rg_etab", CONTENT),
                       ("rg_gtab", QUESTIONS), ("rg_zoom", ZOOMS[0]), ("rg_mview", MV_EDIT),
                       ("rg_st_page", "A4"), ("rg_st_margin", TEMPLATE_MARGIN), ("rg_st_font", "")):
        ss.setdefault(key, value)
    ss.setdefault("rg_touched", set())
    ss.setdefault("rg_order", [])
    ss.setdefault("rg_hidden", [])
    ss.setdefault("rg_target_pages", None)   # None = auto; 1-4 from + Add Page / - Remove Page
    ss.setdefault("rg_breaks", [])           # sections that start on a new page
    ss.setdefault("rg_chat", [])
    ss.setdefault("rg_notes", [])


def view_switched() -> None:
    """on_change of the tabs and the Edit / Live Preview switch: the next run writes the kept values back."""
    ss.rg_switched = True


def snapshot() -> None:
    saved = ss.setdefault("rg_saved", {})
    for key in list(ss.keys()):
        if isinstance(key, str) and _keep(key):
            saved[key] = ss[key]


def _set(key: str, value: Any) -> None:
    ss[key] = value
    ss.setdefault("rg_saved", {})[key] = value


def _drop(prefixes: Tuple[str, ...]) -> Dict[str, Any]:
    """Remove every form key starting with one of `prefixes` (and its saved copy); returns what was removed."""
    gone = {}
    for key in [k for k in list(ss.keys()) if isinstance(k, str) and k.startswith(prefixes)]:
        gone[key] = ss[key]
        del ss[key]
    saved = ss.get("rg_saved", {})
    for key in [k for k in saved if k.startswith(prefixes)]:
        gone.setdefault(key, saved[key])
        del saved[key]
    return gone


def resume_from_state() -> Resume:
    data: Dict[str, Any] = {
        "personal": {f: ss.get(f"rg_p_{f}", "") for f, _ in PERSONAL},
        "summary": ss.get("rg_summary", ""),
        "skills": {k: ss.get(f"rg_sk_{k}", "") for k, _ in SKILL_GROUPS},
        "leadership": str(ss.get("rg_lead", "")).splitlines(),
        "languages": ss.get("rg_langs", ""),
        "interests": ss.get("rg_interests", ""),
        "section_titles": {k[len("rg_title_"):]: v for k, v in ss.items()
                           if isinstance(k, str) and k.startswith("rg_title_") and clean(v)},
    }
    for kind, spec in ENTRY_KINDS.items():
        fields = [f for row in spec["rows"] for f in row]
        data[spec["field"]] = [{**{f: ss.get(f"rg_{kind}_{uid}_{f}", "") for f in fields},
                                **({"id": uid} if kind == "cus" else {})} for uid in ss.rg_ids[kind]]
    return Resume.from_dict(data)


def demo_resume() -> Resume:
    """The fictional profile of the dummy preview (never written into the form)."""
    return Resume.from_dict(tpl.DEMO_PROFILE)


def touch(key: str) -> None:
    ss.rg_touched.add(key)


def accent_choice() -> str:
    accent = ss.get("rg_accent") or DEFAULT_ACCENT
    return "" if accent == DEFAULT_ACCENT else accent


def style_from_state() -> StyleConfig:
    """The editor's StyleConfig. A design value the user never touched stays None / "" ("the template's own"), so a
    template switch keeps the user's choices and takes the new template's defaults for the rest."""
    touched = ss.get("rg_touched", set())

    def val(key: str) -> Any:
        return ss.get(key) if key in touched else None

    font = ss.get("rg_st_font", "")
    return StyleConfig(
        page_size=ss.get("rg_st_page", "A4") if ss.get("rg_st_page") in tpl.PAGE_SIZES else "A4",
        margin_mm=tpl.MARGIN_PRESETS.get(ss.get("rg_st_margin", "")),
        compact_fit=bool(ss.get("rg_compact")),
        font_family=font if font in tpl.FONT_FAMILIES else "",
        body_pt=val("rg_st_body"), heading_scale=val("rg_st_hscale") or 1.0, line_height=val("rg_st_lh"),
        section_gap_pt=val("rg_st_gap"),
        accent_color=val("rg_st_acc") or accent_choice(),
        heading_color=val("rg_st_hc") or "", body_color=val("rg_st_ink") or "", tint_color=val("rg_st_tint") or "",
        section_order=list(ss.get("rg_order", [])), hidden_sections=list(ss.get("rg_hidden", [])),
        target_pages=ss.get("rg_target_pages"), page_break_before=list(ss.get("rg_breaks", [])))


def clear_form() -> None:
    """Reset Content: the form, custom sections, renamed headings, section order and hidden sections."""
    _drop(FORM_PREFIXES)
    ss.rg_ids = _new_ids()
    ss.rg_generated = False
    ss.rg_order, ss.rg_hidden, ss.rg_breaks = [], [], []
    ss.pop("rg_undo", None)
    _set("rg_pv_mode", PV_DUMMY)


def load_sample() -> None:
    clear_form()
    s = tpl.SAMPLE_PROFILE
    for f, _ in PERSONAL:
        _set(f"rg_p_{f}", s["personal"].get(f, ""))
    _set("rg_summary", s["summary"])
    for k, _ in SKILL_GROUPS:
        _set(f"rg_sk_{k}", s["skills"].get(k, ""))
    _set("rg_lead", "\n".join(s["leadership"]))
    _set("rg_langs", s["languages"])
    _set("rg_interests", s["interests"])
    ids: Dict[str, List[str]] = {}
    for kind, spec in ENTRY_KINDS.items():
        ids[kind] = []
        for item in s[spec["field"]]:
            uid = ui.new_id()
            ids[kind].append(uid)
            for f in [f for row in spec["rows"] for f in row]:
                value = item.get(f, "")
                _set(f"rg_{kind}_{uid}_{f}", "\n".join(value) if isinstance(value, list) else str(value or ""))
    ss.rg_ids = ids
    ss.rg_generated = True
    _set("rg_pv_mode", PV_MINE)
    st.toast("Sample profile loaded. Try any template.", icon=":material/person:")


def generate() -> None:
    if clean(ss.get("rg_p_full_name", "")):
        ss.rg_generated = True
        _set("rg_pv_mode", PV_MINE)
        _set("rg_mview", MV_PREVIEW)
        view_switched()
    else:
        ss.rg_flash = "Add your full name first; everything else is optional."


def add_entry(kind: str) -> None:
    ss.rg_ids[kind].append(ui.new_id())


def remove_entry(kind: str, uid: str) -> None:
    ss.rg_ids[kind] = [u for u in ss.rg_ids[kind] if u != uid]
    _drop((f"rg_{kind}_{uid}_",))


def pick_template(template_id: str) -> None:
    ss.rg_template = template_id
    if not ss.get("rg_generated"):  # nothing of the user's yet: show the template filled with the dummy profile
        _set("rg_pv_mode", PV_DUMMY)


def picked_from_editor() -> None:
    pick_template(ss.rg_tpick)


def open_editor() -> None:
    ss.rg_tab = EDITOR
    view_switched()


def queue_ai(action: str, kind: str = "", uid: str = "") -> None:
    ss.rg_pending = (action, kind, uid)


def stop_job() -> None:
    job = ss.get("rg_job")
    if job:
        griller.stop(job)


def grill_built_resume() -> None:
    """Hand the built resume (as the recruiter sees it: hidden sections left out) to the same grill an upload uses."""
    resume = resume_from_state()
    if not resume.name:
        ss.rg_flash = "Add your full name first, then grill the resume."
        return
    stop_job()
    ss.rg_job = None
    ss.rg_incoming = {"text": resume_to_text(resume, style_from_state()), "name": resume.name}
    ss.rg_last_resume = dict(ss.rg_incoming)
    ss.rg_tab = GRILL
    ss.rg_gtab = QUESTIONS
    view_switched()


# --------------------------------------------------------------------------------------------------------
# Section manager actions (order, hide, rename, delete with undo)
# --------------------------------------------------------------------------------------------------------

def section_columns(resume: Resume) -> Tuple[List[str], List[str]]:
    """(main keys, side / top-row keys) of every non-empty section, hidden ones included, in the editor's order."""
    return tpl.arrange(tpl.get(ss.rg_template), list(build_blocks(resume)), ss.get("rg_order") or None)


def move_section(key: str, delta: int) -> None:
    main, side = section_columns(resume_from_state())
    column = main if key in main else side
    i = column.index(key)
    j = i + delta
    if 0 <= j < len(column):
        column[i], column[j] = column[j], column[i]
    ss.rg_order = main + side


def reset_order() -> None:
    ss.rg_order, ss.rg_hidden, ss.rg_breaks = [], [], []


def toggle_break(key: str) -> None:
    """Start this section on a new page (or stop doing so). Only the layout changes, never the text. The page count
    goes back to auto: the user's breaks now say where pages start, so an older Add / Remove Page target must not
    fight them (a target of 1 plus a break would only show an overflow warning)."""
    breaks = list(ss.get("rg_breaks", []))
    ss.rg_breaks = [k for k in breaks if k != key] if key in breaks else breaks + [key]
    ss.rg_target_pages = None


def add_page(pages: int) -> None:
    """+ Add Page: one more page (at most MAX_PAGES); a section boundary near the middle of the fullest page
    starts the new one (render_pdf.paginate)."""
    ss.rg_target_pages = min(MAX_PAGES, pages + 1)


def remove_page(pages: int, breaks_by_page: List[str]) -> None:
    """- Remove Page: one page fewer. The user's last page breaks go first, then the spacing is tightened step by
    step; nothing is ever deleted (a notice says so if the content still needs more pages)."""
    target = max(1, pages - 1)
    keep = breaks_by_page[:target - 1]
    ss.rg_breaks = [k for k in ss.get("rg_breaks", []) if k in keep]
    ss.rg_target_pages = target


def toggle_hidden(key: str) -> None:
    hidden = list(ss.get("rg_hidden", []))
    ss.rg_hidden = [k for k in hidden if k != key] if key in hidden else hidden + [key]


def _section_prefixes(key: str) -> Tuple[str, ...]:
    if key.startswith("custom_"):
        return (f"rg_cus_{key[len('custom_'):]}_", f"rg_title_{key}")
    if key in SECTION_KIND:
        return (f"rg_{SECTION_KIND[key]}_", f"rg_title_{key}")
    return SECTION_STATE.get(key, ()) + (f"rg_title_{key}",)


def delete_section(key: str, title: str) -> None:
    """Delete a section's content; one click on Undo brings it back exactly."""
    ids = copy.deepcopy(ss.rg_ids)
    values = _drop(_section_prefixes(key))
    if key.startswith("custom_"):
        uid = key[len("custom_"):]
        ss.rg_ids["cus"] = [u for u in ss.rg_ids["cus"] if u != uid]
    elif key in SECTION_KIND:
        ss.rg_ids[SECTION_KIND[key]] = []
    ss.rg_hidden = [k for k in ss.get("rg_hidden", []) if k != key]
    ss.rg_undo = {"key": key, "title": title, "values": values, "ids": ids}


def undo_delete() -> None:
    undo = ss.pop("rg_undo", None)
    if not undo:
        return
    ss.rg_ids = undo["ids"]
    for key, value in undo["values"].items():
        _set(key, value)


# --------------------------------------------------------------------------------------------------------
# Design actions
# --------------------------------------------------------------------------------------------------------

def template_defaults(t: tpl.Template) -> Dict[str, Any]:
    """What each design widget shows while the user has not changed it: the template's own values."""
    lk = tpl.look(t, None, accent_choice())

    def snap(value: float, step: float, lo_hi: Tuple[float, float]) -> float:
        return round(min(lo_hi[1], max(lo_hi[0], round(value / step) * step)), 2)

    return {"rg_st_body": snap(lk.size, 0.5, tpl.BODY_PT_RANGE), "rg_st_hscale": 1.0,
            "rg_st_lh": snap(lk.lh, 0.01, tpl.LINE_HEIGHT_RANGE),
            "rg_st_gap": snap(lk.section_gap_pt, 0.5, tpl.SECTION_GAP_RANGE),
            "rg_st_acc": lk.accent, "rg_st_hc": lk.accent, "rg_st_ink": lk.ink, "rg_st_tint": lk.tint}


def accent_preset_changed() -> None:
    for key in ("rg_st_acc", "rg_st_hc", "rg_st_tint"):  # follow the new preset unless set by hand afterwards
        ss.rg_touched.discard(key)


def reset_style() -> None:
    ss.rg_touched = set()
    for key, value in (("rg_st_page", "A4"), ("rg_st_margin", TEMPLATE_MARGIN), ("rg_compact", False),
                       ("rg_st_font", ""), ("rg_accent", DEFAULT_ACCENT)):
        _set(key, value)
    ss.rg_target_pages = None   # page count back to auto (sections set to start a new page keep that)
    st.toast("Style reset to the template's defaults. Your text and sections are unchanged.",
             icon=":material/format_paint:")


# --------------------------------------------------------------------------------------------------------
# AI polish (queued by a button, run before the widgets it fills are drawn)
# --------------------------------------------------------------------------------------------------------

def run_pending_ai() -> None:
    pending = ss.pop("rg_pending", None)
    if not pending:
        return
    action, kind, uid = pending
    started = time.perf_counter()
    try:
        ui.enforce_rate_limit()
        from src.config import route_notes, usage_meter

        with usage_meter() as usage, route_notes() as notes:
            if action == "summary":
                with st.spinner("Writing your summary from your details..."):
                    _set("rg_summary", griller.write_summary(resume_from_state()))
                st.toast("Summary written. Edit it freely; no numbers were added.", icon=":material/auto_awesome:")
            else:
                key = f"rg_{kind}_{uid}_bullets"
                title_field = ENTRY_KINDS[kind]["title"]
                context = " · ".join(x for x in (ss.get(f"rg_{kind}_{uid}_{title_field}", ""),
                                                 ss.get(f"rg_{kind}_{uid}_tech", ""),
                                                 ss.get(f"rg_{kind}_{uid}_company", "")) if clean(x))
                with st.spinner("Strengthening your bullet points..."):
                    new, kept = griller.polish_bullets(ss.get(key, ""), context)
                _set(key, "\n".join(new))
                st.toast("Bullets strengthened." + (f" {kept} kept as written (no invented numbers)." if kept else ""),
                         icon=":material/auto_awesome:")
        usage["routing"] = list(notes)
        usage["fallbacks"] = sum(1 for n in notes if str(n).startswith("Fallback"))
        ui.log_usage("resume_grill", mode=action, model="auto", latency_ms=int((time.perf_counter() - started) * 1000),
                     usage=usage)
    except ui.RateLimited as exc:
        if not quota_view.handle_refusal(exc, key="rg_polish"):
            st.warning(str(exc), icon=":material/hourglass_top:")
    except Exception as exc:  # the form keeps the user's text whatever happens
        st.error(str(exc) if isinstance(exc, griller.GrillError) else
                 f"The AI could not help right now ({exc.__class__.__name__}). Your text is unchanged.",
                 icon=":material/error:")


# --------------------------------------------------------------------------------------------------------
# Preview helpers
# --------------------------------------------------------------------------------------------------------

# Downloads pass a callable: Streamlit builds the file only when the button is clicked (on its own thread), so
# typing in the form never waits for a PDF or DOCX to be rebuilt.


def file_stem(resume: Resume, template_id: str) -> str:
    base = "".join(ch if ch.isalnum() else "_" for ch in (resume.name or "resume")).strip("_") or "resume"
    return f"{base}_{template_id}"


def page_layout(resume: Resume, template_id: str, style: StyleConfig) -> Optional[render_pdf.Pagination]:
    """The page plan of the real PDF (the same layout engine as the downloads; cached in render_pdf), or None if it
    could not be made (the preview then still shows, as one page)."""
    try:
        return render_pdf.paginate(resume, template_id, style=style)
    except Exception:  # never let the page plan break the preview
        return None


def fit_indicator(layout: Optional[render_pdf.Pagination], lk: tpl.Look) -> None:
    pages = layout.pages if layout else 1
    with st.container(key="rg_fit", gap="xsmall"):
        if pages <= 1:
            st.markdown(f":green-badge[:material/check_circle: Estimated: 1 {lk.page_name} page (Recruiter Ideal)]")
        else:
            st.markdown(f":orange-badge[:material/description: Estimated: {pages} {lk.page_name} pages]")
        st.caption(f"{lk.page_name} {lk.page_w:g} × {lk.page_h:g} mm · margins {lk.margin:g} mm · {lk.size:g} pt text "
                   f"· line height {lk.lh:g}" + (" · spacing tightened to fit" if lk.fit else ""))


def page_bar(resume: Resume) -> None:
    """Page controls above the split editor (desktop) and above Edit / Live Preview (phone): the page count, then
    - Remove Page and + Add Page. Neither ever deletes text."""
    shown, _ = shown_resume(resume)
    if shown is None:
        return
    style = style_from_state()
    t = tpl.get(ss.rg_template)
    layout = page_layout(shown, ss.rg_template, style)
    if layout is None:
        return
    lk = tpl.look(t, style, fit=layout.fit)
    pages = layout.pages
    mode = f"set to {layout.target}" if layout.target else "auto"
    user_breaks = sorted(style.page_break_before, key=layout.page_of)   # earliest page first
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="rg_pagebar"):
        st.markdown(f":material/description: **{pages} {lk.page_name} page{'s' * (pages != 1)}** :gray[· {mode}]",
                    width="content")
        st.button("Remove Page", key="rg_b_page_remove", icon=":material/remove:", disabled=pages <= 1,
                  on_click=remove_page, args=(pages, user_breaks),
                  help="One page fewer: your page breaks go first, then the spacing is tightened. No text is "
                       "ever deleted.")
        st.button("Add Page", key="rg_b_page_add", icon=":material/add:",
                  disabled=not layout.can_add,
                  on_click=add_page, args=(pages,),
                  help=(f"Up to {MAX_PAGES} pages: a section near the middle of the fullest page moves to the new "
                        "page." if layout.can_add else
                        f"{MAX_PAGES} pages is the most." if pages >= MAX_PAGES else
                        "Every section already starts a page; add content first."))
    if layout.overflow:
        st.warning(f"Your content needs {pages} pages even with the tightest spacing (sizes and spacing you set "
                   f"yourself are kept), so it can't fit on {layout.target}. Nothing was deleted: shorten or hide "
                   "a section, or use a smaller text size or Compact 1-Page Fit.",
                   icon=":material/info:")
    elif layout.target and pages < layout.target:
        st.caption(f":material/info: {pages} page{'s' * (pages != 1)} for now: every section already starts a "
                   f"page, so there is nothing to move to page {pages + 1}.")


def shown_resume(resume: Resume) -> Tuple[Optional[Resume], str]:
    """(resume to draw, banner): the user's data, the labelled dummy profile, or (None, "") for "nothing yet"."""
    if ss.rg_pv_mode == PV_MINE:
        return (resume, "") if resume.name else (None, "")
    return demo_resume(), tpl.DEMO_LABEL


def sheet(resume: Resume, banner: str, style: StyleConfig,
          zoom: str = ZOOMS[0]) -> Tuple[str, Optional[render_pdf.Pagination]]:
    """(HTML of the live preview: one sheet per page, page plan)."""
    template_id = ss.rg_template
    layout = page_layout(resume, template_id, style)
    if layout is None:
        style = copy.copy(style)
        style.target_pages, style.page_break_before = None, []
        layout = render_pdf.Pagination(1, 0, (), {}, 1, None, False, False)
    html = render_html.render_resume(resume, template_id, banner=banner, style=style, layout=layout)
    if zoom != ZOOMS[0]:
        lk = tpl.look(tpl.get(template_id), style)
        width = lk.page_w * MM_PX * (0.85 if zoom == "85%" else 1.0)
        html = (f'<div class="rg-zoom"><div class="rg-zoom-in" style="width:{width:.0f}px">'
                + html.replace('<div class="rg-wrap">', '<div class="rg-wrap rg-wide">', 1) + "</div></div>")
    return html, layout


def empty_mine() -> None:
    with st.container(border=True, key="rg_pv_empty"):
        st.markdown(":material/description: Your resume appears here.")
        st.caption("Type your full name in **Edit & Customize** (or load the sample profile) and the preview switches "
                   "to your data. **Dummy preview** shows this template filled with example data.")


# --------------------------------------------------------------------------------------------------------
# Templates tab
# --------------------------------------------------------------------------------------------------------

def gallery() -> None:
    with st.container(horizontal=True, vertical_alignment="bottom", gap="medium", key="rg_gallery_bar"):
        st.pills("Category", [ALL, *tpl.CATEGORIES], key="rg_cat", format_func=CATEGORY_SHORT.get, required=True)
        st.text_input("Search templates", key="rg_tsearch", type="search", width=260, live="300ms",
                      placeholder="fresher, two column, finance...")
    found = tpl.search(ss.rg_tsearch, ss.rg_cat)
    where = "all categories" if ss.rg_cat == ALL else CATEGORY_SHORT[ss.rg_cat]
    st.caption(f"{len(found)} template{'s' * (len(found) != 1)} in {where}"
               + (f' matching "{ss.rg_tsearch.strip()}"' if clean(ss.rg_tsearch) else "")
               + " · tap **Preview** to see one filled with example data")
    if not found:
        st.info("No template matches that search. Try another word, or pick **All**.", icon=":material/search_off:")
        return
    accent = accent_choice()
    box = st.container(horizontal=True, gap="small", key="rg_gallery", height=640 if len(found) > 10 else "content")
    with box:
        for i, t in enumerate(found):
            chosen = t.id == ss.rg_template
            with st.container(border=True, width=152, gap="xsmall", key=f"rg_card_{t.id}"):
                st.html(("<style>" + render_html.THUMB_CSS + "</style>" if i == 0 else "")
                        + render_html.thumbnail(t.id, accent))
                st.markdown(f"**{t.name}**")
                st.caption(t.best_for)
                st.button("Selected" if chosen else "Preview", key=f"rg_use_{t.id}",
                          icon=":material/check_circle:" if chosen else ":material/visibility:",
                          type="primary" if chosen else "secondary", width="stretch",
                          on_click=pick_template, args=(t.id,))


def templates_tab() -> None:
    with st.container(key="rg_tcols"):
        left, right = st.columns([1.35, 1], gap="large")
    with left:
        st.subheader("Pick a template", anchor=False)
        gallery()
    with right, st.container(key="rg_tpv"):
        t = tpl.get(ss.rg_template)
        st.subheader(t.name, anchor=False)
        st.caption(f"{CATEGORY_SHORT[t.category]} · {t.best_for}")
        resume = resume_from_state()
        st.segmented_control("Preview", [PV_DUMMY, PV_MINE], key="rg_pv_mode", required=True,
                             label_visibility="collapsed")
        st.button("Edit & Customize →", key="rg_b_open_editor", type="primary", icon=":material/edit_document:",
                  width="stretch", on_click=open_editor,
                  help="Edit your text and sections, change page size, margins, fonts and colours, then download.")
        style = style_from_state()
        shown, banner = shown_resume(resume)
        if shown is None:
            empty_mine()
            return
        html, layout = sheet(shown, banner, style)
        with st.container(key="rg_preview"):
            st.html(html)
        fit_indicator(layout, tpl.look(t, style, fit=layout.fit if layout else 0))


# --------------------------------------------------------------------------------------------------------
# Editor: Content & Sections
# --------------------------------------------------------------------------------------------------------

def field_widget(kind: str, uid: str, f: str) -> None:
    key = f"rg_{kind}_{uid}_{f}"
    ss.setdefault(key, "")
    if f in TEXTAREAS:
        st.text_area(LABELS[f], key=key, height=110, placeholder=PLACEHOLDERS.get(f, ""))
    else:
        st.text_input(LABELS[f], key=key, placeholder=PLACEHOLDERS.get(f, ""))


def entries_editor(kind: str) -> None:
    spec = ENTRY_KINDS[kind]
    for n, uid in enumerate(ss.rg_ids[kind], 1):
        with st.container(border=True, key=f"rg_entry_{kind}_{uid}"):
            title = clean(ss.get(f"rg_{kind}_{uid}_{spec['title']}", "")) or f"{spec['name']} {n}"
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.markdown(f"**{ui.escape_md(title[:60])}**")
                st.button("Remove", key=f"rg_del_{kind}_{uid}", icon=":material/delete:", type="tertiary",
                          on_click=remove_entry, args=(kind, uid))
            for row in spec["rows"]:
                if len(row) == 1:
                    field_widget(kind, uid, row[0])
                else:
                    for col, f in zip(st.columns(len(row)), row):
                        with col:
                            field_widget(kind, uid, f)
            if kind in ("proj", "exp"):
                st.button("Strengthen bullets with AI", key=f"rg_ai_{kind}_{uid}", icon=":material/auto_awesome:",
                          type="tertiary", on_click=queue_ai, args=("bullets", kind, uid),
                          disabled=not ui.llm_ready() or not clean(ss.get(f"rg_{kind}_{uid}_bullets", "")),
                          help="Rewrites with strong action verbs. Never adds numbers or results you did not write.")
    st.button(spec["add"], key=f"rg_add_{kind}", icon=":material/add:", on_click=add_entry, args=(kind,))


def section_row(key: str, title: str, where: str, pos: int, size: int, hidden: bool,
                breakable: bool = False) -> None:
    new_page = breakable and key in ss.get("rg_breaks", [])
    with st.container(horizontal=True, vertical_alignment="center", gap="xsmall", key=f"rg_srow_{key}"):
        label = (f"**{ui.escape_md(title)}**" + (" :gray-badge[Hidden]" if hidden else "")
                 + (" :blue-badge[New page]" if new_page else ""))
        if where:
            label += f" :gray[· {where}]"
        st.markdown(label, width="stretch")
        st.button("", key=f"rg_b_up_{key}", icon=":material/arrow_upward:", help="Move up",
                  disabled=pos == 0, on_click=move_section, args=(key, -1))
        st.button("", key=f"rg_b_down_{key}", icon=":material/arrow_downward:", help="Move down",
                  disabled=pos >= size - 1, on_click=move_section, args=(key, 1))
        st.button("", key=f"rg_b_hide_{key}", icon=":material/visibility:" if hidden else ":material/visibility_off:",
                  help="Show this section again" if hidden else "Hide this section (its text is kept)",
                  on_click=toggle_hidden, args=(key,))
        with st.popover("", icon=":material/more_vert:", key=f"rg_b_more_{key}",
                        help="Rename, start on a new page, or delete"):
            if breakable:
                st.button("Don't start on a new page" if new_page else "Start on a new page",
                          key=f"rg_b_break_{key}", icon=":material/insert_page_break:", on_click=toggle_break,
                          args=(key,), help="Only the page layout changes; the preview, PDF and Word file follow.")
            if key.startswith("custom_"):
                st.caption("Rename this custom section in its **Section heading** field below.")
            else:
                ss.setdefault(f"rg_title_{key}", "")
                st.text_input("Section heading", key=f"rg_title_{key}", placeholder=SECTION_TITLES.get(key, title),
                              help="Leave empty to use the standard heading.")
            st.button("Delete section", key=f"rg_b_del_{key}", icon=":material/delete:",
                      on_click=delete_section, args=(key, title),
                      help="Removes this section's content. You can undo it right away.")


def section_manager(resume: Resume) -> None:
    st.markdown("**Sections**")
    undo = ss.get("rg_undo")
    if undo:
        with st.container(horizontal=True, vertical_alignment="center", key="rg_undo_bar", gap="small"):
            st.caption(f":material/delete: Deleted **{ui.escape_md(undo['title'])}**.")
            st.button("Undo", key="rg_b_undo", icon=":material/undo:", on_click=undo_delete)
    blocks = build_blocks(resume)
    if not blocks:
        st.caption("Your sections appear here as you fill them in below: move them up or down, hide, rename or "
                   "delete them, and the preview, PDF and Word file follow.")
    else:
        t = tpl.get(ss.rg_template)
        main, side = section_columns(resume)
        side_name = "top row" if t.grid else "sidebar"
        hidden = set(ss.get("rg_hidden", []))
        with st.container(key="rg_sections_list", gap="xsmall"):
            for column, where, can_break in ((main, "main" if side else "", True), (side, side_name, not t.grid)):
                for pos, key in enumerate(column):
                    section_row(key, blocks[key].title, where, pos, len(column), key in hidden,
                                breakable=can_break and pos > 0)
        st.button("Reset order and show all", key="rg_b_reset_order", icon=":material/restart_alt:", type="tertiary",
                  on_click=reset_order,
                  disabled=not (ss.get("rg_order") or ss.get("rg_hidden") or ss.get("rg_breaks")))


def content_tab() -> None:
    with st.container(horizontal=True, gap="small"):
        st.button("Load sample profile", icon=":material/person:", on_click=load_sample, key="rg_sample")
        st.button("Show my resume", icon=":material/auto_awesome:", type="primary", key="rg_generate",
                  on_click=generate, help="Switch the preview to your own data.")
    st.caption("Only your name is required. Anything you leave empty is left out of the resume completely.")
    section_manager(resume_from_state())
    with st.container(key="rg_custom_box"):
        st.markdown("**Custom sections**")
        st.caption("Publications, Open Source, Volunteer Work, Patents... any section you like.")
        entries_editor("cus")

    with st.expander("Personal details and links", icon=":material/badge:", expanded=True):
        for (f1, l1), (f2, l2) in zip(PERSONAL[::2], PERSONAL[1::2]):
            c1, c2 = st.columns(2)
            for col, f, label in ((c1, f1, l1), (c2, f2, l2)):
                ss.setdefault(f"rg_p_{f}", "")
                col.text_input(label, key=f"rg_p_{f}")
    with st.expander("Professional summary", icon=":material/notes:"):
        ss.setdefault("rg_summary", "")
        st.text_area("Summary or objective", key="rg_summary", height=110,
                     placeholder="2-3 lines about what you do and what you are looking for.")
        st.button("Polish with AI" if clean(ss.get("rg_summary", "")) else "Write from my details with AI",
                  key="rg_ai_summary", icon=":material/auto_awesome:", type="tertiary", on_click=queue_ai,
                  args=("summary",), disabled=not ui.llm_ready(),
                  help="Uses only facts from your form. Your name and contact details are never sent.")
    with st.expander(f"Education ({len(ss.rg_ids['edu'])})", icon=":material/school:"):
        entries_editor("edu")
    with st.expander("Skills", icon=":material/construction:"):
        st.caption("Separate items with commas.")
        for k, label in SKILL_GROUPS:
            ss.setdefault(f"rg_sk_{k}", "")
            st.text_input(label, key=f"rg_sk_{k}")
    with st.expander(f"Projects ({len(ss.rg_ids['proj'])})", icon=":material/rocket_launch:"):
        entries_editor("proj")
    with st.expander(f"Internships and work experience ({len(ss.rg_ids['exp'])})", icon=":material/work:"):
        entries_editor("exp")
    with st.expander(f"Certifications and courses ({len(ss.rg_ids['cert'])})", icon=":material/workspace_premium:"):
        entries_editor("cert")
    with st.expander(f"Achievements, hackathons and awards ({len(ss.rg_ids['ach'])})", icon=":material/emoji_events:"):
        entries_editor("ach")
    with st.expander("Leadership, languages and interests", icon=":material/groups:"):
        for key in ("rg_lead", "rg_langs", "rg_interests"):
            ss.setdefault(key, "")
        st.text_area("Leadership and extracurriculars (one per line)", key="rg_lead", height=90)
        st.text_input("Languages you speak", key="rg_langs", placeholder="English, Hindi")
        st.text_input("Interests", key="rg_interests", placeholder="Chess, Trekking")


# --------------------------------------------------------------------------------------------------------
# Editor: Design & Layout
# --------------------------------------------------------------------------------------------------------

def design_tab() -> None:
    t = tpl.get(ss.rg_template)
    touched = ss.rg_touched
    for key, value in template_defaults(t).items():   # untouched widgets show the (new) template's values
        if key not in touched:
            ss[key] = value
    ss.rg_tpick = ss.rg_template

    st.selectbox("Template", [x.id for x in tpl.TEMPLATES], key="rg_tpick", on_change=picked_from_editor,
                 format_func=lambda i: f"{tpl.get(i).name} · {CATEGORY_SHORT[tpl.get(i).category]}",
                 help="Switch among all 50 templates. Your text, sections and style changes are kept.")
    st.segmented_control("Page size", list(tpl.PAGE_SIZES), key="rg_st_page", required=True,
                         format_func=lambda k: tpl.PAGE_SIZES[k][1],
                         help="A4 (210 × 297 mm) is the standard in India, Europe and most of Asia; US Letter "
                              "(8.5 × 11 in) and Legal (8.5 × 14 in) in the US and Canada; Executive is 7.25 × 10.5 in.")
    st.segmented_control("Margins", [TEMPLATE_MARGIN, *tpl.MARGIN_PRESETS], key="rg_st_margin", required=True,
                         format_func=lambda k: (f"Template ({t.margin:g} mm)" if k == TEMPLATE_MARGIN else
                                                f"{k} · {tpl.MARGIN_PRESETS[k]:g} mm"
                                                + (" (Ideal)" if k == "Balanced" else "")))
    st.toggle("Compact 1-Page Fit", key="rg_compact",
              help="Tighter margins, line height and gaps; the font size stays the same.")
    font_label = tpl.FONTS_BY_KEY[tpl.TEMPLATE_FONTS[t.font]].docx
    st.selectbox("Font", ["", *tpl.FONT_FAMILIES], key="rg_st_font",
                 format_func=lambda k: tpl.FONT_FAMILIES[k][0] if k else f"Template default ({font_label})",
                 help="Free fonts, the same in the preview, the PDF (embedded) and Word (Calibri, Georgia, Cambria, "
                      "Arial, Times New Roman, Courier New).")
    for key, (_, label, (lo, hi), step, help_text) in STYLE_SLIDERS.items():
        st.slider(label, min_value=float(lo), max_value=float(hi), step=float(step), key=key, on_change=touch,
                  args=(key,), help=help_text or None)

    st.markdown("**Colours**")
    st.pills("Accent preset", [DEFAULT_ACCENT, *tpl.ACCENTS], key="rg_accent", on_change=accent_preset_changed,
             help="Dark, ATS-safe accents that print well.")
    with st.container(horizontal=True, gap="small", key="rg_colors"):
        for key, (_, label) in COLOR_KEYS.items():
            st.color_picker(label, key=key, on_change=touch, args=(key,))
    for warning in tpl.readability_warnings(tpl.look(t, style_from_state())):
        st.warning(warning, icon=":material/contrast:")
    st.button("Reset Style to Template Default", key="rg_b_reset_style", icon=":material/format_paint:",
              on_click=reset_style)


# --------------------------------------------------------------------------------------------------------
# Editor: the live preview column
# --------------------------------------------------------------------------------------------------------

def preview_column(resume: Resume) -> None:
    flash = ss.pop("rg_flash", None)
    if flash:
        st.error(flash, icon=":material/badge:")
    if resume.name and not ss.get("rg_generated"):   # the user's data appears as soon as there is a name
        ss.rg_generated = True
        _set("rg_pv_mode", PV_MINE)
    style = style_from_state()
    t = tpl.get(ss.rg_template)
    shown, banner = shown_resume(resume)
    with st.container(horizontal=True, vertical_alignment="center", gap="small", key="rg_pv_bar"):
        st.segmented_control("Preview data", [PV_DUMMY, PV_MINE], key="rg_pv_mode", required=True,
                             label_visibility="collapsed")
        st.segmented_control("Zoom", ZOOMS, key="rg_zoom", required=True, label_visibility="collapsed")
    if shown is None:
        empty_mine()
        return
    html, layout = sheet(shown, banner, style, ss.get("rg_zoom", ZOOMS[0]))
    fit_indicator(layout, tpl.look(t, style, fit=layout.fit if layout else 0))
    with st.container(key="rg_preview"):
        st.html(html)
    if ss.rg_pv_mode == PV_MINE:
        stem = file_stem(resume, ss.rg_template)
        with st.container(horizontal=True, gap="small", key="rg_downloads"):
            st.download_button("Download PDF", data=partial(render_pdf.render_resume_pdf, resume, ss.rg_template,
                                                            style=style),
                               file_name=f"{stem}.pdf", mime="application/pdf", icon=":material/picture_as_pdf:",
                               type="primary", on_click="ignore", key="rg_dl_pdf")
            st.download_button("Download Word", data=partial(render_docx.render_resume_docx, resume, ss.rg_template,
                                                             style=style),
                               file_name=f"{stem}.docx",
                               mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                               icon=":material/description:", on_click="ignore", key="rg_dl_docx")
            st.button("Grill This Resume →", icon=":material/local_fire_department:", on_click=grill_built_resume,
                      key="rg_to_grill", help="Send this resume straight to Resume Grill for interview practice.")
            with st.popover("Reset Content", icon=":material/restart_alt:", key="rg_b_reset_content"):
                st.markdown("Clear every field, custom section, renamed heading and section order?")
                st.caption("Your template and style stay. This cannot be undone.")
                st.button("Yes, clear my resume", key="rg_b_reset_yes", icon=":material/delete_forever:",
                          type="primary", on_click=clear_form)
        n = len(visible_blocks(resume, style))
        st.caption(f"{t.name} · {n} section{'s' * (n != 1)} · empty fields are left out")
    else:
        st.caption(f":material/info: **{t.name}** with a fictional profile. Your data is untouched; switch to "
                   f"**{PV_MINE}** for your own preview and downloads.")


def editor_tab() -> None:
    run_pending_ai()
    preview_side = ss.get("rg_mview") == MV_PREVIEW
    hide = "rg_ed_left" if preview_side else "rg_ed_right"
    st.html(f"<style>@media (max-width: 991.98px) {{ [data-testid=\"stColumn\"]:has(.st-key-{hide}) "
            f"{{ display: none !important; }} }}</style>")
    with st.container(key="rg_mview_bar"):
        st.segmented_control("Show", [MV_EDIT, MV_PREVIEW], key="rg_mview", required=True, on_change=view_switched,
                             label_visibility="collapsed", width="stretch")
    page_bar(resume_from_state())   # page count, - Remove Page, + Add Page: on both sides and on every screen
    with st.container(key="rg_editor"):
        left, right = st.columns([46, 54], gap="medium")
    with left, st.container(key="rg_ed_left"):
        content, design = st.tabs([CONTENT, DESIGN], key="rg_etab", on_change=view_switched)
        if content.open:
            with content:
                content_tab()
        if design.open:
            with design:
                design_tab()
    with right, st.container(key="rg_ed_right"):
        preview_column(resume_from_state())   # after the editor's widgets, so it shows this run's text


# --------------------------------------------------------------------------------------------------------
# Grill: the resume source (built or uploaded), sections, results
# --------------------------------------------------------------------------------------------------------

def use_other_resume() -> None:
    stop_job()
    ss.rg_incoming = None
    ss.rg_job = None


def resume_source() -> str:
    """The resume text to grill, or "" (with the reason shown). The last usable one is also kept in
    `ss.rg_last_resume` (session only), so the AI Interviewer can offer "Use My ResumeGrill Resume"."""
    text = _resume_source()
    if len(clean(text)) >= parser.MIN_CHARS:
        ss.rg_last_resume = {"text": text, "name": (ss.get("rg_incoming") or {}).get("name", "")}
    return text


def _resume_source() -> str:
    incoming = ss.get("rg_incoming")
    if incoming:
        with st.container(border=True, key="rg_incoming_box"):
            st.markdown(f":material/check_circle: Using the resume you built: **{ui.escape_md(incoming['name'])}**")
            st.button("Use a different resume", icon=":material/swap_horiz:", type="tertiary",
                      on_click=use_other_resume, key="rg_other")
        return incoming["text"]
    st.segmented_control("Resume source", ["Upload a file", "Paste text"], key="rg_src", required=True)
    if ss.rg_src == "Paste text":
        ss.setdefault("rg_paste", "")
        st.text_area("Paste your resume", key="rg_paste", height=220,
                     placeholder="Paste the full text of your resume here.")
        return ss.get("rg_paste", "")
    upload = st.file_uploader("Resume file (PDF, DOCX or TXT)", type=["pdf", "docx", "txt"], key="rg_upload",
                              max_upload_size=5)
    if upload is None:
        return ""
    cache = ss.get("rg_upload_cache") or {}
    if cache.get("id") != upload.file_id:
        try:
            text = parser.extract_text(upload.getvalue(), upload.name)
            cache = {"id": upload.file_id, "text": text, "error": ""}
        except parser.ResumeParseError as exc:
            cache = {"id": upload.file_id, "text": "", "error": str(exc)}
        ss.rg_upload_cache = cache
    if cache["error"]:
        st.error(cache["error"], icon=":material/error:", title="Could not read this resume")
        return ""
    st.caption(f":material/check: Read {len(cache['text']):,} characters from {upload.name}")
    return cache["text"]


def _text_hash(text: str) -> str:
    return hashlib.sha1((text or "").encode("utf-8", "ignore")).hexdigest()


def analysis_for(text: str) -> griller.Analysis:
    h = _text_hash(text)
    cached = ss.get("rg_analysis")
    if not cached or cached[0] != h:
        cached = (h, griller.analyse(text))
        ss.rg_analysis = cached
    return cached[1]


def reset_counts(analysis: griller.Analysis) -> None:
    """The recommended section choice and counts (also the "Reset" button)."""
    for section, info in analysis.sections.items():
        slug = griller.SLUG[section]
        _set(f"rg_inc_{slug}", info.present)
        _set(f"rg_n_{slug}", max(griller.MIN_PER_SECTION, min(griller.MAX_PER_SECTION, info.recommended or
                                                              griller.LIGHT)))


def chosen_counts(analysis: griller.Analysis) -> Dict[str, int]:
    out = {}
    for section, info in analysis.sections.items():
        slug = griller.SLUG[section]
        if info.present and ss.get(f"rg_inc_{slug}"):
            out[section] = int(ss.get(f"rg_n_{slug}") or info.recommended)
    return out


def eta_text(counts: Dict[str, int]) -> str:
    lo, hi = griller.estimate_seconds(counts)
    if not hi:
        return ""
    if hi < 60:
        return "under a minute on the free tier"
    return f"about {max(1, round(lo / 60))}-{max(1, round(hi / 60))} min on the free tier"


def sections_panel(text: str) -> Dict[str, int]:
    """'Customize sections & question counts': one row per section, pre-filled with the recommendation."""
    analysis = analysis_for(text)
    h = _text_hash(text)
    if ss.get("rg_rec_for") != h:  # a new resume: start from its own recommendation
        reset_counts(analysis)
        ss.rg_rec_for = h
    with st.container(border=True, key="rg_sections"):
        st.markdown("**Customize sections & question counts**")
        st.caption("Recommended from your resume: 15 for a light section, up to 25 for a heavy one. Untick a section "
                   "to skip it, or set 5-30 questions each.")
        for section, info in analysis.sections.items():
            slug = griller.SLUG[section]
            with st.container(key=f"rg_row_{slug}", gap="xsmall"):
                with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                                  gap="small"):
                    st.checkbox(section, key=f"rg_inc_{slug}", disabled=not info.present)
                    if info.present:
                        st.number_input(f"{section} questions", min_value=griller.MIN_PER_SECTION,
                                        max_value=griller.MAX_PER_SECTION, step=1, key=f"rg_n_{slug}",
                                        label_visibility="collapsed", width=132,
                                        disabled=not ss.get(f"rg_inc_{slug}"))
                    else:
                        st.markdown(":gray-badge[0 questions]")
                st.caption(f"{info.basis} · recommended {info.recommended}" if info.present else info.basis)
        counts = chosen_counts(analysis)
        total = sum(counts.values())
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                          key="rg_total"):
            st.markdown(f"**Total: {total} questions**" + (f" · {eta_text(counts)}" if total else ""))
            st.button("Reset to recommended", key="rg_reset", icon=":material/restart_alt:", type="tertiary",
                      on_click=reset_counts, args=(analysis,))
        for note in analysis.notes:
            st.caption(f":material/info: {note}")
    return counts


def start_grill(text: str, counts: Dict[str, int]) -> None:
    try:
        ui.enforce_rate_limit(heavy=True)  # a whole grill: a heavy job for the quota governor
        job = griller.new_job(text, counts, level=ss.rg_level, target_role=ss.get("rg_role", ""),
                              job_description=ss.get("rg_jd", ""))
    except ui.RateLimited as exc:
        if not quota_view.handle_refusal(exc, key="rg_grill"):
            st.warning(str(exc), icon=":material/hourglass_top:")
        return
    except griller.GrillError as exc:
        st.error(str(exc), icon=":material/error:", title="No questions this time")
        return
    stop_job()
    ss.rg_job = job
    ss.rg_filter, ss.rg_qdiff, ss.rg_qsearch, ss.rg_show = ALL, ALL, "", PAGE_SIZE
    griller.start_worker(job)


DIFF_COLORS = {"Easy": "green", "Medium": "orange", "Hard": "red"}
SECTION_ICONS = {"Skills": ":material/construction:", "Projects": ":material/rocket_launch:",
                 "Experience": ":material/work:", "Technical": ":material/terminal:",
                 "HR & Behavioral": ":material/forum:"}


def reset_paging() -> None:
    ss.rg_show = PAGE_SIZE


def show_more() -> None:
    ss.rg_show = int(ss.get("rg_show", PAGE_SIZE)) + PAGE_SIZE


def retry_job() -> None:
    job = ss.get("rg_job")
    if job:
        griller.retry(job)
        griller.start_worker(job)


def log_finished(job: Dict[str, Any]) -> None:
    """One usage row per run of rounds (logged when it ends, from the script thread)."""
    taken = griller.take_usage(job)
    if taken:
        usage, busy_ms = taken
        ui.log_usage("resume_grill", mode=f"grill-{sum(job['targets'].values())}", model="auto",
                     latency_ms=busy_ms, usage=usage)


def notes() -> Tuple[Tuple[str, str], ...]:
    """The Grill Assistant replies the user saved to the Prep Kit, as (request, reply) pairs."""
    return tuple((n["user"], n["assistant"]) for n in ss.get("rg_notes", []))


def prep_kit_buttons(result: GrillResult, key: str) -> None:
    saved = notes()
    has = bool(result.questions or saved)
    with st.container(horizontal=True, gap="small", key=key):
        st.download_button("Prep Kit PDF", data=partial(render_pdf.render_prep_kit_pdf, result, saved),
                           file_name="interview_prep_kit.pdf", mime="application/pdf", disabled=not has,
                           icon=":material/picture_as_pdf:", type="primary", on_click="ignore", key=f"{key}_pdf")
        st.download_button("Prep Kit Markdown", data=partial(render_docx.prep_kit_markdown, result, saved),
                           file_name="interview_prep_kit.md", mime="text/markdown", icon=":material/markdown:",
                           disabled=not has, on_click="ignore", key=f"{key}_md")
    if saved:
        st.caption(f":material/bookmark: {len(saved)} saved Grill Assistant repl{'y' if len(saved) == 1 else 'ies'} "
                   "included in the Prep Kit.")


def question_card(n: int, q: InterviewQA, expanded: bool) -> None:
    qid = q.id or f"{q.section}-{n}"
    with st.expander(f"**Q{n}.** {ui.escape_md(q.question)}", icon=SECTION_ICONS.get(q.section), expanded=expanded,
                     key=f"rg_q_{qid}"):
        with st.container(horizontal=True, gap="small"):
            st.badge(q.section, icon=SECTION_ICONS.get(q.section), color="blue")
            st.badge(q.difficulty, color=DIFF_COLORS.get(q.difficulty, "gray"))
        practice = bool(ss.get("rg_practice"))
        if practice:
            st.toggle("Reveal answer", key=f"rg_reveal_{qid}")
        if practice and not ss.get(f"rg_reveal_{qid}"):
            st.caption(":material/record_voice_over: Answer aloud first, then reveal the ideal answer.")
        else:
            st.markdown("**Ideal spoken answer**")
            with st.container(key=f"rg_ans_{qid}"):
                st.markdown(ui.escape_md(q.best_answer))
            with st.popover("Copy answer", icon=":material/content_copy:", type="tertiary"):
                st.code(q.best_answer, language=None, wrap_lines=True)
        if q.what_they_test:
            st.markdown(f"**What they test:** {ui.escape_md(q.what_they_test)}")
        if q.follow_up:
            st.markdown(f"**Likely follow-up:** {ui.escape_md(q.follow_up)}")
        if q.tip:
            st.caption(f":material/lightbulb: {ui.escape_md(q.tip)}")


def more_button(job: Dict[str, Any], section: str, targets: Dict[str, int]) -> None:
    """'Generate more for this section (+10)'."""
    if section == "Experience" and not job.get("experience_present"):
        return
    target = targets.get(section, 0)
    if st.button(f"Generate more for {section} (+10)", key=f"rg_more_{griller.SLUG[section]}",
                 icon=":material/add_circle:", type="tertiary", disabled=target >= griller.MAX_TARGET,
                 help=f"Up to {griller.MAX_TARGET} per section. New questions never repeat earlier ones."):
        try:
            ui.enforce_rate_limit(heavy=True)  # another grill batch: a heavy job
        except ui.RateLimited as exc:
            if not quota_view.handle_refusal(exc, key=f"rg_more_{griller.SLUG[section]}"):
                st.warning(str(exc), icon=":material/hourglass_top:")
            return
        griller.more(job, section, 10)
        griller.start_worker(job)
        st.rerun(scope="app")  # turn the live refresh on


def section_header(job: Dict[str, Any], section: str, have: int, targets: Dict[str, int]) -> None:
    target = targets.get(section, 0)
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute", gap="small",
                      key=f"rg_sec_{griller.SLUG[section]}"):
        st.markdown(f"##### {SECTION_ICONS.get(section, '')} {section} ({have}"
                    + (f"/{target}" if target and have < target else "") + ")")
        more_button(job, section, targets)


def job_result(job: Dict[str, Any]) -> GrillResult:
    with griller.lock_for(job):
        return griller.to_result(job)


def results_view() -> None:
    """The grill's progress and questions. While questions are still being written this runs as a fragment that
    refreshes every POLL_S seconds, so new questions appear section by section and filters stay instant."""
    job = ss.get("rg_job")
    if not job:
        return
    griller.touch(job)
    active = not griller.is_done(job)
    if active and not griller.is_running(job):
        ui.refresh_request_policy()  # a fragment rerun: the worker copies this session's own key / conservation
        griller.start_worker(job)  # e.g. it paused while the page was away
    with griller.lock_for(job):
        result = griller.to_result(job)
        targets = dict(job["targets"])
        error, stopped = job.get("error", ""), job.get("stopped", False)
    if not active:
        log_finished(job)
    counts = result.counts()
    have, want = len(result.questions), sum(targets.values())

    with st.container(border=True, key="rg_summary_bar"):
        with st.container(horizontal=True, gap="medium"):
            st.metric("Candidate", result.candidate_name or "Not detected")
            st.metric("Questions", f"{have}" if not active else f"{have} / {want}")
            st.metric("Level", result.difficulty)
        if result.sections_found:
            st.markdown("**Sections found:** " + " ".join(f":blue-badge[{ui.badge_text(s)}]"
                                                          for s in result.sections_found))
        for note in result.notes:
            st.caption(f":material/info: {note}")
    if active:
        with st.container(key="rg_progress"):
            now = next((s for s in QA_SECTIONS if counts.get(s, 0) < targets.get(s, 0)), QA_SECTIONS[0])
            st.progress(min(1.0, have / max(1, want)),
                        text=f"Generating {now} ({counts.get(now, 0)}/{targets.get(now, 0)})...")
            with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute"):
                st.caption(" · ".join(f"{s} {counts.get(s, 0)}/{n}" for s, n in targets.items()))
                st.button("Stop", key="rg_stop", icon=":material/stop_circle:", type="tertiary", on_click=stop_job)
    elif error:
        st.error(error, icon=":material/error:")
        st.button("Try again", key="rg_retry", icon=":material/refresh:", on_click=retry_job)
    elif stopped and have < want:
        with st.container(horizontal=True, vertical_alignment="center", key="rg_stopped"):
            st.caption(f":material/pause_circle: Stopped at {have} of {want} questions.")
            st.button("Continue", key="rg_continue", icon=":material/play_arrow:", type="tertiary", on_click=retry_job)
    elif not have:
        st.error("The free AI models could not write questions right now (they may be busy). Wait a minute and try "
                 "again.", icon=":material/error:", title="No questions this time")
        st.button("Try again", key="rg_retry", icon=":material/refresh:", on_click=retry_job)

    options = [ALL, *QA_SECTIONS]
    if ss.get("rg_filter") not in options:
        ss.rg_filter = ALL
    st.pills("Filter by section", options, key="rg_filter", required=True, on_change=reset_paging,
             format_func=lambda s: f"{s} ({have if s == ALL else counts.get(s, 0)})")
    with st.container(horizontal=True, vertical_alignment="bottom", gap="medium", key="rg_qtools"):
        st.text_input("Search questions", key="rg_qsearch", type="search", width=260, on_change=reset_paging, live="250ms",
                      placeholder="e.g. SQL, architecture, conflict")
        st.segmented_control("Difficulty", DIFFS, key="rg_qdiff", required=True, on_change=reset_paging)
    st.toggle("Hide Answers (Practice Mode)", key="rg_practice",
              help="Answer each question aloud first, then reveal the ideal answer.")
    prep_kit_buttons(result, "rg_kit")

    flt, diff, query = ss.rg_filter, ss.get("rg_qdiff", ALL), clean(ss.get("rg_qsearch", "")).lower()
    numbered = list(enumerate(result.questions, 1))
    matches = [(n, q) for n, q in numbered if flt in (ALL, q.section) and diff in (ALL, q.difficulty)
               and (not query or query in f"{q.question} {q.best_answer} {q.what_they_test}".lower())]
    shown = matches[: int(ss.get("rg_show", PAGE_SIZE))]
    first = shown[0][0] if shown else None
    sections = QA_SECTIONS if flt == ALL else [flt]
    for section in sections:
        items = [(n, q) for n, q in shown if q.section == section]
        if not items and flt == ALL:
            continue
        section_header(job, section, counts.get(section, 0), targets)
        for n, q in items:
            question_card(n, q, expanded=n == first)
        if not items:
            if section == "Experience" and not job.get("experience_present"):
                st.caption(":material/info: No internships or work experience were found in this resume, so "
                           "Experience has 0 questions. Nothing is invented: your projects, skills and coursework are "
                           "covered instead.")
            elif counts.get(section, 0) and (query or diff != ALL):
                st.caption("No questions in this section match the search or difficulty.")
            elif active and section in targets:
                st.caption(f":material/hourglass_top: {section} questions are on their way...")
            elif section not in targets:
                st.caption(f"{section} was not part of this grill. Use **Generate more** to add 10 questions.")
    if flt == ALL and not shown and have:
        st.caption("No questions match the search or difficulty.")
    if len(matches) > len(shown):
        left = len(matches) - len(shown)
        st.button(f"Show {min(PAGE_SIZE, left)} more ({left} left)", key="rg_show_more", icon=":material/expand_more:",
                  on_click=show_more)

    if bool(active) != bool(ss.get("rg_polling")):
        st.rerun(scope="app")  # start or stop the live refresh


def questions_tab(text: str) -> None:
    with st.container(border=True, key="rg_options"):
        c1, c2 = st.columns(2)
        ss.setdefault("rg_role", "")
        c1.text_input("Target job role (optional)", key="rg_role", placeholder="e.g. Data Scientist")
        with c2:
            st.segmented_control("Interview level", griller.LEVELS, key="rg_level", required=True)
        ss.setdefault("rg_jd", "")
        st.text_area("Job description (optional)", key="rg_jd", height=90,
                     placeholder="Paste a job description to tailor the questions to it.")
    counts: Dict[str, int] = {}
    if len(clean(text)) >= 80:
        counts = sections_panel(text)
    elif clean(text):
        st.caption(":material/info: This resume text is too short to grill. Upload the full resume or paste more.")
    total = sum(counts.values())
    ready = ui.llm_ready()
    go = st.button(f"Grill my resume ({total} questions)" if total else "Grill my resume",
                   icon=":material/local_fire_department:", type="primary", width="stretch", key="rg_go",
                   disabled=not ready or not total)
    if not ready:
        st.caption(":material/key: Add a free GROQ_API_KEY or GOOGLE_API_KEY to use Resume Grill.")
    if go:
        start_grill(text, counts)
    job = ss.get("rg_job")
    if job:
        ss.rg_polling = not griller.is_done(job)
        st.fragment(results_view, run_every=POLL_S if ss.rg_polling else None, key="rg_live")()
    elif notes():
        prep_kit_buttons(GrillResult(candidate_name="", sections_found=[], questions=[]), "rg_kit")


# --------------------------------------------------------------------------------------------------------
# Grill: Ask Grill Assistant (Chat)
# --------------------------------------------------------------------------------------------------------

def queue_chat(message: str) -> None:
    # A message stays in this queue until its turn is saved. A message sent while a reply is still being written
    # stops that run (Streamlit reruns at once); popping the message first lost the whole earlier exchange.
    ss.rg_chat_queue = list(ss.get("rg_chat_queue") or []) + [{"message": message, "admitted": False}]


def chat_submitted() -> None:
    value = ss.get("rg_chat_in")
    text = getattr(value, "text", value)
    if clean(text):
        queue_chat(str(text))


def clear_chat() -> None:
    ss.rg_chat = []
    ss.rg_chat_queue = []


def save_note(i: int) -> None:
    turn = ss.rg_chat[i]
    if not turn.get("saved"):
        turn["saved"] = True
        ss.rg_notes = list(ss.get("rg_notes", [])) + [{"user": turn["user"], "assistant": turn["assistant"]}]
        st.toast("Saved to your Prep Kit (PDF and Markdown).", icon=":material/bookmark_added:")


def assistant_extras(i: int, turn: Dict[str, Any]) -> None:
    if turn.get("warn"):
        st.caption(":material/warning: Check before you use these numbers; they are not in your resume: "
                   + ", ".join(turn["warn"]))
    st.button("Saved to Prep Kit" if turn.get("saved") else "Save Reply to Prep Kit", key=f"rg_b_save_{i}",
              icon=":material/bookmark_added:" if turn.get("saved") else ":material/bookmark_add:", type="tertiary",
              disabled=bool(turn.get("saved")), on_click=save_note, args=(i,))


def chat_view(text: str) -> None:
    if len(clean(text)) < 80:
        st.info("Add a resume above (upload a file, paste it, or use **Grill This Resume →** in the editor), then ask "
                "the Grill Assistant anything about your interview prep.", icon=":material/forum:")
        return
    h = _text_hash(text)
    if ss.get("rg_chat_for") != h:   # a different resume: start a fresh conversation
        ss.rg_chat, ss.rg_chat_for = [], h
    job = ss.get("rg_job")
    result = job_result(job) if job and _text_hash(job["text"]) == h else None
    name = analysis_for(text).parsed.name
    n = len(result.questions) if result else 0
    with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="distribute",
                      key="rg_chat_head"):
        st.caption(":material/verified_user: Grounded in your resume" + (f" and its {n} generated questions" if n else "")
                   + ". Your name and contacts are removed before anything is sent. Replies follow your language: "
                     "English, Hindi or Hinglish.")
        st.button("Clear Chat", key="rg_b_chat_clear", icon=":material/delete_sweep:", type="tertiary",
                  on_click=clear_chat, disabled=not ss.rg_chat)

    with st.container(key="rg_chat_log"):
        if not ss.rg_chat and not ss.get("rg_chat_queue"):
            st.caption("Try a quick start below, or ask e.g. \"Make Q3's answer shorter\" or \"Rewrite my HR answer "
                       "in confident Hinglish\".")
        for i, turn in enumerate(ss.rg_chat):
            with st.chat_message("user"):
                st.markdown(ui.escape_md(turn["user"]))
            with st.chat_message("assistant"):
                st.markdown(turn["assistant"])
                assistant_extras(i, turn)
        # Oldest first. send() returns once the turn is saved (or refused / failed, which is shown and dropped);
        # a rerun that interrupts it raises out of here, so the message stays queued and is answered next run.
        while ss.get("rg_chat_queue"):
            send(ss.rg_chat_queue[0], text, name, result)
            ss.rg_chat_queue = ss.rg_chat_queue[1:]

    with st.container(horizontal=True, gap="small", key="rg_chips"):
        for i, (label, message) in enumerate(assistant.CHIPS):
            st.button(label, key=f"rg_b_chip_{i}", on_click=queue_chat, args=(message,), disabled=not ui.llm_ready())
    ready = ui.llm_ready()
    st.chat_input("Ask the Grill Assistant..." if ready else "Add a free API key to chat", key="rg_chat_in",
                  on_submit=chat_submitted, disabled=not ready, max_chars=assistant.MAX_MESSAGE_CHARS)
    prep_kit_buttons(result or GrillResult(candidate_name="", sections_found=[], questions=[]), "rg_chat_kit")


def send(item: Dict[str, Any], text: str, name: str, result: Optional[GrillResult]) -> None:
    message = item["message"]
    with st.chat_message("user"):
        st.markdown(ui.escape_md(message))
    with st.chat_message("assistant"):
        if not item.get("admitted"):   # counted once, even when an interrupted reply is written again
            try:
                ui.enforce_rate_limit()
            except ui.RateLimited as exc:
                if not quota_view.handle_refusal(exc, key="rg_chat"):
                    st.warning(str(exc), icon=":material/hourglass_top:")
                return
            item["admitted"] = True
        history = list(ss.rg_chat)
        messages, language = assistant.build_messages(text, name, result, history, message)
        usage: Dict[str, Any] = {}
        started = time.perf_counter()
        try:
            reply = st.write_stream(assistant.stream_reply(messages, language, usage=usage))
        except Exception as exc:  # every free model failed: say so, keep the conversation
            st.error(f"The free AI models could not answer right now ({exc.__class__.__name__}). Wait a minute and "
                     "try again.", icon=":material/error:")
            return
        reply = reply if isinstance(reply, str) else "".join(str(part) for part in reply)
        turn = {"user": message, "assistant": reply, "lang": language,
                "warn": assistant.unsupported_numbers(reply, text, result, history, message)}
        ss.rg_chat.append(turn)
        assistant_extras(len(ss.rg_chat) - 1, turn)
        usage["fallbacks"] = int(usage.get("fallbacks") or 0)
        ui.log_usage("resume_grill", mode="chat", model="auto",
                     latency_ms=int((time.perf_counter() - started) * 1000), usage=usage)


def grill_tab() -> None:
    st.caption("Upload any resume (or send the one you built) and get interview questions on its own sections, each "
               "with a natural spoken answer, what it tests and the likely follow-up, then practise with the Grill "
               "Assistant. Contact details and your name are removed before anything is sent to the AI.")
    text = resume_source()
    questions, chat = st.tabs([QUESTIONS, CHAT], key="rg_gtab", on_change=view_switched)
    if questions.open:
        with questions:
            questions_tab(text)
    if chat.open:
        with chat:
            chat_view(text)


# --------------------------------------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------------------------------------

init_state()
st.html(PAGE_CSS)
st.title(":material/local_fire_department: ResumeGrill", anchor=False)
st.caption(f"Build a placement-ready resume from {len(tpl.TEMPLATES)} ATS-friendly templates, customise every detail "
           "with a live preview, then get grilled on it like a real interview. Free, and nothing leaves your session.")
templates_view, editor_view, grill_view = st.tabs([TEMPLATES_TAB, EDITOR, GRILL], key="rg_tab", on_change=view_switched)
if templates_view.open:
    with templates_view:
        templates_tab()
if editor_view.open:
    with editor_view:
        editor_tab()
if grill_view.open:
    with grill_view:
        grill_tab()
snapshot()
