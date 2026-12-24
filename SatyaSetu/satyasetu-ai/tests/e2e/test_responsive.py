"""Phone layouts (360x800 and 390x844): nothing scrolls the page sideways or leaves the screen, every touch target
is at least 40px, the sidebar drawer opens from a clear toggle and closes itself after navigating, and the pages
people use most (sign-in, Ask, VaaniSetu with the Live Translator and the Rocket Orb, Image Studio, Usage) fit.

The server and temp database come from conftest.py. Nothing here calls an LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

import pytest
from playwright.sync_api import Page, expect

from test_ui import SIDEBAR, TIMEOUT, assert_model_in_box, assert_no_sideways_scroll, no_errors, open_sign_in, \
    settle, visible

PHONES = [({"width": 360, "height": 800}, "dark"), ({"width": 390, "height": 844}, "light")]
PHONE_IDS = ["360x800-dark", "390x844-light"]
MIN_TAP = 40  # px

# Elements outside the sidebar that stick out of the screen (outermost only; own scroll areas such as tab strips
# and tables are allowed), and touch targets under MIN_TAP px tall. Chart and table toolbars, the small "?" help
# icons, a selectbox's inner chevron (the whole field is the target) and open menus are exempt.
LAYOUT = """(minTap) => {
  const vw = innerWidth;
  const shown = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 &&
    getComputedStyle(e).visibility !== 'hidden'; };
  const inScroller = e => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
    if (['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) return true; } return false; };
  const name = e => (e.innerText || e.getAttribute('aria-label') || e.dataset.testid || e.tagName).trim()
    .replace(/\\s+/g, ' ').slice(0, 40);
  const all = [...document.querySelectorAll('body *')].filter(e => !e.closest('[data-testid=stSidebar]') && shown(e));
  const off = all.filter(e => !inScroller(e) && !e.closest('[data-testid=stToast]') && (() => {
    const r = e.getBoundingClientRect(); return r.right > vw + 1 || r.left < -1; })());
  const offscreen = off.filter(e => !off.includes(e.parentElement)).map(e => {
    const r = e.getBoundingClientRect(); return `${name(e)} [${Math.round(r.left)}..${Math.round(r.right)}]`; });
  const exempt = e => e.matches('[data-testid=stBaseButton-elementToolbar], [aria-label^="Help for"], ' +
    '[data-testid=stSelectbox] button') || !!e.closest('[data-testid=stPopoverBody], [data-baseweb=popover]');
  const target = e => e.matches('input[type=checkbox]') ? (e.closest('label') || e) : e;
  const small = all.filter(e => e.matches('button, [role=tab], [role=radio], a[data-testid*=PageLink], ' +
      'input[type=checkbox]') && !exempt(e))
    .map(e => [e, target(e).getBoundingClientRect().height]).filter(([, h]) => h > 4 && h < minTap)
    .map(([e, h]) => `${name(e)}: ${Math.round(h)}px`);
  return {offscreen, small: [...new Set(small)]};
}"""


def assert_fits(page: Page, where: str) -> None:
    """No sideways page scroll, nothing off the screen, every touch target at least MIN_TAP px."""
    assert_no_sideways_scroll(page)
    found = page.evaluate(LAYOUT, MIN_TAP)
    assert not found["offscreen"], f"{where}: elements leave the screen: {found['offscreen']}"
    assert not found["small"], f"{where}: touch targets under {MIN_TAP}px: {found['small']}"


# How far the drawer reaches into the screen (0 when closed: it slides out to the left).
DRAWER_RIGHT = ("() => { const s = document.querySelector(\"[data-testid='stSidebar']\");"
                " return s ? Math.max(0, s.getBoundingClientRect().right) : 0; }")


def drawer_open(page: Page) -> bool:
    return page.evaluate(DRAWER_RIGHT) > 50


def open_drawer(page: Page) -> None:
    toggle = page.get_by_test_id("stExpandSidebarButton")
    expect(toggle).to_be_visible()
    box = toggle.bounding_box()
    assert box and box["width"] >= MIN_TAP and box["height"] >= MIN_TAP, f"drawer toggle is too small: {box}"
    toggle.click()
    page.wait_for_function(f"({DRAWER_RIGHT})() > 200", timeout=5_000)
    page.wait_for_timeout(300)  # slide-in


def expect_drawer_closed(page: Page, after: str) -> None:
    try:
        page.wait_for_function(f"({DRAWER_RIGHT})() <= 1", timeout=5_000)
    except Exception:
        raise AssertionError(f"the drawer still covers the page after {after} "
                             f"(reaches {page.evaluate(DRAWER_RIGHT)}px in)") from None
    expect(page.get_by_test_id("stExpandSidebarButton")).to_be_visible()


def phone_go_to(page: Page, url_path: str) -> None:
    """Open the drawer, follow a page link and check the drawer closed itself and left the page uncovered."""
    open_drawer(page)
    link = page.locator(f"{SIDEBAR} a[data-testid='stPageLink-NavLink'][href='{url_path}']").first
    if not link.is_visible():
        page.locator(SIDEBAR).locator("[data-testid='stExpander'] summary").filter(has_text="More").click()
    expect(link).to_be_visible()
    link.click()
    page.wait_for_url(re.compile(rf"/{url_path}(\?|$)"), timeout=TIMEOUT)
    settle(page)
    expect_drawer_closed(page, f"opening {url_path}")


def phone_sign_in(page: Page, base_url: str, account: Dict[str, str]) -> None:
    open_sign_in(page, base_url)
    page.locator(".st-key-signin_username input").fill(account["username"])
    page.locator(".st-key-signin_password input").fill(account["password"])
    page.locator("[data-testid='stForm']").get_by_role("button", name=re.compile("Sign in")).click()
    expect(page.locator(".st-key-auth_card")).to_have_count(0, timeout=TIMEOUT)
    settle(page)
    assert not drawer_open(page), "the drawer is open over the home page after signing in"


@pytest.mark.parametrize("viewport,theme", PHONES, ids=PHONE_IDS)
def test_phone_pages_fit(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                         console_errors: List[str], viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    w = viewport["width"]
    tag = f"{w}_{theme}"

    # Sign-in: the card uses the whole width (less the page margin).
    open_sign_in(page, app_server)
    card = page.locator(".st-key-auth_card").bounding_box()
    assert card and card["width"] >= w - 48 and card["x"] >= 0, f"sign-in card is not full width: {card}"
    assert_fits(page, "sign-in")
    page.screenshot(path=str(shots / f"phone_signin_{tag}.png"))

    # Ask: the top bar is one row; the pickers sit beside the mic without covering the text.
    phone_sign_in(page, app_server, e2e_account)
    bar = page.locator(".st-key-top_bar")
    expect(bar).to_be_visible()
    tops = bar.evaluate("b => [...b.children].filter(c => c.getBoundingClientRect().width > 0)"
                        ".map(c => Math.round(c.getBoundingClientRect().top + c.getBoundingClientRect().height / 2))")
    assert max(tops) - min(tops) <= 6, f"top bar wraps onto several rows: {tops}"
    assert_model_in_box(page, f"home {tag}", depth=True)
    for sel in ("[data-testid=stChatInputSubmitButton]", "[data-testid=stChatInputMicButton]"):
        expect(visible(page, sel)).to_be_visible()
    assert_fits(page, "Ask")
    page.screenshot(path=str(shots / f"phone_home_{tag}.png"))

    # VaaniSetu: three compact mode cards (one row each) and a Rocket Orb that fits.
    phone_go_to(page, "voice")
    expect(page.locator(".st-key-vaani_hero")).to_contain_text("VaaniSetu", timeout=TIMEOUT)
    cards = page.locator("[class*='st-key-vaani_card_']")
    expect(cards).to_have_count(3)
    for i in range(3):
        box = cards.nth(i).bounding_box()
        assert box and box["height"] <= 90, f"VaaniSetu mode card {i} is not compact on a phone: {box}"
        expect(cards.nth(i).get_by_role("button").filter(visible=True).first).to_be_visible()
    assert_fits(page, "VaaniSetu hub")
    page.screenshot(path=str(shots / f"phone_vaani_{tag}.png"))

    tab = page.get_by_role("tab", name=re.compile("Live Translator"))
    tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")
    settle(page)
    src = page.locator(".st-key-tr_pickers .st-key-tr_src").bounding_box()
    tgt = page.locator(".st-key-tr_pickers .st-key-tr_tgt").bounding_box()
    assert src and tgt and tgt["y"] > src["y"] + src["height"] - 1, f"translator pickers do not stack: {src} {tgt}"
    assert src["width"] >= w * 0.75 and tgt["width"] >= w * 0.75, f"translator pickers are squeezed: {src} {tgt}"
    expect(visible(page, ".st-key-tr_swap button")).to_be_visible()
    assert_fits(page, "Live Translator setup")
    for name, lang in (("Speak in", "Hindi"), ("AI replies in", "English")):
        page.get_by_role("combobox", name=name).filter(visible=True).first.click()
        page.keyboard.type(lang)
        page.keyboard.press("Enter")
        settle(page)
    page.get_by_role("button", name=re.compile("Start translation")).click()
    settle(page)
    expect(visible(page, ".st-key-tr_end button")).to_be_visible(timeout=TIMEOUT)
    orb = page.locator(".ss-voice").filter(visible=True).locator(".ss-orb")
    box = orb.bounding_box()
    assert box and box["width"] > 100 and box["x"] >= 0 and box["x"] + box["width"] <= w, f"orb does not fit: {box}"
    assert_fits(page, "Live Translator")
    page.screenshot(path=str(shots / f"phone_translator_{tag}.png"))

    # Image Studio: controls stacked, the Generate button reachable.
    phone_go_to(page, "image_studio")
    expect(page.locator("[data-testid='stMain'] h1").first).to_contain_text("Image Studio", timeout=TIMEOUT)
    expect(page.get_by_role("button", name=re.compile("Generate")).filter(visible=True).first).to_be_visible()
    assert_fits(page, "Image Studio")
    page.screenshot(path=str(shots / f"phone_image_studio_{tag}.png"))

    # Usage: the six KPI cards in two columns.
    phone_go_to(page, "usage")
    metrics = page.locator("[data-testid='stMain'] [data-testid='stMetric']")
    expect(metrics).to_have_count(6, timeout=TIMEOUT)
    lefts = {round(metrics.nth(i).bounding_box()["x"]) for i in range(6)}
    assert len(lefts) == 2, f"Usage KPI cards are not in two columns on a phone: x={sorted(lefts)}"
    assert_fits(page, "Usage")
    page.screenshot(path=str(shots / f"phone_usage_{tag}.png"))
    no_errors(console_errors)


def test_phone_drawer_closes_after_picking_a_session(page: Page, app_server: str, e2e_account: Dict[str, str],
                                                     console_errors: List[str]) -> None:
    """Opening a saved session from the drawer closes it too; the expander ("More") keeps it open."""
    page.set_viewport_size(PHONES[1][0])
    phone_sign_in(page, app_server, e2e_account)
    open_drawer(page)
    page.locator(SIDEBAR).locator("[data-testid='stExpander'] summary").filter(has_text="More").click()
    page.wait_for_timeout(400)
    assert drawer_open(page), "opening the More group closed the drawer"
    page.locator(SIDEBAR).get_by_role("button", name="E2E saved question").click()
    settle(page)
    expect_drawer_closed(page, "opening a session")
    expect(page.get_by_text("E2E saved answer.")).to_be_visible()
    assert_fits(page, "session")
    no_errors(console_errors)
