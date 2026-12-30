"""Real-browser (Chromium) checks for SatyaSetu AI's sign-in, Guest Mode, sidebar, VaaniSetu, Image Studio
and Usage. These catch what AppTest cannot: stripped inline SVGs, layout overflow, CSS that never applies,
clicks that do nothing and JS console errors.

The server and temp database come from conftest.py. Nothing here calls an LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional

import pytest
from playwright.sync_api import Page, expect

DESKTOP = {"width": 1366, "height": 768}
MOBILE = {"width": 390, "height": 844}
SIDEBAR = "[data-testid='stSidebar']"
TIMEOUT = 30_000  # ms: the first page load builds caches
FIRST_RUN_TIMEOUT = 120_000  # ms: the first sign-in of a fresh server builds the sample knowledge base
# Below this width the sidebar is a drawer over the page: Streamlit's own below 768px (toggle stExpandSidebarButton),
# the theme's from 768 to 1023px (toggle ssDrawerToggle, glass_theme.RESPONSIVE_CSS). From 1024px it stays open.
DRAWER_BELOW = 1024
STREAMLIT_DRAWER_BELOW = 768
MIN_TAP = 40  # px


# --- helpers ----------------------------------------------------------------------------------------------

def width_of(page: Page) -> int:
    return (page.viewport_size or DESKTOP)["width"]


def drawer_mode(page: Page) -> bool:
    return width_of(page) < DRAWER_BELOW


# How far the drawer reaches into the screen (0 when closed: it slides out to the left).
DRAWER_RIGHT = ("() => { const s = document.querySelector(\"[data-testid='stSidebar']\");"
                " return s ? Math.max(0, s.getBoundingClientRect().right) : 0; }")


def drawer_toggle(page: Page):
    test_id = "stExpandSidebarButton" if width_of(page) < STREAMLIT_DRAWER_BELOW else "ssDrawerToggle"
    return page.get_by_test_id(test_id)


def drawer_open(page: Page) -> bool:
    return page.evaluate(DRAWER_RIGHT) > 50


def open_drawer(page: Page) -> None:
    toggle = drawer_toggle(page)
    expect(toggle).to_be_visible()
    box = toggle.bounding_box()
    assert box and box["width"] >= MIN_TAP and box["height"] >= MIN_TAP, f"drawer toggle is too small: {box}"
    toggle.click()
    page.wait_for_function(f"({DRAWER_RIGHT})() > 200", timeout=5_000)
    page.wait_for_timeout(350)  # slide-in


def expect_drawer_closed(page: Page, after: str) -> None:
    try:
        page.wait_for_function(f"({DRAWER_RIGHT})() <= 1", timeout=5_000)
    except Exception:
        raise AssertionError(f"the drawer still covers the page after {after} "
                             f"(reaches {page.evaluate(DRAWER_RIGHT)}px in)") from None
    expect(drawer_toggle(page)).to_be_visible()


def drawer_go_to(page: Page, url_path: str) -> None:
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


def open_sign_in(page: Page, base_url: str) -> None:
    """A fresh visitor's sign-in screen. An email/password sign-in now keeps the browser signed in (the ss_session
    cookie, tests/e2e/test_auth_otp.py checks it), so that cookie is dropped first: tests that switch accounts this
    way act like a different browser."""
    page.context.clear_cookies(name="ss_session")
    page.goto(base_url)
    expect(page.locator(".st-key-auth_card")).to_be_visible(timeout=TIMEOUT)
    settle(page)


def settle(page: Page) -> None:
    """Wait until Streamlit has finished the current run and fonts are in. A run marks the previous run's elements
    stale (data-stale="true") until it ends; the 'Running...' status widget is not shown with toolbarMode="minimal"."""
    page.wait_for_function("!document.querySelector('[data-stale=\"true\"], "
                           "[data-testid=stStatusWidget] [data-testid=stStatusWidgetRunningIcon]')",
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
    expect(page.locator(".st-key-auth_card")).to_have_count(0, timeout=FIRST_RUN_TIMEOUT)
    if not drawer_mode(page):  # on phones and tablets the sidebar is a closed drawer
        expect(page.locator(SIDEBAR)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def sign_in(page: Page, base_url: str, account: Dict[str, str]) -> None:
    open_sign_in(page, base_url)
    # The seeded accounts were made with a username (accounts.create_user): the "Email ID" field still takes one.
    page.locator(".st-key-signin_email input").fill(account["username"])
    page.locator(".st-key-signin_password input").fill(account["password"])
    page.locator("[data-testid='stForm']").get_by_role("button", name=re.compile("Sign in")).click()
    expect(page.locator(".st-key-auth_card")).to_have_count(0, timeout=FIRST_RUN_TIMEOUT)
    if not drawer_mode(page):
        expect(page.locator(SIDEBAR)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def go_to(page: Page, url_path: str) -> None:
    """Navigate with the sidebar's page links (a fresh page load would start a new, signed-out session).
    Links like Usage sit in the collapsed "More" expander, which is opened first when needed. On phones and
    tablets the sidebar is a drawer: it is opened first, and must close itself after the link."""
    if drawer_mode(page):
        drawer_go_to(page, url_path)
        return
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
  const depth = box(vis('.st-key-ask_depth button'));  // Search only
  const input = box(vis('.st-key-ask_box [data-testid=stChatInput]'));
  const ta = vis('.st-key-ask_wrap [data-testid=stChatInputTextArea]'), text = box(ta);
  const textRight = text.right - parseFloat(getComputedStyle(ta).paddingRight);
  const inside = b => b.left >= input.left && b.right <= input.right && b.top >= input.top && b.bottom <= input.bottom;
  const mid = b => (b.top + b.bottom) / 2;
  const first = depth || model;  // leftmost picker
  return {
    inside: inside(model) && (!depth || inside(depth)),
    gapToMic: mic.left - model.right,
    centerDelta: Math.abs(mid(model) - mid(mic)),
    depth: !!depth,
    depthGap: depth ? model.left - depth.right : null,
    depthCenterDelta: depth ? Math.abs(mid(depth) - mid(model)) : null,
    overlapsText: textRight > first.left && text.bottom > first.top && text.top < first.bottom,
  };
}"""


def assert_model_in_box(page: Page, state: str, depth: Optional[bool] = None) -> None:
    """Model picker beside the mic; the depth picker (if shown) just left of it; neither covers typed text."""
    g = page.evaluate(ASK_GEOMETRY)
    assert g["inside"], f"{state}: pickers are not inside the ask box: {g}"
    assert 0 <= g["gapToMic"] <= 16, f"{state}: model picker is not next to the mic: {g}"
    assert g["centerDelta"] <= 6, f"{state}: model picker is not level with the mic: {g}"
    if depth is not None:
        assert g["depth"] == depth, f"{state}: depth picker shown={g['depth']}, expected {depth}"
    if g["depth"]:
        assert 0 <= g["depthGap"] <= 8, f"{state}: depth picker is not just left of the model picker: {g}"
        assert g["depthCenterDelta"] <= 2, f"{state}: depth picker is not level with the model picker: {g}"
    assert not g["overlapsText"], f"{state}: a picker covers the typed text: {g}"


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
    assert_model_in_box(page, "empty", depth=True)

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


# The theme's font (Geist, 14px base) is not always what people get: Streamlit Community Cloud has shown the app
# with Streamlit's default "Source Sans" at a 16px base, which grows the mic and send buttons (they are sized in
# rem) and once pushed the "Auto" picker 5px over the mic. Same checks with those fonts and a larger base.
FONT_OVERRIDE = """html {{ font-size: {px}px !important; }}
html, body, .stApp, .stApp p, .stApp button, .stApp textarea, .stApp input {{
  font-family: "Source Sans", sans-serif !important; }}"""


@pytest.mark.parametrize("base_px", [16, 18], ids=["source-sans-16", "source-sans-18"])
@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["desktop", "mobile"])
def test_pickers_clear_of_mic_with_other_fonts(page: Page, app_server: str, shots: Path,
                                               console_errors: List[str], viewport, base_px) -> None:
    page.set_viewport_size(viewport)
    enter_guest(page, app_server)
    page.add_style_tag(content=FONT_OVERRIDE.format(px=base_px))
    page.wait_for_timeout(600)
    assert page.evaluate("getComputedStyle(document.documentElement).fontSize") == f"{base_px}px"
    assert_model_in_box(page, f"empty, {base_px}px", depth=True)
    box = page.locator("[data-testid='stChatInputTextArea']")
    box.fill("hello there")
    assert_model_in_box(page, f"typed, {base_px}px")
    box.fill("line one\nline two\nline three\nline four")
    assert_model_in_box(page, f"multi-line, {base_px}px")
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"ask_box_font{base_px}_{viewport['width']}.png"))
    no_errors(console_errors)


# Streamlit Community Cloud fills the header ("Fork", GitHub link, menu) on a solid background and pads the page by
# the header's height. The home top bar once sat under it in the dark theme (pinned with position: fixed), and a
# first fix then left a double gap there. "empty": the header as it is locally (no buttons, 1rem page padding),
# painted solid; "cloud": a toolbar button added and the page padded as Cloud does.
SOLID_HEADER = 'header[data-testid="stHeader"] { background: rgb(128, 0, 128) !important; }'
CLOUD_PADDING = '[data-testid="stMainBlockContainer"] { padding-top: 4.75rem !important; }'
ADD_TOOLBAR_BUTTON = """() => { const b = document.createElement('button'); b.dataset.testid = 'stToolbarActionButton';
  b.textContent = 'Fork'; document.querySelector('header[data-testid=stHeader]').appendChild(b); }"""
TOP_BAR_HITS = """() => {
  const header = document.querySelector('header[data-testid=stHeader]').getBoundingClientRect();
  const parts = [['status pill', '.st-key-top_bar .status-pill'], ['bell', '.st-key-top_bell button'],
                 ['help', '.st-key-top_help button'], ['share', '.st-key-top_share button']];
  return parts.map(([name, sel]) => {
    const el = [...document.querySelectorAll(sel)].find(e => e.getBoundingClientRect().width > 0);
    if (!el) return {name, missing: true};
    const r = el.getBoundingClientRect(), hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    return {name, top: Math.round(r.top), headerBottom: Math.round(header.bottom), onTop: !!hit && el.contains(hit)};
  });
}"""


@pytest.mark.parametrize("viewport,theme,header", [(DESKTOP, "dark", "empty"), (DESKTOP, "light", "empty"),
                                                   (DESKTOP, "dark", "cloud"), (DESKTOP, "light", "cloud"),
                                                   (MOBILE, "dark", "cloud")],
                         ids=["desktop-dark-empty", "desktop-light-empty", "desktop-dark-cloud", "desktop-light-cloud",
                              "mobile-dark-cloud"])
def test_top_bar_below_a_solid_header(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                      viewport, theme, header) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    enter_guest(page, app_server)
    page.add_style_tag(content=SOLID_HEADER)
    if header == "cloud":
        page.add_style_tag(content=CLOUD_PADDING)
        page.evaluate(ADD_TOOLBAR_BUTTON)
    page.wait_for_timeout(400)
    where = f"{theme}, {header} header"
    for part in page.evaluate(TOP_BAR_HITS):
        assert not part.get("missing"), f"{where}: top bar {part['name']} is missing"
        gap = part["top"] - part["headerBottom"]
        assert gap >= 0, f"{where}: top bar {part['name']} starts under the header: {part}"
        assert gap <= 24, f"{where}: empty space between the header and the top bar {part['name']}: {part}"
        assert part["onTop"], f"{where}: top bar {part['name']} is covered by another element: {part}"
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"top_bar_{header}_header_{viewport['width']}_{theme}.png"))
    no_errors(console_errors)


def test_no_search_button_assistant_toggles(page: Page, app_server: str, shots: Path,
                                            console_errors: List[str]) -> None:
    """The Search pill is gone; verified Search is the default and Assistant is an on/off pill."""
    enter_guest(page, app_server)
    controls = page.locator(".st-key-home_controls")
    expect(controls.get_by_role("radio", name="Search")).to_have_count(0)
    expect(controls.get_by_text("Search", exact=True)).to_have_count(0)
    assistant = controls.get_by_role("radio", name="Assistant")
    expect(assistant).to_have_attribute("aria-checked", "false")
    depth = page.locator(".st-key-ask_depth button").filter(visible=True)
    expect(depth).to_have_count(1)  # search depth = Search mode
    expect(visible(page, "[data-testid='stChatInputTextArea']")).to_have_attribute(
        "placeholder", re.compile("Ask anything"))

    assistant.click()
    settle(page)
    expect(assistant).to_have_attribute("aria-checked", "true")
    expect(depth).to_have_count(0)
    assert_model_in_box(page, "assistant on", depth=False)
    expect(visible(page, "[data-testid='stChatInputTextArea']")).to_have_attribute(
        "placeholder", re.compile("Message the Assistant"))
    page.screenshot(path=str(shots / "assistant_on.png"))

    assistant.click()  # click again: back to verified Search
    settle(page)
    expect(assistant).to_have_attribute("aria-checked", "false")
    expect(depth).to_have_count(1)
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "assistant_off.png"))
    no_errors(console_errors)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["desktop", "mobile"])
def test_depth_picker_inside_ask_box(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                     viewport) -> None:
    """Search depth sits in the ask box left of the model picker ("Quick ⌄  Auto ⌄"), not in the row under it;
    its arrow opens Quick / Pro Search / Deep Research, and the choice survives turning Assistant on and off."""
    page.set_viewport_size(viewport)
    enter_guest(page, app_server)
    controls = page.locator(".st-key-home_controls")
    expect(controls.get_by_role("combobox", name="Depth")).to_have_count(0)  # gone from the row
    depth = visible(page, ".st-key-ask_depth button")
    expect(depth).to_contain_text("Quick")
    expect(depth).to_contain_text("expand_more")  # same label + chevron format as the model picker
    assert_model_in_box(page, "empty", depth=True)
    box = page.locator("[data-testid='stChatInputTextArea']")
    box.fill("line one\nline two\nline three\nline four")
    assert_model_in_box(page, "multi-line", depth=True)
    box.fill("")

    depth.click()
    menu = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
    expect(menu.locator("[data-testid='stCaptionContainer']").filter(has_text="Search depth")).to_be_visible()
    for name in ("Quick", "Pro Search", "Deep Research"):
        expect(menu.get_by_text(name, exact=True)).to_be_visible()
    expect(menu.get_by_text("Plans 2-3 focused searches and merges the evidence.")).to_be_visible()
    m = menu.bounding_box()
    assert m["width"] <= 420, f"the menu should be compact like the model menu: {m}"
    page.screenshot(path=str(shots / f"ask_depth_open_{viewport['width']}.png"))
    menu.get_by_text("Deep Research", exact=True).click()
    settle(page)
    page.keyboard.press("Escape")
    expect(visible(page, ".st-key-ask_depth button")).to_contain_text("Deep")
    assert_model_in_box(page, "after picking Deep", depth=True)

    assistant = controls.get_by_role("radio", name="Assistant")
    assistant.click()
    settle(page)
    expect(page.locator(".st-key-ask_depth button").filter(visible=True)).to_have_count(0)
    assistant.click()
    settle(page)
    expect(visible(page, ".st-key-ask_depth button")).to_contain_text("Deep")  # kept while hidden
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"ask_depth_{viewport['width']}.png"))
    no_errors(console_errors)


THEME_PROBE = """() => {
  const vis = s => [...document.querySelectorAll(s)].find(e => e.getBoundingClientRect().width > 0);
  const lum = c => { const [r, g, b] = c.match(/[\\d.]+/g).map(Number); return (0.299 * r + 0.587 * g + 0.114 * b) / 255; };
  const logo = vis('[data-testid=stSidebarLogo]');
  return {attr: document.documentElement.dataset.ssTheme,
          sidebar: lum(getComputedStyle(vis('[data-testid=stSidebar]')).backgroundColor),
          heading: lum(getComputedStyle(vis('.st-key-home_hero h2')).color),
          assistant: lum(getComputedStyle(vis('.st-key-assistant_box button p')).color),
          logo: getComputedStyle(logo).content};  // full data URI: both SVGs start with the same header
}"""


def assert_theme(page: Page, theme: str) -> dict:
    """Text must contrast with its background: no dark-theme styles left on a light page, or the reverse."""
    page.wait_for_function(f"document.documentElement.dataset.ssTheme === '{theme}'", timeout=5000)
    page.wait_for_timeout(300)
    t = page.evaluate(THEME_PROBE)
    if theme == "light":
        assert t["sidebar"] > 0.8, f"light page with a dark sidebar: {t}"
        assert t["heading"] < 0.35 and t["assistant"] < 0.35, f"light page with light (unreadable) text: {t}"
    else:
        assert t["sidebar"] < 0.25, f"dark page with a light sidebar: {t}"
        assert t["heading"] > 0.8 and t["assistant"] > 0.8, f"dark page with dark (unreadable) text: {t}"
    return t


def test_theme_switch_without_rerun_restyles_everything(page: Page, app_server: str, shots: Path,
                                                         console_errors: List[str]) -> None:
    """Switching the theme while the page is open (Settings -> Appearance, or the OS theme) triggers no rerun, so
    st.context.theme lags behind; the styles must follow the theme the browser shows, both ways, logo included."""
    page.emulate_media(color_scheme="dark")
    enter_guest(page, app_server)
    dark_logo = assert_theme(page, "dark")["logo"]
    hello_y = visible(page, ".st-key-home_hero h4").bounding_box()["y"]

    page.emulate_media(color_scheme="light")  # live switch: no rerun
    light_logo = assert_theme(page, "light")["logo"]
    assert dark_logo.startswith("url(") and dark_logo != light_logo, "the sidebar logo did not change with the theme"
    page.screenshot(path=str(shots / "theme_dark_to_light.png"))

    page.emulate_media(color_scheme="dark")
    assert_theme(page, "dark")
    page.screenshot(path=str(shots / "theme_light_to_dark.png"))
    # The theme watcher adds no visible element: the page does not move.
    assert abs(visible(page, ".st-key-home_hero h4").bounding_box()["y"] - hello_y) <= 1
    no_errors(console_errors)


def open_tools_menu(page: Page):
    """Click the arrow inside the Assistant pill; return its dropdown."""
    visible(page, ".st-key-assistant_tools button").click()
    menu = page.locator("[data-testid='stPopoverBody']").filter(visible=True)
    expect(menu.locator("[data-testid='stCaptionContainer']").filter(has_text="Assistant tools")).to_be_visible()
    return menu


def tool_box(menu, name: str):
    return menu.get_by_role("checkbox", name=re.compile(name))


def test_assistant_tools_arrow_inside_pill(page: Page, app_server: str, shots: Path,
                                           console_errors: List[str]) -> None:
    """The arrow sits inside the Assistant pill (one box) and opens a dropdown under it, like the model menu."""
    enter_guest(page, app_server)
    controls = page.locator(".st-key-home_controls")
    # Nothing opens to the side: no loose Web search / Knowledge base pills in the row.
    expect(controls.get_by_role("button", name=re.compile("Web search|Knowledge base"))).to_have_count(0)
    box = visible(page, ".st-key-assistant_box").bounding_box()
    pill = controls.get_by_role("radio", name="Assistant").bounding_box()
    arrow = visible(page, ".st-key-assistant_tools button")
    expect(arrow).to_contain_text("expand_more")
    a = arrow.bounding_box()
    for part, b in (("Assistant", pill), ("arrow", a)):  # both parts inside the one box
        assert b["x"] >= box["x"] - 1 and b["x"] + b["width"] <= box["x"] + box["width"] + 1, f"{part} leaves the box"
        assert b["y"] >= box["y"] - 1 and b["y"] + b["height"] <= box["y"] + box["height"] + 1, f"{part} leaves the box"
    assert abs(a["x"] - (pill["x"] + pill["width"])) <= 2, "arrow is not joined to the Assistant label"

    # Picking a tool while Assistant is off switches Assistant on (tools belong to it).
    menu = open_tools_menu(page)
    m = menu.bounding_box()
    assert m["y"] >= a["y"] + a["height"] - 2, "the menu should open below the pill"
    assert m["width"] <= 420, f"the menu should be compact like the model menu: {m}"
    for name in ("Web search", "Knowledge base"):
        expect(tool_box(menu, name)).to_have_count(1)
    expect(menu.get_by_text("Searches the web and cites the results")).to_be_visible()
    page.screenshot(path=str(shots / "assistant_tools_open.png"))
    was_on = tool_box(menu, "Web search").is_checked()
    menu.get_by_text("Web search").click()
    settle(page)
    expect(controls.get_by_role("radio", name="Assistant")).to_have_attribute("aria-checked", "true")
    expect(visible(page, "[data-testid='stChatInputTextArea']")).to_have_attribute(
        "placeholder", re.compile("Message the Assistant"))

    # The boxes follow the choice across reruns; the tooltip names what is on.
    page.keyboard.press("Escape")
    menu = open_tools_menu(page)
    expect(tool_box(menu, "Web search")).to_be_checked(checked=not was_on)
    for name in ("Web search", "Knowledge base"):  # turn both off: plain chat
        if tool_box(menu, name).is_checked():
            menu.get_by_text(name).click()
            settle(page)
    page.keyboard.press("Escape")
    menu = open_tools_menu(page)
    expect(tool_box(menu, "Web search")).not_to_be_checked()
    expect(tool_box(menu, "Knowledge base")).not_to_be_checked()
    menu.get_by_text("Knowledge base").click()
    settle(page)
    expect(tool_box(menu, "Knowledge base")).to_be_checked()
    page.keyboard.press("Escape")
    assert_no_sideways_scroll(page)
    no_errors(console_errors)


def test_ask_bar_in_a_session(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                              console_errors: List[str]) -> None:
    """The pinned ask bar inside a saved session (seeded, so no LLM call) keeps the same layout."""
    sign_in(page, app_server, e2e_account)
    page.locator(SIDEBAR).get_by_role("button", name="E2E saved question").click()
    settle(page)
    expect(page.get_by_text("E2E saved answer.")).to_be_visible()
    expect(visible(page, ".st-key-ask_model button")).to_contain_text("Auto")
    assert_model_in_box(page, "session", depth=True)
    controls = page.locator(".st-key-ask_controls")
    expect(controls.locator("[data-testid='stSelectbox']")).to_have_count(0)  # no model or depth selectbox
    controls.get_by_role("radio", name="Assistant").click()
    settle(page)
    expect(visible(page, ".st-key-assistant_tools button")).to_be_visible()
    page.screenshot(path=str(shots / "ask_bar_session.png"))
    no_errors(console_errors)


def test_answer_tier_badges(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                            console_errors: List[str]) -> None:
    """A seeded Search session with one answer per tier (no LLM call): each answer gets its honest badge,
    General AI answers carry no sources or citations, and nothing shows the old "insufficient evidence" wall. The
    last one is a Knowledge Base only miss: "Not in your Knowledge Base", never Verified grounded or Web Search."""
    sign_in(page, app_server, e2e_account)
    page.locator(SIDEBAR).get_by_role("button", name="E2E answer tiers").click()
    settle(page)
    main = page.locator("[data-testid='stMain']")
    expect(main.get_by_text("E2E web down: general answer.")).to_be_visible(timeout=TIMEOUT)

    rows = main.locator("[class*='st-key-trust_']")
    expect(rows).to_have_count(6)
    # (must show, must not show) per answer, in the seeded order
    expected = [
        (["Verified grounded", "Quick", "Knowledge base"], ["General AI", "Not verified"]),
        (["Web Search", "Quick"], ["Verified grounded", "General AI", "Not verified", "Includes web sources"]),
        (["General AI", "Quick"], ["Verified grounded", "Not verified", "Not in your documents", "Knowledge base"]),
        (["General AI", "Not in your documents", "Knowledge base"], ["Verified grounded", "Not verified"]),
        (["General AI", "Web search unavailable"], ["Verified grounded", "Not verified", "Web Search"]),
        (["Not in your Knowledge Base", "Quick"],
         ["Verified grounded", "Web Search", "General AI", "Not verified", "Not in your documents"]),
    ]
    for i, (shown, hidden) in enumerate(expected):
        text = rows.nth(i).inner_text()
        for label in shown:
            assert label in text, f"answer {i + 1}: badge {label!r} missing in {text!r}"
        for label in hidden:
            assert label not in text, f"answer {i + 1}: badge {label!r} must not show in {text!r}"

    # Only the two checked answers have sources; General AI answers and the KB-only miss show none.
    tabs = main.get_by_role("tab")
    expect(tabs.filter(has_text=re.compile(r"Sources · 1$"))).to_have_count(2)
    expect(tabs.filter(has_text=re.compile(r"Sources · 0$"))).to_have_count(4)
    expect(main.get_by_text("I could not find this information in your Knowledge Base.", exact=False)).to_be_visible()
    expect(main.get_by_text("Live web search was unavailable; answering from general AI knowledge")).to_be_visible()
    expect(main.get_by_text("the uploaded documents don't mention this specific policy", exact=False)).to_be_visible()
    expect(main.get_by_text(re.compile("could not find sufficient verified evidence", re.I))).to_have_count(0)
    expect(main.locator("[data-testid='stException']")).to_have_count(0)
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / "answer_tiers.png"), full_page=True)
    rows.nth(3).scroll_into_view_if_needed()  # the General AI answers sit below the fold
    page.screenshot(path=str(shots / "answer_tiers_general.png"))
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
