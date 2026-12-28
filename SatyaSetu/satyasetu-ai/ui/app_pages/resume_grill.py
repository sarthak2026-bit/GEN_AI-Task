"""ResumeGrill: build a resume from 25 ATS-friendly templates (live preview, PDF and Word export), then grill any
resume with 15-20 section-wise interview questions and spoken answers (free LLMs, Auto routing + fallback).

Everything lives in st.session_state (guests included): uploads are read from memory, exports are built in memory,
and nothing is written to disk or to the database except the usual usage row for signed-in accounts.
"""

from __future__ import annotations

import time
from functools import partial
from typing import Any, Dict, List

import streamlit as st

import satya_ui as ui
from src.resume_grill import griller, parser, render_docx, render_html, render_pdf
from src.resume_grill import templates as tpl
from src.resume_grill.schema import (QA_SECTIONS, SKILL_GROUPS, GrillResult, Resume, build_blocks, clean,
                                     resume_to_text)

ss = st.session_state
BUILDER, GRILL = "Resume Builder", "Resume Grill"
DEFAULT_ACCENT = "Template default"
CATEGORY_SHORT = dict(zip(tpl.CATEGORIES, ["ATS & Classic", "Tech", "Business", "Creative", "Academic & Eng"]))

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
    "cus": {"field": "custom_sections", "add": "Add section", "title": "heading", "name": "Custom section",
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
# Form keys kept across page switches (Streamlit drops a widget's state when its page or tab is not shown).
KEEP_PREFIXES = ("rg_p_", "rg_summary", "rg_sk_", "rg_lead", "rg_langs", "rg_interests", "rg_accent", "rg_cat",
                 "rg_role", "rg_jd", "rg_count", "rg_level", "rg_src", "rg_paste", "rg_practice", "rg_filter",
                 "rg_tab", *(f"rg_{k}_" for k in ENTRY_KINDS))


# --------------------------------------------------------------------------------------------------------
# State
# --------------------------------------------------------------------------------------------------------

def _keep(key: str) -> bool:
    return key.startswith(KEEP_PREFIXES) and not key.startswith(("rg_del_", "rg_ai_", "rg_add_"))


def init_state() -> None:
    ss.setdefault("rg_ids", {"edu": [ui.new_id()], "proj": [ui.new_id()], "exp": [ui.new_id()], "cert": [],
                             "ach": [], "cus": []})
    ss.setdefault("rg_template", tpl.DEFAULT_ID)
    saved = ss.setdefault("rg_saved", {})
    for key, value in saved.items():  # bring back values Streamlit dropped while another page was open
        if key not in ss:
            ss[key] = value
    ss.setdefault("rg_tab", BUILDER)
    ss.setdefault("rg_cat", tpl.get(ss.rg_template).category)
    ss.setdefault("rg_accent", DEFAULT_ACCENT)
    ss.setdefault("rg_count", 18)
    ss.setdefault("rg_level", "Balanced")
    ss.setdefault("rg_src", "Upload a file")
    ss.setdefault("rg_filter", "All")


def snapshot() -> None:
    saved = ss.setdefault("rg_saved", {})
    for key in list(ss.keys()):
        if isinstance(key, str) and _keep(key):
            saved[key] = ss[key]


def _set(key: str, value: Any) -> None:
    ss[key] = value
    ss.setdefault("rg_saved", {})[key] = value


def resume_from_state() -> Resume:
    data: Dict[str, Any] = {
        "personal": {f: ss.get(f"rg_p_{f}", "") for f, _ in PERSONAL},
        "summary": ss.get("rg_summary", ""),
        "skills": {k: ss.get(f"rg_sk_{k}", "") for k, _ in SKILL_GROUPS},
        "leadership": ss.get("rg_lead", ""),
        "languages": ss.get("rg_langs", ""),
        "interests": ss.get("rg_interests", ""),
    }
    data["leadership"] = str(data["leadership"]).splitlines()
    for kind, spec in ENTRY_KINDS.items():
        fields = [f for row in spec["rows"] for f in row]
        data[spec["field"]] = [{f: ss.get(f"rg_{kind}_{uid}_{f}", "") for f in fields} for uid in ss.rg_ids[kind]]
    return Resume.from_dict(data)


def clear_form() -> None:
    for key in [k for k in list(ss.keys()) if isinstance(k, str) and _keep(k) and k not in (
            "rg_tab", "rg_cat", "rg_accent", "rg_count", "rg_level", "rg_src", "rg_practice", "rg_filter")]:
        del ss[key]
    ss.rg_saved = {k: v for k, v in ss.get("rg_saved", {}).items() if not k.startswith(
        ("rg_p_", "rg_summary", "rg_sk_", "rg_lead", "rg_langs", "rg_interests", *(f"rg_{k}_" for k in ENTRY_KINDS)))}
    ss.rg_ids = {"edu": [ui.new_id()], "proj": [ui.new_id()], "exp": [ui.new_id()], "cert": [], "ach": [], "cus": []}
    ss.rg_generated = False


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
    st.toast("Sample profile loaded. Try any template.", icon=":material/person:")


def add_entry(kind: str) -> None:
    ss.rg_ids[kind].append(ui.new_id())


def remove_entry(kind: str, uid: str) -> None:
    ss.rg_ids[kind] = [u for u in ss.rg_ids[kind] if u != uid]
    prefix = f"rg_{kind}_{uid}_"
    for key in [k for k in list(ss.keys()) if isinstance(k, str) and k.startswith(prefix)]:
        del ss[key]
    ss.rg_saved = {k: v for k, v in ss.get("rg_saved", {}).items() if not k.startswith(prefix)}


def pick_template(template_id: str) -> None:
    ss.rg_template = template_id


def queue_ai(action: str, kind: str = "", uid: str = "") -> None:
    ss.rg_pending = (action, kind, uid)


def grill_built_resume() -> None:
    resume = resume_from_state()
    if not resume.name:
        ss.rg_flash = ("error", "Add your full name first, then grill the resume.")
        return
    ss.rg_incoming = {"text": resume_to_text(resume), "name": resume.name}
    ss.rg_result = None
    ss.rg_tab = GRILL


def run_pending_ai() -> None:
    """AI polish queued by a button: runs before the widgets it fills are drawn (so it may set their values)."""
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
        st.warning(str(exc), icon=":material/hourglass_top:")
    except Exception as exc:  # the form keeps the user's text whatever happens
        st.error(str(exc) if isinstance(exc, griller.GrillError) else
                 f"The AI could not help right now ({exc.__class__.__name__}). Your text is unchanged.",
                 icon=":material/error:")


# --------------------------------------------------------------------------------------------------------
# Cached exports (pure functions of the resume JSON)
# --------------------------------------------------------------------------------------------------------

# Downloads pass a callable: Streamlit builds the file only when the button is clicked (on its own thread), so
# typing in the form never waits for a PDF or DOCX to be rebuilt.


def file_stem(resume: Resume, template_id: str) -> str:
    base = "".join(ch if ch.isalnum() else "_" for ch in (resume.name or "resume")).strip("_") or "resume"
    return f"{base}_{template_id}"


# --------------------------------------------------------------------------------------------------------
# Builder UI
# --------------------------------------------------------------------------------------------------------

def gallery() -> None:
    st.subheader("1. Pick a template", anchor=False)
    with st.container(horizontal=True, vertical_alignment="bottom", gap="medium", key="rg_gallery_bar"):
        st.segmented_control("Category", tpl.CATEGORIES, key="rg_cat", format_func=CATEGORY_SHORT.get,
                             required=True)
        st.pills("Accent colour", [DEFAULT_ACCENT, *tpl.ACCENTS], key="rg_accent",
                 help="Dark accents only, so every template stays readable, printable and ATS-safe.")
    accent = ss.get("rg_accent") or DEFAULT_ACCENT
    accent = "" if accent == DEFAULT_ACCENT else accent
    with st.container(horizontal=True, gap="small", key="rg_gallery"):
        for i, t in enumerate(tpl.in_category(ss.rg_cat)):
            chosen = t.id == ss.rg_template
            with st.container(border=True, width=176, gap="xsmall", key=f"rg_card_{t.id}"):
                st.html(("<style>" + render_html.THUMB_CSS + "</style>" if i == 0 else "")
                        + render_html.thumbnail(t.id, accent))
                st.markdown(f"**{t.name}**")
                st.caption(t.best_for)
                st.button("Selected" if chosen else "Use template", key=f"rg_use_{t.id}",
                          icon=":material/check_circle:" if chosen else None,
                          type="primary" if chosen else "secondary", width="stretch",
                          on_click=pick_template, args=(t.id,))
    current = tpl.get(ss.rg_template)
    st.caption(f":material/check: **{current.name}** · {current.category} · "
               f"{'two columns' if current.two_column else 'single column'}")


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


def details_form() -> None:
    st.subheader("2. Your details", anchor=False)
    with st.container(horizontal=True, gap="small"):
        st.button("Load sample profile", icon=":material/person:", on_click=load_sample, key="rg_sample")
        st.button("Clear form", icon=":material/restart_alt:", type="tertiary", on_click=clear_form, key="rg_clear")
    st.caption("Only your name is required. Anything you leave empty is left out of the resume completely.")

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
    with st.expander(f"Custom sections ({len(ss.rg_ids['cus'])})", icon=":material/playlist_add:", key="rg_custom_box"):
        st.caption("Add any section: Publications, Open Source, Volunteer Work, Patents...")
        entries_editor("cus")


def preview_and_export(resume: Resume) -> None:
    st.subheader("3. Preview and download", anchor=False)
    if not ss.get("rg_generated"):
        with st.container(border=True):
            st.markdown(":material/description: Your resume preview appears here.")
            st.caption("Fill in at least your name (or load the sample profile), then click **Generate resume**.")
        return
    if not resume.name:
        st.warning("Add your full name to see the preview.", icon=":material/badge:")
        return
    template_id = ss.rg_template
    accent = ss.get("rg_accent") or DEFAULT_ACCENT
    accent = "" if accent == DEFAULT_ACCENT else accent
    stem = file_stem(resume, template_id)
    with st.container(horizontal=True, gap="small", key="rg_downloads"):
        st.download_button("Download PDF", data=partial(render_pdf.render_resume_pdf, resume, template_id, accent),
                           file_name=f"{stem}.pdf",
                           mime="application/pdf", icon=":material/picture_as_pdf:", type="primary",
                           on_click="ignore", key="rg_dl_pdf")
        st.download_button("Download Word", data=partial(render_docx.render_resume_docx, resume, template_id, accent),
                           file_name=f"{stem}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           icon=":material/description:", on_click="ignore", key="rg_dl_docx")
        st.button("Grill This Resume →", icon=":material/local_fire_department:", on_click=grill_built_resume,
                  key="rg_to_grill", help="Send this resume straight to Resume Grill for interview practice.")
    shown = len(build_blocks(resume))
    st.caption(f"{tpl.get(template_id).name} · {shown} sections · empty fields are left out")
    with st.container(key="rg_preview"):
        st.html(render_html.render_resume(resume, template_id, accent))


def builder_tab() -> None:
    run_pending_ai()
    gallery()
    st.space("small")
    form_col, preview_col = st.columns([1, 1], gap="large")
    with form_col:
        details_form()
        if st.button("Generate resume", icon=":material/auto_awesome:", type="primary", width="stretch",
                     key="rg_generate"):
            if clean(ss.get("rg_p_full_name", "")):
                ss.rg_generated = True
            else:
                st.error("Add your full name first; everything else is optional.", icon=":material/badge:")
    with preview_col:
        flash = ss.pop("rg_flash", None)
        if flash:
            st.error(flash[1], icon=":material/error:")
        preview_and_export(resume_from_state())


# --------------------------------------------------------------------------------------------------------
# Grill UI
# --------------------------------------------------------------------------------------------------------

def use_other_resume() -> None:
    ss.rg_incoming = None
    ss.rg_result = None


def resume_source() -> str:
    """The resume text to grill, or "" (with the reason shown)."""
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


def run_grill(text: str) -> None:
    started = time.perf_counter()
    try:
        ui.enforce_rate_limit()
        from src.config import route_notes, usage_meter

        with usage_meter() as usage, route_notes() as notes:
            with st.status("Grilling your resume...", expanded=False) as status:
                result = griller.grill(text, target_role=ss.get("rg_role", ""), job_description=ss.get("rg_jd", ""),
                                       count=int(ss.rg_count), level=ss.rg_level,
                                       progress=lambda msg: status.update(label=msg))
                status.update(label=f"{len(result.questions)} questions ready", state="complete")
        usage["routing"] = list(notes)
        usage["fallbacks"] = sum(1 for n in notes if str(n).startswith("Fallback"))
        result.model_notes = list(dict.fromkeys(str(n) for n in notes))
        ui.log_usage("resume_grill", mode=f"grill-{ss.rg_count}", model="auto",
                     latency_ms=int((time.perf_counter() - started) * 1000), usage=usage)
        ss.rg_result = result.to_dict()
        ss.rg_run = ui.new_id()
        ss.rg_filter = "All"
    except ui.RateLimited as exc:
        st.warning(str(exc), icon=":material/hourglass_top:")
    except griller.GrillError as exc:
        st.error(str(exc), icon=":material/error:", title="No questions this time")
    except Exception as exc:
        st.error(f"The free AI models could not grill this resume right now ({exc.__class__.__name__}). "
                 "Wait a minute and try again.", icon=":material/error:", title="No questions this time")


DIFF_COLORS = {"Easy": "green", "Medium": "orange", "Hard": "red"}
SECTION_ICONS = {"Skills": ":material/construction:", "Projects": ":material/rocket_launch:",
                 "Experience": ":material/work:", "Technical": ":material/terminal:",
                 "HR & Behavioral": ":material/forum:"}


def show_results(result: GrillResult) -> None:
    counts = result.counts()
    with st.container(border=True, key="rg_summary_bar"):
        with st.container(horizontal=True, gap="medium"):
            st.metric("Candidate", result.candidate_name or "Not detected")
            st.metric("Questions", len(result.questions))
            st.metric("Level", result.difficulty)
        if result.sections_found:
            st.markdown("**Sections found:** " + " ".join(f":blue-badge[{ui.badge_text(s)}]"
                                                          for s in result.sections_found))
        for note in result.notes:
            st.caption(f":material/info: {note}")
    with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
        st.segmented_control("Filter by section", ["All", *QA_SECTIONS], key="rg_filter", required=True,
                             format_func=lambda s: f"{s} ({len(result.questions) if s == 'All' else counts.get(s, 0)})")
    ss.setdefault("rg_practice", False)
    st.toggle("Hide answers (self-practice mode)", key="rg_practice",
              help="Answer each question aloud first, then reveal the ideal answer.")
    with st.container(horizontal=True, gap="small", key="rg_kit"):
        st.download_button("Prep Kit PDF", data=partial(render_pdf.render_prep_kit_pdf, result),
                           file_name="interview_prep_kit.pdf", mime="application/pdf",
                           icon=":material/picture_as_pdf:", type="primary", on_click="ignore", key="rg_kit_pdf")
        st.download_button("Prep Kit Markdown", data=render_docx.prep_kit_markdown(result),
                           file_name="interview_prep_kit.md", mime="text/markdown", icon=":material/markdown:",
                           on_click="ignore", key="rg_kit_md")

    run = ss.get("rg_run", "r")
    shown = [(i, q) for i, q in enumerate(result.questions, 1) if ss.rg_filter in ("All", q.section)]
    if not shown:
        st.caption("No questions in this section for this resume.")
    for i, q in shown:
        with st.expander(f"**Q{i}.** {q.question}", icon=SECTION_ICONS.get(q.section), expanded=i == shown[0][0],
                         key=f"rg_q_{run}_{i}"):
            with st.container(horizontal=True, gap="small"):
                st.badge(q.section, icon=SECTION_ICONS.get(q.section), color="blue")
                st.badge(q.difficulty, color=DIFF_COLORS.get(q.difficulty, "gray"))
            hidden = ss.get("rg_practice") and not ss.get(f"rg_reveal_{run}_{i}")
            if ss.get("rg_practice"):
                st.toggle("Reveal answer", key=f"rg_reveal_{run}_{i}")
            if hidden:
                st.caption(":material/record_voice_over: Answer aloud first, then reveal the ideal answer.")
            else:
                st.markdown("**Ideal spoken answer**")
                with st.container(key=f"rg_ans_{run}_{i}"):
                    st.markdown(ui.escape_md(q.best_answer))
                with st.popover("Copy answer", icon=":material/content_copy:", type="tertiary"):
                    st.code(q.best_answer, language=None, wrap_lines=True)
            if q.what_they_test:
                st.markdown(f"**What they test:** {ui.escape_md(q.what_they_test)}")
            if q.follow_up:
                st.markdown(f"**Likely follow-up:** {ui.escape_md(q.follow_up)}")
            if q.tip:
                st.caption(f":material/lightbulb: {ui.escape_md(q.tip)}")


def grill_tab() -> None:
    st.caption("Upload any resume and get 15-20 interview questions on its own sections, each with a natural "
               "spoken answer, what it tests and the likely follow-up. Contact details and your name are removed "
               "before anything is sent to the AI.")
    text = resume_source()
    with st.container(border=True, key="rg_options"):
        c1, c2 = st.columns(2)
        ss.setdefault("rg_role", "")
        c1.text_input("Target job role (optional)", key="rg_role", placeholder="e.g. Data Scientist")
        with c2:
            st.segmented_control("Questions", [15, 18, 20], key="rg_count", required=True)
        st.segmented_control("Difficulty", griller.LEVELS, key="rg_level", required=True)
        ss.setdefault("rg_jd", "")
        st.text_area("Job description (optional)", key="rg_jd", height=90,
                     placeholder="Paste a job description to tailor the questions to it.")
    ready = ui.llm_ready()
    go = st.button("Grill my resume", icon=":material/local_fire_department:", type="primary", width="stretch",
                   key="rg_go", disabled=not ready or not clean(text))
    if not ready:
        st.caption(":material/key: Add a free GROQ_API_KEY or GOOGLE_API_KEY to use Resume Grill.")
    if go:
        run_grill(text)
    if ss.get("rg_result"):
        show_results(GrillResult.from_dict(ss.rg_result))


# --------------------------------------------------------------------------------------------------------
# Page
# --------------------------------------------------------------------------------------------------------

init_state()
st.title(":material/local_fire_department: ResumeGrill", anchor=False)
st.caption("Build a company-ready resume from 25 ATS-friendly templates, then get grilled on it like a real "
           "interview. Free, and nothing leaves your session.")
builder, grill_view = st.tabs([BUILDER, GRILL], key="rg_tab", on_change="rerun")
if builder.open:
    with builder:
        builder_tab()
if grill_view.open:
    with grill_view:
        grill_tab()
snapshot()
