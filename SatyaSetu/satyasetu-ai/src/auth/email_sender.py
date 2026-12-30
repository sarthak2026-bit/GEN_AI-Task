"""Free email sender for the Forgot password 6-digit codes. No paid service, no new package.

Providers, read from Streamlit secrets first, then the environment (`.env`):

1. Gmail or any SMTP server (the ₹0 default: a Gmail account with 2-Step Verification and an App Password sends
   about 500 emails a day): `SMTP_HOST` (default smtp.gmail.com), `SMTP_PORT` (587 = STARTTLS, 465 = SSL),
   `SMTP_USER`, `SMTP_PASS` (the App Password, never the normal Gmail password), `SMTP_FROM` (default SMTP_USER).
2. Resend's free plan, only when SMTP is not set: `RESEND_API_KEY` and `SMTP_FROM` (an address on a domain verified
   in Resend), sent over HTTPS with the standard library.

With neither, `configured()` is False and the sign-in screen says "Email sending is not configured on this server
yet." instead of pretending a code was sent. Codes, passwords and keys are never logged or put in an error message.

Tests: unit tests call `capture(outbox)` to collect messages in memory. The Playwright E2E server (src/e2e_fake.py
switched on, temp E2E database) never sends real email either: messages go to an in-memory list and, so the browser
test in another process can read the code, to `SATYASETU_E2E_OUTBOX`, a file that must sit inside the E2E run's own
temp folder (`satyasetu_e2e_...`), deleted after the run.
"""

from __future__ import annotations

import html
import json
import logging
import os
import re
import smtplib
import ssl
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr
from typing import List, Optional

log = logging.getLogger("satyasetu.email")

TIMEOUT_S = 15
RESEND_URL = "https://api.resend.com/emails"
APP_NAME = "SatyaSetu AI"
_PLACEHOLDER = re.compile(r"^(your[-_ ]|replace[-_ ]|xxx|<|\.\.\.|example)", re.IGNORECASE)

_capture: Optional[List[dict]] = None  # set by capture(): unit tests collect messages here, nothing is sent
_e2e_outbox: List[dict] = []           # the offline E2E server's in-memory outbox


class EmailNotConfigured(RuntimeError):
    """No email provider is set up on this server."""


class EmailSendError(RuntimeError):
    """The provider refused or could not be reached (the message never contains a code or a credential)."""


def _setting(name: str, default: str = "") -> str:
    value = ""
    try:
        import streamlit as st

        value = str(st.secrets.get(name) or "")
    except Exception:  # no secrets file, or Streamlit not running
        value = ""
    value = (value or os.getenv(name) or "").strip()
    return "" if _PLACEHOLDER.match(value) else (value or default)


def capture(outbox: Optional[List[dict]]) -> None:
    """Unit tests: collect every message in `outbox` instead of sending it (None switches capture off)."""
    global _capture
    _capture = outbox


def _offline_test() -> bool:
    try:
        from src import e2e_fake

        return e2e_fake.enabled()
    except Exception:
        return False


def provider() -> str:
    """"capture" / "offline-test" (tests only), "smtp", "resend" or "" when nothing is configured."""
    if _capture is not None:
        return "capture"
    if _offline_test():
        return "offline-test"
    if _setting("SMTP_USER") and _setting("SMTP_PASS"):
        return "smtp"
    if _setting("RESEND_API_KEY") and _setting("SMTP_FROM"):
        return "resend"
    return ""


def configured() -> bool:
    return bool(provider())


def _sender() -> str:
    address = _setting("SMTP_FROM") or _setting("SMTP_USER")
    name, email = parseaddr(address)
    return formataddr((name or APP_NAME, email)) if email else address


def otp_bodies(code: str, name: str = "", minutes: int = 10) -> tuple:
    """(subject, plain text, HTML) of the verification email."""
    hello = f"Hi {name}," if name else "Hi,"
    subject = f"{code} is your {APP_NAME} verification code"
    text = (f"{hello}\n\nYour {APP_NAME} verification code is:\n\n    {code}\n\n"
            f"Expires in {minutes} minutes. Enter it on the sign-in screen to get back into your account.\n\n"
            "If you didn't request this, ignore this email. Your password has not changed.\n\n"
            f"- {APP_NAME}\n")
    safe_hello = html.escape(hello)
    page = f"""<!doctype html><html><body style="margin:0;padding:24px;background:#f4f5fb;font-family:Arial,Helvetica,sans-serif;color:#1f2433">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0"><tr><td align="center">
<table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:460px;background:#ffffff;border-radius:14px;padding:28px">
<tr><td style="font-size:18px;font-weight:bold;color:#4f46e5">{APP_NAME}</td></tr>
<tr><td style="padding-top:18px;font-size:15px">{safe_hello}</td></tr>
<tr><td style="padding-top:8px;font-size:15px">Your verification code is:</td></tr>
<tr><td style="padding:18px 0;font-size:34px;font-weight:bold;letter-spacing:8px;font-family:Consolas,Menlo,monospace">{html.escape(code)}</td></tr>
<tr><td style="font-size:14px"><b>Expires in {minutes} minutes.</b> Enter it on the sign-in screen to get back into your account.</td></tr>
<tr><td style="padding-top:18px;font-size:13px;color:#6b7080">If you didn't request this, ignore this email. Your password has not changed.</td></tr>
</table></td></tr></table></body></html>"""
    return subject, text, page


def _record_test_message(message: dict) -> None:
    if _capture is not None:
        _capture.append(message)
        return
    _e2e_outbox.append(message)
    path = os.getenv("SATYASETU_E2E_OUTBOX", "")
    if path and "satyasetu_e2e_" in path:  # only inside the E2E run's own temp folder, never anywhere else
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"to": message["to"], "code": message["code"]}) + "\n")


def send_otp(to: str, code: str, name: str = "", minutes: int = 10) -> None:
    """Send the 6-digit code. Raises EmailNotConfigured or EmailSendError (never with the code or a secret)."""
    kind = provider()
    if not kind:
        raise EmailNotConfigured("Email sending is not configured on this server yet.")
    subject, text, page = otp_bodies(code, name, minutes)
    if kind in ("capture", "offline-test"):
        _record_test_message({"to": to, "code": code, "subject": subject, "text": text, "html": page})
        return
    if kind == "smtp":
        _send_smtp(to, subject, text, page)
    else:
        _send_resend(to, subject, text, page)
    log.info("Verification email sent via %s.", kind)  # no address, no code


def _send_smtp(to: str, subject: str, text: str, page: str) -> None:
    host = _setting("SMTP_HOST", "smtp.gmail.com")
    try:
        port = int(_setting("SMTP_PORT", "587"))
    except ValueError:
        port = 587
    user, password = _setting("SMTP_USER"), _setting("SMTP_PASS")
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, _sender(), to
    message["Message-ID"] = make_msgid(domain=(user.rsplit("@", 1)[-1] if "@" in user else None))
    message.set_content(text)
    message.add_alternative(page, subtype="html")
    context = ssl.create_default_context()
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=TIMEOUT_S, context=context) as smtp:
                smtp.login(user, password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(host, port, timeout=TIMEOUT_S) as smtp:
                smtp.starttls(context=context)
                smtp.login(user, password)
                smtp.send_message(message)
    except (smtplib.SMTPException, OSError) as exc:
        log.warning("SMTP send failed (%s).", type(exc).__name__)  # the exception text may echo the login
        raise EmailSendError("The email server did not accept the message.") from None


def _send_resend(to: str, subject: str, text: str, page: str) -> None:
    body = json.dumps({"from": _sender(), "to": [to], "subject": subject, "text": text, "html": page}).encode()
    request = urllib.request.Request(RESEND_URL, data=body, method="POST", headers={
        "Authorization": f"Bearer {_setting('RESEND_API_KEY')}", "Content-Type": "application/json",
        "User-Agent": "satyasetu-ai"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            if response.status >= 300:
                raise EmailSendError(f"Resend answered HTTP {response.status}.")
    except urllib.error.HTTPError as exc:
        log.warning("Resend send failed (HTTP %s).", exc.code)
        raise EmailSendError(f"Resend answered HTTP {exc.code}.") from None
    except (urllib.error.URLError, OSError) as exc:
        log.warning("Resend send failed (%s).", type(exc).__name__)
        raise EmailSendError("Resend could not be reached.") from None
