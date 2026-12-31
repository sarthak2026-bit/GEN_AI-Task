"""Sign-in / sign-up screen shown before any page when nobody is signed in.

Email/password accounts: Create account (full name, email, password), Sign in (email, password; older accounts may
type their username), "stay signed in" for 30 days (ui/session_cookie.py), and Forgot password with a 6-digit code
sent by email (ui/accounts.py: request_password_code / verify_password_code). A right code signs the user in at once;
setting a new password after it is optional. "Continue with Google" and "Continue as Guest" are separate flows.
"""

from __future__ import annotations

import time
from pathlib import Path

import streamlit as st

import accounts
import session_cookie

FAIL_DELAY_S = 0.8  # slows down scripted guessing from one browser session
BRAND_MARK = Path(__file__).resolve().parent / "assets" / "icon.svg"  # a human and an AI joined by a golden bridge
RESET_STATE = "auth_reset"     # Forgot password flow: {"step": "email" | "code", "email": ..., "notice": ...}
OTP_STATE = "otp_signed_in"    # signed in by an email code; the optional new-password card is showing
PASSWORD_HINT = (f"At least {accounts.MIN_PASSWORD} characters with a letter and a number. A longer passphrase is "
                 "stronger.")


def _signed_in(user: dict) -> None:
    st.session_state.user = user
    for key in ("threads", "thread_id", "active_space", "active_teammate", "query_log", "auth_tab"):
        st.session_state.pop(key, None)
    st.rerun()


def _start_session(user: dict) -> None:
    """Stay signed in: a new opaque token for this browser's cookie (email/password accounts only)."""
    token = accounts.create_session(user["id"])
    st.session_state.session_token = token
    session_cookie.remember(token)


def restore_session() -> bool:
    """Reopen the email/password account whose "stay signed in" cookie this browser sent. True when signed in.

    A token the server no longer accepts (signed out, expired, account gone) clears the cookie. Each token is
    looked up at most once per session, so the sign-in screen's reruns cost no database call.
    """
    token = session_cookie.browser_token()
    if not token or session_cookie.already_checked(token):
        return False
    session_cookie.mark_checked(token)
    user = accounts.user_for_session(token)
    if not user:
        session_cookie.forget()
        return False
    st.session_state.user = user
    st.session_state.session_token = token
    return True


def enter_guest() -> None:
    """Start Guest Mode: a throwaway in-memory profile, no account and nothing written to disk."""
    _signed_in(accounts.guest_user())


def leave_guest(create_account: bool = False) -> None:
    """End Guest Mode: drop everything the guest made, back to the sign-in screen (optionally on Create account)."""
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if create_account:
        st.session_state.auth_tab = "signup"
    st.rerun()


def _guest_entry() -> None:
    with st.container(key="guest_entry", gap="xsmall"):
        if st.button("Continue as Guest", icon=":material/rocket_launch:", type="secondary", width="stretch",
                     key="guest_go", help="Opens the app without an account. Nothing is saved after you leave."):
            enter_guest()
        st.caption(":material/bolt: No sign-up required · temporary session", text_alignment="center")


def _sso_unavailable(label: str) -> None:
    """An [auth] section exists but cannot work yet: say so quietly instead of silently dropping the button.
    The exact problem is shown to admins on the Plugins page, not to every visitor."""
    what = f"{label} sign-in" if label in ("Google", "Microsoft") else "Single sign-on"
    with st.container(key="sso_unavailable"):
        st.caption(f":material/info: {what} isn't available right now: its setup is incomplete. "
                   "A workspace admin can see what to fix on the Plugins page.", text_alignment="center")


def _sso_entry(provider: str) -> None:
    """The "Continue with Google" button (or the configured provider's), shown first on the sign-in screen."""
    label = accounts.sso_label()
    google = label == "Google"
    with st.container(key="sso_entry", gap="xsmall"):
        # Google's button carries the "G" mark (drawn in glass_theme) instead of a Material icon.
        if st.button(f"Continue with {label}", key="sso_google" if google else "sso_go", type="secondary",
                     icon=None if google else ":material/key:", width="stretch",
                     help=f"Sign in with your {label} account. First time? Your SatyaSetu account is created "
                          "automatically."):
            try:
                st.login(None if provider == "default" else provider)
            except Exception:  # misconfigured [auth] or missing streamlit[auth]: never a raw traceback here
                st.error(f"{label} sign-in is not available right now. Use a SatyaSetu account or continue as "
                         "guest; an admin can check the [auth] settings in the app's secrets.",
                         icon=":material/error:")


def sso_problem(message: str) -> None:
    """Signed in at the provider, but no SatyaSetu account could be opened: explain, and offer a way back."""
    with st.container(horizontal_alignment="center", key="auth_page"):
        with st.container(key="auth_card", width=460, gap="medium"):
            _brand()
            st.error(message, icon=":material/error:")
            # st.logout ends the SatyaSetu session only; the browser may stay signed in to the provider, and its
            # account chooser (prompt=select_account) lets the user pick another account next time.
            if st.button("Back to sign in", icon=":material/arrow_back:", type="primary", width="stretch",
                         key="sso_back"):
                st.logout()
                st.stop()
            st.caption(f"You may still be signed in to {accounts.sso_label()} in this browser; next time you can "
                       "choose a different account.")


def _show_recovery_code(user: dict, code: str, intro: str) -> None:
    """Hold the user on a screen showing their recovery code once, before entering the app."""
    st.session_state.pending_recovery = {"user": user, "code": code, "intro": intro}
    st.rerun()


def _recovery_screen(pending: dict) -> None:
    st.markdown("### :material/key: Save your recovery code")
    st.markdown(pending["intro"])
    st.code(pending["code"], language=None)
    st.download_button("Download as a text file", file_name="satyasetu-recovery-code.txt", mime="text/plain",
                       data=f"SatyaSetu AI recovery code for @{pending['user']['username']}\n{pending['code']}\n\n"
                            "Use it on the sign-in screen under 'Forgot password?'. It works once and is then "
                            "replaced by a new code.\n",
                       icon=":material/download:", on_click="ignore", width="stretch")
    st.warning("This code is shown only now. Anyone who has it can reset your password, so keep it private.",
               icon=":material/visibility_off:")
    saved = st.checkbox("I have saved my recovery code", key="recovery_saved")
    if st.button("Continue", type="primary", icon=":material/arrow_forward:", width="stretch", disabled=not saved):
        st.session_state.pop("pending_recovery", None)
        st.session_state.pop("recovery_saved", None)
        _start_session(pending["user"])
        _signed_in(pending["user"])


@st.dialog("Reset with a recovery code", icon=":material/lock_reset:")
def forgot_password() -> None:
    """The fallback that needs no email server: a recovery code (Profile page) or an admin's reset code."""
    st.markdown("Use the **recovery code** from your Profile page, or a **reset code** from your workspace admin.")
    with st.form("reset_password", border=False):
        username = st.text_input("Email ID or username", autocomplete="username", max_chars=accounts.MAX_EMAIL)
        code = st.text_input("Recovery or reset code", max_chars=40, placeholder="XXXXX-XXXXX-XXXXX",
                             autocomplete="one-time-code")
        new = st.text_input("New password", type="password", max_chars=128, autocomplete="new-password",
                            help=f"At least {accounts.MIN_PASSWORD} characters with a letter and a number.")
        confirm = st.text_input("Confirm new password", type="password", max_chars=128, autocomplete="new-password")
        if st.form_submit_button("Reset password", type="primary", icon=":material/lock_reset:", width="stretch"):
            if new != confirm:
                st.error("The new passwords do not match.", icon=":material/error:")
                return
            user, new_code, error = accounts.reset_password(username, code, new)
            if not user:
                time.sleep(FAIL_DELAY_S)
                st.error(error, icon=":material/error:")
                return
            _show_recovery_code(user, new_code, "Your password was reset and you are signed in. Your old recovery "
                                "code no longer works; this is your **new** one.")
    st.caption(":material/help: No code? Ask a workspace admin to create a reset code for you on the "
               "**System** page (Members).")


SIGN_IN_TAB = ":material/login: Sign in"
SIGN_UP_TAB = ":material/person_add: Create account"


def _brand() -> None:
    with st.container(key="auth_brand", gap="xxsmall", horizontal_alignment="center"):
        # Mark and name share one row, so the card keeps its height and still fits a 768 px laptop screen.
        with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="center", gap="small"):
            st.image(str(BRAND_MARK), width=46)
            st.markdown("## SatyaSetu AI", width="content", anchors=False)
        st.caption("Your Free AI Placement Coach — Build Resumes, Conquer Interviews & Boost Your Communication",
                   text_alignment="center")
        st.markdown(" ".join(f":violet-badge[{pill}]" for pill in AUTH_PILLS), text_alignment="center",
                    width="stretch")


# Short feature pills under the sign-in heading: what a new visitor can do here, at a glance.
AUTH_PILLS = ("ResumeGrill", "AI Interviewer", "VaaniSetu voice", "Study KB", "Image Studio", "100% free")


def _divider(text: str) -> None:
    with st.container(key="auth_or", horizontal=True, vertical_alignment="center", gap="small"):
        st.html('<div class="auth-or-line"></div>')
        st.caption(text, width="content")
        st.html('<div class="auth-or-line"></div>')


# "Forgot password?" sits right under the password field, but in the form it comes after "Sign in", because
# pressing Enter in a form clicks its FIRST submit button (that must stay Sign in). CSS puts it back in order.
# Each keyed container sits in a layout wrapper, which is the flex item that takes the order.
_SIGN_IN_ORDER = """<style>
.st-key-signin_form_body > :has(> .st-key-signin_forgot) { order: 1; margin-top: -0.35rem; }
.st-key-signin_form_body > :has(> .st-key-signin_submit) { order: 2; }
.st-key-signin_forgot button { padding-left: 0; padding-right: 0; min-height: 40px; }
</style>"""


def _sign_in_form(first_run: bool, provider_label: str) -> None:
    if first_run:
        # Never hide Sign in: on a fresh database (e.g. a Cloud reboot without DATABASE_URL) returning users
        # still look for it, so explain instead.
        alt = f", or continue with {provider_label}" if provider_label else ""
        st.caption(f":material/info: No accounts exist on this workspace yet. Create one in the **Create account** "
                   f"tab{alt}.")
    st.html(_SIGN_IN_ORDER)
    with st.form("sign_in", border=False):
        with st.container(key="signin_form_body", gap="small"):
            ident = st.text_input("Email ID", autocomplete="username", max_chars=accounts.MAX_EMAIL,
                                  key="signin_email", placeholder="you@example.com",
                                  help="Accounts made before email sign-in can also use their username.")
            password = st.text_input("Password", type="password", autocomplete="current-password", max_chars=128,
                                     key="signin_password")
            with st.container(key="signin_submit"):
                submitted = st.form_submit_button("Sign in", type="primary", icon=":material/login:", width="stretch")
            with st.container(key="signin_forgot", horizontal=True, horizontal_alignment="left"):
                forgot = st.form_submit_button("Forgot password?", type="tertiary", key="forgot_password")
    if forgot:
        typed = accounts.normalize_email(ident)
        st.session_state[RESET_STATE] = {"step": "email", "email": typed if "@" in typed else ""}
        st.rerun()
    if submitted:
        user, error = accounts.authenticate(ident, password)
        if user:
            _start_session(user)
            _signed_in(user)
        time.sleep(FAIL_DELAY_S)
        st.error(error, icon=":material/error:")


def _sign_up_form(first_run: bool, admin_listed: bool) -> None:
    if first_run and not admin_listed:
        # Classic rule without ADMIN_EMAILS: the first account becomes the admin. Said once, quietly.
        st.caption(":material/shield_person: The first account on this workspace becomes its admin.")
    with st.form("sign_up", border=False):
        display = st.text_input("Full name", max_chars=60, autocomplete="name", key="signup_name")
        email = st.text_input("Email ID", max_chars=accounts.MAX_EMAIL, autocomplete="email", key="signup_email",
                              placeholder="you@example.com")
        password = st.text_input("Password", type="password", max_chars=128, autocomplete="new-password",
                                 key="signup_password", help=PASSWORD_HINT)
        st.caption(f":material/shield: {PASSWORD_HINT}")
        if st.form_submit_button("Create account", type="primary", icon=":material/person_add:", width="stretch"):
            try:
                user = accounts.create_account(display, email, password)
            except ValueError as exc:
                st.error(str(exc), icon=":material/error:")
            else:
                _start_session(user)
                _signed_in(user)


def _back_to_sign_in() -> None:
    st.session_state.pop(RESET_STATE, None)
    st.rerun()


def _forgot_email_step(reset: dict) -> None:
    """Step A: the registered email, then "Send verification code"."""
    st.markdown("#### :material/lock_reset: Reset your password")
    st.caption("Enter the email you signed up with. We'll send you a 6-digit code.")
    with st.form("reset_email", border=False):
        email = st.text_input("Email ID", value=reset.get("email", ""), max_chars=accounts.MAX_EMAIL,
                              autocomplete="email", key="reset_email", placeholder="you@example.com")
        send = st.form_submit_button("Send verification code", type="primary", icon=":material/mail:",
                                     width="stretch")
    if send:
        sent, message, _wait = accounts.request_password_code(email)
        if sent:
            st.session_state[RESET_STATE] = {"step": "code", "email": accounts.normalize_email(email),
                                             "notice": message}
            st.rerun()
        if message == accounts.EMAIL_NOT_CONFIGURED:
            st.warning(f"{message} Use a recovery code instead, or ask a workspace admin for a reset code.",
                       icon=":material/mail_lock:")
        else:
            st.error(message, icon=":material/error:")
    _forgot_footer()


def _forgot_code_step(reset: dict) -> None:
    """Step C: the 6-digit code. A right code signs the user in; a new password is optional afterwards."""
    st.markdown("#### :material/pin: Enter your code")
    if notice := reset.get("notice"):
        st.success(notice, icon=":material/mark_email_read:")
    # In backticks: Markdown would turn a bare address into a tiny mailto link (a sub-40 px tap target on phones).
    st.caption(f"Check `{reset['email']}` (and its spam folder). The code expires in "
               f"{accounts.OTP_MINUTES} minutes.")
    with st.form("reset_code", border=False):
        code = st.text_input(f"{accounts.OTP_DIGITS}-digit code", max_chars=accounts.OTP_DIGITS,
                             autocomplete="one-time-code", key="reset_code", placeholder="123456")
        verify = st.form_submit_button("Verify and sign in", type="primary", icon=":material/login:",
                                       width="stretch")
    if verify:
        user, error = accounts.verify_password_code(reset["email"], code)
        if user:
            _start_session(user)
            st.session_state.pop(RESET_STATE, None)
            st.session_state[OTP_STATE] = {"user": user, "saved": False}
            st.rerun()
        time.sleep(FAIL_DELAY_S)
        st.error(error, icon=":material/error:")
    if st.button("Resend code", icon=":material/refresh:", type="secondary", width="stretch", key="reset_resend",
                 help=f"A new code can be sent {accounts.OTP_COOLDOWN_S} seconds after the last one."):
        sent, message, _wait = accounts.request_password_code(reset["email"])
        if sent:
            st.session_state[RESET_STATE] = {**reset, "notice": "A new code is on its way. Only the newest code works."}
            st.rerun()
        st.warning(message, icon=":material/schedule:")
    _forgot_footer()


def _forgot_footer() -> None:
    with st.container(key="reset_footer", horizontal=True, horizontal_alignment="distribute",
                      vertical_alignment="center"):
        if st.button("Back to Sign in", icon=":material/arrow_back:", type="tertiary", key="reset_back"):
            _back_to_sign_in()
        if st.button("Use a recovery code", type="tertiary", key="reset_legacy"):
            forgot_password()


def _new_password_card(state: dict) -> None:
    """After a right email code: the user is signed in; setting a new password is optional."""
    user = state["user"]
    if state.get("saved"):
        st.success("Your new password is saved. Use it next time you sign in.", icon=":material/check_circle:")
        if st.button("Continue to SatyaSetu AI", type="primary", icon=":material/arrow_forward:", width="stretch",
                     key="newpw_continue"):
            _enter_after_code(user)
        return
    name = user.get("display_name") or user.get("email") or user.get("username")
    st.success(f"Verified. You're signed in as **{name}**.", icon=":material/verified_user:")
    st.markdown("#### Create a new password?")
    st.caption("Optional. Set one now so you can sign in with it next time, or skip and change it later on your "
               "Profile page.")
    with st.form("new_password", border=False):
        new = st.text_input("New password", type="password", max_chars=128, autocomplete="new-password",
                            key="newpw_new", help=PASSWORD_HINT)
        confirm = st.text_input("Confirm new password", type="password", max_chars=128, autocomplete="new-password",
                                key="newpw_confirm")
        save = st.form_submit_button("Save new password", type="primary", icon=":material/lock_reset:",
                                     width="stretch")
    if save:
        if new != confirm:
            st.error("The new passwords do not match.", icon=":material/error:")
        else:
            try:
                accounts.set_password_after_code(user["id"], new, keep_token=st.session_state.get("session_token"))
            except ValueError as exc:
                st.error(str(exc), icon=":material/error:")
            else:
                st.session_state[OTP_STATE] = {**state, "saved": True}
                st.rerun()
    if st.button("Skip — Continue to SatyaSetu AI", type="secondary", icon=":material/arrow_forward:",
                 width="stretch", key="newpw_skip"):
        _enter_after_code(user)


def _enter_after_code(user: dict) -> None:
    st.session_state.pop(OTP_STATE, None)
    _signed_in(user)


def render() -> None:
    """The sign-in screen: one centered glass card with the brand, quick access (Google, Guest), then the
    Sign in | Create account tabs, which are always both shown."""
    try:
        _render_card()
    finally:
        session_cookie.flush()  # a cookie set by an email code sign-in, or cleared after Sign out


def _render_card() -> None:
    pending = st.session_state.get("pending_recovery")
    otp = st.session_state.get(OTP_STATE)
    reset = st.session_state.get(RESET_STATE)
    with st.container(horizontal_alignment="center", key="auth_page"):
        with st.container(key="auth_card", width=460, gap="small"):
            _brand()
            if pending:
                _recovery_screen(pending)
                return
            if otp:
                _new_password_card(otp)
                return

            provider = accounts.sso_provider()
            sso_state, _ = accounts.sso_status()
            provider_label = accounts.sso_label() if provider else ""
            if provider:
                _sso_entry(provider)
            elif sso_state == "incomplete":
                _sso_unavailable(accounts.sso_intended_label())
            _guest_entry()
            _divider("or use a SatyaSetu account")

            if reset:
                with st.container(key="reset_flow", gap="small"):
                    if reset.get("step") == "code" and reset.get("email"):
                        _forgot_code_step(reset)
                    else:
                        _forgot_email_step(reset)
            else:
                first_run = not accounts.has_users()
                admin_listed = bool(accounts.admin_emails())
                wants_signup = st.session_state.get("auth_tab") == "signup"  # from "Create free account"; stable
                sign_in_tab, sign_up_tab = st.tabs([SIGN_IN_TAB, SIGN_UP_TAB],
                                                   default=SIGN_UP_TAB if wants_signup else SIGN_IN_TAB)
                with sign_in_tab:
                    _sign_in_form(first_run, provider_label)
                with sign_up_tab:
                    _sign_up_form(first_run, admin_listed)

            if provider:
                where = provider_label if provider_label in ("Google", "Microsoft") else "your identity provider"
                st.caption(f":material/lock: Single sign-on happens at {where}; SatyaSetu never sees that password. "
                           "SatyaSetu passwords are stored only as salted scrypt hashes.", text_alignment="center")
            else:
                st.caption(":material/lock: Passwords are stored only as salted scrypt hashes.",
                           text_alignment="center")


def sign_out() -> None:
    was_sso = st.session_state.get("user", {}).get("auth") == "oidc"
    token = st.session_state.get("session_token")
    if token:  # "stay signed in": the token stops working at once, then the browser's cookie is cleared
        try:
            accounts.revoke_session(token)
        except Exception:  # never keep someone stuck signed in because the database blinked
            pass
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if token:
        session_cookie.forget()
        session_cookie.mark_checked(token)  # this page load's cookie is the old token: don't try it again
    if was_sso:
        st.logout()  # queues the browser redirect to /auth/logout, which deletes the identity cookie
        st.stop()    # end the run here: a rerun would clear the outgoing queue and drop that redirect
    st.rerun()
