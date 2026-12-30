"""AI Interviewer end to end, as a Guest, answered by the offline fake (src/e2e_fake.py: no LLM, web or TTS call).

The fake scores an answer from its length (35+ words: 8.6, so the ladder climbs; 10+ words: 6.0, it holds; shorter:
3.0, it steps down), which lets a test drive the difficulty ladder deterministically.

    test_full_interview_flow            upload a TXT resume, configure, start, 3 answers (L1 -> L2 -> L3 -> L2),
                                        End Interview & Evaluate, the /100 scorecard, PDF + Markdown downloads
    test_custom_counts_per_section x2   1366 dark / 390 light: "Custom counts per section", 0 ticked -> Start
                                        disabled with a hint, Skills 1 · Projects 2 · HR 1 -> exactly 4 turns in
                                        order, HUD "Projects (2/2) · Overall 3/4 · Level 2/5", auto-finish into the
                                        100% scorecard, Practice weak section again
    test_ai_interviewer_fits  x8        setup, live and report at 390 / 768 / 1366 / 1920 in light and dark:
                                        assert_fits (no sideways scroll, nothing off screen, 40px targets below
                                        1024px), screenshots into the temp folder only
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest
from playwright.sync_api import Page, expect

from test_responsive import assert_fits, layout_problems
from test_ui import DRAWER_BELOW, TIMEOUT, assert_no_sideways_scroll, enter_guest, go_to, no_errors, settle

# Fictional resume (no real person). The name and contacts must be redacted before the fake "model" sees them.
RESUME = """Riya Verma
riya.verma.demo@example.com | +91 98765 43210

EDUCATION
B.Tech Computer Science, 2025
Class XII (CBSE), 2021

SKILLS
Python, SQL, FastAPI, Docker, React

PROJECTS
Expense Tracker - React and FastAPI app with JWT login, charts and a PostgreSQL database.
Smart Notes - a Python CLI that summarises lecture notes and tags them by topic.

EXPERIENCE
Software Engineering Intern, Demo Labs (Jun 2024 - Aug 2024)
Built FastAPI endpoints and reduced API latency by 30% with caching.
"""

LONG = ("I built the Expense Tracker backend in FastAPI because it is fast and typed, then I added JWT login, "
        "measured the latency of every endpoint, cached the slow reports in memory and explained the trade-off "
        "between freshness and speed to my team, which cut the average response time by about thirty percent.")
MEDIUM = "I used FastAPI and React for the project and tested every endpoint with pytest before the demo."
SHORT = "I am not sure."


def btn(page: Page, key: str):
    """The visible button of a keyed widget (some render twice in the DOM)."""
    return page.locator(f".st-key-{key} button").filter(visible=True).first


def hud_text(page: Page) -> str:
    return page.locator(".st-key-ai_hud").filter(visible=True).first.inner_text()


def wait_question(page: Page, number: int) -> None:
    """Question `number` has been streamed and the answer box is open again."""
    expect(page.locator(f".st-key-ssq_ivw_{number}")).to_have_count(1, timeout=TIMEOUT)
    expect(page.locator(f".st-key-ssq_ivw_{number}")).to_contain_text("E2E fake", timeout=TIMEOUT)
    expect(page.locator(".st-key-ai_answer textarea")).to_be_enabled(timeout=TIMEOUT)
    settle(page)


def answer(page: Page, text: str) -> None:
    box = page.locator(".st-key-ai_answer textarea")
    box.fill(text)
    box.press("Enter")


def open_page(page: Page, base_url: str) -> None:
    enter_guest(page, base_url)
    go_to(page, "ai_interviewer")
    expect(page.locator("[data-testid='stMain'] h1").filter(has_text="AI Interviewer").first).to_be_visible(
        timeout=TIMEOUT)
    settle(page)


def pick(page: Page, key: str, label: str) -> None:
    """Click an option of st.pills (plain buttons, any ARIA role) by the start of its visible label."""
    page.locator(f".st-key-{key} button").filter(has_text=re.compile(rf"^\s*{re.escape(label)}")).filter(
        visible=True).first.click()
    settle(page)


def configure(page: Page, *, upload: Path | None = None, quick: bool = True) -> None:
    if upload is not None:
        page.locator(".st-key-ai_upload input[type='file']").set_input_files(str(upload))
        expect(page.locator(".st-key-ai_setup_resume")).to_contain_text("characters from", timeout=TIMEOUT)
    else:
        pick(page, "ai_src", "Paste text")
        area = page.locator(".st-key-ai_paste textarea")
        area.fill(RESUME)
        area.press("Tab")
    settle(page)
    role = page.locator(".st-key-ai_role input")
    role.fill("Backend Developer")
    role.press("Tab")
    settle(page)
    if quick:
        pick(page, "ai_length", "Quick (5 Qs)")
    expect(btn(page, "ai_start")).to_be_enabled(timeout=TIMEOUT)


def start(page: Page) -> None:
    btn(page, "ai_start").click()
    wait_question(page, 1)


def end(page: Page) -> None:
    btn(page, "ai_end").click()
    expect(page.locator(".ai-score")).to_have_text(re.compile(r"^\d{1,3} / 100%$"), timeout=TIMEOUT)
    settle(page)


def test_full_interview_flow(page: Page, app_server: str, shots: Path, e2e_tmp: Path,
                             console_errors: List[str]) -> None:
    resume = e2e_tmp / "resume_ai_interviewer.txt"
    resume.write_text(RESUME, encoding="utf-8")
    open_page(page, app_server)

    # Setup wizard: Start waits for a resume and a role; the camera is off by default with the privacy note.
    expect(btn(page, "ai_start")).to_be_disabled()
    expect(page.locator(".st-key-ai_setup_plan")).to_contain_text("never uploaded or saved")
    expect(page.locator(".st-key-ai_camera_on input[type='checkbox']")).not_to_be_checked()
    configure(page, upload=resume)
    page.screenshot(path=str(shots / "ai_interviewer_setup.png"), full_page=True)
    start(page)

    # Live: the HUD, the first (welcoming) question, no name or contact in what the model was given.
    hud = hud_text(page)
    assert "Difficulty: Level 1/5" in hud and "Question 1 / 5" in hud and "Camera: off" in hud, hud
    assert "Warm-up" in hud, hud
    expect(btn(page, "ai_end")).to_be_disabled()   # nothing answered yet
    first = page.locator(".st-key-ssq_ivw_1").inner_text()
    assert "Riya" not in first and "example.com" not in first, first
    expect(btn(page, "ai_skip")).to_be_visible()
    expect(btn(page, "ai_repeat")).to_be_visible()

    # Three answers: strong (up to L2), strong (up to L3), weak (down to L2).
    answer(page, LONG)
    wait_question(page, 2)
    assert "Difficulty: Level 2/5" in hud_text(page) and "Question 2 / 5" in hud_text(page), hud_text(page)
    answer(page, LONG)
    wait_question(page, 3)
    assert "Difficulty: Level 3/5" in hud_text(page), hud_text(page)
    answer(page, SHORT)
    wait_question(page, 4)
    assert "Difficulty: Level 2/5" in hud_text(page) and "Question 4 / 5" in hud_text(page), hud_text(page)
    # The question text matches the level it was asked at.
    expect(page.locator(".st-key-ssq_ivw_3")).to_contain_text("L3")
    page.screenshot(path=str(shots / "ai_interviewer_live.png"), full_page=True)

    # End Interview & Evaluate: the unanswered 4th question is left out of the report.
    end(page)
    size = page.locator(".ai-score").evaluate("e => parseFloat(getComputedStyle(e).fontSize)")
    assert size >= 36, f"the hero score is not shown large ({size}px)"
    expect(page.locator(".st-key-ai_hero")).to_contain_text("3 questions")
    expect(page.locator(".st-key-ai_hero")).to_contain_text("L1 → L2 → L3")
    breakdown = page.locator(".st-key-ai_breakdown")
    expect(breakdown).to_contain_text("weights total 100%")
    expect(breakdown.locator("[data-testid='stProgress']")).to_have_count(5)   # camera off: 5 parameters
    expect(breakdown).to_contain_text("Not recorded")
    expect(breakdown).to_contain_text("weight 33.3%")
    expect(page.locator(".st-key-ai_sections")).to_contain_text("Warm-up")
    expect(page.locator(".st-key-ai_delivery")).to_contain_text("Filler words")
    expect(page.locator(".st-key-ai_strengths li")).to_have_count(3)
    expect(page.locator(".st-key-ai_improvements li")).to_have_count(3)
    for i in (1, 2, 3):
        expect(page.locator(f".st-key-ai_turn_{i}")).to_be_visible()
    expect(page.locator(".st-key-ai_turn_4")).to_have_count(0)
    page.screenshot(path=str(shots / "ai_interviewer_report.png"), full_page=True)

    # Downloads, built in memory.
    with page.expect_download() as pdf_info:
        btn(page, "ai_pdf").click()
    pdf = pdf_info.value
    assert pdf.suggested_filename == "ai-interview-report.pdf"
    assert Path(pdf.path()).read_bytes().startswith(b"%PDF")
    with page.expect_download() as md_info:
        btn(page, "ai_md").click()
    md = Path(md_info.value.path()).read_text(encoding="utf-8")
    assert re.search(r"\*\*Score: \d{1,3} / 100%\*\*", md), md[:300]
    assert "| **Total** | **100.0%** |" in md and "### Q3" in md and "Riya" not in md

    # Practice the weakest section again: a fresh 5-question interview on one section.
    btn(page, "ai_weak").click()
    wait_question(page, 1)
    assert "Question 1 / 5" in hud_text(page), hud_text(page)
    no_errors(console_errors)


def tick(page: Page, slug: str, on: bool) -> None:
    """Set a section's checkbox in the custom-counts panel."""
    box = page.locator(f".st-key-ai_inc_{slug} input[type='checkbox']")
    if box.is_checked() != on:
        page.locator(f".st-key-ai_inc_{slug} label").filter(visible=True).first.click()
        settle(page)
    expect(box).to_be_checked(checked=on)


def set_count(page: Page, slug: str, n: int) -> None:
    field = page.locator(f".st-key-ai_n_{slug} input").filter(visible=True).first
    field.fill(str(n))
    field.press("Enter")
    settle(page)


CUSTOM_MATRIX = [(1366, 768, "dark"), (390, 844, "light")]


@pytest.mark.parametrize("w,h,theme", CUSTOM_MATRIX, ids=[f"{w}-{t}" for w, h, t in CUSTOM_MATRIX])
def test_custom_counts_per_section(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                   w: int, h: int, theme: str) -> None:
    page.set_viewport_size({"width": w, "height": h})
    page.emulate_media(color_scheme=theme)
    open_page(page, app_server)
    configure(page, quick=False)
    pick(page, "ai_length", "Custom counts per section")
    panel = page.locator(".st-key-ai_counts")
    expect(panel).to_be_visible(timeout=TIMEOUT)
    expect(page.locator(".st-key-ai_focus_mode")).to_have_count(0)   # a custom plan names its own sections
    total = page.locator(".st-key-ai_counts_total")
    expect(total).to_have_text("Total: 12 questions — Skills 2 · Projects 3 · Experience 2 · Technical 3 · HR 2")

    # Nothing ticked: 0 questions, Start disabled with a friendly hint.
    for slug in ("skills", "projects", "experience", "technical", "hr"):
        tick(page, slug, False)
    expect(total).to_have_text("Total: 0 questions")
    expect(panel.get_by_text("0 questions", exact=True)).to_have_count(5)
    expect(btn(page, "ai_start")).to_be_disabled()
    expect(page.get_by_text("tick at least one section with 1 or more questions")).to_be_visible()

    # Skills 1 · Projects 2 · HR 1.
    for slug, n in (("skills", 1), ("projects", 2), ("hr", 1)):
        tick(page, slug, True)
        set_count(page, slug, n)
    expect(total).to_have_text("Total: 4 questions — Skills 1 · Projects 2 · HR 1")
    expect(btn(page, "ai_start")).to_be_enabled()

    # + / - change the count without the page jumping (a full page run used to flip the layout wide -> centered
    # and back on every click, moving the panel ~50 px on a laptop screen).
    page.locator(".st-key-ai_n_projects").scroll_into_view_if_needed()
    settle(page)
    top = page.locator(".st-key-ai_counts").bounding_box()["y"]
    page.evaluate("""() => { window.__shift = 0; new PerformanceObserver(l => { for (const e of l.getEntries())
                     window.__shift += e.value; }).observe({type: 'layout-shift'}); }""")
    stepper = page.locator(".st-key-ai_n_projects button").filter(visible=True)
    stepper.last.click()    # +
    expect(total).to_have_text("Total: 5 questions — Skills 1 · Projects 3 · HR 1")
    stepper.first.click()   # -
    expect(total).to_have_text("Total: 4 questions — Skills 1 · Projects 2 · HR 1")
    settle(page)
    page.wait_for_timeout(500)
    assert page.evaluate("window.__shift") == 0, "the page moved while the count changed"
    assert abs(page.locator(".st-key-ai_counts").bounding_box()["y"] - top) <= 1
    fits(page, f"ai_interviewer custom setup {w} {theme}", w)
    page.screenshot(path=str(shots / f"ai_interviewer_custom_{w}_{theme}_setup.png"), full_page=True)
    start(page)

    # Exactly 4 turns in order; the HUD shows the section's and the overall progress; the ladder keeps adapting.
    expected = [("Skills (1/1)", "Overall 1/4", "Level 1/5", "Skills", LONG),
                ("Projects (1/2)", "Overall 2/4", "Level 2/5", "Projects", MEDIUM),
                ("Projects (2/2)", "Overall 3/4", "Level 2/5", "Projects", LONG),
                ("HR & Behavioral (1/1)", "Overall 4/4", "Level 3/5", "HR & Behavioral", MEDIUM)]
    for number, (section, overall, level, asked, reply) in enumerate(expected, start=1):
        if number > 1:
            wait_question(page, number)
        hud = hud_text(page)
        assert section in hud and overall in hud and level in hud, (number, hud)
        expect(page.locator(f".st-key-ssq_ivw_{number}")).to_contain_text(f"{asked} question {number}")
        if number == 2:
            fits(page, f"ai_interviewer custom live {w} {theme}", w)
            page.screenshot(path=str(shots / f"ai_interviewer_custom_{w}_{theme}_live.png"), full_page=True)
        answer(page, reply)

    # The last planned answer finishes the interview by itself: the 100% scorecard, no 5th question.
    expect(page.locator(".ai-score")).to_have_text(re.compile(r"^\d{1,3} / 100%$"), timeout=TIMEOUT)
    settle(page)
    expect(page.locator(".st-key-ai_hero")).to_contain_text("4 questions")
    expect(page.locator(".st-key-ai_hero")).to_contain_text("L1 → L2 → L2 → L3")
    expect(page.locator(".st-key-ai_breakdown")).to_contain_text("weights total 100%")
    sections = page.locator(".st-key-ai_sections")
    for name in ("Skills", "Projects", "HR & Behavioral"):
        expect(sections).to_contain_text(name)
    for name in ("Warm-up", "Experience", "Technical"):
        expect(sections).not_to_contain_text(name)
    for i in (1, 2, 3, 4):
        expect(page.locator(f".st-key-ai_turn_{i}")).to_be_visible()
    expect(page.locator(".st-key-ai_turn_5")).to_have_count(0)
    fits(page, f"ai_interviewer custom report {w} {theme}", w)
    page.screenshot(path=str(shots / f"ai_interviewer_custom_{w}_{theme}_report.png"), full_page=True)

    # Practice weak section again still works after a custom plan: a fixed 5-question round.
    btn(page, "ai_weak").click()
    wait_question(page, 1)
    assert "Question 1 / 5" in hud_text(page), hud_text(page)
    no_errors(console_errors)


def fits(page: Page, where: str, w: int) -> None:
    """The layout checks of test_responsive: 40px touch targets only below 1024 px, as everywhere else."""
    if w < DRAWER_BELOW:
        assert_fits(page, where)
    else:
        assert_no_sideways_scroll(page)
        problems = layout_problems(page, where, tap=False)
        assert not problems, "\n".join(problems)


MATRIX = [(390, 844, "light"), (390, 844, "dark"), (768, 1024, "light"), (768, 1024, "dark"),
          (1366, 768, "light"), (1366, 768, "dark"), (1920, 1080, "light"), (1920, 1080, "dark")]


@pytest.mark.parametrize("w,h,theme", MATRIX, ids=[f"{w}-{t}" for w, h, t in MATRIX])
def test_ai_interviewer_fits(page: Page, app_server: str, shots: Path, console_errors: List[str],
                             w: int, h: int, theme: str) -> None:
    page.set_viewport_size({"width": w, "height": h})
    page.emulate_media(color_scheme=theme)
    open_page(page, app_server)
    fits(page, f"ai_interviewer setup {w} {theme}", w)
    page.screenshot(path=str(shots / f"ai_interviewer_{w}_{theme}_setup.png"), full_page=True)

    configure(page)
    start(page)
    fits(page, f"ai_interviewer live {w} {theme}", w)
    answer(page, MEDIUM)   # holds the level
    wait_question(page, 2)
    assert "Difficulty: Level 1/5" in hud_text(page), hud_text(page)
    page.screenshot(path=str(shots / f"ai_interviewer_{w}_{theme}_live.png"), full_page=True)

    end(page)
    fits(page, f"ai_interviewer report {w} {theme}", w)
    sections, delivery = (page.locator(f".st-key-{k}").bounding_box() for k in ("ai_sections", "ai_delivery"))
    if w < 640:   # phones: full-width cards, one under the other
        assert delivery["y"] >= sections["y"] + sections["height"] - 1, f"report cards not stacked: {sections} {delivery}"
    else:         # side by side, equal height
        assert abs(delivery["y"] - sections["y"]) <= 2 and abs(delivery["height"] - sections["height"]) <= 2, \
            f"report cards not side by side: {sections} {delivery}"
    page.screenshot(path=str(shots / f"ai_interviewer_{w}_{theme}_report.png"), full_page=True)
    no_errors(console_errors)
