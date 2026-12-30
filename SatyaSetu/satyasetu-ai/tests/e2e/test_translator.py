"""Real-browser checks for the Live Translator's "Custom · any language" source (VaaniSetu): the user speaks any
language, unknown in advance, and picks only the reply language. Custom is offered first under "Your language",
never as a reply language; Swap is off while it is picked (it can't become the reply side); the rest of the flow is
unchanged.

The server and temp database come from conftest.py. Replies come from the offline fake model; TTS returns no audio.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

import pytest
from playwright.sync_api import Page, expect

from test_responsive import assert_fits
from test_ui import (DESKTOP, DRAWER_BELOW, MOBILE, TIMEOUT, assert_no_sideways_scroll, enter_guest, go_to,
                     no_errors, settle, visible)


def fits(page: Page, where: str) -> None:
    if (page.viewport_size or DESKTOP)["width"] < DRAWER_BELOW:
        assert_fits(page, where)
    else:
        assert_no_sideways_scroll(page)


def pick(page: Page, name: str, option: str) -> None:
    page.get_by_role("combobox", name=name).filter(visible=True).first.click()
    page.get_by_role("option", name=option).filter(visible=True).first.click()
    settle(page)


def options(page: Page, name: str) -> List[str]:
    page.get_by_role("combobox", name=name).filter(visible=True).first.click()
    found = page.get_by_role("option").filter(visible=True).all_inner_texts()
    page.keyboard.press("Escape")
    settle(page)
    return [t.strip() for t in found]


@pytest.mark.parametrize("viewport,theme", [(DESKTOP, "dark"), (MOBILE, "light")], ids=["1366-dark", "390-light"])
def test_custom_source_language(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                viewport, theme: str) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    tag = f"{viewport['width']}_{theme}"
    enter_guest(page, app_server)
    go_to(page, "voice")
    tab = page.get_by_role("tab", name=re.compile("Live Translator"))
    tab.click()
    expect(tab).to_have_attribute("aria-selected", "true")
    settle(page)

    # "Your language" offers Custom first, then every fixed language; the reply side never offers Custom.
    src_options = options(page, "Speak in")
    assert src_options[0] == "Custom · any language", src_options
    assert any("Hindi" in o for o in src_options[1:]) and any("Maithili" in o for o in src_options[1:]), src_options
    tgt_options = options(page, "AI replies in")
    assert not any("Custom" in o for o in tgt_options), f"Custom offered as a reply language: {tgt_options}"

    pick(page, "Speak in", "Custom · any language")
    expect(visible(page, ".st-key-tr_swap button")).to_be_disabled()  # Custom can't become the reply language
    expect(page.get_by_text("Custom: speak in any language, even a mix.")).to_be_visible()
    start = page.get_by_role("button", name=re.compile("Start translation"))
    expect(start).to_be_disabled()  # still needs a reply language
    pick(page, "AI replies in", "English")
    expect(page.locator(".ss-voice").filter(visible=True)).to_contain_text("Speak any language, hear English.")
    expect(visible(page, ".st-key-tr_swap button")).to_be_disabled()
    fits(page, f"Custom setup {tag}")
    page.screenshot(path=str(shots / f"translator_custom_setup_{tag}.png"), full_page=True)

    # Translate only (the default mode), exactly as with a fixed language.
    start.click()
    settle(page)
    expect(visible(page, ".st-key-tr_end button")).to_be_visible(timeout=TIMEOUT)
    expect(page.get_by_text("Any language → English").filter(visible=True).first).to_be_visible()
    expect(visible(page, ".st-key-tr_swap_live button")).to_be_disabled()
    typed = page.get_by_placeholder("Or type in any language").filter(visible=True).first
    typed.fill("Hola, ¿cómo estás?")
    typed.press("Enter")
    settle(page)
    transcript = page.locator(".st-key-tr_transcript")
    expect(transcript).to_contain_text("You · Any language", timeout=TIMEOUT)
    expect(transcript).to_contain_text("Hola, ¿cómo estás?")
    expect(transcript.locator("[data-testid='stChatMessage']")).to_have_count(2, timeout=TIMEOUT)  # said + reply
    expect(transcript).to_contain_text("Translate only")
    fits(page, f"Custom live {tag}")
    page.screenshot(path=str(shots / f"translator_custom_live_{tag}.png"), full_page=True)

    # Change languages keeps Custom picked; Translate & answer works with it too.
    visible(page, ".st-key-tr_change button").click()
    settle(page)
    # The picked option is the combobox input's value, not text inside the widget.
    expect(page.get_by_role("combobox", name="Speak in").filter(visible=True).first).to_have_value(
        "Custom · any language")
    page.locator(".st-key-tr_mode").get_by_text("Translate & answer").click()
    settle(page)
    page.get_by_role("button", name=re.compile("Start translation")).click()
    settle(page)
    typed = page.get_by_placeholder("Or type in any language").filter(visible=True).first
    typed.fill("Quelle est la capitale de la France ?")
    typed.press("Enter")
    settle(page)
    expect(transcript.locator("[data-testid='stChatMessage']")).to_have_count(4, timeout=TIMEOUT)
    expect(transcript).to_contain_text("Translate & answer")
    fits(page, f"Custom answer {tag}")
    no_errors(console_errors)
