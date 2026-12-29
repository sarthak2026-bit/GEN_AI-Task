"""Responsive layout on phones, tablets, laptops and wide monitors, in both themes.

* `test_every_page_fits`: 360, 390, 768, 1024, 1366, 1440 and 1920 px wide, dark and light, on every page a signed-in
  user can open and each of its top-level tabs: no sideways page scroll, nothing off the screen, touch targets at least
  40 px below 1024 px, no text under 11 px, the sidebar locked open from 1024 px and a closed drawer below (that closes
  itself after every page link, the settings menu's links included), the home top bar on one row under the header,
  the Ask box pickers clear of mic and send, the home quick row (one row from 1024 px, a 2 x 2 grid below), KPI cards
  two to a row on phones and at least three on laptops, and content capped to a readable width on wide monitors.
* `test_phone_pages_fit`: the phone-only details (compact VaaniSetu cards, stacked translator pickers, the Rocket Orb).
* `test_tablet_drawer`: the theme's drawer from 768 to 1023 px (Streamlit only makes one below 768 px).
* `test_top_bar_clear_of_header_*` and `test_pickers_clear_of_mic_on_tablets`: header and font checks on tablets and
  wide monitors (test_ui covers the laptop and the phone).

The server and temp database come from conftest.py. Nothing here calls an LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable, Dict, List

import pytest
from playwright.sync_api import Page, expect

from test_ui import ADD_TOOLBAR_BUTTON, CLOUD_PADDING, DRAWER_BELOW, DRAWER_RIGHT, FONT_OVERRIDE, MIN_TAP, SIDEBAR, \
    SOLID_HEADER, TIMEOUT, TOP_BAR_HITS, assert_model_in_box, assert_no_sideways_scroll, drawer_go_to, drawer_open, \
    drawer_toggle, enter_guest, expect_drawer_closed, go_to, no_errors, open_drawer, open_sign_in, settle, sign_in, \
    visible

__all__ = ["DRAWER_RIGHT", "assert_fits", "drawer_open", "expect_drawer_closed", "open_drawer", "phone_go_to",
           "phone_sign_in"]

PHONES = [({"width": 360, "height": 800}, "dark"), ({"width": 390, "height": 844}, "light")]
PHONE_IDS = ["360x800-dark", "390x844-light"]
MATRIX = [(w, h, theme) for (w, h) in ((360, 740), (390, 844), (768, 1024), (1024, 768), (1366, 768), (1440, 900),
                                         (1920, 1080)) for theme in ("dark", "light")]
WIDE_CAP = 1500  # px: the most the page's content may span on a wide monitor (glass_theme.RESPONSIVE_CSS)
MIN_TEXT = 11    # px

# Elements outside the sidebar that stick out of the screen (outermost only; own scroll areas such as tab strips
# and tables are allowed), touch targets under MIN_TAP px tall (only checked when minTap > 0) and text under
# minText px. Exempt from the tap check: chart and table toolbars, the small "?" help icons, a selectbox's or a
# multiselect's inner chevron (the whole 40px field opens the menu), open menus, and links inside a sentence (WCAG 2.5.8's inline
# exception). Exempt from the text check: the ResumeGrill paper preview and thumbnails, which are pictures of a
# printed page (the zoom control shows them full size).
LAYOUT = """([minTap, minText]) => {
  const vw = innerWidth;
  const shown = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 &&
    getComputedStyle(e).visibility !== 'hidden'; };
  const inScroller = e => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) {
    if (['auto', 'scroll'].includes(getComputedStyle(p).overflowX)) return true; } return false; };
  const name = e => (e.innerText || e.getAttribute('aria-label') || e.dataset.testid || e.tagName).trim()
    .replace(/\\s+/g, ' ').slice(0, 40);
  const all = [...document.querySelectorAll('body *')].filter(e => !e.closest('[data-testid=stSidebar]') && shown(e));
  // st.progress draws its fill as a full-width bar slid left (translateX) inside a track with overflow: hidden, so
  // the part outside the track is clipped and never on screen (the AI Interviewer report has several).
  const off = all.filter(e => !inScroller(e) && !e.closest('[data-testid=stToast]') &&
                              !e.closest('[data-testid=stProgressBarTrack]') && (() => {
    const r = e.getBoundingClientRect(); return r.right > vw + 1 || r.left < -1; })());
  const offscreen = off.filter(e => !off.includes(e.parentElement)).map(e => {
    const r = e.getBoundingClientRect(); return `${name(e)} [${Math.round(r.left)}..${Math.round(r.right)}]`; });
  const inline = e => e.tagName === 'A' && !e.matches('[data-testid*=PageLink]') &&
    !!e.closest('[data-testid=stMarkdownContainer] :is(p, li)') && !e.closest('button');
  const exempt = e => e.matches('[data-testid=stBaseButton-elementToolbar], [aria-label^="Help for"], ' +
    '[data-testid=stSelectbox] button, [data-testid=stMultiSelect] button[aria-label=Open], ' +
    '[data-testid=stMultiSelect] button[title=Open]') || inline(e) ||
    !!e.closest('[data-testid=stPopoverBody], [data-baseweb=popover]');
  const target = e => e.matches('input[type=checkbox], input[type=radio]') ? (e.closest('label') || e) : e;
  const small = !minTap ? [] : all.filter(e => e.matches('button, [role=tab], [role=radio], a, summary, ' +
      'input[type=checkbox], input[type=radio], [data-baseweb=select] > div') && !exempt(e) && shown(target(e)))
    .map(e => [e, target(e).getBoundingClientRect().height]).filter(([, h]) => h > 4 && h < minTap)
    .map(([e, h]) => `${name(e)}: ${Math.round(h)}px`);
  const tiny = all.filter(e => !e.closest('.rg-paper, .rg-thumb, .rg-wrap') &&
      [...e.childNodes].some(n => n.nodeType === 3 && n.textContent.trim()) &&
      parseFloat(getComputedStyle(e).fontSize) < minText)
    .map(e => `${name(e)}: ${getComputedStyle(e).fontSize}`);
  return {offscreen, small: [...new Set(small)], tiny: [...new Set(tiny)]};
}"""


def layout_problems(page: Page, where: str, tap: bool) -> List[str]:
    """Everything wrong with the page as it is now, as readable lines (empty when it fits)."""
    out = []
    for sel in ("html", "body"):
        box = page.locator(sel).first.evaluate("e => ({scroll: e.scrollWidth, client: e.clientWidth})")
        if box["scroll"] > box["client"]:
            out.append(f"{where}: {sel} scrolls sideways {box}")
    found = page.evaluate(LAYOUT, [MIN_TAP if tap else 0, MIN_TEXT])
    if found["offscreen"]:
        out.append(f"{where}: elements leave the screen: {found['offscreen']}")
    if found["small"]:
        out.append(f"{where}: touch targets under {MIN_TAP}px: {found['small']}")
    if found["tiny"]:
        out.append(f"{where}: text under {MIN_TEXT}px: {found['tiny']}")
    return out


def assert_fits(page: Page, where: str) -> None:
    """No sideways page scroll, nothing off the screen, every touch target at least MIN_TAP px, no tiny text."""
    assert_no_sideways_scroll(page)
    problems = layout_problems(page, where, tap=True)
    assert not problems, "\n".join(problems)


def phone_go_to(page: Page, url_path: str) -> None:
    """Open the drawer, follow a page link and check the drawer closed itself (phones and tablets)."""
    drawer_go_to(page, url_path)


def phone_sign_in(page: Page, base_url: str, account: Dict[str, str]) -> None:
    sign_in(page, base_url, account)
    assert not drawer_open(page), "the drawer is open over the home page after signing in"


def open_profile(page: Page) -> None:
    """Profile is only linked from the sidebar's settings menu (which opens outside the sidebar)."""
    if page.viewport_size["width"] < DRAWER_BELOW:
        open_drawer(page)
    page.locator(".st-key-user_card [data-testid='stPopover'] button").filter(visible=True).first.click()
    link = page.locator("[data-testid='stPopoverBody'] a[data-testid='stPageLink-NavLink'][href='profile']")
    expect(link.filter(visible=True).first).to_be_visible()
    link.filter(visible=True).first.click()
    page.wait_for_url(re.compile(r"/profile(\?|$)"), timeout=TIMEOUT)
    settle(page)
    if page.viewport_size["width"] < DRAWER_BELOW:
        expect_drawer_closed(page, "opening Profile from the settings menu")
    page.keyboard.press("Escape")


# --- the whole app, every width, both themes ----------------------------------------------------------------

# Top-level tabs of each page (clicked one by one; each gets the layout checks).
PAGES = [("voice", "VaaniSetu"), ("image_studio", "Image Studio"), ("resume_grill", "ResumeGrill"),
         ("ai_interviewer", "AI Interviewer"),
         ("automations", "Automations"), ("artifacts", "Artifacts"), ("plugins", "Plugins"),
         ("teammates", "Teammates"), ("library", "Library"), ("profile", "Profile"), ("usage", "Usage"),
         ("knowledge_base", "Knowledge base"), ("observability", "Observability")]

QUICK_ROW = """() => {
  const row = document.querySelector('.st-key-home_controls');
  const vis = e => e && e.getBoundingClientRect().width > 0;
  const links = [...row.querySelectorAll('a[data-testid=stPageLink-NavLink]')].filter(vis);
  return [row.querySelector('.st-key-assistant_box'), ...links].filter(vis).map(e => {
    const r = e.getBoundingClientRect(); return {left: Math.round(r.left), mid: Math.round(r.top + r.height / 2),
      width: Math.round(r.width), height: Math.round(r.height)}; });
}"""

KPI_ROWS = """() => {
  const cards = [...document.querySelectorAll('[data-testid=stMain] [data-testid=stMetric]')]
    .filter(e => e.getBoundingClientRect().width > 0);
  const rows = {};
  cards.forEach(c => { const t = Math.round(c.getBoundingClientRect().top / 8); rows[t] = (rows[t] || 0) + 1; });
  return {count: cards.length, perRow: Object.values(rows)};
}"""


def check_home(page: Page, w: int, where: str) -> List[str]:
    out = []
    # Top bar: one row, under Streamlit's header, not covered.
    bar = page.locator(".st-key-top_bar").filter(visible=True).first
    mids = bar.evaluate("b => [...b.children].filter(c => c.getBoundingClientRect().width > 0)"
                        ".map(c => Math.round(c.getBoundingClientRect().top + c.getBoundingClientRect().height / 2))")
    if max(mids) - min(mids) > 6:
        out.append(f"{where}: top bar wraps onto several rows: {mids}")
    for part in page.evaluate(TOP_BAR_HITS):
        gap = part.get("top", 0) - part.get("headerBottom", 0)
        if part.get("missing") or not 0 <= gap <= 24 or not part["onTop"]:
            out.append(f"{where}: top bar {part['name']} is not just under the header or is covered: {part}")
    # Ask box: pickers inside, beside the mic, never over typed text.
    box = page.locator("[data-testid='stChatInputTextArea']")
    for state, text in (("empty", ""), ("typed", "hello there"), ("multi-line", "one\ntwo\nthree\nfour")):
        box.fill(text)
        try:
            assert_model_in_box(page, f"{where} {state}", depth=True)
        except AssertionError as exc:
            out.append(str(exc))
    box.fill("")
    # Quick row: one aligned row on laptops; on tablets and phones the Assistant pill fills the first row, then a
    # 2 x 2 grid of equal link pills.
    items = page.evaluate(QUICK_ROW)
    if len(items) != 5:
        out.append(f"{where}: quick row shows {len(items)} items: {items}")
    elif w >= DRAWER_BELOW:
        if max(i["mid"] for i in items) - min(i["mid"] for i in items) > 4:
            out.append(f"{where}: quick row is not one aligned row on a laptop: {items}")
    else:
        links = items[1:]
        lines = sorted({i["mid"] // 4 for i in links})
        lefts = sorted({i["left"] for i in links})
        widths = [i["width"] for i in links]
        if len(lines) != 2 or len(lefts) != 2 or max(widths) - min(widths) > 2 or min(i["height"] for i in items) < 40:
            out.append(f"{where}: quick row links are not a 2 x 2 grid of equal 40px pills: {items}")
        if items[0]["mid"] >= min(i["mid"] for i in links) or items[0]["width"] < 2 * min(widths):
            out.append(f"{where}: the Assistant pill does not fill the first row of the quick row: {items}")
    for sel in ("[data-testid=stChatInputSubmitButton]", "[data-testid=stChatInputMicButton]"):
        if not visible(page, sel).is_visible():
            out.append(f"{where}: {sel} is not visible")
    return out


def check_chrome(page: Page, w: int, where: str) -> List[str]:
    """Sidebar (locked open on desktop, a closed drawer with a 40px toggle below) and the wide-monitor cap."""
    out = []
    reach = page.evaluate(DRAWER_RIGHT)
    if w >= DRAWER_BELOW and reach < 200:
        out.append(f"{where}: the sidebar is not open on a desktop (reaches {reach}px)")
    if w < DRAWER_BELOW:
        if reach > 1:
            out.append(f"{where}: the drawer covers the page (reaches {reach}px)")
        box = drawer_toggle(page).bounding_box()
        if not box or box["width"] < MIN_TAP or box["height"] < MIN_TAP:
            out.append(f"{where}: drawer toggle missing or under {MIN_TAP}px: {box}")
    block = page.locator("[data-testid='stMainBlockContainer']").first.bounding_box()
    if w >= 1600 and block["width"] > WIDE_CAP + 1:
        out.append(f"{where}: content spans {block['width']}px on a wide monitor (cap {WIDE_CAP}px)")
    if w >= 1600:
        main = page.locator("[data-testid='stMain']").first.bounding_box()
        left, right = block["x"] - main["x"], main["x"] + main["width"] - block["x"] - block["width"]
        if abs(left - right) > 2:
            out.append(f"{where}: content is not centred on a wide monitor (left {left}, right {right})")
    return out


def each_tab(page: Page, check: Callable[[str], None], where: str) -> None:
    """Run check on the page as it is, then on each of its top-level tabs."""
    check(where)
    strip = page.locator("[data-testid='stMain'] [data-testid='stTabs']")
    if not strip.count():
        return
    tabs = strip.first.get_by_role("tab")
    for i in range(1, tabs.count()):
        label = tabs.nth(i).inner_text().strip()
        tabs.nth(i).click()
        settle(page)
        check(f"{where} › {label}")


@pytest.mark.parametrize("w,h,theme", MATRIX, ids=[f"{w}x{h}-{t}" for w, h, t in MATRIX])
def test_every_page_fits(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                         console_errors: List[str], w: int, h: int, theme: str) -> None:
    page.set_viewport_size({"width": w, "height": h})
    page.emulate_media(color_scheme=theme)
    tap = w < DRAWER_BELOW
    problems: List[str] = []
    tag = f"{w}_{theme}"
    shoot = w in (390, 768, 1366, 1920)

    open_sign_in(page, app_server)
    problems += layout_problems(page, f"{tag} sign-in", tap)
    card = page.locator(".st-key-auth_card").bounding_box()
    if not card or card["x"] < 8 or card["x"] + card["width"] > w - 8:
        problems.append(f"{tag} sign-in: the card touches the screen edge: {card}")
    for name in ("Continue as Guest", "Sign in"):
        btn = page.get_by_role("button", name=re.compile(name)).filter(visible=True).first.bounding_box()
        if not btn or (tap and btn["height"] < MIN_TAP):
            problems.append(f"{tag} sign-in: '{name}' missing or under {MIN_TAP}px: {btn}")

    sign_in(page, app_server, e2e_account)
    problems += check_chrome(page, w, f"{tag} home")
    problems += check_home(page, w, f"{tag} home")
    problems += layout_problems(page, f"{tag} home", tap)
    if shoot:
        page.screenshot(path=str(shots / f"matrix_{tag}_home.png"))

    def check(where: str) -> None:
        problems.extend(layout_problems(page, where, tap))

    for url_path, title in PAGES:
        if url_path == "profile":
            open_profile(page)
        else:
            go_to(page, url_path)   # on phones and tablets: through the drawer, which must close itself
        if url_path == "profile":   # its big heading is the avatar's initials badge, not a page title
            expect(page.get_by_role("tab", name=re.compile("Account"))).to_be_visible(timeout=TIMEOUT)
        else:
            expect(page.locator("[data-testid='stMain'] h1").filter(has_text=title).first).to_be_visible(
                timeout=TIMEOUT)
        where = f"{tag} {title}"
        problems.extend(check_chrome(page, w, where))
        kpi = page.evaluate(KPI_ROWS)
        if kpi["count"] >= 4:
            if w < 640 and min(kpi["perRow"]) < 2 and kpi["count"] % 2 == 0:
                problems.append(f"{where}: KPI cards are not two to a row on a phone: {kpi}")
            if w >= DRAWER_BELOW and max(kpi["perRow"]) < 3:
                problems.append(f"{where}: fewer than three KPI cards to a row on a laptop: {kpi}")
        if shoot and url_path in ("voice", "resume_grill", "usage"):
            page.screenshot(path=str(shots / f"matrix_{tag}_{url_path}.png"))
        each_tab(page, check, where)
    assert not problems, f"{len(problems)} layout problems:\n" + "\n".join(problems)
    no_errors(console_errors)


# --- phone details ------------------------------------------------------------------------------------------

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


# --- tablets ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("viewport,theme", [({"width": 820, "height": 1180}, "dark"),
                                            ({"width": 768, "height": 1024}, "light")], ids=["820-dark", "768-light"])
def test_tablet_drawer(page: Page, app_server: str, shots: Path, e2e_account: Dict[str, str],
                       console_errors: List[str], viewport, theme) -> None:
    """768-1023px: the sidebar is a drawer over the full-width page. It opens from a 40px toggle in the header's
    corner (with a scrim behind it), closes on Escape, on a tap on the scrim, after a page link, a session or a
    settings-menu link, and stays open for the "More" expander. Turning the tablet to landscape (1024px) locks the
    sidebar open again, without a toggle."""
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    w = viewport["width"]
    phone_sign_in(page, app_server, e2e_account)
    main = page.locator("[data-testid='stMain']").first.bounding_box()
    assert main and main["x"] <= 1 and main["width"] >= w - 1, f"the page is not full width under the drawer: {main}"
    expect(page.get_by_test_id("stExpandSidebarButton")).to_have_count(0)   # not Streamlit's phone toggle
    toggle = page.get_by_test_id("ssDrawerToggle")
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_have_attribute("aria-label", "Open navigation")

    open_drawer(page)
    expect(toggle).to_have_attribute("aria-expanded", "true")
    scrim = page.locator(".ss-drawer-scrim")
    expect(scrim).to_be_visible()
    hit = page.evaluate("() => { const e = document.elementFromPoint(innerWidth - 20, innerHeight / 2);"
                        " return e && e.className; }")
    assert hit == "ss-drawer-scrim", f"a tap beside the open drawer reaches the page, not the scrim: {hit}"
    page.screenshot(path=str(shots / f"tablet_drawer_{w}_{theme}.png"))
    page.keyboard.press("Escape")
    expect_drawer_closed(page, "Escape")

    open_drawer(page)
    page.mouse.click(w - 20, viewport["height"] // 2)
    expect_drawer_closed(page, "a tap on the scrim")

    open_drawer(page)
    page.locator(SIDEBAR).locator("[data-testid='stExpander'] summary").filter(has_text="More").click()
    page.wait_for_timeout(400)
    assert drawer_open(page), "opening the More group closed the drawer"
    page.locator(SIDEBAR).get_by_role("button", name="E2E saved question").click()
    settle(page)
    expect_drawer_closed(page, "opening a session")
    expect(page.get_by_text("E2E saved answer.")).to_be_visible()

    drawer_go_to(page, "resume_grill")   # a page link closes it
    open_profile(page)                   # so does a link in the settings menu (it opens outside the sidebar)
    assert_fits(page, f"Profile on a {w}px tablet")

    page.set_viewport_size({"width": 1024, "height": 768})   # landscape: a desktop layout
    page.wait_for_function(f"({DRAWER_RIGHT})() > 200", timeout=5_000)
    expect(toggle).to_be_hidden()
    expect(scrim).to_be_hidden()
    no_errors(console_errors)


TABLET_AND_WIDE = [({"width": 768, "height": 1024}, "dark", "empty"), ({"width": 820, "height": 1180}, "light", "cloud"),
                   ({"width": 1920, "height": 1080}, "dark", "cloud"), ({"width": 1920, "height": 1080}, "light", "empty")]


@pytest.mark.parametrize("viewport,theme,header", TABLET_AND_WIDE,
                         ids=["768-dark-empty", "820-light-cloud", "1920-dark-cloud", "1920-light-empty"])
def test_top_bar_clear_of_header_on_tablets_and_wide(page: Page, app_server: str, shots: Path,
                                                     console_errors: List[str], viewport, theme, header) -> None:
    """test_ui.test_top_bar_below_a_solid_header on a tablet (with the drawer toggle in the header) and a wide
    monitor: the top bar starts just under Streamlit's header, empty or as on Community Cloud, and is not covered."""
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    enter_guest(page, app_server)
    page.add_style_tag(content=SOLID_HEADER)
    if header == "cloud":
        page.add_style_tag(content=CLOUD_PADDING)
        page.evaluate(ADD_TOOLBAR_BUTTON)
    page.wait_for_timeout(400)
    where = f"{viewport['width']} {theme}, {header} header"
    for part in page.evaluate(TOP_BAR_HITS):
        assert not part.get("missing"), f"{where}: top bar {part['name']} is missing"
        gap = part["top"] - part["headerBottom"]
        assert 0 <= gap <= 24, f"{where}: top bar {part['name']} is not just under the header: {part}"
        assert part["onTop"], f"{where}: top bar {part['name']} is covered by another element: {part}"
    if viewport["width"] < DRAWER_BELOW:   # the toggle sits inside the header, clear of the top bar
        t = drawer_toggle(page).bounding_box()
        head = page.locator("header[data-testid='stHeader']").bounding_box()
        assert t and t["y"] >= head["y"] and t["y"] + t["height"] <= head["y"] + head["height"] + 1, (t, head)
    assert_no_sideways_scroll(page)
    page.screenshot(path=str(shots / f"top_bar_{header}_{viewport['width']}_{theme}.png"))
    no_errors(console_errors)


@pytest.mark.parametrize("base_px", [14, 16, 18], ids=["geist-14", "source-sans-16", "source-sans-18"])
def test_pickers_clear_of_mic_on_tablets(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                         base_px: int) -> None:
    """The Ask box on a tablet (touch-size 40px mic and send) with the theme's font and with Streamlit's default font
    at a 16px and an 18px base: the depth and model pickers sit beside the mic and never cover typed text."""
    page.set_viewport_size({"width": 820, "height": 1180})
    enter_guest(page, app_server)
    if base_px != 14:
        page.add_style_tag(content=FONT_OVERRIDE.format(px=base_px))
        page.wait_for_timeout(600)
    for state, text in (("empty", ""), ("typed", "hello there"), ("multi-line", "one\ntwo\nthree\nfour")):
        page.locator("[data-testid='stChatInputTextArea']").fill(text)
        assert_model_in_box(page, f"tablet {base_px}px {state}", depth=True)
    for sel in ("[data-testid=stChatInputSubmitButton]", "[data-testid=stChatInputMicButton]"):
        box = visible(page, sel).bounding_box()
        assert box and box["width"] >= MIN_TAP and box["height"] >= MIN_TAP, f"{sel} under {MIN_TAP}px: {box}"
    assert_fits(page, f"Ask on a tablet, {base_px}px")
    page.screenshot(path=str(shots / f"tablet_ask_{base_px}.png"))
    no_errors(console_errors)
