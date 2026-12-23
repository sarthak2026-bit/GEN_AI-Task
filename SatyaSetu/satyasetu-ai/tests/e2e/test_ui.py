"""Real-browser (Chromium) checks for SatyaSetu AI's sign-in, Guest Mode, sidebar, VaaniSetu, Image Studio
and Usage. These catch what AppTest cannot: stripped inline SVGs, layout overflow, CSS that never applies,
clicks that do nothing and JS console errors.

The server and temp database come from conftest.py. Nothing here calls an LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

import pytest
from playwright.sync_api import Page, expect

DESKTOP = {"width": 1366, "height": 768}
MOBILE = {"width": 390, "height": 844}
SIDEBAR = "[data-testid='stSidebar']"
TIMEOUT = 30_000  # ms: the first page load builds caches


# --- helpers ----------------------------------------------------------------------------------------------

def open_sign_in(page: Page, base_url: str) -> None:
    page.goto(base_url)
    expect(page.locator(".st-key-auth_card")).to_be_visible(timeout=TIMEOUT)
    settle(page)


def settle(page: Page) -> None:
    """Wait until Streamlit has finished the current run (no 'Running...' status) and fonts are in."""
    page.wait_for_function("!document.querySelector('[data-testid=stStatusWidget] [data-testid=stStatusWidgetRunningIcon]')",
                           timeout=TIMEOUT)
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(400)


def horizontal_overflow(page: Page, selector: str = "html") -> Dict[str, int]:
    """scrollWidth vs clientWidth of an element (the page itself by default)."""
    return page.locator(selector).first.evaluate("e => ({scroll: e.scrollWidth, client: e.clientWidth})")


def assert_no_sideways_scroll(page: Page) -> None:
    for sel in ("html", "body"):
        box = horizontal_overflow(page, sel)
        assert box["scroll"] <= box["client"], f"{sel} scrolls sideways: {box}"


def enter_guest(page: Page, base_url: str) -> None:
    open_sign_in(page, base_url)
    page.locator(".st-key-guest_go").get_by_role("button", name=re.compile("Continue as Guest")).filter(
        visible=True).first.click()
    expect(page.locator(".st-key-auth_card")).to_have_count(0, timeout=TIMEOUT)
    if (page.viewport_size or DESKTOP)["width"] >= 768:  # on phones the sidebar is a closed drawer
        expect(page.locator(SIDEBAR)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def sign_in(page: Page, base_url: str, account: Dict[str, str]) -> None:
    open_sign_in(page, base_url)
    page.locator(".st-key-signin_username input").fill(account["username"])
    page.locator(".st-key-signin_password input").fill(account["password"])
    page.locator("[data-testid='stForm']").get_by_role("button", name=re.compile("Sign in")).click()
    expect(page.locator(SIDEBAR)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def go_to(page: Page, url_path: str) -> None:
    """Navigate with the sidebar's page links (a fresh page load would start a new, signed-out session).
    Links like Usage sit in the collapsed "More" expander, which is opened first when needed."""
    link = page.locator(f"{SIDEBAR} a[data-testid='stPageLink-NavLink'][href='{url_path}']").first
    if not link.is_visible():
        page.locator(SIDEBAR).locator("[data-testid='stExpander'] summary").filter(has_text="More").click()
    expect(link).to_be_visible()
    link.click()
    page.wait_for_url(re.compile(rf"/{url_path}(\?|$)"), timeout=TIMEOUT)
    settle(page)


def open_account_menu(page: Page) -> None:
    page.locator(".st-key-user_card [data-testid='stPopover'] button").filter(visible=True).first.click()


def no_errors(errors: List[str]) -> None:
    assert not errors, "JS console errors:\n" + "\n".join(errors)


# --- sign-in screen -------------------------------------------------------------------------------------

@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["desktop-1366x768", "mobile-390x844"])
def test_sign_in_card(page: Page, app_server: str, shots: Path, console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    open_sign_in(page, app_server)
    card = page.locator(".st-key-auth_card")

    expect(card.locator(".st-key-guest_go").get_by_role("button", name=re.compile("Continue as Guest"))).to_be_visible()
    expect(card.get_by_role("tab", name=re.compile("Sign in"))).to_be_visible()
    expect(card.get_by_role("tab", name=re.compile("Create account"))).to_be_visible()
    expect(card.locator(".st-key-auth_brand")).to_contain_text("SatyaSetu AI")

    logo = card.locator(".st-key-auth_brand img").first
    expect(logo).to_be_visible()
    assert logo.evaluate("img => img.complete && img.naturalWidth > 0"), "brand logo did not load"

    box = card.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= viewport["width"] + 1, f"card leaves the viewport: {box}"
    assert_no_sideways_scroll(page)
    expect(page.locator(SIDEBAR)).to_be_hidden()
    page.screenshot(path=str(shots / f"sign_in_{viewport['width']}x{viewport['height']}.png"), full_page=True)
    no_errors(console_errors)


# --- Guest Mode -----------------------------------------------------------------------------------------

def test_guest_one_click_and_exit_hides_sidebar(page: Page, app_server: str, shots: Path,
                                                console_errors: List[str]) -> None:
    enter_guest(page, app_server)  # one click on "Continue as Guest"
    expect(page.locator(".st-key-auth_card")).to_have_count(0)
    page.screenshot(path=str(shots / "guest_home.png"))

    open_account_menu(page)
    exit_btn = page.locator(".st-key-guest_exit button").filter(visible=True).first
    expect(exit_btn).to_be_visible()
    exit_btn.click()

    expect(page.locator(".st-key-guest_go")).to_be_visible(timeout=TIMEOUT)
    settle(page)
    expect(page.locator(SIDEBAR)).to_be_hidden()
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "guest_exited.png"))
    no_errors(console_errors)


# --- sidebar --------------------------------------------------------------------------------------------

def test_locked_sidebar_stays_open_without_sideways_scroll(page: Page, app_server: str,
                                                           console_errors: List[str]) -> None:
    enter_guest(page, app_server)
    sidebar = page.locator(SIDEBAR)
    expect(sidebar).to_be_visible()
    box = sidebar.bounding_box()
    assert box and box["width"] >= 200, f"sidebar is not open: {box}"
    # "locked": no collapse control, so it can't be closed by accident.
    expect(page.locator("[data-testid='stSidebarCollapseButton']").filter(visible=True)).to_have_count(0)
    expect(page.locator("[data-testid='stSidebarResizeHandle']")).to_have_count(1)
    # The Discover page was removed: no link to it anywhere in the sidebar (the "More" group included).
    expect(sidebar.locator("a[href='discover']")).to_have_count(0)
    expect(sidebar.get_by_text("Discover", exact=True)).to_have_count(0)

    content = horizontal_overflow(page, "[data-testid='stSidebarContent']")  # the sidebar's own scroller
    assert content["scroll"] <= content["client"], f"sidebar content scrolls sideways: {content}"
    assert not sidebar_scrollbars(page), f"horizontal scrollbar in the sidebar: {sidebar_scrollbars(page)}"
    assert_no_sideways_scroll(page)

    go_to(page, "image_studio")  # still open after navigating
    expect(sidebar).to_be_visible()
    assert sidebar.bounding_box()["width"] >= 200
    assert not sidebar_scrollbars(page)
    no_errors(console_errors)


def sidebar_scrollbars(page: Page) -> List[Dict[str, object]]:
    """Elements in the sidebar that can scroll sideways (overflow-x auto/scroll) and do. Elements with
    overflow-x visible never show a scrollbar: the resize handle's hover hint overflows that way on purpose."""
    return page.locator(SIDEBAR).evaluate("""sb => [sb, ...sb.querySelectorAll('*')]
        .filter(e => ['auto', 'scroll'].includes(getComputedStyle(e).overflowX) && e.scrollWidth > e.clientWidth + 1)
        .map(e => ({testid: e.dataset.testid || e.tagName, scroll: e.scrollWidth, client: e.clientWidth}))""")


# --- VaaniSetu ------------------------------------------------------------------------------------------

def test_vaanisetu_silent_hub_translator_and_rocket_orb(page: Page, app_server: str, shots: Path,
                                                        console_errors: List[str]) -> None:
    enter_guest(page, app_server)
    go_to(page, "voice")
    expect(page.locator(".st-key-vaani_hero")).to_contain_text("VaaniSetu", timeout=TIMEOUT)
    assert page.get_by_text("Add a free `GROQ_API_KEY`").count() == 0, "VaaniSetu needs GROQ_API_KEY in .env"

    expect(page.locator("[class*='st-key-vaani_card_']")).to_have_count(3)
    for mode in ("chat", "practice", "translate"):
        expect(page.locator(f".st-key-vaani_card_{mode}")).to_be_visible()
    guide = page.locator(".st-key-vaani_guide")
    expect(guide).to_contain_text("Pick a mode")
    expect(guide).to_contain_text("Click Start")

    # Silent on open: no audio element is playing, nothing set to autoplay.
    page.wait_for_timeout(1500)
    playing = page.evaluate("[...document.querySelectorAll('audio,video')].filter(m => !m.paused).length")
    autoplay = page.locator("audio[autoplay], video[autoplay]").count()
    assert playing == 0 and autoplay == 0, f"VaaniSetu made sound on open (playing={playing}, autoplay={autoplay})"

    tab = page.get_by_role("tab", name=re.compile("Live Translator"))
    tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")
    settle(page)
    expect(page.locator(".st-key-vaani_open_translate button")).to_contain_text("Selected")

    orb = page.locator(".ss-voice").filter(visible=True)
    expect(orb).to_have_count(1)
    expect(orb).to_have_attribute("aria-label", re.compile("Voice assistant status"))
    size = orb.locator(".ss-orb").bounding_box()
    assert size and size["width"] > 100 and size["height"] > 100, f"orb has no size: {size}"
    # The rocket is a CSS data-URI background: st.html strips inline <svg>, so none may be left in the markup.
    rocket = orb.locator(".ss-body")
    expect(rocket).to_be_visible()
    background = rocket.evaluate("e => getComputedStyle(e).backgroundImage")
    assert "data:image/svg+xml" in background, f"rocket art missing: {background[:80]}"
    assert orb.locator("svg").count() == 0, "inline <svg> found inside the orb (it would be stripped)"
    assert_no_sideways_scroll(page)

    page.wait_for_timeout(800)
    assert page.evaluate("[...document.querySelectorAll('audio,video')].filter(m => !m.paused).length") == 0
    page.screenshot(path=str(shots / "vaanisetu_translator.png"), full_page=True)
    no_errors(console_errors)


# --- Ask box: model picker inside it, Assistant tools behind an arrow -----------------------------------

ASK_GEOMETRY = """() => {
  const vis = s => [...document.querySelectorAll(s)].find(e => e.getBoundingClientRect().width > 0);
  const box = e => e && e.getBoundingClientRect();
  const model = box(vis('.st-key-ask_model button')), mic = box(vis('[data-testid=stChatInputMicButton]'));
  const input = box(vis('.st-key-ask_box [data-testid=stChatInput]'));
  const ta = vis('.st-key-ask_wrap [data-testid=stChatInputTextArea]'), text = box(ta);
  const textRight = text.right - parseFloat(getComputedStyle(ta).paddingRight);
  return {
    inside: model.left >= input.left && model.right <= input.right && model.top >= input.top && model.bottom <= input.bottom,
    gapToMic: mic.left - model.right,
    centerDelta: Math.abs((model.top + model.bottom) / 2 - (mic.top + mic.bottom) / 2),
    overlapsText: textRight > model.left && text.bottom > model.top && text.top < model.bottom,
  };
}"""


def assert_model_in_box(page: Page, state: str) -> None:
    g = page.evaluate(ASK_GEOMETRY)
    assert g["inside"], f"{state}: model picker is not inside the ask box: {g}"
    assert 0 <= g["gapToMic"] <= 16, f"{state}: model picker is not next to the mic: {g}"
    assert g["centerDelta"] <= 6, f"{state}: model picker is not level with the mic: {g}"
    assert not g["overlapsText"], f"{state}: model picker covers the typed text: {g}"


def visible(page: Page, selector: str):
    return page.locator(selector).filter(visible=True).first


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["desktop", "mobile"])
def test_model_picker_inside_ask_box(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                     viewport) -> None:
    page.set_viewport_size(viewport)
    enter_guest(page, app_server)
    model = visible(page, ".st-key-ask_model button")
    expect(model).to_contain_text("Auto")
    # Gone from the row under the box.
    expect(page.locator(".st-key-home_controls [data-testid='stSelectbox']").filter(has_text="Auto")).to_have_count(0)
    assert_model_in_box(page, "empty")

    box = page.locator("[data-testid='stChatInputTextArea']")
    box.fill("hello there")
    assert_model_in_box(page, "typed")
    box.fill("line one\nline two\nline three\nline four")  # mic and send move to a row under the text
    assert_model_in_box(page, "multi-line")
    box.fill("")

    model.click()
    menu = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
    expect(menu.get_by_text("Strongest reasoning (Groq)")).to_be_visible()
    menu.get_by_text("GPT-OSS 20B", exact=True).click()
    settle(page)
    page.keyboard.press("Escape")
    expect(visible(page, ".st-key-ask_model button")).to_contain_text("GPT-OSS")
    assert_model_in_box(page, "after picking a model")
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"ask_box_model_{viewport['width']}.png"))
    no_errors(console_errors)


def test_assistant_tools_behind_arrow(page: Page, app_server: str, shots: Path, console_errors: List[str]) -> None:
    enter_guest(page, app_server)
    controls = page.locator(".st-key-home_controls")
    expect(page.locator(".st-key-assistant_tools")).to_have_count(0)  # Search mode: no arrow
    controls.get_by_role("radio", name="Assistant").click()
    settle(page)
    # No more loose Web search / Knowledge base pills in the row: just the arrow next to Assistant.
    expect(controls.get_by_role("button", name=re.compile("Web search|Knowledge base"))).to_have_count(0)
    arrow = visible(page, ".st-key-assistant_tools button")
    expect(arrow).to_contain_text("expand_more")
    assistant_pill = controls.get_by_role("radio", name="Assistant").bounding_box()
    arrow_box = arrow.bounding_box()
    assert 0 <= arrow_box["x"] - (assistant_pill["x"] + assistant_pill["width"]) <= 12, "arrow is not beside Assistant"

    arrow.click()
    menu = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
    expect(menu.locator("[data-testid='stCaptionContainer']").filter(has_text="Assistant tools")).to_be_visible()
    for name in ("Web search", "Knowledge base"):
        expect(menu.get_by_role("button", name=re.compile(name))).to_be_visible()
    page.screenshot(path=str(shots / "assistant_tools_open.png"))

    # Turn both tools off: the arrow then shows only the chevron (plain chat); turn web search back on.
    for name in ("Web search", "Knowledge base"):
        tool = menu.get_by_role("button", name=re.compile(name))
        if tool.get_attribute("aria-pressed") == "true" or "Active" in (tool.get_attribute("data-testid") or ""):
            tool.click()
            settle(page)
    page.keyboard.press("Escape")
    expect(visible(page, ".st-key-assistant_tools button")).not_to_contain_text("travel_explore")
    expect(visible(page, ".st-key-assistant_tools button")).not_to_contain_text("database")
    visible(page, ".st-key-assistant_tools button").click()
    menu.get_by_role("button", name=re.compile("Web search")).click()
    settle(page)
    page.keyboard.press("Escape")
    expect(visible(page, ".st-key-assistant_tools button")).to_contain_text("travel_explore")
    no_errors(console_errors)


def test_ask_bar_in_a_session(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                              console_errors: List[str]) -> None:
    """The pinned ask bar inside a saved session (seeded, so no LLM call) keeps the same layout."""
    sign_in(page, app_server, e2e_account)
    page.locator(SIDEBAR).get_by_role("button", name="E2E saved question").click()
    settle(page)
    expect(page.get_by_text("E2E saved answer.")).to_be_visible()
    expect(visible(page, ".st-key-ask_model button")).to_contain_text("Auto")
    assert_model_in_box(page, "session")
    controls = page.locator(".st-key-ask_controls")
    expect(controls.locator("[data-testid='stSelectbox']").filter(has_text="Auto")).to_have_count(0)
    controls.get_by_role("radio", name="Assistant").click()
    settle(page)
    expect(visible(page, ".st-key-assistant_tools button")).to_be_visible()
    page.screenshot(path=str(shots / "ask_bar_session.png"))
    no_errors(console_errors)


# --- Image Studio and Usage -----------------------------------------------------------------------------

def test_image_studio_renders(page: Page, app_server: str, shots: Path, console_errors: List[str]) -> None:
    enter_guest(page, app_server)
    go_to(page, "image_studio")
    expect(page.locator("[data-testid='stMain'] h1").first).to_contain_text("Image Studio", timeout=TIMEOUT)
    expect(page.locator("[data-testid='stException']")).to_have_count(0)
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "image_studio.png"), full_page=True)
    no_errors(console_errors)


def test_usage_shows_fallbacks_kpi_and_routing_column(page: Page, app_server: str, shots: Path,
                                                      e2e_account: Dict[str, str],
                                                      console_errors: List[str]) -> None:
    sign_in(page, app_server, e2e_account)  # the seeded account has one usage row with one fallback
    go_to(page, "usage")
    main = page.locator("[data-testid='stMain']")
    expect(main.locator("h1").first).to_contain_text("Usage", timeout=TIMEOUT)

    kpi = main.locator("[data-testid='stMetric']").filter(has_text="Model fallbacks")
    expect(kpi).to_have_count(1)
    expect(kpi.locator("[data-testid='stMetricValue']")).to_have_text("1")

    main.get_by_text("Activity log").click()
    grid = main.locator("[data-testid='stDataFrame']")
    expect(grid).to_be_visible()
    # The grid draws on a canvas; its accessible table (role=columnheader/gridcell) is visually hidden, so
    # match by CSS role rather than get_by_role (which skips hidden elements).
    headers = grid.locator("[role='columnheader']")
    expect(headers.filter(has_text=re.compile(r"^Model routing$"))).to_have_count(1)
    expect(headers.filter(has_text=re.compile(r"^Fallbacks$"))).to_have_count(1)
    expect(grid.locator("[role='gridcell']").filter(has_text="Fallback → gpt-oss-120b")).to_have_count(1)
    expect(main.locator("[data-testid='stException']")).to_have_count(0)
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "usage.png"), full_page=True)
    no_errors(console_errors)
