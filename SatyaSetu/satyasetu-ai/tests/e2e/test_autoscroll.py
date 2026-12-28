"""Smart auto-scroll for new turns (ui/glass_theme.py: _TURN_SCROLL), in real Chromium.

Questions are really asked through the UI; every answer comes from the offline fake model (src/e2e_fake.py, on
only for this temp-DB server), so there is no network call and no quota. Checks:
  * Chat (laptop, desktop, tablet, phone; dark and light): opening a long saved session does not scroll; a new
    question is brought just under the header, clear of the sticky ask bar; a short Q&A that fits is fully visible.
  * Scrolling up, then reruns that add no turn (Assistant pill, model menu, theme switch) never pull the page back.
  * VaaniSetu voice chat: each new turn shows its question in the transcript box and the box on screen, with no
    sideways scroll and no console errors.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Dict, List

import pytest
from playwright.sync_api import Page, expect

from test_responsive import expect_drawer_closed, open_drawer, phone_go_to, phone_sign_in
from test_ui import SIDEBAR, drawer_mode, TIMEOUT, assert_no_sideways_scroll, enter_guest, go_to, no_errors, settle, sign_in

VIEWPORTS = {
    "laptop-1366x768-dark": ({"width": 1366, "height": 768}, "dark"),
    "desktop-1440x900-light": ({"width": 1440, "height": 900}, "light"),
    "tablet-820x1180-dark": ({"width": 820, "height": 1180}, "dark"),
    "phone-390x844-light": ({"width": 390, "height": 844}, "light"),
}
HEADER_GAP = 40  # px: the question's top may sit at most this far under the header (the script aims for 12)

# The latest question of a conversation area and the frame around it.
FRAME = """(group) => {
  const marks = [...document.querySelectorAll(`[class*="st-key-ssq_${group}_"], [class*="st-key-ssnew_${group}_"]`)]
    .filter((e) => e.getClientRects().length);
  const q = marks[marks.length - 1];
  const head = document.querySelector('[data-testid="stHeader"]');
  const dock = document.querySelector('[data-testid="stBottom"]');
  const main = document.querySelector('[data-testid="stMain"]');
  const r = q ? q.getBoundingClientRect() : {top: NaN, bottom: NaN};
  return {count: marks.length, text: q ? q.innerText : '', top: r.top, bottom: r.bottom,
          headerBottom: head ? head.getBoundingClientRect().bottom : 0,
          dockTop: dock ? dock.getBoundingClientRect().top : innerHeight, vh: innerHeight,
          scrollTop: main.scrollTop, maxScroll: main.scrollHeight - main.clientHeight};
}"""


def frame(page: Page, group: str = "chat") -> Dict[str, float]:
    return page.evaluate(FRAME, group)


def is_phone(page: Page) -> bool:
    """Phones and tablets: the sidebar is a drawer (test_ui.DRAWER_BELOW)."""
    return drawer_mode(page)


def open_long_session(page: Page, base_url: str, account: Dict[str, str]) -> None:
    if is_phone(page):
        phone_sign_in(page, base_url, account)
        open_drawer(page)
    else:
        sign_in(page, base_url, account)
    page.locator(SIDEBAR).get_by_role("button", name="E2E long session").click()
    settle(page)
    if is_phone(page):
        expect_drawer_closed(page, "opening a session")
    expect(page.get_by_text("E2E long question 1", exact=True)).to_be_attached(timeout=TIMEOUT)


def assistant_on(page: Page) -> None:
    """Assistant mode: answers come straight from the (fake) model, no document search."""
    page.locator(".st-key-ask_controls").get_by_role("radio", name="Assistant").click()
    settle(page)


def ask(page: Page, question: str, reply: str) -> None:
    box = page.locator("[data-testid='stChatInputTextArea']").filter(visible=True).first
    box.fill(question)
    box.press("Enter")
    expect(page.get_by_text(reply, exact=False).first).to_be_attached(timeout=TIMEOUT)
    settle(page)


def wait_until(page: Page, check, what: str, timeout_s: float = 10.0):
    """Poll `check()` (returns (ok, detail)) until ok, then return the detail."""
    deadline, detail = time.time() + timeout_s, None
    while time.time() < deadline:
        ok, detail = check()
        if ok:
            return detail
        page.wait_for_timeout(200)
    raise AssertionError(f"{what}: {detail}")


def framed_under_header(page: Page, question: str) -> Dict[str, float]:
    """The new question sits just under the header, or lower when the page is scrolled to its end (a tall screen
    with less left below the question than one screen): then it is still fully visible above the ask bar."""
    def check():
        f = frame(page)
        at_end = f["scrollTop"] >= f["maxScroll"] - 2
        ok = (question in f["text"] and f["top"] >= f["headerBottom"] - 1 and f["bottom"] < f["dockTop"]
              and (f["top"] <= f["headerBottom"] + HEADER_GAP or at_end))
        return ok, f
    return wait_until(page, check, f"the new question {question!r} was not brought under the header")


# --- Chat ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("viewport,theme", list(VIEWPORTS.values()), ids=list(VIEWPORTS))
def test_new_chat_turn_scrolls_into_view(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                                         console_errors: List[str], viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    open_long_session(page, app_server, e2e_account)
    page.wait_for_timeout(1500)  # well past the script's quiet time
    assert frame(page)["scrollTop"] == 0, "opening a saved session must not scroll (no new turn)"

    assistant_on(page)
    tag = f"{viewport['width']}x{viewport['height']}"
    question = f"E2E scroll check {tag}"
    ask(page, question, f"E2E fake reply to {question}.")
    f = framed_under_header(page, question)
    assert f["scrollTop"] > 0
    page.screenshot(path=str(shots / f"autoscroll_chat_{tag}.png"))

    # A short Q&A that fits on screen: the question and the whole answer are visible, above the ask bar.
    short = f"short E2E {tag}"
    ask(page, short, f"E2E fake reply: a short answer to {short}.")

    def pair_visible():
        f = frame(page)
        answer = page.get_by_text(f"E2E fake reply: a short answer to {short}.").last.bounding_box()
        ok = (short in f["text"] and answer is not None and f["top"] >= f["headerBottom"] - 1
              and answer["y"] + answer["height"] <= f["dockTop"] + 1)
        return ok, {**f, "answer": answer}
    wait_until(page, pair_visible, "the short question and its answer are not both visible above the ask bar")
    page.screenshot(path=str(shots / f"autoscroll_chat_short_{tag}.png"))
    assert_no_sideways_scroll(page)
    no_errors(console_errors)


def test_unrelated_reruns_do_not_scroll_back(page: Page, app_server: str, e2e_account: Dict[str, str],
                                             console_errors: List[str]) -> None:
    open_long_session(page, app_server, e2e_account)
    assistant_on(page)
    question = "E2E rerun check"
    ask(page, question, f"E2E fake reply to {question}.")
    framed = framed_under_header(page, question)
    page.wait_for_timeout(3000)  # framing has finished

    page.mouse.move(700, 350)
    page.mouse.wheel(0, -1500)  # the user scrolls up to read older turns
    page.wait_for_timeout(800)
    up = frame(page)
    assert up["scrollTop"] < framed["scrollTop"] - 300, f"the wheel did not scroll up: {up} vs {framed}"

    # Reruns and UI changes that add no turn.
    controls = page.locator(".st-key-ask_controls")
    controls.get_by_role("radio", name="Assistant").click()  # Assistant off (rerun)
    settle(page)
    controls.get_by_role("radio", name="Assistant").click()  # and on again (rerun)
    settle(page)
    page.locator(".st-key-ask_model button").filter(visible=True).first.click()  # open the model menu
    page.wait_for_timeout(400)
    page.keyboard.press("Escape")
    page.emulate_media(color_scheme="light")  # theme switch (no rerun)
    page.wait_for_timeout(500)
    page.emulate_media(color_scheme="dark")
    page.wait_for_timeout(3000)  # longer than every timer in the script

    after = frame(page)
    assert after["count"] == up["count"], "no turn was added"
    assert abs(after["scrollTop"] - up["scrollTop"]) <= 2, f"the page moved without a new turn: {up} -> {after}"
    no_errors(console_errors)


# --- VaaniSetu ----------------------------------------------------------------------------------------------

TRANSCRIPT = """() => {
  const box = document.querySelector('.st-key-voice_transcript');
  const marks = [...box.querySelectorAll('[class*="st-key-ssq_talk_"], [class*="st-key-ssnew_talk_"]')];
  const q = marks[marks.length - 1];
  const head = document.querySelector('[data-testid="stHeader"]');
  const b = box.getBoundingClientRect(), r = q ? q.getBoundingClientRect() : {top: NaN};
  return {count: marks.length, text: q ? q.innerText : '', qTop: r.top, qBottom: r.bottom, boxTop: b.top,
          boxBottom: b.bottom, headerBottom: head ? head.getBoundingClientRect().bottom : 0, vh: innerHeight,
          boxScroll: box.scrollTop, boxMax: box.scrollHeight - box.clientHeight};
}"""


@pytest.mark.parametrize("viewport", [{"width": 1366, "height": 768}, {"width": 390, "height": 844}],
                         ids=["laptop-1366x768", "phone-390x844"])
def test_vaanisetu_new_turn_scrolls_into_view(page: Page, app_server: str, shots: Path,
                                              console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    enter_guest(page, app_server)
    if drawer_mode(page):
        phone_go_to(page, "voice")
    else:
        go_to(page, "voice")
    page.locator(".st-key-voice_lang button").filter(has_text=re.compile(r"^English")).first.click()
    settle(page)
    page.locator("[class*='st-key-pick_'] button").filter(visible=True).first.click()
    settle(page)
    page.locator(".st-key-voice_start button").click()
    settle(page)
    expect(page.locator(".st-key-voice_transcript")).to_be_visible(timeout=TIMEOUT)

    for n in (1, 2):
        question = f"E2E voice turn {n}"
        typed = page.get_by_placeholder(re.compile("Or type a message to")).filter(visible=True).first
        typed.fill(question)
        typed.press("Enter")
        expect(page.locator(".st-key-voice_transcript").get_by_text(f"E2E fake reply to {question}.")).to_be_attached(
            timeout=TIMEOUT)
        settle(page)

        def in_view():
            # The question at the top of the transcript box (lower only when the box cannot scroll further, e.g.
            # the first question under the greeting), fully inside it, and the box on screen under the header.
            t = page.evaluate(TRANSCRIPT)
            at_end = t["boxScroll"] >= t["boxMax"] - 2
            ok = (question in t["text"] and t["qTop"] >= t["boxTop"] - 1 and t["qBottom"] <= t["boxBottom"]
                  and (t["qTop"] <= t["boxTop"] + 60 or at_end)
                  and t["boxTop"] >= t["headerBottom"] - 1 and t["boxBottom"] <= t["vh"] + 1)
            return ok, t
        wait_until(page, in_view, f"voice turn {n}: the question or the transcript box is not in view")
    page.screenshot(path=str(shots / f"autoscroll_voice_{viewport['width']}.png"))
    assert_no_sideways_scroll(page)
    no_errors(console_errors)
