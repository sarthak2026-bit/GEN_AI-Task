"""Real-browser checks for email/password accounts: Create account (3 fields) -> Sign out -> Sign in (2 fields)
-> a page reload keeps the user signed in; and Forgot password -> 6-digit email code -> signed in at once -> the
optional "Create a new password?" card -> the new password works.

No real email is sent: the offline E2E server (src/e2e_fake.py on) writes each code to the run's temp outbox
(conftest.py: e2e_outbox), which these tests read. Phone (390 px) and laptop (1366 px), light and dark.
"""

from __future__ import annotations

import json
import re
import secrets
from pathlib import Path
from typing import Dict, List

import pytest
from playwright.sync_api import Page, expect

from test_quota import fits
from test_ui import (DESKTOP, FIRST_RUN_TIMEOUT, MOBILE, SIDEBAR, TIMEOUT, drawer_mode, no_errors, open_drawer,
                     open_sign_in, settle)

CARD = ".st-key-auth_card"
VIEWS = [(DESKTOP, "dark"), (MOBILE, "light")]
VIEW_IDS = ["1366-dark", "390-light"]


def new_person() -> Dict[str, str]:
    tag = secrets.token_hex(3)
    return {"name": f"Otp Tester {tag}", "email": f"Otp.Tester.{tag}@Example.com",
            "password": f"Pass-{secrets.token_urlsafe(8)}7a"}


def card(page: Page):
    return page.locator(CARD)


def open_tab(page: Page, name: str) -> None:
    card(page).get_by_role("tab", name=re.compile(name)).click()
    settle(page)


def visible_inputs(page: Page, form_key: str) -> List[str]:
    """aria-labels of the visible text inputs in one of the card's forms."""
    form = card(page).locator("[data-testid='stForm']").filter(has=page.locator(f".st-key-{form_key}")).first
    return form.locator("input").filter(visible=True).evaluate_all(
        "els => els.map(e => e.getAttribute('aria-label') || e.placeholder || e.type)")


def expect_signed_in(page: Page) -> None:
    expect(card(page)).to_have_count(0, timeout=FIRST_RUN_TIMEOUT)
    if not drawer_mode(page):
        expect(page.locator(SIDEBAR)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def expect_signed_out(page: Page) -> None:
    expect(card(page)).to_be_visible(timeout=TIMEOUT)
    settle(page)


def sign_out(page: Page) -> None:
    if drawer_mode(page):
        open_drawer(page)
    page.locator(".st-key-user_card [data-testid='stPopover'] button").filter(visible=True).first.click()
    out = page.get_by_role("button", name=re.compile(r"^\W*Sign out$|logout\s*Sign out")).filter(visible=True).first
    expect(out).to_be_visible()
    out.click()
    expect_signed_out(page)


def sign_in(page: Page, ident: str, password: str) -> None:
    open_tab(page, "Sign in")
    page.locator(".st-key-signin_email input").fill(ident)
    page.locator(".st-key-signin_password input").fill(password)
    page.locator(".st-key-signin_submit button").click()


def create_account(page: Page, person: Dict[str, str]) -> None:
    open_tab(page, "Create account")
    page.locator(".st-key-signup_name input").fill(person["name"])
    page.locator(".st-key-signup_email input").fill(person["email"])
    page.locator(".st-key-signup_password input").fill(person["password"])
    card(page).get_by_role("button", name=re.compile("Create account")).filter(visible=True).last.click()


def session_cookie(page: Page):
    return next((c for c in page.context.cookies() if c["name"] == "ss_session"), None)


def outbox_code(outbox: Path, email: str) -> str:
    lines = [json.loads(line) for line in outbox.read_text(encoding="utf-8").splitlines() if line.strip()]
    mine = [m for m in lines if m["to"] == email.lower()]
    assert mine, f"no code was 'sent' to {email}"
    return mine[-1]["code"]


def tap_ok(page: Page, selector: str) -> None:
    """The project's touch rule: at least 40 px tall below 1024 px (glass_theme.RESPONSIVE_CSS); visible above."""
    box = page.locator(selector).filter(visible=True).first.bounding_box()
    assert box, f"{selector} is not visible"
    if drawer_mode(page):
        assert box["height"] >= 40, f"{selector} is under 40px: {box}"


# --- Create account -> Sign out -> Sign in -> reload -----------------------------------------------------------

@pytest.mark.parametrize("viewport,theme", VIEWS, ids=VIEW_IDS)
def test_create_sign_out_sign_in_and_stay_signed_in(page: Page, app_server: str, shots: Path,
                                                    console_errors: List[str], viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    person = new_person()
    tag = f"{viewport['width']}_{theme}"
    open_sign_in(page, app_server)
    # Google / Guest entry points are still there, untouched.
    expect(card(page).locator(".st-key-guest_go")).to_be_visible()

    open_tab(page, "Create account")
    assert visible_inputs(page, "signup_name") == ["Full name", "Email ID", "Password"], visible_inputs(page, "signup_name")
    expect(card(page).get_by_text("Username", exact=True)).to_have_count(0)
    expect(card(page).get_by_text("Confirm password")).to_have_count(0)
    expect(card(page).locator(".st-key-signup_password [data-testid='stTextInputRootElement'] button")).to_have_count(1)  # eye
    fits(page, f"create account {tag}")
    page.screenshot(path=str(shots / f"auth_create_{tag}.png"), full_page=True)

    create_account(page, person)
    expect_signed_in(page)
    cookie = session_cookie(page)
    assert cookie, "no stay-signed-in cookie after Create account"
    assert person["email"].lower() not in cookie["value"] and person["password"] not in cookie["value"]
    assert cookie["sameSite"] == "Lax" and cookie["expires"] > 0

    page.reload()  # a new browser session: the cookie signs the user straight back in
    expect_signed_in(page)

    sign_out(page)
    assert session_cookie(page) is None, "the cookie survived Sign out"
    page.reload()
    expect_signed_out(page)  # signed out stays signed out

    # The same email again: a crisp duplicate message.
    create_account(page, {**person, "name": "Someone Else"})
    expect(card(page).get_by_text("An account with this email already exists. Please Sign in or use Forgot "
                                  "password?")).to_be_visible(timeout=TIMEOUT)

    open_tab(page, "Sign in")
    assert visible_inputs(page, "signin_email") == ["Email ID", "Password"], visible_inputs(page, "signin_email")
    pw = page.locator(".st-key-signin_password").bounding_box()
    forgot = page.locator(".st-key-signin_forgot button").bounding_box()
    submit = page.locator(".st-key-signin_submit button").bounding_box()
    assert pw and forgot and submit and pw["y"] + pw["height"] <= forgot["y"] + 1 <= submit["y"], \
        f"'Forgot password?' is not right below the password field: {pw} {forgot} {submit}"
    tap_ok(page, ".st-key-signin_forgot button")
    tap_ok(page, ".st-key-signin_submit button")
    fits(page, f"sign in {tag}")
    page.screenshot(path=str(shots / f"auth_signin_{tag}.png"), full_page=True)

    sign_in(page, person["email"], "Wrong-password-1")
    expect(card(page).get_by_text(re.compile("Incorrect email or password"))).to_be_visible(timeout=TIMEOUT)
    expect(card(page).locator("[data-testid='stAlert']").filter(has_text="Forgot password?")).to_be_visible()

    sign_in(page, person["email"].upper(), person["password"])  # any case
    expect_signed_in(page)
    page.reload()
    expect_signed_in(page)
    no_errors(console_errors)


# --- Forgot password -> email code -> signed in -> new password ----------------------------------------------

def forgot_to_code_card(page: Page, outbox: Path, person: Dict[str, str], tag: str, shots: Path) -> None:
    open_tab(page, "Sign in")
    page.locator(".st-key-signin_email input").fill(person["email"])
    page.locator(".st-key-signin_forgot button").click()
    settle(page)
    flow = page.locator(".st-key-reset_flow")
    expect(flow).to_be_visible()
    expect(page.locator(".st-key-reset_email input")).to_have_value(person["email"].lower())  # carried over
    expect(card(page).locator(".st-key-guest_go")).to_be_visible()  # Guest / Google stay where they were
    fits(page, f"forgot email {tag}")
    flow.get_by_role("button", name=re.compile("Send verification code")).click()
    settle(page)
    expect(flow.get_by_text("If an account exists for that email, we've sent a 6-digit code.")).to_be_visible()
    for name in ("Verify and sign in", "Resend code", "Back to Sign in"):
        expect(flow.get_by_role("button", name=re.compile(name))).to_be_visible()
    expect(flow).not_to_contain_text(outbox_code(outbox, person["email"]))  # the code is never on the page
    fits(page, f"forgot code {tag}")
    page.screenshot(path=str(shots / f"auth_code_{tag}.png"), full_page=True)

    flow.get_by_role("button", name=re.compile("Resend code")).click()  # inside the 60 s cooldown
    settle(page)
    expect(flow.get_by_text(re.compile(r"Please wait \d+ seconds"))).to_be_visible()

    code = outbox_code(outbox, person["email"])
    wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
    page.locator(".st-key-reset_code input").fill(wrong)
    flow.get_by_role("button", name=re.compile("Verify and sign in")).click()
    settle(page)
    expect(flow.get_by_text(re.compile("That code is not correct. 4 attempts left"))).to_be_visible()
    page.locator(".st-key-reset_code input").fill(code)
    flow.get_by_role("button", name=re.compile("Verify and sign in")).click()
    settle(page)
    expect(card(page).get_by_text("Create a new password?")).to_be_visible(timeout=TIMEOUT)
    expect(card(page).get_by_text(re.compile("You're signed in as"))).to_be_visible()
    expect(card(page).locator(".st-key-guest_go")).to_have_count(0)  # signed in: no Guest button here
    assert session_cookie(page), "the email code did not sign the user in (no session cookie)"
    tap_ok(page, ".st-key-newpw_skip button")
    fits(page, f"new password card {tag}")
    page.screenshot(path=str(shots / f"auth_newpw_{tag}.png"), full_page=True)


@pytest.mark.parametrize("viewport,theme", [(DESKTOP, "light"), (MOBILE, "dark")], ids=["1366-light", "390-dark"])
def test_forgot_password_code_signs_in_and_sets_a_new_password(page: Page, app_server: str, shots: Path,
                                                               e2e_outbox: Path, console_errors: List[str],
                                                               viewport, theme) -> None:
    page.set_viewport_size(viewport)
    page.emulate_media(color_scheme=theme)
    person = new_person()
    tag = f"{viewport['width']}_{theme}"
    open_sign_in(page, app_server)
    create_account(page, person)
    expect_signed_in(page)
    sign_out(page)

    forgot_to_code_card(page, e2e_outbox, person, tag, shots)
    new_password = f"New-{secrets.token_urlsafe(8)}5b"
    page.locator(".st-key-newpw_new input").fill(new_password)
    page.locator(".st-key-newpw_confirm input").fill(new_password)
    card(page).get_by_role("button", name=re.compile("Save new password")).click()
    settle(page)
    expect(card(page).get_by_text(re.compile("Your new password is saved"))).to_be_visible(timeout=TIMEOUT)
    page.locator(".st-key-newpw_continue button").click()
    expect_signed_in(page)

    sign_out(page)
    sign_in(page, person["email"], person["password"])  # the old password no longer works
    expect(card(page).get_by_text(re.compile("Incorrect email or password"))).to_be_visible(timeout=TIMEOUT)
    sign_in(page, person["email"], new_password)
    expect_signed_in(page)
    no_errors(console_errors)


def test_forgot_password_skip_keeps_the_user_signed_in(page: Page, app_server: str, shots: Path,
                                                       e2e_outbox: Path, console_errors: List[str]) -> None:
    page.set_viewport_size(MOBILE)
    page.emulate_media(color_scheme="light")
    person = new_person()
    open_sign_in(page, app_server)
    create_account(page, person)
    expect_signed_in(page)
    sign_out(page)

    forgot_to_code_card(page, e2e_outbox, person, "390_light_skip", shots)
    page.locator(".st-key-newpw_skip button").click()
    expect_signed_in(page)
    page.reload()  # still signed in after a reload, by the session the code opened
    expect_signed_in(page)
    sign_out(page)
    sign_in(page, person["email"], person["password"])  # skipped: the old password still works
    expect_signed_in(page)
    no_errors(console_errors)
