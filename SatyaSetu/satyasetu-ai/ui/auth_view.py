"""Sign-in / sign-up screen shown before any page when nobody is signed in."""

from __future__ import annotations

import time
from pathlib import Path

import streamlit as st

import accounts

FAIL_DELAY_S = 0.8  # slows down scripted guessing from one browser session
BRAND_MARK = Path(__file__).resolve().parent / "assets" / "icon.svg"  # a human and an AI joined by a golden bridge


def _signed_in(user: dict) -> None:
    st.session_state.user = user
    for key in ("threads", "thread_id", "active_space", "active_teammate", "query_log", "auth_tab"):
        st.session_state.pop(key, None)
    st.rerun()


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
        _signed_in(pending["user"])


@st.dialog("Reset your password", icon=":material/lock_reset:")
def forgot_password() -> None:
    st.markdown("Use the **recovery code** you saved when you created your account, or a **reset code** from "
                "your workspace admin.")
    with st.form("reset_password", border=False):
        username = st.text_input("Username", autocomplete="username", max_chars=32)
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
        st.caption("Bridge of Truth · verified answers from your enterprise knowledge", text_alignment="center")


def _divider(text: str) -> None:
    with st.container(key="auth_or", horizontal=True, vertical_alignment="center", gap="small"):
        st.html('<div class="auth-or-line"></div>')
        st.caption(text, width="content")
        st.html('<div class="auth-or-line"></div>')


def _sign_in_form(first_run: bool, provider_label: str) -> None:
    if first_run:
        # Never hide Sign in: on a fresh database (e.g. a Cloud reboot without DATABASE_URL) returning users
        # still look for it, so explain instead.
        alt = f", or continue with {provider_label}" if provider_label else ""
        st.caption(f":material/info: No accounts exist on this workspace yet. Create one in the **Create account** "
                   f"tab{alt}.")
    with st.form("sign_in", border=False):
        username = st.text_input("Username", autocomplete="username", max_chars=32, key="signin_username")
        password = st.text_input("Password", type="password", autocomplete="current-password", max_chars=128,
                                 key="signin_password")
        if st.form_submit_button("Sign in", type="primary", icon=":material/login:", width="stretch"):
            user, error = accounts.authenticate(username, password)
            if user:
                _signed_in(user)
            time.sleep(FAIL_DELAY_S)
            st.error(error, icon=":material/error:")
    if st.button("Forgot password?", type="tertiary", icon=":material/help:", key="forgot_password"):
        forgot_password()


def _sign_up_form(first_run: bool, admin_listed: bool) -> None:
    if first_run and not admin_listed:
        # Classic rule without ADMIN_EMAILS: the first account becomes the admin. Said once, quietly.
        st.caption(":material/shield_person: The first account on this workspace becomes its admin.")
    with st.form("sign_up", border=False):
        name_col, user_col = st.columns(2, gap="small")
        display = name_col.text_input("Full name", max_chars=60, autocomplete="name", key="signup_name")
        username = user_col.text_input("Username", max_chars=32, autocomplete="username", key="signup_username",
                                       help="3-32 characters: lowercase letters, numbers, '.', '_' or '-'.")
        email = st.text_input("Work email (optional)", max_chars=120, autocomplete="email", key="signup_email")
        pass_col, confirm_col = st.columns(2, gap="small")
        password = pass_col.text_input("Password", type="password", max_chars=128, autocomplete="new-password",
                                       key="signup_password",
                                       help=f"At least {accounts.MIN_PASSWORD} characters with a letter and a number.")
        confirm = confirm_col.text_input("Confirm password", type="password", max_chars=128,
                                         autocomplete="new-password", key="signup_confirm")
        if st.form_submit_button("Create account", type="primary", icon=":material/person_add:", width="stretch"):
            if password != confirm:
                st.error("The passwords do not match.", icon=":material/error:")
            else:
                try:
                    user = accounts.create_user(username, password, display, email)
                except ValueError as exc:
                    st.error(str(exc), icon=":material/error:")
                else:
                    _show_recovery_code(user, accounts.new_recovery_code(user["id"]),
                                        "Your account is ready. If you ever forget your password, this "
                                        "code lets you reset it from the sign-in screen.")


def render() -> None:
    """The sign-in screen: one centered glass card with the brand, quick access (Google, Guest), then the
    Sign in | Create account tabs, which are always both shown."""
    pending = st.session_state.get("pending_recovery")
    with st.container(horizontal_alignment="center", key="auth_page"):
        with st.container(key="auth_card", width=460, gap="small"):
            _brand()
            if pending:
                _recovery_screen(pending)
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

            first_run = not accounts.has_users()
            admin_listed = bool(accounts.admin_emails())
            wants_signup = st.session_state.get("auth_tab") == "signup"  # from "Create free account"; kept stable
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
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    if was_sso:
        st.logout()  # queues the browser redirect to /auth/logout, which deletes the identity cookie
        st.stop()    # end the run here: a rerun would clear the outgoing queue and drop that redirect
    st.rerun()
