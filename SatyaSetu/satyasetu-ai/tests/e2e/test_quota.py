"""Real-browser checks for the Smart Dynamic Pool Quota Governor (src/quota_governor.py): the Admin · Unlimited
pill and Daily Pool Status card (admins only), the RED reserve notice and refusal for a Guest, the AMBER note, and
the session-only "Use my own free API key" (BYOK) panel.

The pool's mode is pinned per browser session with ?e2e_pool=green|amber|red, which only the offline E2E server
honours (src/e2e_fake.py must be on). The seeded account is the first one created with no ADMIN_EMAILS, so it is
the admin. Every answer comes from the offline fake model; the BYOK key below is fake and never leaves the machine.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List

import pytest
from playwright.sync_api import Page, expect

from test_responsive import assert_fits
from test_ui import (DESKTOP, DRAWER_BELOW, FIRST_RUN_TIMEOUT, MOBILE, SIDEBAR, TIMEOUT, assert_no_sideways_scroll,
                     go_to, no_errors, open_drawer, settle, sign_in)

FAKE_KEY = "gsk_e2eFakeKeyNotReal" + "x" * 24 + "WXYZ"
MAIN = "[data-testid='stMain']"


def guest_with_pool(page: Page, base_url: str, mode: str) -> None:
    page.goto(f"{base_url}/?e2e_pool={mode}")
    expect(page.locator(".st-key-auth_card")).to_be_visible(timeout=TIMEOUT)
    settle(page)
    page.locator(".st-key-guest_go").get_by_role("button", name=re.compile("Continue as Guest")).filter(
        visible=True).first.click()
    expect(page.locator(".st-key-auth_card")).to_have_count(0, timeout=FIRST_RUN_TIMEOUT)
    settle(page)


def fits(page: Page, where: str) -> None:
    if (page.viewport_size or DESKTOP)["width"] < DRAWER_BELOW:
        assert_fits(page, where)
    else:
        assert_no_sideways_scroll(page)


def ask(page: Page, question: str) -> None:
    box = page.locator("[data-testid='stChatInputTextArea']").filter(visible=True).first
    box.fill(question)
    box.press("Enter")
    settle(page)


def open_byok(page: Page, scope: str):
    panel = page.locator(f".st-key-{scope}_byok")
    expect(panel).to_be_visible(timeout=TIMEOUT)
    if not panel.locator("input[type='password']").is_visible():
        panel.locator("summary").first.click()
    expect(panel.locator("input[type='password']")).to_be_visible()
    return panel


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["laptop-1366", "phone-390"])
def test_admin_pill_and_pool_meter(page: Page, app_server: str, e2e_account: Dict[str, str], shots: Path,
                                   console_errors: List[str], viewport) -> None:
    page.set_viewport_size(viewport)
    sign_in(page, app_server, e2e_account)
    go_to(page, "usage")
    meter = page.locator(".st-key-pool_meter")
    expect(meter).to_be_visible(timeout=TIMEOUT)
    expect(meter).to_contain_text("Daily Pool Status")
    expect(meter).to_contain_text("GREEN")
    expect(meter).to_contain_text(re.compile(r"\d+% of today's free pool used"))
    for stat in ("requests", "heavy jobs", "cache hits saved", "active", "Resets at 00:00 UTC"):
        expect(meter).to_contain_text(stat)
    # The card uses no st.metric, so the six Usage KPI cards stay six (their layout checks still hold).
    expect(page.locator(f"{MAIN} [data-testid='stMetric']")).to_have_count(6, timeout=TIMEOUT)
    # The admin list itself is never printed.
    assert "ADMIN_EMAILS" not in meter.inner_text()
    fits(page, f"usage meter {viewport['width']}")
    page.screenshot(path=str(shots / f"quota_meter_{viewport['width']}.png"), full_page=True)

    # The subtle pill under the admin's name in the sidebar (in the drawer on phones).
    if viewport["width"] < DRAWER_BELOW:
        open_drawer(page)
    pill = page.locator(f"{SIDEBAR} .st-key-admin_unlimited")
    expect(pill).to_be_visible(timeout=TIMEOUT)
    expect(pill).to_contain_text("Admin · Unlimited")
    assert_no_sideways_scroll(page)
    no_errors(console_errors)


def test_guest_sees_no_admin_pill_or_meter(page: Page, app_server: str, console_errors: List[str]) -> None:
    guest_with_pool(page, app_server, "green")
    expect(page.locator(f"{SIDEBAR} .st-key-admin_unlimited")).to_have_count(0)
    expect(page.locator(".st-key-ask_home_quota_notice")).to_have_count(0)  # GREEN: no notice
    go_to(page, "usage")
    expect(page.locator(".st-key-pool_meter")).to_have_count(0)
    no_errors(console_errors)


@pytest.mark.parametrize("viewport", [DESKTOP, MOBILE], ids=["laptop-1366", "phone-390"])
def test_red_reserve_notice_refusal_and_byok(page: Page, app_server: str, shots: Path, console_errors: List[str],
                                            viewport) -> None:
    page.set_viewport_size(viewport)
    guest_with_pool(page, app_server, "red")
    w = viewport["width"]

    # 1. The reserve notice up front on Ask, with the reset time and the BYOK panel (collapsed).
    notice = page.locator(".st-key-ask_home_quota_notice")
    expect(notice).to_be_visible(timeout=TIMEOUT)
    expect(notice).to_contain_text("held in reserve")
    expect(notice).to_contain_text(re.compile(r"00:00 UTC \(05:30 IST\), in \d+"))
    expect(notice).to_contain_text("Saved (cached) answers still work")
    expect(notice.locator(".st-key-ask_home_byok")).to_contain_text("Use my own free API key")
    fits(page, f"red notice {w}")
    page.screenshot(path=str(shots / f"quota_red_home_{w}.png"), full_page=True)

    # 2. A new question is refused politely; nothing is added to the conversation.
    question = f"E2E quota question {w}"
    ask(page, question)
    refusal = page.locator(".st-key-ask_quota_notice")
    expect(refusal).to_be_visible(timeout=TIMEOUT)
    expect(refusal).to_contain_text("held in reserve")
    expect(page.get_by_text(f"E2E fake reply to {question}.")).to_have_count(0)
    fits(page, f"red refusal {w}")

    # 3. A wrong key is rejected with a hint; the field never keeps what was typed. (The rerun shows the fresh Ask
    #    screen again, so the hint appears in its reserve notice's panel, opened.)
    panel = open_byok(page, "ask")
    panel.locator("input[type='password']").fill("not-a-key")
    panel.get_by_role("button", name=re.compile("Use for this session")).click()
    settle(page)
    panel = page.locator(".st-key-ask_home_byok")
    expect(panel.locator("input[type='password']")).to_be_visible(timeout=TIMEOUT)
    expect(panel).to_contain_text("does not look like an API key")
    expect(panel.locator("input[type='password']")).to_have_value("")

    # 4. The user's own (fake) key: shown masked only, and the next question is answered without the shared pool.
    panel.locator("input[type='password']").fill(FAKE_KEY)
    panel.get_by_role("button", name=re.compile("Use for this session")).click()
    settle(page)
    expect(page.get_by_text("Your Groq key is on for this session.")).to_be_visible(timeout=TIMEOUT)
    expect(page.locator(".st-key-ask_home_quota_notice")).to_have_count(0)  # own key: no reserve for this user
    ask(page, question)
    expect(page.get_by_text(f"E2E fake reply to {question}.").first).to_be_attached(timeout=TIMEOUT)
    assert FAKE_KEY not in page.content(), "the BYOK key appears in the page"
    fits(page, f"answered with own key {w}")

    # 5. Plugins shows the key masked and clears it; the reserve applies again.
    go_to(page, "plugins")
    plugins = page.locator(".st-key-plugins_byok")
    expect(plugins).to_contain_text("Using your own free API key")
    expect(plugins).to_contain_text("Groq ••••WXYZ")
    assert FAKE_KEY not in page.content()
    fits(page, f"plugins byok {w}")
    page.screenshot(path=str(shots / f"quota_plugins_byok_{w}.png"), full_page=True)
    plugins.get_by_role("button", name=re.compile("Clear my key")).click()
    settle(page)
    expect(page.get_by_text("Your key is cleared.")).to_be_visible(timeout=TIMEOUT)
    expect(page.locator(".st-key-plugins_byok")).to_contain_text("Use my own free API key")
    expect(page.locator(".st-key-plugins_byok")).not_to_contain_text("••••")
    no_errors(console_errors)


def test_red_reserve_on_ai_interviewer_setup(page: Page, app_server: str, console_errors: List[str]) -> None:
    guest_with_pool(page, app_server, "red")
    go_to(page, "ai_interviewer")
    notice = page.locator(".st-key-ai_setup_quota_notice")
    expect(notice).to_be_visible(timeout=TIMEOUT)
    expect(notice).to_contain_text("held in reserve")
    expect(notice.locator(".st-key-ai_setup_byok")).to_be_visible()
    assert_no_sideways_scroll(page)
    no_errors(console_errors)


def test_amber_note_and_answers_still_work(page: Page, app_server: str, console_errors: List[str]) -> None:
    guest_with_pool(page, app_server, "amber")
    expect(page.get_by_text("Saving the shared free quota: answers use lighter models for now.")).to_be_visible(
        timeout=TIMEOUT)
    expect(page.locator(".st-key-ask_home_quota_notice")).to_have_count(0)
    question = "E2E amber question"
    ask(page, question)
    expect(page.get_by_text(f"E2E fake reply to {question}.").first).to_be_attached(timeout=TIMEOUT)
    no_errors(console_errors)
