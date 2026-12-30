"""User accounts for the SatyaSetu AI console.

Two ways to sign in:

* Single sign-on (recommended for teams): configure an OpenID Connect provider
  (Google, Microsoft, Okta, ...) in `.streamlit/secrets.toml` under `[auth]`;
  the console then offers "Continue with ..." via `st.login`. Identity comes
  from the provider and is kept in a signed cookie.
* Local accounts (works offline, no setup): full name + email + password, stored in
  the `users` table of the app database (src/db.py). Passwords are hashed with scrypt and a per-user salt,
  compared in constant time, and an account locks for 5 minutes after 5
  failed attempts. Sign-in takes the email, or the username of an account made before emails were used.
  A unique internal username is still derived from the email (the table needs one).

Stay signed in: after an email/password sign-in the browser keeps an opaque random token in a cookie for 30 days;
`auth_sessions` stores only its SHA-256, and Sign out deletes it (`create_session`, `user_for_session`).

Admins: without `ADMIN_EMAILS` in the app's secrets, the first account created becomes the workspace admin.
With `ADMIN_EMAILS` (e.g. on Streamlit Community Cloud, whose disk is wiped on every reboot), admin comes
only from that list, and only for single-sign-on identities whose email the provider has verified: being
first no longer makes anyone admin, and a local sign-up can't claim a listed address.

Forgot password:

* Email code (the main way): a 6-digit code sent by the free email sender (src/auth/email_sender.py), valid for
  10 minutes, single use, at most 5 wrong tries, a new code at most every 60 s and 5 an hour per email. A right
  code signs the user in; a new password is optional (`request_password_code`, `verify_password_code`).
* Recovery code (a fallback that needs no email server): created on the Profile page. It resets the password from
  the sign-in screen and is replaced by a new code each time it is used.
* Admin reset code: an admin creates a one-time code for a member, valid for
  30 minutes, and hands it over in person or by chat.

Codes are stored only as scrypt hashes. Wrong recovery / reset codes count towards the same
5-attempt lock as passwords.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import library  # also puts the repo root on sys.path for `src`
import sqlalchemy as sa
from src import db

User = Dict[str, Any]

USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,31}$")
EMAIL_RE = re.compile(r"^[a-z0-9._%+'-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*"
                      r"\.[a-z]{2,24}$")
MAX_EMAIL = 120
MIN_PASSWORD = 8
MAX_FAILED = 5
LOCK_MINUTES = 5
RESET_CODE_MINUTES = 30
_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I: easy to read aloud and type
_SECRET_FIELDS = ("password", "failed", "locked_until", "recovery", "reset", "sso_sub")
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_lock = threading.RLock()

DEFAULT_PROFILE: Dict[str, Any] = {
    "about": "",                 # "Introduce yourself": used to personalise answers
    "department": "",
    "language": "English",       # answer language
    "style": "Balanced",         # Concise / Balanced / Detailed
    "default_mode": "quick",     # default search depth
    "default_model": "default",
    "avatar_color": "blue",
    "plugins": {"web": True, "knowledge": True},
}

ROLES = ("admin", "member")

DUPLICATE_EMAIL = "An account with this email already exists. Please Sign in or use Forgot password?"
INVALID_LOGIN = ("Incorrect email or password. Forgot your password? Use **Forgot password?** below the password "
                 "field to get a 6-digit code by email.")

SESSION_DAYS = 30
SESSION_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")

OTP_DIGITS = 6
OTP_MINUTES = 10
OTP_MAX_ATTEMPTS = 5
OTP_COOLDOWN_S = 60
OTP_MAX_PER_HOUR = 5
OTP_SENT = "If an account exists for that email, we've sent a 6-digit code."
EMAIL_NOT_CONFIGURED = "Email sending is not configured on this server yet."
CODE_INVALID = "That code is invalid or has expired. Request a new code."


def _load_rows() -> Dict[str, Any]:
    """{"users": [full records, sign-up order], "avatars": {user id: photo version}} from the users table."""
    t = db.users
    with db.db_conn() as conn:
        rows = conn.execute(sa.select(t.c.id, t.c.record, t.c.avatar_version).order_by(t.c.seq, t.c.id)).all()
    users = [u for u in (db.loads(r.record) for r in rows) if isinstance(u, dict) and u.get("id")]
    return {"users": users, "avatars": {r.id: r.avatar_version for r in rows if r.avatar_version}}


def _snapshot() -> Dict[str, Any]:
    return library.cached("users", "all", _load_rows)


_baseline = threading.local()  # the records this thread's last _load() returned, as stored JSON


def _load() -> List[User]:
    users = _snapshot()["users"]
    _baseline.records = {u["id"]: db.dumps(u) for u in users}
    return users


def user_columns(user: User) -> Dict[str, Any]:
    """The users-table columns for an account record (the full record goes into `record`)."""
    return {"id": user["id"], "username": library.text(user.get("username"), 64) or user["id"],
            "email": library.text((user.get("email") or "").lower(), 255), "role": user.get("role") or "member",
            "auth": library.text(user.get("auth"), 16) or "local", "sso_sub": library.text(user.get("sso_sub"), 255),
            "created": library.text(user.get("created"), 32), "last_login": library.text(user.get("last_login"), 32),
            "record": db.dumps(user)}


def _save(users: List[User]) -> None:
    """Write what the caller changed in the list it got from `_load()` (same thread, under `_lock`).

    Only accounts the caller added, edited or removed are written. Rows this process has not seen (created on
    another replica, or after this process cached the list) and rows it did not touch (perhaps newer elsewhere)
    are left alone, so several app servers sharing one database never undo each other's changes.
    Safe to retry (inserts check what is stored), so a dropped connection is retried once.
    """
    base: Dict[str, str] = dict(getattr(_baseline, "records", None) or {})
    mine = {u["id"]: u for u in users}
    changed = [u for uid, u in mine.items() if base.get(uid) != db.dumps(u)]
    removed = [uid for uid in base if uid not in mine]
    if not changed and not removed:
        return

    def _work(conn: sa.Connection) -> None:
        t = db.users
        if removed:
            conn.execute(sa.delete(t).where(t.c.id.in_(removed)))
        ids = [u["id"] for u in changed]
        stored = set(conn.execute(sa.select(t.c.id).where(t.c.id.in_(ids))).scalars()) if ids else set()
        for user in changed:
            values = user_columns(user)
            if user["id"] in stored:
                conn.execute(sa.update(t).where(t.c.id == user["id"]).values(**values))
            else:
                conn.execute(sa.insert(t).values(**values, seq=db.now_ns()))

    library._write(_work)
    library.invalidate("users")
    _baseline.records = {uid: db.dumps(u) for uid, u in mine.items()}


def public(user: User) -> User:
    """User record without secrets, safe to keep in session state."""
    clean = {k: v for k, v in user.items() if k not in _SECRET_FIELDS}
    clean["has_recovery"] = bool(user.get("recovery"))
    clean["profile"] = {**DEFAULT_PROFILE, **(user.get("profile") or {})}
    return clean


# ---------------------------------------------------------------------------
# Password hashing
# ---------------------------------------------------------------------------

def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    b64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: Optional[str]) -> bool:
    try:
        scheme, n, r, p, salt, digest = (stored or "").split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=base64.b64decode(salt), dklen=len(expected),
                                n=int(n), r=int(r), p=int(p))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = hash_password(secrets.token_hex(8))


def password_problem(password: str) -> Optional[str]:
    if len(password) < MIN_PASSWORD:
        return f"Use at least {MIN_PASSWORD} characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Use at least one letter and one number."
    return None


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------

def admin_emails() -> set:
    """Lower-cased addresses in `ADMIN_EMAILS` (secrets, or the environment): a TOML list or a comma-separated string.

    Empty means the classic rule (the first account becomes admin).
    """
    raw: Any = None
    try:
        import streamlit as st

        raw = st.secrets.get("ADMIN_EMAILS")
        if raw is None:
            # TOML puts every key written after a [section] header inside that section, so ADMIN_EMAILS pasted
            # below the [auth] block lands in st.secrets["auth"]. The secrets are the owner's own, so read it there.
            for section in st.secrets.values():
                if hasattr(section, "get") and section.get("ADMIN_EMAILS") is not None:
                    raw = section.get("ADMIN_EMAILS")
                    break
    except Exception:  # no secrets file
        raw = None
    if raw is None:
        raw = os.getenv("ADMIN_EMAILS")
    items = list(raw) if isinstance(raw, (list, tuple)) else re.split(r"[,;\s]+", str(raw or ""))
    return {str(item).strip().lower() for item in items if "@" in str(item)}


_GMAIL = ("gmail.com", "googlemail.com")


def _email_key(email: Any) -> str:
    """An address as a mailbox: lower case; for Gmail also without dots or a +tag in the name, which Gmail ignores
    (asha.verma@gmail.com and AshaVerma@googlemail.com are one mailbox)."""
    email = str(email or "").strip().lower()
    name, _, domain = email.rpartition("@")
    if domain in _GMAIL and name:
        return name.split("+", 1)[0].replace(".", "") + "@gmail.com"
    return email


def on_admin_list(email: Any) -> bool:
    """Whether this address is in ADMIN_EMAILS (case-insensitive; Gmail dots and +tags ignored)."""
    key = _email_key(email)
    return bool(key) and "@" in key and key in {_email_key(e) for e in admin_emails()}


def _listed_admin(email: str, email_verified: Any) -> bool:
    """Admin by the owner's list: only for an address the identity provider has verified."""
    verified = email_verified is True or str(email_verified).strip().lower() == "true"
    return verified and on_admin_list(email)


def unlimited_quota(user: Optional[User]) -> bool:
    """Admin · Unlimited: bypasses the quota governor's allowances, the reserve and the per-minute fair-use limits.

    With `ADMIN_EMAILS` set: an admin whose email is on that list (case-insensitive) and came from a single-sign-on
    provider (which verified it when it granted the role, see `sso_user`). A local account can type any email on its
    Profile, so a listed address on a local account does not count. Without the list (the classic rule): any admin.
    Guests never.
    """
    if not user or is_guest(user) or user.get("role") != "admin":
        return False
    if not admin_emails():
        return True
    return user.get("auth") not in ("local", "guest") and on_admin_list(user.get("email"))


def is_workspace_admin(user: Optional[User]) -> bool:
    """The one admin rule for every admin-only action (shared-document delete, index maintenance, the System page,
    member management in the UI), the same as Admin · Unlimited (`unlimited_quota`), so the admin pill and the
    admin rights can never disagree:

    * without `ADMIN_EMAILS`: an account whose role is admin (the classic rule: the first account);
    * with `ADMIN_EMAILS`: an admin signed in with single sign-on whose verified email is on the list. A password
      account is never admin then, even one whose stored role says admin (e.g. the first account, made before the
      list was set), because anyone can type any address into a sign-up form.
    Guests never.
    """
    return unlimited_quota(user)


def admin_reason(user: Optional[User]) -> str:
    """Why this account is not an admin, in plain words, so the owner can fix it themselves ("" for an admin).
    Speaks only about the account's own email, never about who else is on the list."""
    if not user or is_guest(user):
        return "Guests are never admins. Sign in first."
    if is_workspace_admin(user):
        return ""
    sso = user.get("auth") not in ("local", "guest", None)
    if admin_emails():
        if not sso:
            return ("You are signed in with email and password. On this workspace admin rights come only from "
                    "Continue with Google with an email on the admin list (ADMIN_EMAILS). Sign out, then use "
                    "Continue with Google.")
        if not on_admin_list(user.get("email")):
            return (f"You are signed in with Google as `{user.get('email', '')}`, and that email is not on the "
                    "admin list (ADMIN_EMAILS in the app secrets). Add it there, save, then sign out and sign in "
                    "again.")
        return "Your email is on the admin list. Sign out, then Continue with Google again to get admin rights."
    return ("No admin list (ADMIN_EMAILS) is set in the app secrets, so the admin is the first account ever created "
            "on this workspace, and that is another account. To make yourself admin, add "
            "ADMIN_EMAILS = [\"your Google email\"] at the top of the app secrets (above any [section]), then sign out "
            "and use Continue with Google with that email.")


def list_users() -> List[User]:
    return [public(u) for u in _load()]


def has_users() -> bool:
    return bool(_load())


def get_user(user_id: str) -> Optional[User]:
    found = next((u for u in _load() if u["id"] == user_id), None)
    return public(found) if found else None


def normalize_email(email: Any) -> str:
    return str(email or "").strip().lower()


def email_problem(email: str) -> Optional[str]:
    """None for a usable address (already normalized), else what is wrong with it."""
    if not email:
        return "Enter your email address."
    if len(email) > MAX_EMAIL or not EMAIL_RE.match(email) or ".." in email:
        return "Enter a valid email address, like name@example.com."
    return None


def _local_by_email(users: List[User], email: str) -> List[User]:
    return [u for u in users if u.get("auth") == "local" and normalize_email(u.get("email")) == email]


def _unique_username(base: str, users: List[User]) -> str:
    """An internal username derived from an email's local part: valid for USERNAME_RE and not taken yet."""
    base = re.sub(r"[^a-z0-9_.-]", "", base.lower()).lstrip("._-")[:24] or "user"
    if len(base) < 3:
        base = (base + "user")[:24]
    taken = {u.get("username") for u in users}
    username, n = base, 1
    while username in taken:
        n += 1
        username = f"{base}{n}"
    return username


def _new_local_user(users: List[User], username: str, password: str, display_name: str, email: str) -> User:
    """Add a local account to `users` and save (caller holds _lock and checked the inputs)."""
    listed = bool(admin_emails())
    first = not users and not listed  # with an admin list, only listed SSO identities become admin
    user = {
        "id": library.new_id(),
        "username": username,
        "display_name": display_name.strip()[:60] or username,
        "email": email.strip()[:MAX_EMAIL],
        "role": "admin" if first else "member",
        "auth": "local",
        "password": hash_password(password),
        "created": library.now(),
        "last_login": library.now(),
        "failed": 0,
        "locked_until": None,
        "profile": dict(DEFAULT_PROFILE),
    }
    _save(users + [user])
    if first:
        library.migrate_legacy(user["id"])
    return user


def create_user(username: str, password: str, display_name: str = "", email: str = "") -> User:
    """Create a local account with a chosen username (scripts, tests and accounts made before email sign-up)."""
    username = username.strip().lower()
    if not USERNAME_RE.match(username):
        raise ValueError("Username: 3-32 characters, lowercase letters, numbers, '.', '_' or '-'.")
    if problem := password_problem(password):
        raise ValueError(problem)
    with _lock:
        users = _load()
        if any(u.get("username") == username for u in users):
            raise ValueError("That username is taken.")
        user = _new_local_user(users, username, password, display_name, email)
    return public(user)


def create_account(full_name: str, email: str, password: str) -> User:
    """The Create account form: full name + email + password. The internal username is derived from the email.

    The email is normalized (trimmed, lower case) and must be unique among email/password accounts. A Google account
    with the same address is a separate identity and never makes this one an admin: ADMIN_EMAILS only ever applies
    to verified single sign-on emails (`unlimited_quota`, `sso_user`).
    """
    name = " ".join(str(full_name or "").split())[:60]
    email = normalize_email(email)
    if not name:
        raise ValueError("Enter your full name.")
    if problem := email_problem(email):
        raise ValueError(problem)
    if problem := password_problem(password):
        raise ValueError(problem)
    with _lock:
        users = _load()
        if _local_by_email(users, email):
            raise ValueError(DUPLICATE_EMAIL)
        user = _new_local_user(users, _unique_username(email.split("@")[0], users), password, name, email)
    return public(user)


def _locked_until(user: User) -> Optional[datetime]:
    locked = user.get("locked_until")
    if locked and datetime.fromisoformat(locked) > datetime.now():
        return datetime.fromisoformat(locked)
    return None


def authenticate(identifier: str, password: str) -> Tuple[Optional[User], str]:
    """Sign in with an email (any case) or, for older accounts, a username. Returns (user, "") or (None, reason).

    The same message is shown for an unknown email and a wrong password, and an unknown one costs the same scrypt
    work, so neither the wording nor the timing tells which emails have accounts.
    """
    ident = (identifier or "").strip().lower()
    with _lock:
        users = _load()
        if "@" in ident:
            candidates = _local_by_email(users, ident)
            if not candidates:  # an account made before email sign-up may use an address-like username
                candidates = [u for u in users if u.get("username") == ident and u.get("auth") == "local"]
        else:
            candidates = [u for u in users if u.get("username") == ident and u.get("auth") == "local"]
        if not candidates:
            verify_password(password, _DUMMY_HASH)  # same work as a real check: no account probing by timing
            return None, INVALID_LOGIN
        open_ = [u for u in candidates if _locked_until(u) is None]
        if not open_:
            return None, f"Too many failed attempts. Try again after {_locked_until(candidates[0]):%H:%M}."
        user = next((u for u in open_ if verify_password(password, u.get("password"))), None)
        if user is None:
            for u in open_:
                u["failed"] = int(u.get("failed") or 0) + 1
                if u["failed"] >= MAX_FAILED:
                    u["failed"] = 0
                    u["locked_until"] = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")
            _save(users)
            return None, INVALID_LOGIN
        user.update(failed=0, locked_until=None, last_login=library.now())
        _save(users)
        return public(user), ""


def sso_user(email: str, name: str = "", provider: str = "oidc", *, subject: str = "",
             email_verified: Any = None, idp: str = "") -> User:
    """Get or create the account for a single-sign-on identity.

    A returning user is found by the provider's stable subject id (`sub`), which survives an email change.
    Accounts made before the id was stored are matched once by email and then remember the id. A different
    `sub` with a known email is a different identity (e.g. a recycled address), so it gets its own account
    instead of taking over the old one.
    """
    email = (email or "").strip().lower()
    if not email:
        raise ValueError("The identity provider did not share an email address.")
    if email_verified is False or str(email_verified).strip().lower() == "false":
        raise ValueError(f"The email address of this {idp or 'single sign-on'} account is not verified yet. "
                         "Verify it with the provider, then sign in again.")
    subject = str(subject or "").strip()
    with _lock:
        users = _load()
        mine = [u for u in users if u.get("auth") == provider]
        user = next((u for u in mine if subject and u.get("sso_sub") == subject), None)
        if user is None:
            user = next((u for u in mine if u.get("email") == email
                         and not (subject and u.get("sso_sub") and u.get("sso_sub") != subject)), None)
        if user is not None:
            if subject and not user.get("sso_sub"):
                user["sso_sub"] = subject
            if idp and not user.get("sso_provider"):
                user["sso_provider"] = idp
            user["email"] = email  # follows a changed address at the provider (same sub)
        allowed_admin = _listed_admin(email, email_verified)
        had_admin = any(u.get("role") == "admin" for u in users)
        if user is not None and allowed_admin and user.get("role") != "admin":
            user["role"] = "admin"  # the owner's list wins, e.g. after an admin demoted them by mistake
        if user is None:
            make_admin = allowed_admin if admin_emails() else not users  # list set: only listed, verified emails
            base = re.sub(r"[^a-z0-9_.-]", "", email.split("@")[0])[:24] or "user"
            username, n = base, 1
            while any(u.get("username") == username for u in users):
                n += 1
                username = f"{base}{n}"
            user = {"id": library.new_id(), "username": username, "display_name": (name or username)[:60],
                    "email": email, "role": "admin" if make_admin else "member", "auth": provider, "password": None,
                    "sso_sub": subject or None, "sso_provider": idp or None,
                    "created": library.now(), "profile": dict(DEFAULT_PROFILE)}
            users.append(user)
            if make_admin and not had_admin:  # sessions saved before accounts existed go to the first admin only
                _save(users)
                library.migrate_legacy(user["id"])
        user["last_login"] = library.now()
        _save(users)
        return public(user)


def update_user(user_id: str, **fields: Any) -> User:
    if str(user_id).startswith(GUEST_PREFIX):
        raise ValueError("Guest settings live only in the browser session; use satya_ui.update_profile.")
    allowed = {"display_name", "email", "profile"}
    with _lock:
        users = _load()
        user = next(u for u in users if u["id"] == user_id)
        for key, value in fields.items():
            if key not in allowed:
                raise ValueError(f"Field {key!r} cannot be changed here.")
            if key == "profile":
                user["profile"] = {**DEFAULT_PROFILE, **(user.get("profile") or {}), **value}
            else:
                user[key] = str(value).strip()[:120]
        _save(users)
        return public(user)


def change_password(user_id: str, current: str, new: str, keep_token: Optional[str] = None) -> None:
    """Change the password; every other "stay signed in" browser is signed out (this one keeps `keep_token`)."""
    if problem := password_problem(new):
        raise ValueError(problem)
    with _lock:
        users = _load()
        user = next(u for u in users if u["id"] == user_id)
        if user.get("auth") != "local":
            raise ValueError("This account signs in with single sign-on; its password is managed by the provider.")
        if not verify_password(current, user.get("password")):
            raise ValueError("The current password is incorrect.")
        user["password"] = hash_password(new)
        _save(users)
    revoke_user_sessions(user_id, keep_token=keep_token)


def set_password_after_code(user_id: str, new: str, keep_token: Optional[str] = None) -> None:
    """The optional "Create a new password?" step after a verified email code (the code already proved the email
    is theirs, so no current password is asked). Other signed-in browsers are signed out."""
    if problem := password_problem(new):
        raise ValueError(problem)
    with _lock:
        users = _load()
        user = next((u for u in users if u["id"] == user_id), None)
        if user is None or user.get("auth") != "local":
            raise ValueError("This account signs in with single sign-on; its password is managed by the provider.")
        user.update(password=hash_password(new), failed=0, locked_until=None)
        _save(users)
    revoke_user_sessions(user_id, keep_token=keep_token)


# ---------------------------------------------------------------------------
# Forgot password: recovery codes and admin reset codes
# ---------------------------------------------------------------------------

def _new_code() -> str:
    """A 15-character one-time code like K7QMZ-2XRPH-9TW4N, grouped for reading (75 bits)."""
    raw = "".join(secrets.choice(_CODE_ALPHABET) for _ in range(15))
    return "-".join(raw[i:i + 5] for i in range(0, 15, 5))


def _normalise_code(code: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
    cleaned = cleaned.replace("0", "O").replace("1", "I")  # typed look-alikes; never issued
    return "-".join(cleaned[i:i + 5] for i in range(0, len(cleaned), 5))


def new_recovery_code(user_id: str) -> str:
    """Create (or replace) the user's recovery code. Returns it once; only its hash is stored."""
    code = _new_code()
    with _lock:
        users = _load()
        user = next(u for u in users if u["id"] == user_id)
        if user.get("auth") != "local":
            raise ValueError("This account signs in with single sign-on; its password is managed by the provider.")
        user["recovery"] = hash_password(code)
        _save(users)
    return code


def admin_reset_code(admin_id: str, user_id: str) -> str:
    """One-time password reset code for a member, valid for RESET_CODE_MINUTES. Admins only."""
    code = _new_code()
    with _lock:
        users = _load()
        admin = next((u for u in users if u["id"] == admin_id), None)
        if not admin or admin.get("role") != "admin":
            raise ValueError("Only an admin can create reset codes.")
        user = next(u for u in users if u["id"] == user_id)
        if user.get("auth") != "local":
            raise ValueError("This member signs in with single sign-on; reset the password at the provider.")
        expires = datetime.now() + timedelta(minutes=RESET_CODE_MINUTES)
        user["reset"] = {"hash": hash_password(code), "expires": expires.isoformat(timespec="seconds"),
                         "by": admin["username"]}
        _save(users)
    return code


def reset_password(username: str, code: str, new: str) -> Tuple[Optional[User], str, str]:
    """Reset a forgotten password with a recovery code or an admin reset code. `username` may also be the
    account's email.

    Returns (user, new_recovery_code, "") on success or (None, "", reason). A used recovery code is
    replaced by a new one, which the caller must show to the user.
    """
    if problem := password_problem(new):
        return None, "", problem
    username = (username or "").strip().lower()
    code = _normalise_code(code)
    with _lock:
        users = _load()
        user = next((u for u in users if u.get("username") == username and u.get("auth") == "local"), None)
        if user is None and "@" in username:
            user = next(iter(_local_by_email(users, username)), None)
        if user is None:
            verify_password(code, _DUMMY_HASH)  # same work as a real check: no username probing by timing
            return None, "", "That username and code do not match."
        locked = user.get("locked_until")
        if locked and datetime.fromisoformat(locked) > datetime.now():
            return None, "", f"Too many failed attempts. Try again after {datetime.fromisoformat(locked):%H:%M}."
        reset = user.get("reset") or {}
        reset_valid = bool(reset) and datetime.fromisoformat(reset["expires"]) > datetime.now()
        used = None
        if reset_valid and verify_password(code, reset.get("hash")):
            used = "reset"
        elif verify_password(code, user.get("recovery")):
            used = "recovery"
        if used is None:
            user["failed"] = int(user.get("failed") or 0) + 1
            if user["failed"] >= MAX_FAILED:
                user["failed"] = 0
                user["locked_until"] = (datetime.now() + timedelta(minutes=LOCK_MINUTES)).isoformat(timespec="seconds")
            if reset and not reset_valid:
                user.pop("reset", None)
                _save(users)
                return None, "", "That reset code has expired. Ask your admin for a new one."
            _save(users)
            return None, "", "That username and code do not match."
        new_code = _new_code()
        user.update(password=hash_password(new), recovery=hash_password(new_code), failed=0, locked_until=None,
                    last_login=library.now())
        user.pop("reset", None)
        _save(users)
    revoke_user_sessions(user["id"])  # the old password's browsers are signed out
    return public(user), new_code, ""


def set_role(user_id: str, role: str) -> None:
    if role not in ROLES:
        raise ValueError(f"Unknown role {role!r}.")
    with _lock:
        users = _load()
        if role != "admin" and sum(u.get("role") == "admin" for u in users if u["id"] != user_id) == 0:
            raise ValueError("The workspace needs at least one admin.")
        next(u for u in users if u["id"] == user_id)["role"] = role
        _save(users)


def delete_user(user_id: str) -> None:
    with _lock:
        users = _load()
        target = next(u for u in users if u["id"] == user_id)
        if target.get("role") == "admin" and sum(u.get("role") == "admin" for u in users) == 1 and len(users) > 1:
            raise ValueError("Make another member an admin before deleting the only admin.")
        _save([u for u in users if u["id"] != user_id])
    revoke_user_sessions(user_id)
    library.UserLibrary(user_id).erase()


# ---------------------------------------------------------------------------
# Stay signed in: opaque session tokens (email/password accounts only)
# ---------------------------------------------------------------------------

def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def create_session(user_id: str, days: int = SESSION_DAYS) -> str:
    """A new random token for the browser's cookie; only its SHA-256 is stored. Returns the token (once)."""
    library.check_id(user_id)
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    row = {"token_hash": _sha256(token), "user_id": user_id, "created_at": now,
           "expires_at": now + days * 86400, "last_seen": now}
    library._write(lambda conn: conn.execute(sa.insert(db.auth_sessions).values(**row)))
    return token


def user_for_session(token: Optional[str]) -> Optional[User]:
    """The email/password account a cookie token belongs to, or None (unknown, expired, revoked, or not a local
    account). An expired row is deleted when it is seen."""
    if not token or not SESSION_TOKEN_RE.match(str(token)):
        return None
    digest, now = _sha256(str(token)), int(time.time())
    t = db.auth_sessions
    with db.db_conn() as conn:
        row = conn.execute(sa.select(t.c.user_id, t.c.expires_at).where(t.c.token_hash == digest)).first()
        if row is None:
            return None
        if row.expires_at <= now:
            conn.execute(sa.delete(t).where(t.c.token_hash == digest))
            return None
        conn.execute(sa.update(t).where(t.c.token_hash == digest).values(last_seen=now))
    user = next((u for u in _load() if u["id"] == row.user_id), None)
    if user is None or user.get("auth") != "local":
        return None
    return public(user)


def revoke_session(token: Optional[str]) -> None:
    """Sign out: the token stops working at once, on every server."""
    if token and SESSION_TOKEN_RE.match(str(token)):
        digest = _sha256(str(token))
        library._write(lambda conn: conn.execute(sa.delete(db.auth_sessions).where(
            db.auth_sessions.c.token_hash == digest)))


def revoke_user_sessions(user_id: str, keep_token: Optional[str] = None) -> None:
    """Sign the account out of every browser (except the one holding `keep_token`), and drop expired tokens."""
    t = db.auth_sessions
    keep = _sha256(keep_token) if keep_token else None

    def _work(conn: sa.Connection) -> None:
        cond = t.c.user_id == user_id
        if keep:
            cond = sa.and_(cond, t.c.token_hash != keep)
        conn.execute(sa.delete(t).where(cond))
        conn.execute(sa.delete(t).where(t.c.expires_at <= int(time.time())))

    library._write(_work)


# ---------------------------------------------------------------------------
# Forgot password: 6-digit email codes
# ---------------------------------------------------------------------------

def _email_hash(email: str) -> str:
    return _sha256("satyasetu-reset:" + email)


def new_otp() -> str:
    """A uniformly random 6-digit code from the OS's secure generator (leading zeros kept)."""
    return f"{secrets.randbelow(10 ** OTP_DIGITS):0{OTP_DIGITS}d}"


def request_password_code(email: str) -> Tuple[bool, str, int]:
    """Step A of Forgot password. Returns (sent, message, seconds to wait before the next request).

    Same answer whether or not the email has an account (OTP_SENT), and the cooldown and hourly cap count every
    request, so nothing tells which emails exist. A code is only made and emailed for an email/password account.
    The code itself never leaves this function except inside the email.
    """
    from src.auth import email_sender

    email = normalize_email(email)
    if problem := email_problem(email):
        return False, problem, 0
    if not email_sender.configured():
        return False, EMAIL_NOT_CONFIGURED, 0
    now = int(time.time())
    ehash = _email_hash(email)
    t = db.password_reset_codes
    with db.db_conn() as conn:
        recent = conn.execute(sa.select(t.c.created_at).where(t.c.email_hash == ehash, t.c.created_at > now - 3600)
                              .order_by(t.c.created_at.desc())).scalars().all()
    if recent and now - recent[0] < OTP_COOLDOWN_S:
        wait = OTP_COOLDOWN_S - (now - recent[0])
        return False, f"Please wait {wait} seconds before requesting another code.", wait
    if len(recent) >= OTP_MAX_PER_HOUR:
        wait = max(1, 3600 - (now - recent[-1]))
        return False, "Too many codes were requested for this email. Try again in about an hour.", wait

    with _lock:
        candidates = _local_by_email(_load(), email)
    user = max(candidates, key=lambda u: u.get("last_login") or "", default=None)
    code = new_otp() if user else None
    row = {"email_hash": ehash, "user_id": user["id"] if user else None,
           "code_hash": hash_password(code) if code else None, "expires_at": now + OTP_MINUTES * 60,
           "attempts": 0, "used": user is None, "created_at": now}

    def _store(conn: sa.Connection) -> int:
        # Only the newest code works: earlier unused ones stop now. Rows older than a day are cleaned up.
        conn.execute(sa.update(t).where(t.c.email_hash == ehash, t.c.used.is_(False)).values(used=True))
        conn.execute(sa.delete(t).where(t.c.created_at < now - 86400))
        return conn.execute(sa.insert(t).values(**row)).inserted_primary_key[0]

    with db.db_conn() as conn:
        row_id = _store(conn)
    if user:
        try:
            email_sender.send_otp(email, code, user.get("display_name") or "", OTP_MINUTES)
        except (email_sender.EmailNotConfigured, email_sender.EmailSendError):
            library._write(lambda conn: conn.execute(sa.update(t).where(t.c.id == row_id).values(used=True)))
            return False, "We couldn't send the email right now. Please try again in a few minutes.", 0
    return True, OTP_SENT, OTP_COOLDOWN_S


def verify_password_code(email: str, code: str) -> Tuple[Optional[User], str]:
    """Step C: check the 6-digit code. Returns (user, "") and signs nothing in by itself, or (None, reason).

    Constant-time comparison (scrypt + hmac.compare_digest), 10-minute expiry, single use (marked used before the
    account is returned, atomically, so the same code can't open two sessions), and after 5 wrong tries the code
    stops working.
    """
    email = normalize_email(email)
    digits = re.sub(r"\D", "", code or "")
    if len(digits) != OTP_DIGITS:
        return None, f"Enter the {OTP_DIGITS}-digit code from the email."
    ehash, now = _email_hash(email), int(time.time())
    t = db.password_reset_codes
    with db.db_conn() as conn:
        row = conn.execute(sa.select(t).where(t.c.email_hash == ehash, t.c.used.is_(False), t.c.user_id.is_not(None))
                           .order_by(t.c.created_at.desc(), t.c.id.desc()).limit(1)).first()
        if row is None:
            verify_password(digits, _DUMMY_HASH)  # same work either way
            return None, CODE_INVALID
        if row.expires_at <= now:
            conn.execute(sa.update(t).where(t.c.id == row.id).values(used=True))
            return None, "That code has expired. Request a new code."
        if not verify_password(digits, row.code_hash):
            attempts = int(row.attempts or 0) + 1
            spent = attempts >= OTP_MAX_ATTEMPTS
            conn.execute(sa.update(t).where(t.c.id == row.id).values(attempts=t.c.attempts + 1, used=spent))
            if spent:
                return None, "Too many wrong attempts. This code no longer works; request a new one."
            left = OTP_MAX_ATTEMPTS - attempts
            return None, f"That code is not correct. {left} attempt{'s' if left != 1 else ''} left."
        claimed = conn.execute(sa.update(t).where(t.c.id == row.id, t.c.used.is_(False)).values(used=True)).rowcount
        if claimed != 1:
            return None, CODE_INVALID
        user_id = row.user_id
    with _lock:
        users = _load()
        user = next((u for u in users if u["id"] == user_id and u.get("auth") == "local"), None)
        if user is None:
            return None, CODE_INVALID
        user.update(failed=0, locked_until=None, last_login=library.now())  # the email proved it is theirs
        _save(users)
    return public(user), ""


_SSO_CLIENT_KEYS = ("client_id", "client_secret", "server_metadata_url")
# Values still as shipped in secrets.toml.example: a half-filled template must not show a button that can only fail.
_SSO_PLACEHOLDER = re.compile(r"^(your[-_ ]|replace[-_ ]|xxx|<|\.\.\.)", re.IGNORECASE)


def _sso_filled(value: Any) -> bool:
    text = str(value or "").strip()
    return bool(text) and not _SSO_PLACEHOLDER.match(text)


def _sso_check() -> Tuple[Optional[str], Dict[str, Any], str]:
    """(provider name for st.login, its settings, problem).

    Ready: (name, settings, ""). No [auth] section at all: (None, {}, ""). An [auth] section that cannot work
    yet: (None, {}, what to fix) - shown on the Plugins page instead of a sign-in button that can only fail.

    Mirrors Streamlit's own checks for `[auth]` in `.streamlit/secrets.toml` (or Streamlit Cloud Secrets):
    shared `redirect_uri` (ending in /oauth2callback) and `cookie_secret`, plus `client_id`, `client_secret`
    and `server_metadata_url` either directly under [auth] (provider "default") or in a named [auth.<name>]
    section. Also needs Authlib and httpx (`streamlit[auth]`), and the redirect URI must point at the address
    this app is served from (Streamlit only accepts the sign-in cookie on that origin).
    """
    try:
        import importlib.util
        from collections.abc import Mapping
        from urllib.parse import urlparse

        import streamlit as st
        from streamlit import config as st_config
        from streamlit.auth_util import is_authlib_installed

        try:
            auth = st.secrets["auth"]
        except Exception:  # no secrets file, or no [auth] section: single sign-on simply is not set up
            return None, {}, ""
        if not isinstance(auth, Mapping):
            return None, {}, "[auth] in the app's secrets must be a TOML table."
        if not is_authlib_installed() or importlib.util.find_spec("httpx") is None:
            return None, {}, "Install streamlit[auth] (Authlib and httpx) from requirements.txt."
        redirect = str(auth.get("redirect_uri") or "").strip().replace("{port}", str(st_config.get_option("server.port")))
        if not (redirect.startswith(("http://", "https://")) and redirect.endswith("/oauth2callback")):
            return None, {}, "Set redirect_uri to this app's address + /oauth2callback."
        if not _sso_filled(auth.get("cookie_secret")):
            return None, {}, "Set cookie_secret to a long random string."
        try:
            here = st.context.url
        except Exception:
            here = None
        if here and urlparse(here).netloc.lower() != urlparse(redirect).netloc.lower():
            return None, {}, (f"redirect_uri points at {urlparse(redirect).netloc}, but this app runs at "
                              f"{urlparse(here).netloc}.")
        if all(_sso_filled(auth.get(key)) for key in _SSO_CLIENT_KEYS):
            return "default", dict(auth), ""
        for name, section in auth.items():
            if isinstance(section, Mapping) and "_" not in str(name)                     and all(_sso_filled(section.get(key)) for key in _SSO_CLIENT_KEYS):
                return str(name), dict(section), ""
        return None, {}, "Fill in client_id, client_secret and server_metadata_url from your OAuth client."
    except Exception as exc:  # never let a settings problem break the sign-in screen
        return None, {}, f"Single sign-on settings could not be read ({type(exc).__name__})."


def _sso_settings() -> Tuple[Optional[str], Dict[str, Any]]:
    name, settings, _ = _sso_check()
    return name, settings


def sso_provider() -> Optional[str]:
    """What to pass to st.login ("default" means call it without a name), or None when SSO is not set up."""
    return _sso_settings()[0]


def sso_configured() -> bool:
    """True when single sign-on is fully configured, so "Continue with ..." can actually sign people in."""
    return sso_provider() is not None


def sso_status() -> Tuple[str, str]:
    """("ready", ""), ("absent", "") or ("incomplete", what to fix) for the Plugins page."""
    name, _, problem = _sso_check()
    if name:
        return "ready", ""
    return ("incomplete", problem) if problem else ("absent", "")


def _provider_label(name: str, settings: Any) -> str:
    url = str((settings.get("server_metadata_url") if hasattr(settings, "get") else "") or "").lower()
    if name.lower() == "google" or "accounts.google.com" in url:
        return "Google"
    if name.lower() == "microsoft" or "login.microsoftonline.com" in url:
        return "Microsoft"
    return "single sign-on"


def sso_label() -> str:
    """Display name of the configured identity provider: "Google", "Microsoft" or "single sign-on"."""
    name, settings = _sso_settings()
    if name is None:
        return "single sign-on"
    return _provider_label(name, settings)


def sso_intended_label() -> str:
    """The provider an [auth] section is meant for, even while it is incomplete (for the sign-in screen's
    "not available yet" hint): "Google", "Microsoft" or "single sign-on"."""
    try:
        from collections.abc import Mapping

        import streamlit as st

        auth = st.secrets["auth"]
        if not isinstance(auth, Mapping):
            return "single sign-on"
        candidates = [("default", auth)] + [(str(k), v) for k, v in auth.items() if isinstance(v, Mapping)]
        for name, section in candidates:
            label = _provider_label(name, section)
            if label != "single sign-on":
                return label
    except Exception:  # no secrets, or no [auth]: nothing is intended
        pass
    return "single sign-on"


# ---------------------------------------------------------------------------
# Profile photo
# ---------------------------------------------------------------------------

AVATAR_PX = 256
AVATAR_MAX_BYTES = 5 * 1024 * 1024
AVATAR_TYPES = ["png", "jpg", "jpeg", "webp"]


GUEST_PREFIX = "guest-"  # never matches library's id pattern, so a guest id can never name a folder on disk


def guest_user() -> User:
    """A fresh in-memory guest profile. It is never saved to the database."""
    stamp = library.now()
    return {"id": GUEST_PREFIX + library.new_id(), "username": "guest", "display_name": "Guest", "email": "",
            "role": "member", "auth": "guest", "is_guest": True, "created": stamp, "last_login": stamp,
            "has_recovery": False, "profile": json.loads(json.dumps(DEFAULT_PROFILE))}


def is_guest(user: Optional[User]) -> bool:
    return bool(user) and (bool(user.get("is_guest")) or str(user.get("id", "")).startswith(GUEST_PREFIX))


def _avatar_dir():
    return library.library_dir() / ".cache" / "avatars"  # local copies only; the photo itself is in the database


def _avatar_cache(user_id: str, version: int):
    return _avatar_dir() / f"{library.check_id(user_id)}-{version}.png"


def _drop_avatar_cache(user_id: str, keep=None) -> None:
    for old in _avatar_dir().glob(f"{library.check_id(user_id)}-*.png"):
        if old != keep:
            old.unlink(missing_ok=True)


def avatar_path(user_id: str):
    """Path of the user's profile photo, or None when they have not added one (guests never have one).

    The photo lives in the database (users.avatar); this is a local copy, fetched again after a reboot.
    """
    if str(user_id).startswith(GUEST_PREFIX):
        return None
    library.check_id(user_id)
    version = _snapshot()["avatars"].get(user_id)
    if not version:
        return None
    path = _avatar_cache(user_id, version)
    if path.is_file():
        return path
    def _read() -> Optional[bytes]:
        with db.db_conn() as conn:
            return conn.execute(sa.select(db.users.c.avatar).where(db.users.c.id == user_id,
                                                                   db.users.c.avatar_version == version)).scalar()

    try:
        data = db.retry_once(_read)
    except Exception as exc:
        if db.is_transient(exc):
            return None  # show the initials badge until the database answers again
        raise
    if not data:
        return None
    _write_avatar_file(user_id, version, bytes(data))
    return path


def _write_avatar_file(user_id: str, version: int, data: bytes) -> None:
    path = _avatar_cache(user_id, version)
    path.parent.mkdir(parents=True, exist_ok=True)
    _drop_avatar_cache(user_id, keep=path)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def save_avatar(user_id: str, data: bytes) -> None:
    """Validate an uploaded picture, crop it to a centred circle, and store it as a small PNG.

    Re-encoding drops EXIF data (such as GPS location) and anything that is not image pixels.
    """
    from PIL import Image, ImageDraw, ImageOps, UnidentifiedImageError

    if not data:
        raise ValueError("The file is empty.")
    if len(data) > AVATAR_MAX_BYTES:
        raise ValueError(f"Use a picture under {AVATAR_MAX_BYTES // (1024 * 1024)} MB.")
    try:
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in ("PNG", "JPEG", "WEBP", "MPO"):
                raise ValueError("Use a PNG, JPG or WebP picture.")
            if probe.width * probe.height > 40_000_000:
                raise ValueError("That picture is too large. Use one under 40 megapixels.")
            probe.verify()
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image).convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("That file is not a readable picture.") from exc
    image = ImageOps.fit(image, (AVATAR_PX, AVATAR_PX), Image.Resampling.LANCZOS, centering=(0.5, 0.4))
    scale = 4  # draw the mask large, then shrink it: smooth circle edge
    mask = Image.new("L", (AVATAR_PX * scale, AVATAR_PX * scale), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, AVATAR_PX * scale - 1, AVATAR_PX * scale - 1), fill=255)
    image.putalpha(mask.resize((AVATAR_PX, AVATAR_PX), Image.Resampling.LANCZOS))
    out = io.BytesIO()
    image.save(out, format="PNG", optimize=True)
    _set_avatar(library.check_id(user_id), out.getvalue())


def _set_avatar(user_id: str, data: Optional[bytes]) -> None:
    version = db.now_ns() if data else None
    library._write(lambda conn: conn.execute(
        sa.update(db.users).where(db.users.c.id == user_id).values(avatar=data, avatar_version=version)))
    library.invalidate("users")
    if data:
        _write_avatar_file(user_id, version, data)
    else:
        _drop_avatar_cache(user_id)


def remove_avatar(user_id: str) -> None:
    if not str(user_id).startswith(GUEST_PREFIX):
        _set_avatar(library.check_id(user_id), None)


def initials(user: User) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", user.get("display_name") or user.get("username") or "?")
    return ("".join(p[0] for p in parts[:2]) or "?").upper()
