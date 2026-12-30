"""The "stay signed in" browser cookie for email/password accounts.

The cookie holds only an opaque random token (ui/accounts.py: create_session); the database keeps its SHA-256, so
the cookie carries no user id, email or password, and Sign out deletes the row, which ends it on every server.
Streamlit can read cookies (`st.context.cookies`, sent with the page request) but not set them, so a tiny script
sets or clears it in the browser: `Max-Age` 30 days, `Path=/`, `SameSite=Lax`, `Secure` on https. A script can't
set `HttpOnly`; that is why the token is opaque, hashed at rest, revocable and expires.

Google sign-in keeps Streamlit's own identity cookie (st.login / st.logout) and never uses this one.
"""

from __future__ import annotations

import re
from typing import Optional

import streamlit as st

COOKIE = "ss_session"
MAX_AGE_S = 30 * 86400
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")
_STATE = "_ss_cookie"            # (op, token) for this browser session
_CHECKED = "_ss_cookie_checked"  # a cookie token already tried this session (no database call on every rerun)

# The element only carries a script: its container is hidden so it adds no gap to the page.
_HIDE = ('<style>[data-testid="stElementContainer"]:has(> [data-testid="stHtml"] .ss-cookie-op) '
         "{ display: none; }</style>")


def browser_token() -> Optional[str]:
    """The token the browser sent with this session's page request, if it looks like one of ours."""
    try:
        value = st.context.cookies.get(COOKIE)
    except Exception:  # no browser context (AppTest, bare mode)
        return None
    return value if value and _TOKEN_RE.match(value) else None


def remember(token: str) -> None:
    """Set the cookie (and keep it set on later runs of this session)."""
    if _TOKEN_RE.match(token or ""):
        st.session_state[_STATE] = ("set", token)


def forget() -> None:
    """Clear the cookie in this browser (after Sign out, or for a token the server no longer accepts)."""
    st.session_state[_STATE] = ("clear", "")


def already_checked(token: str) -> bool:
    return st.session_state.get(_CHECKED) == token


def mark_checked(token: str) -> None:
    st.session_state[_CHECKED] = token


def flush() -> None:
    """Write the pending cookie change into the page. Called on every run (the same element is kept, so the
    script runs once per change; if a quick rerun dropped it before the browser ran it, the next run sends it
    again)."""
    op = st.session_state.get(_STATE)
    if not op:
        return
    kind, token = op
    if kind == "set" and _TOKEN_RE.match(token):
        value, age = token, MAX_AGE_S
    else:
        value, age = "", 0
    script = (f"(function () {{ var secure = window.location.protocol === 'https:' ? '; Secure' : '';"
              f" document.cookie = '{COOKIE}={value}; Max-Age={age}; Path=/; SameSite=Lax' + secure; }})();")
    st.html(f'{_HIDE}<span class="ss-cookie-op" data-op="{kind}" hidden></span><script>{script}</script>',
            unsafe_allow_javascript=True)
