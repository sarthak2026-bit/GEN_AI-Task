"""The Home quick-launch row: Assistant, VaaniSetu, Image Studio and ResumeGrill side by side, the same glass pill
style for each link (size, surface, border, icon, font, hover, both themes), one balanced row on laptops and a clean
wrap with full-size touch targets on tablets and phones. ResumeGrill opens /resume_grill.

The server and temp database come from conftest.py. Nothing here calls an LLM.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest
from playwright.sync_api import Page, expect

from test_responsive import assert_fits
from test_ui import TIMEOUT, assert_model_in_box, assert_no_sideways_scroll, enter_guest, no_errors, settle

LINKS = ["VaaniSetu", "Image Studio", "ResumeGrill"]
ROW = ".st-key-home_controls"

# The row's 4 items (the Assistant pill, then each link) and the ask box's controls, as viewport rectangles.
GEOMETRY = """(links) => {
  const rect = e => { const r = e.getBoundingClientRect();
    return {left: r.left, right: r.right, top: r.top, bottom: r.bottom, width: r.width, height: r.height}; };
  const row = document.querySelector('.st-key-home_controls');
  const anchors = [...row.querySelectorAll('a[data-testid=stPageLink-NavLink]')]   // each link is in the DOM twice
    .filter(a => a.getBoundingClientRect().width > 0);
  const items = [['Assistant', row.querySelector('.st-key-assistant_box')],
                 ...links.map(n => [n, anchors.find(a => a.innerText.trim().endsWith(n))])];
  const vis = s => [...document.querySelectorAll(s)].filter(e => e.getBoundingClientRect().width > 0);
  const ask = vis('.st-key-ask_box [data-testid=stChatInput]').concat(vis('.st-key-ask_pickers button'),
                                                                        vis('[data-testid=stChatInputMicButton]'));
  return {
    items: items.map(([n, e]) => ({name: n, found: !!e, ...(e ? rect(e) : {}),
      clipped: e ? [...e.querySelectorAll('p, span')].some(t => t.scrollWidth > t.clientWidth + 1) : true})),
    ask: ask.map(rect),
    vw: innerWidth,
  };
}"""

# Computed styles that make a pill look the same.
STYLE = """(a) => { const s = getComputedStyle(a), p = a.querySelector('p'), i = a.querySelector('[data-testid=stIconMaterial]');
  return {h: Math.round(a.getBoundingClientRect().height), radius: s.borderRadius, bg: s.backgroundColor,
          border: s.borderTopWidth + ' ' + s.borderTopStyle + ' ' + s.borderTopColor, shadow: s.boxShadow,
          filter: s.backdropFilter || s.webkitBackdropFilter, padding: s.paddingLeft + ' ' + s.paddingRight,
          font: p ? getComputedStyle(p).fontSize + ' ' + getComputedStyle(p).fontWeight + ' ' + getComputedStyle(p).fontFamily : '',
          color: p ? getComputedStyle(p).color : '', icon: i ? getComputedStyle(i).fontSize + ' ' + getComputedStyle(i).color : ''}; }"""


def overlap(a, b) -> bool:
    return a["left"] < b["right"] - 1 and b["left"] < a["right"] - 1 and a["top"] < b["bottom"] - 1 and \
        b["top"] < a["bottom"] - 1


def link(page: Page, name: str):
    return page.locator(f"{ROW} a[data-testid='stPageLink-NavLink']").filter(has_text=name).filter(visible=True).first


def assert_same_style(page: Page, where: str) -> None:
    """ResumeGrill's pill looks exactly like Image Studio's, at rest and on hover."""
    ref, new = link(page, "Image Studio"), link(page, "ResumeGrill")
    rest = ref.evaluate(STYLE), new.evaluate(STYLE)
    assert rest[0] == rest[1], f"{where}: ResumeGrill pill differs from Image Studio:\n{rest[0]}\n{rest[1]}"
    hovered = []
    for item in (ref, new):
        item.hover()
        page.wait_for_timeout(350)   # the hover transition is .18s
        hovered.append(item.evaluate(STYLE))
    page.mouse.move(0, 0)
    assert hovered[0] == hovered[1], f"{where}: hover differs:\n{hovered[0]}\n{hovered[1]}"
    assert hovered[1]["shadow"] != rest[1]["shadow"] or hovered[1]["bg"] != rest[1]["bg"], \
        f"{where}: ResumeGrill pill has no hover effect"


WIDE = [({"width": 1366, "height": 768}, "dark"), ({"width": 1440, "height": 900}, "light"),
        ({"width": 1366, "height": 768}, "light")]


@pytest.mark.parametrize("viewport,theme", WIDE, ids=["1366-dark", "1440-light", "1366-light"])
def test_home_row_one_line_on_laptops(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                      viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    enter_guest(page, app_server)
    page.screenshot(path=str(shots / f"home_row_{viewport['width']}_{theme}.png"))
    g = page.evaluate(GEOMETRY, LINKS)
    items = g["items"]
    assert all(i["found"] for i in items), f"missing items: {items}"
    names = [i["name"] for i in sorted(items, key=lambda i: i["left"])]
    assert names == ["Assistant", *LINKS], f"order is {names}"
    mids = [(i["top"] + i["bottom"]) / 2 for i in items]
    assert max(mids) - min(mids) <= 2, f"not one aligned row: {items}"
    # The links are one size (in the light theme they are flat links beside the bordered Assistant switch, as
    # VaaniSetu and Image Studio always were; in the dark theme all four are equal glass pills).
    heights = [i["height"] for i in items[1:]] + ([items[0]["height"]] if theme == "dark" else [])
    assert max(heights) - min(heights) <= 2, f"pills differ in height: {items}"
    gaps = [b["left"] - a["right"] for a, b in zip(sorted(items, key=lambda i: i["left"]),
                                                   sorted(items, key=lambda i: i["left"])[1:])]
    assert all(0 <= x <= 16 for x in gaps) and max(gaps) - min(gaps) <= 6, f"uneven gaps: {gaps}"
    for item in items:
        assert not item["clipped"], f"{item['name']} label is clipped: {item}"
        assert 0 <= item["left"] and item["right"] <= g["vw"], f"{item['name']} leaves the screen: {item}"
        for box in g["ask"]:
            assert not overlap(item, box), f"{item['name']} overlaps the ask box: {item} / {box}"
    assert_same_style(page, f"{viewport['width']} {theme}")
    assert_model_in_box(page, "home row with ResumeGrill", depth=True)
    assert_no_sideways_scroll(page)

    link(page, "ResumeGrill").click()
    page.wait_for_url(re.compile(r"/resume_grill(\?|$)"), timeout=TIMEOUT)
    settle(page)
    expect(page.get_by_role("tab", name="Templates", exact=True)).to_be_visible()
    no_errors(console_errors)


NARROW = [({"width": 820, "height": 1180}, "dark"), ({"width": 390, "height": 844}, "light"),
          ({"width": 360, "height": 800}, "dark")]


@pytest.mark.parametrize("viewport,theme", NARROW, ids=["820-dark", "390-light", "360-dark"])
def test_home_row_wraps_on_tablets_and_phones(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                              viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    enter_guest(page, app_server)
    page.screenshot(path=str(shots / f"home_row_{viewport['width']}_{theme}.png"), full_page=True)
    g = page.evaluate(GEOMETRY, LINKS)
    items = g["items"]
    assert all(i["found"] for i in items), f"missing items: {items}"
    for i, a in enumerate(items):
        assert not a["clipped"], f"{a['name']} label is clipped: {a}"
        assert 40 <= a["height"] <= 48, f"{a['name']} is not one 40px+ line (wrapped inside?): {a}"
        assert -1 <= a["left"] and a["right"] <= g["vw"] + 1, f"{a['name']} leaves the screen: {a}"
        for b in items[i + 1:]:
            assert not overlap(a, b), f"{a['name']} overlaps {b['name']}"
        for box in g["ask"]:
            assert not overlap(a, box), f"{a['name']} overlaps the ask box: {a} / {box}"
    rows = sorted({round((i["top"] + i["bottom"]) / 2) for i in items})
    lines = []   # group items into visual lines (centres within 4px)
    for mid in rows:
        if not lines or mid - lines[-1] > 4:
            lines.append(mid)
    if viewport["width"] < 768:   # phones: a clean 2 x 2 grid of equal pills
        assert len(lines) == 2, f"expected 2 rows of 2, got {len(lines)} rows: {items}"
        widths = [i["width"] for i in items]
        assert max(widths) - min(widths) <= 2, f"pills in the grid differ in width: {widths}"
        columns: List[float] = []   # left edges, within 2px
        for left in sorted(i["left"] for i in items):
            if not columns or left - columns[-1] > 2:
                columns.append(left)
        assert len(columns) == 2, f"expected 2 aligned columns, got lefts {columns}"
    else:
        assert len(lines) <= 2, f"too many rows on a tablet: {items}"
    order = [i["name"] for i in sorted(items, key=lambda i: (round((i["top"] + i["bottom"]) / 8), i["left"]))]
    assert order == ["Assistant", *LINKS], f"reading order is {order}"
    # The Assistant pill keeps its tools arrow inside it, on the same line.
    arrow = page.locator(f"{ROW} .st-key-assistant_tools button").filter(visible=True).first.bounding_box()
    switch = page.locator(f"{ROW} .st-key-ask_assistant button").filter(visible=True).first.bounding_box()
    assert arrow and switch and abs((arrow["y"] + arrow["height"] / 2) - (switch["y"] + switch["height"] / 2)) <= 2 \
        and arrow["x"] >= switch["x"] + switch["width"] - 1, f"tools arrow is not beside the switch: {switch} {arrow}"
    assert_same_style(page, f"{viewport['width']} {theme}")
    if viewport["width"] < 768:
        assert_fits(page, f"home row {viewport['width']}")   # the whole phone page: nothing off screen, 40px targets
    else:
        assert_no_sideways_scroll(page)   # tablets: the row's own 40px targets are checked above
    assert_model_in_box(page, "home row on a narrow screen", depth=True)

    link(page, "ResumeGrill").click()
    page.wait_for_url(re.compile(r"/resume_grill(\?|$)"), timeout=TIMEOUT)
    settle(page)
    expect(page.get_by_role("tab", name="Templates", exact=True)).to_be_visible()
    assert_no_sideways_scroll(page)
    no_errors(console_errors)
