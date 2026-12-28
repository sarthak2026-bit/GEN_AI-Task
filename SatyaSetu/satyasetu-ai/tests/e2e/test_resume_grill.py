"""ResumeGrill in a real browser (Chromium), as a Guest, with the offline fake model (no quota, no network).

Covers: the page on a laptop and a phone in light and dark mode (no console errors, no sideways scroll, 40px touch
targets on phones, a white sheet with the exact page proportions); the Templates tab (50 templates, category pills,
search, mini thumbnails, the instant labelled dummy preview that never touches the user's data, at 1366 and 390 px);
the split-screen live editor (inline text edits, renamed headings, a custom section, move up / down, hide, delete with
undo, template switches that keep every edit, accent preset, font, body size, page size A4 -> US Letter -> A4 with the
fit estimate, zoom, AI bullet polish, compact fit, PDF and Word downloads in the chosen page size; the Edit / Live
Preview switch on a phone); the per-section grill (recommended counts, Experience 0 for a resume without internships,
custom counts, live batched progress, section filter counts, search, difficulty filter, "+10 more", Hide / Reveal
answers, Prep Kit downloads); "Grill This Resume" handing the built resume to the same grill; the Grill Assistant
chat (quick chips, a question about Q2, Hindi and Hinglish replies, mock interview turns, Save Reply to Prep Kit,
Clear Chat).
"""

from __future__ import annotations

import copy
import io
import re
import sys
from pathlib import Path
from typing import List

import pymupdf
import pytest
from docx import Document
from docx.shared import Mm
from playwright.sync_api import Page, expect

from test_responsive import assert_fits, phone_go_to
from test_ui import DESKTOP, MOBILE, TIMEOUT, assert_no_sideways_scroll, enter_guest, go_to, no_errors, settle, \
    visible

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.resume_grill import render_pdf, templates as tpl  # noqa: E402
from src.resume_grill.schema import Resume, StyleConfig, resume_to_text  # noqa: E402

GRILL_WAIT = 90_000  # ms: the whole batched grill with the offline fake (0.4 s per batch, 2 at a time)
PT = {"A4": (595.28, 841.89), "Letter": (612.0, 792.0)}
DEMO_NAME = tpl.DEMO_PROFILE["personal"]["full_name"]
CARDS = "[class*='st-key-rg_card_']"
QCARDS = "[class*='st-key-rg_q_']"
TEMPLATES, EDITOR, GRILL = "Templates", "Edit & Customize", "Resume Grill"


def open_resume_grill(page: Page, base_url: str) -> None:
    enter_guest(page, base_url)
    if (page.viewport_size or DESKTOP)["width"] < 768:
        phone_go_to(page, "resume_grill")
    else:
        go_to(page, "resume_grill")
    expect(page.locator("[data-testid='stMain'] h1").first).to_contain_text("ResumeGrill", timeout=TIMEOUT)


def after_action(page: Page) -> None:
    """Let the rerun an interaction triggers start before waiting for it to end: settle() alone can return before
    the run marks anything stale, and a second click in that gap can replace the first one's button trigger."""
    page.wait_for_timeout(200)
    settle(page)


def click(page: Page, selector: str) -> None:
    visible(page, selector).click()
    after_action(page)


def tab(page: Page, name: str) -> None:
    page.get_by_role("tab", name=name, exact=True).click()
    after_action(page)


def seg_button(page: Page, container_key: str, label: str):
    """An option of a segmented control / pills (plain buttons) by the start of its visible label."""
    return page.locator(f".st-key-{container_key} button").filter(
        has_text=re.compile(rf"^\s*{re.escape(label)}")).filter(visible=True).first


def segment(page: Page, container_key: str, label: str) -> None:
    seg_button(page, container_key, label).click()
    after_action(page)


def preview(page: Page):
    return page.locator(".st-key-rg_preview .rg-paper").filter(visible=True).first


def preview_box(page: Page):
    return page.locator(".st-key-rg_preview").filter(visible=True).first


def preview_template(page: Page) -> str:
    cls = preview(page).get_attribute("class") or ""
    return next((c[5:] for c in cls.split() if c.startswith("rg-t-")), "")


def sections_in_preview(page: Page) -> List[str]:
    return preview(page).locator("[data-sec]").evaluate_all("els => els.map(e => e.dataset.sec)")


def fill(page: Page, selector: str, value: str) -> None:
    box = visible(page, selector)
    box.fill(value)
    box.press("Tab")
    after_action(page)


def choose(page: Page, label: str, option: str) -> None:
    """Pick an option of a selectbox (by its label) by the option's visible text."""
    page.get_by_role("combobox", name=label).filter(visible=True).first.click()
    page.keyboard.type(option)   # long option lists are virtualised: filter first, so the option is rendered
    page.get_by_role("option", name=option).first.click()
    after_action(page)


def open_editor(page: Page) -> None:
    tab(page, EDITOR)
    expect(visible(page, ".st-key-rg_ed_left")).to_be_visible(timeout=TIMEOUT)


def load_sample(page: Page) -> None:
    open_editor(page)
    click(page, ".st-key-rg_sample button")
    expect(visible(page, ".st-key-rg_p_full_name input")).to_have_value("Aarav Sharma", timeout=TIMEOUT)
    if (page.viewport_size or DESKTOP)["width"] < 992:
        segment(page, "rg_mview_bar", "Live Preview")
    expect(preview(page)).to_be_visible(timeout=TIMEOUT)
    expect(preview_box(page).locator(".rg-name")).to_contain_text("Aarav Sharma")
    expect(preview_box(page).locator(".rg-banner")).to_have_count(0)
    if (page.viewport_size or DESKTOP)["width"] < 992:
        segment(page, "rg_mview_bar", "Edit")


def assert_sheet(page: Page, where: str, size: str = "A4") -> int:
    """The preview sheet is white, its text dark, and it is exactly N pages of `size` tall for its width (N = the
    PDF's page count, which the fit indicator shows). Returns N."""
    _, short, w, h = tpl.PAGE_SIZES[size]
    info = preview(page).evaluate(
        """e => { const r = e.getBoundingClientRect(); const s = getComputedStyle(e);
                  return {ratio: r.height / r.width, pages: parseInt(s.getPropertyValue('--pages')),
                          bg: s.backgroundColor,
                          ink: getComputedStyle(e.querySelector('.rg-main .rg-sec .rg-body')).color}; }""")
    assert info["bg"] == "rgb(255, 255, 255)", f"{where}: preview paper is not white: {info}"
    r, g, b = (int(x) for x in re.findall(r"\d+", info["ink"])[:3])
    assert r + g + b < 200, f"{where}: preview text is not dark: {info}"
    pages = info["pages"]
    assert pages >= 1
    # min-height is pages x the page; the HTML content must not run past it (that would mean the preview is longer
    # than the PDF the user downloads).
    ratio = h / w
    assert pages * ratio - 0.01 <= info["ratio"] <= pages * ratio + 0.03, f"{where}: not {pages} {size} page(s): {info}"
    label = f"1 {short} page (Recruiter Ideal)" if pages == 1 else f"{pages} {short} pages"
    fit = page.locator(".st-key-rg_fit").filter(visible=True).first
    expect(fit).to_contain_text(f"Estimated: {label}")
    expect(fit).to_contain_text(f"{short} {w:g} × {h:g} mm · margins")  # also: no mojibake
    return pages


# --------------------------------------------------------------------------------------------------------
# Layout, themes, phones
# --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("viewport,theme", [(DESKTOP, "dark"), (DESKTOP, "light"), (MOBILE, "dark"),
                                            (MOBILE, "light")],
                         ids=["1366-dark", "1366-light", "390-dark", "390-light"])
def test_resume_grill_page_fits(page: Page, app_server: str, shots: Path, console_errors: List[str], viewport,
                                theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    open_resume_grill(page, app_server)
    phone = viewport["width"] < 768
    for name in (TEMPLATES, EDITOR, GRILL):
        expect(page.get_by_role("tab", name=name, exact=True)).to_be_visible()
    expect(page.locator(CARDS)).to_have_count(10)
    expect(page.locator(".rg-thumb").first).to_be_visible()

    # Before any data: the dummy preview of the selected template, clearly labelled.
    expect(preview_box(page).locator(".rg-banner")).to_contain_text("Dummy Preview — Your data replaces this")
    expect(preview_box(page).locator(".rg-name")).to_contain_text(DEMO_NAME)
    assert_sheet(page, f"dummy {theme}")
    if phone:
        assert_fits(page, f"ResumeGrill templates {theme}")
    else:
        assert_no_sideways_scroll(page)

    load_sample(page)
    if phone:  # one side at a time: the editor, then the live preview
        expect(visible(page, ".st-key-rg_mview_bar")).to_be_visible()
        expect(page.locator(".st-key-rg_ed_right").filter(visible=True)).to_have_count(0)
        assert_fits(page, f"ResumeGrill editor {theme}")
        segment(page, "rg_mview_bar", "Live Preview")
        expect(page.locator(".st-key-rg_ed_left").filter(visible=True)).to_have_count(0)
        assert_sheet(page, f"sample {theme}")
        assert_fits(page, f"ResumeGrill live preview {theme}")
        # A two-column template stays a faithful scaled page on a phone (no stacking, nothing off screen).
        tab(page, TEMPLATES)
        segment(page, "rg_gallery_bar", "Tech")
        click(page, ".st-key-rg_card_cloud_architect_sidebar button")
        side = preview_box(page).locator(".rg-side").bounding_box()
        main = preview_box(page).locator(".rg-main").bounding_box()
        assert side and main and abs(side["y"] - main["y"]) < 40, f"sidebar is not beside the main column: {side} {main}"
        assert_sheet(page, f"two-column {theme}")
        assert_fits(page, f"ResumeGrill two-column preview {theme}")
    else:
        expect(page.locator(".st-key-rg_mview_bar").filter(visible=True)).to_have_count(0)
        left = visible(page, ".st-key-rg_ed_left").bounding_box()
        right = visible(page, ".st-key-rg_ed_right").bounding_box()
        assert left and right and right["x"] > left["x"] + left["width"] - 2, f"not side by side: {left} {right}"
        assert 0.40 <= left["width"] / (left["width"] + right["width"]) <= 0.50, (left, right)
        assert_sheet(page, f"sample {theme}")
        assert_no_sideways_scroll(page)
        # The preview stays in view while the editor column scrolls.
        page.mouse.wheel(0, 1400)
        page.wait_for_timeout(300)
        box = visible(page, ".st-key-rg_ed_right").bounding_box()
        assert box and box["y"] < 140, f"the preview column scrolled away: {box}"
    page.screenshot(path=str(shots / f"resume_grill_{viewport['width']}_{theme}.png"), full_page=True)
    tab(page, GRILL)
    expect(visible(page, ".st-key-rg_go button")).to_be_visible()
    if phone:
        assert_fits(page, f"Resume Grill tab {theme}")
    else:
        assert_no_sideways_scroll(page)
    no_errors(console_errors)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["1366", "390"])
def test_gallery_filters_search_and_dummy_preview(page: Page, app_server: str, shots: Path,
                                                  console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    open_resume_grill(page, app_server)
    segment(page, "rg_gallery_bar", "All 50")
    expect(page.locator(CARDS)).to_have_count(50)
    ids = page.locator(CARDS).evaluate_all("els => els.map(e => [...e.classList].find(c => c.startsWith('st-key-')))")
    assert len(set(ids)) == 50
    expect(page.locator(".rg-thumb")).to_have_count(50)
    for short, category in zip(["ATS & Classic", "Tech", "Business", "Creative", "Academic & Freshers"],
                               tpl.CATEGORIES):
        segment(page, "rg_gallery_bar", short)
        expect(page.locator(CARDS)).to_have_count(10)
        for t in tpl.in_category(category):
            expect(page.locator(f".st-key-rg_card_{t.id}")).to_have_count(1)

    # Search (live, across all categories when "All" is picked).
    segment(page, "rg_gallery_bar", "All 50")
    box = visible(page, ".st-key-rg_tsearch input")
    box.fill("fresher")
    settle(page)
    expect(page.locator(CARDS)).to_have_count(len(tpl.search("fresher", "All")))
    box.fill("zzz-no-such-template")
    settle(page)
    expect(page.locator(CARDS)).to_have_count(0)
    expect(page.get_by_text("No template matches that search")).to_be_visible()
    box.fill("")
    box.press("Enter")
    settle(page)
    expect(page.locator(CARDS)).to_have_count(50)

    # Preview any template instantly with dummy data; the user's data stays empty.
    for template_id in ("sde_monogram", "strategy_top_grid", "magazine_split", "side_label_professional",
                        "engineering_fresher_grid"):
        click(page, f".st-key-rg_card_{template_id} button")
        expect(preview(page)).to_have_class(re.compile(rf"\brg-t-{template_id}\b"))
        expect(preview_box(page).locator(".rg-banner")).to_contain_text("Dummy Preview")
        expect(preview_box(page)).to_contain_text(DEMO_NAME)
        assert_sheet(page, template_id)
    expect(page.locator(".st-key-rg_tpv")).to_contain_text(tpl.get("engineering_fresher_grid").name)

    # "My data" with nothing yet: a clear placeholder. Typing a name in the editor shows it live; the dummy never
    # overwrites what was typed.
    segment(page, "rg_tpv", "My data")
    expect(page.locator(".st-key-rg_pv_empty").filter(visible=True)).to_have_count(1)
    segment(page, "rg_tpv", "Dummy preview")
    click(page, ".st-key-rg_b_open_editor button")
    expect(page.get_by_role("tab", name=EDITOR, exact=True)).to_have_attribute("aria-selected", "true")
    fill(page, ".st-key-rg_p_full_name input", "Test Person")
    if viewport["width"] < 992:
        segment(page, "rg_mview_bar", "Live Preview")
    expect(preview_box(page).locator(".rg-name")).to_contain_text("Test Person")
    expect(preview_box(page).locator(".rg-banner")).to_have_count(0)
    segment(page, "rg_pv_bar", "Dummy preview")
    expect(preview_box(page).locator(".rg-name")).to_contain_text(DEMO_NAME)
    expect(page.locator(".st-key-rg_downloads")).to_have_count(0)  # downloads only for the user's own resume
    segment(page, "rg_pv_bar", "My data")
    expect(preview_box(page).locator(".rg-name")).to_contain_text("Test Person")
    if viewport["width"] < 992:
        segment(page, "rg_mview_bar", "Edit")
    expect(visible(page, ".st-key-rg_p_full_name input")).to_have_value("Test Person")
    if viewport["width"] < 768:
        assert_fits(page, "ResumeGrill gallery flow")
    else:
        assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"resume_gallery_{viewport['width']}.png"), full_page=True)
    no_errors(console_errors)


# --------------------------------------------------------------------------------------------------------
# The live editor
# --------------------------------------------------------------------------------------------------------

def _download(page: Page, key: str, path: Path) -> bytes:
    with page.expect_download() as info:
        visible(page, f".st-key-{key} button").click()
    info.value.save_as(path)
    return path.read_bytes()


def test_live_editor_text_sections_design_and_downloads(page: Page, app_server: str, shots: Path, tmp_path: Path,
                                                        console_errors: List[str]) -> None:
    page.set_viewport_size(DESKTOP)
    open_resume_grill(page, app_server)
    load_sample(page)
    assert preview_template(page) == tpl.DEFAULT_ID

    # Inline text edits show up live ("Personal details and links" starts open).
    fill(page, ".st-key-rg_p_title input", "Platform Engineer")
    expect(preview_box(page)).to_contain_text("Platform Engineer")

    # Rename a heading, add a custom section.
    click(page, ".st-key-rg_b_more_projects button")
    fill(page, ".st-key-rg_title_projects input", "Selected Projects")
    page.keyboard.press("Escape")
    expect(preview_box(page)).to_contain_text("Selected Projects")
    click(page, ".st-key-rg_add_cus button")
    custom = page.locator("[class*='st-key-rg_entry_cus_']")
    expect(custom).to_have_count(2)
    new_box = custom.nth(1)
    new_box.get_by_label("Section heading").fill("Patents")
    new_box.get_by_label("Section heading").press("Tab")
    new_box.get_by_label("Entries (one per line)").fill("Low-power sensor patent")
    new_box.get_by_label("Entries (one per line)").press("Tab")
    settle(page)
    expect(preview_box(page)).to_contain_text("Patents")
    expect(preview_box(page)).to_contain_text("Low-power sensor patent")

    # Reorder: Projects one up; the preview follows.
    before = sections_in_preview(page)
    i = before.index("projects")
    click(page, ".st-key-rg_b_up_projects button")
    after = sections_in_preview(page)
    assert after.index("projects") < i, (before, after)
    # Hide the summary (its text is kept), then show it again.
    click(page, ".st-key-rg_b_hide_summary button")
    assert "summary" not in sections_in_preview(page)
    expect(page.locator(".st-key-rg_srow_summary")).to_contain_text("Hidden")
    click(page, ".st-key-rg_b_hide_summary button")
    assert "summary" in sections_in_preview(page)
    # Delete the certifications, then undo it in one click.
    click(page, ".st-key-rg_b_more_certifications button")
    click(page, ".st-key-rg_b_del_certifications button")
    assert "certifications" not in sections_in_preview(page)
    expect(page.locator(".st-key-rg_undo_bar")).to_contain_text("Deleted")
    click(page, ".st-key-rg_b_undo button")
    assert "certifications" in sections_in_preview(page)
    order = sections_in_preview(page)

    # Design: accent preset, font, body size, then template switches that keep every edit.
    tab(page, "Design & Layout")
    segment(page, "rg_accent", "Burgundy")
    expect(preview(page)).to_have_attribute("style", re.compile("--acc:#7A1F2B", re.I))
    choose(page, "Font", "Georgia / Editorial Serif")
    expect(preview(page)).to_have_attribute("style", re.compile("Gelasio"))
    body_value = lambda: float(visible(page, ".st-key-rg_st_body [data-testid='stSliderThumbValue']")  # noqa: E731
                               .inner_text())
    start = body_value()
    page.locator(".st-key-rg_st_body input[type='range'], .st-key-rg_st_body [role='slider']").first.focus()
    page.keyboard.press("ArrowRight")
    after_action(page)
    assert body_value() == start + 0.5
    expect(preview(page)).to_have_attribute("style", re.compile(rf"--fs:{start + 0.5:g};"))
    for template_id in ("data_science_ml", "harvard_academic"):
        choose(page, "Template", tpl.get(template_id).name)
        expect(preview(page)).to_have_class(re.compile(rf"\brg-t-{template_id}\b"))
        box = preview_box(page)
        for text in ("Aarav Sharma", "Platform Engineer", "Selected Projects", "Patents"):
            expect(box).to_contain_text(text)
        expect(preview(page)).to_have_attribute("style", re.compile("--acc:#7A1F2B", re.I))
        expect(preview(page)).to_have_attribute("style", re.compile("Gelasio"))
        expect(preview(page)).to_have_attribute("style", re.compile(rf"--fs:{start + 0.5:g};"))
    # harvard_academic is single-column, so the editor's order is the preview's order.
    assert sections_in_preview(page) == [k for k in order if k in sections_in_preview(page)]

    # Page size: A4 -> US Letter (the sheet, the estimate, the PDF and the Word file follow) -> A4.
    segment(page, "rg_st_page", "US Letter")
    expect(preview(page)).to_have_attribute("style", re.compile(r"--pw:215\.9;--ph:279\.4;"))
    assert_sheet(page, "letter", "Letter")
    pdf = _download(page, "rg_dl_pdf", tmp_path / "letter.pdf")
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        text = " ".join(p.get_text() for p in doc).upper()
        fonts = {f[3] for p in doc for f in p.get_fonts()}
        for p in doc:
            assert abs(p.rect.width - PT["Letter"][0]) < 0.5 and abs(p.rect.height - PT["Letter"][1]) < 0.5, p.rect
    assert "SELECTED PROJECTS" in text and "PATENTS" in text and "PLATFORM ENGINEER" in text
    assert any("Gelasio" in f for f in fonts), fonts
    docx = Document(io.BytesIO(_download(page, "rg_dl_docx", tmp_path / "letter.docx")))
    assert abs(docx.sections[0].page_width - Mm(215.9)) < Mm(0.1)
    assert abs(docx.sections[0].page_height - Mm(279.4)) < Mm(0.1)
    assert docx.styles["Normal"].font.name == "Georgia"
    segment(page, "rg_st_page", "A4")
    normal_pages = assert_sheet(page, "a4")
    pdf = _download(page, "rg_dl_pdf", tmp_path / "a4.pdf")
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        assert all(abs(p.rect.width - PT["A4"][0]) < 0.5 and abs(p.rect.height - PT["A4"][1]) < 0.5 for p in doc)

    # Compact 1-Page Fit: tighter spacing, never more pages, the estimate equals the real PDF's page count.
    page.locator(".st-key-rg_compact label").filter(visible=True).first.click()
    settle(page)
    expect(preview(page)).to_have_class(re.compile(r"\brg-compact\b"))
    compact_pages = assert_sheet(page, "compact")
    assert compact_pages <= normal_pages

    # Zoom 100%: the page at its real width (210 mm = 794 px), scrolling inside the preview, never the page.
    segment(page, "rg_pv_bar", "100%")
    width = visible(page, ".st-key-rg_preview .rg-zoom-in").evaluate("e => e.getBoundingClientRect().width")
    assert abs(width - 794) < 2, width
    assert_no_sideways_scroll(page)
    segment(page, "rg_pv_bar", "Fit width")

    # Reset Style brings back the template's own look; the text stays.
    click(page, ".st-key-rg_b_reset_style button")
    expect(preview(page)).not_to_have_attribute("style", re.compile("Gelasio"))
    expect(preview_box(page)).to_contain_text("Selected Projects")

    # "Strengthen bullets with AI" rewrites a project's bullets in place (offline fake: "Delivered: ...").
    tab(page, "Content & Sections")
    page.locator("[data-testid='stExpander'] summary").filter(has_text="Projects (").click()
    click(page, "[class*='st-key-rg_ai_proj_'] button")
    expect(preview_box(page)).to_contain_text("Delivered: Built a hybrid retriever", timeout=TIMEOUT)
    # List items use the paper's own font size (Streamlit's global li styles must not leak in).
    sizes = preview(page).evaluate(
        "p => [getComputedStyle(p.querySelector('.rg-sec')).fontSize, getComputedStyle(p.querySelector('li')).fontSize]")
    assert sizes[0] == sizes[1], f"bullets are not the body size: {sizes}"
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "resume_editor_desktop.png"), full_page=True)
    no_errors(console_errors)


def test_live_editor_on_a_phone(page: Page, app_server: str, shots: Path, console_errors: List[str]) -> None:
    page.set_viewport_size(MOBILE)
    page.emulate_media(color_scheme="dark")
    open_resume_grill(page, app_server)
    load_sample(page)
    # Section manager rows: move, hide and more buttons are full-size touch targets, nothing leaves the screen.
    expect(page.locator(".st-key-rg_srow_projects").filter(visible=True)).to_have_count(1)
    click(page, ".st-key-rg_b_down_summary button")
    click(page, ".st-key-rg_b_hide_interests button")
    assert_fits(page, "phone editor content")
    tab(page, "Design & Layout")
    segment(page, "rg_st_page", "US Letter")
    assert_fits(page, "phone editor design")
    segment(page, "rg_mview_bar", "Live Preview")
    assert_sheet(page, "phone letter", "Letter")
    assert "interests" not in sections_in_preview(page)
    expect(visible(page, ".st-key-rg_downloads")).to_be_visible()
    assert_fits(page, "phone live preview")
    page.screenshot(path=str(shots / "resume_editor_phone.png"), full_page=True)
    no_errors(console_errors)


# --------------------------------------------------------------------------------------------------------
# The grill
# --------------------------------------------------------------------------------------------------------

def _no_internship_pdf() -> bytes:
    data = copy.deepcopy(tpl.SAMPLE_PROFILE)
    data["experience"] = []
    return render_pdf.render_resume_pdf(Resume.from_dict(data), "faang_single")


def planned_total(page: Page) -> int:
    label = visible(page, ".st-key-rg_go button").inner_text()
    return int(re.search(r"\((\d+) questions\)", label).group(1))


def start_and_wait(page: Page, expect_progress: bool = True) -> int:
    """Click Grill, see the live batched progress, wait for the end. Returns the number of questions."""
    total = planned_total(page)
    visible(page, ".st-key-rg_go button").click()
    if expect_progress:
        expect(page.locator(".st-key-rg_progress")).to_be_visible(timeout=TIMEOUT)
        expect(page.locator(".st-key-rg_progress")).to_contain_text(re.compile(r"Generating [A-Za-z &]+ \(\d+/\d+\)"))
    wait_done(page)
    expect(page.locator(".st-key-rg_summary_bar")).to_contain_text(str(total))
    return total


def wait_done(page: Page) -> None:
    expect(page.locator(".st-key-rg_summary_bar")).to_be_visible(timeout=GRILL_WAIT)
    expect(page.locator(".st-key-rg_progress")).to_have_count(0, timeout=GRILL_WAIT)
    settle(page)


def filter_count(page: Page, section: str) -> int:
    label = seg_button(page, "rg_filter", f"{section} (").inner_text()
    return int(re.search(r"\((\d+)\)", label).group(1))


def show_all(page: Page) -> None:
    while page.locator(".st-key-rg_show_more button").filter(visible=True).count():
        click(page, ".st-key-rg_show_more button")


def question_texts(page: Page) -> List[str]:
    return page.locator(f"{QCARDS} summary").evaluate_all("els => els.map(e => e.innerText.trim())")


def upload(page: Page, name: str, mime: str, data: bytes) -> None:
    page.locator(".st-key-rg_upload input[type='file']").set_input_files(
        files=[{"name": name, "mimeType": mime, "buffer": data}])
    settle(page)


def test_grill_sections_progress_filters_more_and_practice(page: Page, app_server: str, shots: Path,
                                                           tmp_path: Path, console_errors: List[str]) -> None:
    page.set_viewport_size(DESKTOP)
    open_resume_grill(page, app_server)
    tab(page, GRILL)
    expect(visible(page, ".st-key-rg_go button")).to_be_disabled()

    # A scanned / empty PDF gets a clear message.
    blank = render_pdf.Doc()
    blank.add_page()
    upload(page, "scan.pdf", "application/pdf", bytes(blank.output()))
    expect(page.get_by_text("probably a scanned image")).to_be_visible(timeout=TIMEOUT)

    upload(page, "resume.pdf", "application/pdf", _no_internship_pdf())
    expect(page.get_by_text(re.compile(r"Read [\d,]+ characters from resume\.pdf"))).to_be_visible(timeout=TIMEOUT)
    page.locator(".st-key-rg_role input").fill("Backend Engineer")

    # Recommended counts per section; no internships: Experience is 0 and cannot be picked.
    panel = page.locator(".st-key-rg_sections")
    expect(panel).to_contain_text("Customize sections & question counts")
    expect(page.locator(".st-key-rg_row_experience")).to_contain_text("0 questions")
    expect(page.locator(".st-key-rg_row_experience")).to_contain_text("nothing is invented")
    expect(page.locator(".st-key-rg_inc_experience input")).to_be_disabled()
    for slug in ("skills", "projects", "technical", "hr"):
        value = int(page.locator(f".st-key-rg_n_{slug} input").input_value())
        assert 15 <= value <= 25, (slug, value)
    recommended = planned_total(page)
    expect(page.locator(".st-key-rg_total")).to_contain_text(f"Total: {recommended} questions")

    # Customise: skip Technical, 10 Skills, 6 HR.
    page.locator(".st-key-rg_inc_technical label").filter(visible=True).first.click()
    settle(page)
    expect(page.locator(".st-key-rg_n_technical input")).to_be_disabled()
    for slug, n in (("skills", 10), ("hr", 6)):
        box = page.locator(f".st-key-rg_n_{slug} input")
        box.fill(str(n))
        box.press("Tab")
        settle(page)
    projects = int(page.locator(".st-key-rg_n_projects input").input_value())
    total = 10 + 6 + projects
    expect(page.locator(".st-key-rg_total")).to_contain_text(f"Total: {total} questions")
    assert planned_total(page) == total

    assert start_and_wait(page) == total
    bar = page.locator(".st-key-rg_summary_bar")
    expect(bar).to_contain_text("Aarav Sharma")
    expect(bar).to_contain_text("No internships or work experience found")
    assert filter_count(page, "All") == total
    assert (filter_count(page, "Skills"), filter_count(page, "HR & Behavioral"), filter_count(page, "Projects"),
            filter_count(page, "Technical"), filter_count(page, "Experience")) == (10, 6, projects, 0, 0)

    # Experience: explained, nothing to generate.
    segment(page, "rg_filter", "Experience (")
    expect(page.locator(".st-key-rg_sec_experience")).to_be_visible()
    expect(page.get_by_text("No internships or work experience were found in this resume")).to_be_visible()
    expect(page.locator(".st-key-rg_more_experience")).to_have_count(0)
    expect(page.locator(QCARDS)).to_have_count(0)

    # Projects only, then "+10 more" for Projects: new questions arrive live, none repeated.
    segment(page, "rg_filter", "Projects (")
    expect(page.locator(QCARDS)).to_have_count(projects)
    for i in range(projects):
        expect(page.locator(QCARDS).nth(i)).to_contain_text("Projects")
    click(page, ".st-key-rg_more_projects button")
    try:
        expect(seg_button(page, "rg_filter", "Projects (")).to_contain_text(f"Projects ({projects + 10})",
                                                                          timeout=GRILL_WAIT)
    except AssertionError:
        raise AssertionError("'+10 more' did not add 10 Projects questions. Page says:\n"
                             + page.locator("[data-testid='stMain']").inner_text()[:3000]) from None
    wait_done(page)
    assert filter_count(page, "Projects") == projects + 10
    assert filter_count(page, "All") == total + 10
    show_all(page)
    texts = question_texts(page)
    assert len(texts) == projects + 10
    stems = [re.sub(r"^\s*Q\d+\.\s*", "", t) for t in texts]
    assert len(set(stems)) == len(stems), "a question was repeated"

    # Search and difficulty filters.
    segment(page, "rg_filter", "All (")
    search = visible(page, ".st-key-rg_qsearch input")
    search.fill("E2E fake #001")
    expect(page.locator(QCARDS)).to_have_count(3, timeout=TIMEOUT)  # #001 of each of the 3 sections asked
    settle(page)
    search.fill("")
    search.press("Enter")
    settle(page)
    segment(page, "rg_qtools", "Hard")
    show_all(page)
    hard = page.locator(QCARDS)
    assert hard.count() > 0
    for i in range(hard.count()):
        expect(hard.nth(i)).to_contain_text("Hard")
        expect(hard.nth(i)).not_to_contain_text("Medium")
    segment(page, "rg_qtools", "All")

    # Practice mode hides the answers; Reveal shows one again.
    cards = page.locator(QCARDS)
    first = cards.first
    expect(first.locator("[class*='st-key-rg_ans_']")).to_be_visible()
    page.locator(".st-key-rg_practice label").filter(visible=True).first.click()
    settle(page)
    expect(page.locator("[class*='st-key-rg_ans_']")).to_have_count(0)
    expect(first).to_contain_text("Answer aloud first")
    first.get_by_text("Reveal answer").click()
    settle(page)
    expect(first.locator("[class*='st-key-rg_ans_']")).to_be_visible()
    expect(page.locator("[class*='st-key-rg_ans_']")).to_have_count(1)
    page.screenshot(path=str(shots / "resume_grill_results.png"), full_page=True)

    for key, magic, suffix in (("rg_kit_pdf", b"%PDF-", ".pdf"), ("rg_kit_md", b"# Interview Prep Kit", ".md")):
        assert _download(page, key, tmp_path / f"kit{suffix}").startswith(magic), key
    md = (tmp_path / "kit.md").read_text(encoding="utf-8")
    assert f"## Projects ({projects + 10})" in md and "## Skills (10)" in md and "## Experience" not in md
    assert_no_sideways_scroll(page)
    no_errors(console_errors)


def test_grill_txt_upload_on_phone(page: Page, app_server: str, shots: Path, console_errors: List[str]) -> None:
    page.set_viewport_size(MOBILE)
    page.emulate_media(color_scheme="light")
    open_resume_grill(page, app_server)
    tab(page, GRILL)
    upload(page, "resume.txt", "text/plain", resume_to_text(Resume.from_dict(tpl.SAMPLE_PROFILE)).encode("utf-8"))
    expect(page.locator(".st-key-rg_sections")).to_be_visible()
    assert_fits(page, "Resume Grill section picker")
    total = start_and_wait(page)
    expect(page.locator(".st-key-rg_summary_bar")).to_contain_text("Aarav Sharma")
    assert filter_count(page, "All") == total
    expect(page.locator(QCARDS)).to_have_count(min(total, 30))  # the first 30, then "Show more"
    expect(page.locator(".st-key-rg_show_more button")).to_contain_text(f"({total - 30} left)")
    assert_fits(page, "Resume Grill results")
    page.screenshot(path=str(shots / "resume_grill_phone.png"), full_page=True)
    no_errors(console_errors)


def test_grill_this_resume_hands_over_the_built_resume(page: Page, app_server: str,
                                                       console_errors: List[str]) -> None:
    page.set_viewport_size(DESKTOP)
    open_resume_grill(page, app_server)
    load_sample(page)
    click(page, ".st-key-rg_b_hide_achievements button")   # a hidden section is not grilled either
    expect(visible(page, ".st-key-rg_to_grill button")).to_contain_text("Grill This Resume →")
    click(page, ".st-key-rg_to_grill button")
    expect(page.get_by_role("tab", name=GRILL, exact=True)).to_have_attribute("aria-selected", "true")
    expect(page.locator(".st-key-rg_incoming_box")).to_contain_text("Aarav Sharma")
    expect(page.locator(".st-key-rg_upload")).to_have_count(0)  # no download / re-upload needed
    expect(page.locator(".st-key-rg_sections")).not_to_contain_text("Achievements")
    experience = int(page.locator(".st-key-rg_n_experience input").input_value())
    assert 15 <= experience <= 25
    total = start_and_wait(page)
    assert filter_count(page, "Experience") == experience
    assert filter_count(page, "All") == total
    # The built resume survives a trip to another page and back.
    go_to(page, "image_studio")
    go_to(page, "resume_grill")
    tab(page, EDITOR)
    expect(preview_box(page).locator(".rg-name")).to_contain_text("Aarav Sharma", timeout=TIMEOUT)
    assert "achievements" not in sections_in_preview(page)
    no_errors(console_errors)


# --------------------------------------------------------------------------------------------------------
# The Grill Assistant
# --------------------------------------------------------------------------------------------------------

def chat(page: Page, message: str) -> None:
    box = visible(page, ".st-key-rg_chat_in textarea")
    box.fill(message)
    box.press("Enter")
    settle(page)


def replies(page: Page):
    return page.locator(".st-key-rg_chat_log [data-testid='stChatMessage']")


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["1366", "390"])
def test_grill_assistant_chat_and_prep_kit(page: Page, app_server: str, shots: Path, tmp_path: Path,
                                           console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    open_resume_grill(page, app_server)
    tab(page, GRILL)
    upload(page, "resume.txt", "text/plain", resume_to_text(Resume.from_dict(tpl.SAMPLE_PROFILE)).encode("utf-8"))
    # A small grill first, so the chat can refer to question numbers.
    for slug in ("skills", "projects", "experience", "technical", "hr"):
        if slug != "skills":
            page.locator(f".st-key-rg_inc_{slug} label").filter(visible=True).first.click()
            settle(page)
    box = page.locator(".st-key-rg_n_skills input")
    box.fill("5")
    box.press("Tab")
    settle(page)
    start_and_wait(page)

    tab(page, "Ask Grill Assistant (Chat)")
    expect(page.locator(".st-key-rg_chat_head")).to_contain_text("5 generated questions")
    for i in range(4):
        expect(visible(page, f".st-key-rg_b_chip_{i} button")).to_be_visible()
    # A quick chip: the reply quotes a real item of the resume.
    click(page, ".st-key-rg_b_chip_0 button")
    expect(replies(page)).to_have_count(2, timeout=TIMEOUT)
    expect(replies(page).nth(1)).to_contain_text("your resume lists Python")
    # About a numbered question: its full answer is sent along (the reply names it).
    chat(page, "Make Q2's answer shorter")
    expect(replies(page).nth(3)).to_contain_text("about Q2", timeout=TIMEOUT)
    # Language follows the user: Hindi in Devanagari, Hinglish in Latin letters.
    chat(page, "मेरे प्रोजेक्ट के बारे में बताइए")
    expect(replies(page).nth(5)).to_contain_text("आपके रिज़्यूमे में", timeout=TIMEOUT)
    chat(page, "Mera HR answer confident Hinglish mein likho")
    expect(replies(page).nth(7)).to_contain_text("Aapke resume mein", timeout=TIMEOUT)
    # Mock interview: one question, then an honest score for the answer.
    click(page, ".st-key-rg_b_chip_2 button")
    expect(replies(page).nth(9)).to_contain_text("Mock question 1", timeout=TIMEOUT)
    chat(page, "I used Python to build the retriever because it fit the problem.")
    expect(replies(page).nth(11)).to_contain_text("Score: 6/10", timeout=TIMEOUT)

    # Save a reply to the Prep Kit: it is in the Markdown and the PDF.
    click(page, ".st-key-rg_b_save_0 button")
    expect(visible(page, ".st-key-rg_b_save_0 button")).to_contain_text("Saved to Prep Kit")
    expect(page.get_by_text("1 saved Grill Assistant reply")).to_be_visible()
    md = _download(page, "rg_chat_kit_md", tmp_path / "kit.md").decode("utf-8")
    assert "## Saved from Grill Assistant (1)" in md and "your resume lists Python" in md
    pdf = _download(page, "rg_chat_kit_pdf", tmp_path / "kit.pdf")
    with pymupdf.open(stream=pdf, filetype="pdf") as doc:
        text = " ".join(p.get_text() for p in doc)
    assert "SAVED FROM GRILL ASSISTANT" in text and "your resume lists Python" in text
    if viewport["width"] < 768:
        assert_fits(page, "Grill Assistant on a phone")
    else:
        assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"resume_grill_chat_{viewport['width']}.png"), full_page=True)

    # Clear Chat empties the conversation; saved replies stay in the Prep Kit.
    click(page, ".st-key-rg_b_chat_clear button")
    expect(replies(page)).to_have_count(0)
    expect(page.get_by_text("1 saved Grill Assistant reply")).to_be_visible()
    no_errors(console_errors)
