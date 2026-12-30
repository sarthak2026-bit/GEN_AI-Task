"""Unit tests for email/password accounts: Create account, Sign in (email or legacy username), "stay signed in"
session tokens, and Forgot password with a 6-digit email code.

Each test uses a throwaway SQLite database; emails are captured in memory (src/auth/email_sender.capture), so no
real email is ever sent and no network is used.

    python -m unittest tests.test_auth_otp -v
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for p in (str(ROOT), str(ROOT / "ui")):
    if p not in sys.path:
        sys.path.insert(0, p)

import sqlalchemy as sa  # noqa: E402

from src import db  # noqa: E402
from src.auth import email_sender  # noqa: E402

PASSWORD = "Sunrise-2026x"


class AuthTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="satyasetu_auth_test_"))
        self.env = mock.patch.dict(os.environ, {
            "DATABASE_URL": f"sqlite:///{(self.tmp / 'auth.db').as_posix()}",
            "SATYASETU_LIBRARY_DIR": str(self.tmp / "library"),
            "ADMIN_EMAILS": "", "SATYASETU_E2E_FAKE_LLM": "",
            "SMTP_USER": "", "SMTP_PASS": "", "RESEND_API_KEY": "", "SMTP_FROM": ""})
        self.env.start()
        db.reset_for_tests()
        import accounts

        self.accounts = accounts
        self.outbox: list = []
        email_sender.capture(self.outbox)
        # Every account test starts with one admin already there, so the accounts under test are ordinary members.
        self.owner = accounts.create_user("owner", PASSWORD, "Owner")

    def tearDown(self) -> None:
        email_sender.capture(None)
        db.reset_for_tests()
        self.env.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # helpers ----------------------------------------------------------------------------------------------
    def make(self, email: str = "Asha.Verma@Example.com", name: str = "Asha Verma", password: str = PASSWORD):
        return self.accounts.create_account(name, email, password)

    def rows(self, table: sa.Table) -> list:
        with db.db_conn() as conn:
            return [dict(r._mapping) for r in conn.execute(sa.select(table)).all()]

    def last_code(self) -> str:
        return self.outbox[-1]["code"]

    def age_codes(self, seconds: int) -> None:
        """Move every stored code `seconds` into the past (instead of sleeping)."""
        t = db.password_reset_codes
        with db.db_conn() as conn:
            conn.execute(sa.update(t).values(created_at=t.c.created_at - seconds, expires_at=t.c.expires_at - seconds))


class CreateAccountAndSignIn(AuthTestCase):
    def test_three_fields_make_an_account_with_a_derived_username(self) -> None:
        user = self.make()
        self.assertEqual(user["email"], "asha.verma@example.com")  # normalized
        self.assertEqual(user["display_name"], "Asha Verma")
        self.assertEqual(user["auth"], "local")
        self.assertEqual(user["role"], "member")
        self.assertRegex(user["username"], self.accounts.USERNAME_RE)
        self.assertNotIn("password", user)  # public record: no hash
        stored = next(r for r in self.rows(db.users) if r["id"] == user["id"])
        self.assertTrue(stored["record"].count("scrypt$"))
        self.assertNotIn(PASSWORD, stored["record"])

    def test_usernames_stay_unique_for_the_same_local_part(self) -> None:
        a = self.make("asha@one.example")
        b = self.make("asha@two.example")
        self.assertNotEqual(a["username"], b["username"])
        short = self.make("a@x.example")
        self.assertRegex(short["username"], self.accounts.USERNAME_RE)

    def test_duplicate_email_is_refused_in_any_case(self) -> None:
        self.make()
        with self.assertRaises(ValueError) as ctx:
            self.make("  ASHA.VERMA@example.COM ", name="Someone Else")
        self.assertEqual(str(ctx.exception), self.accounts.DUPLICATE_EMAIL)
        self.assertEqual(str(ctx.exception),
                         "An account with this email already exists. Please Sign in or use Forgot password?")

    def test_inputs_are_validated(self) -> None:
        for name, email, password in (("", "a@b.example", PASSWORD), ("Asha", "not-an-email", PASSWORD),
                                      ("Asha", "a@b", PASSWORD), ("Asha", "a..b@c.example", PASSWORD),
                                      ("Asha", "a@b.example", "short1"), ("Asha", "a@b.example", "longpassword")):
            with self.subTest(email=email, password=password), self.assertRaises(ValueError):
                self.accounts.create_account(name, email, password)

    def test_sign_in_with_email_in_any_case(self) -> None:
        made = self.make()
        user, error = self.accounts.authenticate("  ASHA.verma@EXAMPLE.com ", PASSWORD)
        self.assertEqual(error, "")
        self.assertEqual(user["id"], made["id"])

    def test_wrong_password_points_to_forgot_password(self) -> None:
        self.make()
        for ident in ("asha.verma@example.com", "nobody@example.com"):  # same message: no account probing
            user, error = self.accounts.authenticate(ident, "Wrong-pass-1")
            self.assertIsNone(user)
            self.assertEqual(error, self.accounts.INVALID_LOGIN)
            self.assertIn("Forgot password?", error)

    def test_legacy_username_accounts_still_sign_in(self) -> None:
        legacy = self.accounts.create_user("old_timer", PASSWORD, "Old Timer", email="old@example.com")
        self.assertEqual(self.accounts.authenticate("old_timer", PASSWORD)[0]["id"], legacy["id"])
        self.assertEqual(self.accounts.authenticate("OLD_TIMER", PASSWORD)[0]["id"], legacy["id"])
        self.assertEqual(self.accounts.authenticate("Old@Example.com", PASSWORD)[0]["id"], legacy["id"])

    def test_five_wrong_passwords_lock_the_account(self) -> None:
        self.make()
        for _ in range(self.accounts.MAX_FAILED):
            self.accounts.authenticate("asha.verma@example.com", "Wrong-pass-1")
        user, error = self.accounts.authenticate("asha.verma@example.com", PASSWORD)
        self.assertIsNone(user)
        self.assertIn("Too many failed attempts", error)


class StaySignedIn(AuthTestCase):
    def test_token_round_trip_and_only_a_hash_is_stored(self) -> None:
        user = self.make()
        token = self.accounts.create_session(user["id"])
        self.assertGreaterEqual(len(token), 40)
        self.assertEqual(self.accounts.user_for_session(token)["id"], user["id"])
        stored = self.rows(db.auth_sessions)
        self.assertEqual(len(stored), 1)
        self.assertNotEqual(stored[0]["token_hash"], token)
        self.assertNotIn(token, repr(stored))
        self.assertEqual(stored[0]["expires_at"] - stored[0]["created_at"], 30 * 86400)

    def test_unknown_malformed_and_expired_tokens_fail(self) -> None:
        user = self.make()
        for bad in (None, "", "short", "x" * 300, "bad token with spaces and enough length!!", "A" * 43):
            self.assertIsNone(self.accounts.user_for_session(bad))
        token = self.accounts.create_session(user["id"])
        with db.db_conn() as conn:
            conn.execute(sa.update(db.auth_sessions).values(expires_at=int(time.time()) - 1))
        self.assertIsNone(self.accounts.user_for_session(token))
        self.assertEqual(self.rows(db.auth_sessions), [])  # an expired row is removed when seen

    def test_sign_out_revokes_the_token(self) -> None:
        user = self.make()
        token = self.accounts.create_session(user["id"])
        self.accounts.revoke_session(token)
        self.assertIsNone(self.accounts.user_for_session(token))

    def test_new_password_signs_out_other_browsers_only(self) -> None:
        user = self.make()
        here, there = self.accounts.create_session(user["id"]), self.accounts.create_session(user["id"])
        self.accounts.change_password(user["id"], PASSWORD, "Brand-new-pass9", keep_token=here)
        self.assertIsNotNone(self.accounts.user_for_session(here))
        self.assertIsNone(self.accounts.user_for_session(there))

    def test_sessions_never_reopen_single_sign_on_or_deleted_accounts(self) -> None:
        sso = self.accounts.sso_user("sso.person@example.com", "SSO Person", subject="sub-1", email_verified=True)
        self.assertIsNone(self.accounts.user_for_session(self.accounts.create_session(sso["id"])))
        user = self.make()
        token = self.accounts.create_session(user["id"])
        self.accounts.delete_user(user["id"])
        self.assertIsNone(self.accounts.user_for_session(token))


class ForgotPasswordCode(AuthTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.user = self.make()
        self.email = "asha.verma@example.com"

    def request(self, email: str = None):
        return self.accounts.request_password_code(email or self.email)

    def test_code_is_sent_six_digits_and_only_hashed_in_the_database(self) -> None:
        sent, message, wait = self.request("  Asha.Verma@EXAMPLE.com ")
        self.assertTrue(sent)
        self.assertEqual(message, "If an account exists for that email, we've sent a 6-digit code.")
        self.assertEqual(wait, 60)
        self.assertEqual(len(self.outbox), 1)
        mail = self.outbox[0]
        self.assertEqual(mail["to"], self.email)
        self.assertRegex(mail["code"], r"^\d{6}$")
        for part in (mail["text"], mail["html"]):
            self.assertIn(mail["code"], part)
            self.assertIn("Expires in 10 minutes", part)
            self.assertIn("If you didn't request this, ignore this email.", part)
        rows = self.rows(db.password_reset_codes)
        self.assertEqual(len(rows), 1)
        self.assertNotIn(mail["code"], repr(rows))  # never plaintext
        self.assertTrue(rows[0]["code_hash"].startswith("scrypt$"))
        self.assertNotIn(self.email, repr(rows))     # the email is stored only as a hash
        self.assertEqual(rows[0]["expires_at"] - rows[0]["created_at"], 600)

    def test_codes_come_from_the_secure_generator(self) -> None:
        with mock.patch.object(self.accounts.secrets, "randbelow", return_value=42) as rb:
            self.assertEqual(self.accounts.new_otp(), "000042")
        rb.assert_called_once_with(10 ** 6)

    def test_unknown_email_gets_the_same_answer_and_no_email(self) -> None:
        sent, message, wait = self.request("nobody@example.com")
        self.assertEqual((sent, message, wait), (True, self.accounts.OTP_SENT, 60))
        self.assertEqual(self.outbox, [])
        again = self.request("nobody@example.com")  # the cooldown applies the same way
        self.assertFalse(again[0])
        self.assertIn("Please wait", again[1])

    def test_sixty_second_cooldown_then_five_an_hour(self) -> None:
        self.assertTrue(self.request()[0])
        sent, message, wait = self.request()
        self.assertFalse(sent)
        self.assertIn("Please wait", message)
        self.assertTrue(0 < wait <= 60)
        for _ in range(4):
            self.age_codes(61)
            self.assertTrue(self.request()[0])
        self.age_codes(61)
        sent, message, _ = self.request()
        self.assertFalse(sent)
        self.assertIn("Too many codes", message)
        self.assertEqual(len(self.outbox), 5)

    def test_unconfigured_email_is_honest_and_creates_nothing(self) -> None:
        email_sender.capture(None)  # no SMTP / Resend set in this test's environment
        self.assertFalse(email_sender.configured())
        sent, message, _ = self.request()
        self.assertFalse(sent)
        self.assertEqual(message, "Email sending is not configured on this server yet.")
        self.assertEqual(self.rows(db.password_reset_codes), [])

    def test_a_failed_send_is_reported_and_its_code_never_works(self) -> None:
        with mock.patch.object(email_sender, "send_otp", side_effect=email_sender.EmailSendError("down")):
            sent, message, _ = self.request()
        self.assertFalse(sent)
        self.assertIn("couldn't send", message)
        self.assertTrue(all(r["used"] for r in self.rows(db.password_reset_codes)))

    def test_right_code_signs_in_once(self) -> None:
        self.request()
        code = self.last_code()
        user, error = self.accounts.verify_password_code(self.email.upper(), f" {code[:3]} {code[3:]} ")
        self.assertEqual(error, "")
        self.assertEqual(user["id"], self.user["id"])
        again, error = self.accounts.verify_password_code(self.email, code)  # single use
        self.assertIsNone(again)
        self.assertEqual(error, self.accounts.CODE_INVALID)

    def test_code_expires_after_ten_minutes(self) -> None:
        self.request()
        code = self.last_code()
        self.age_codes(10 * 60 + 1)
        user, error = self.accounts.verify_password_code(self.email, code)
        self.assertIsNone(user)
        self.assertIn("expired", error)

    def test_five_wrong_tries_kill_the_code(self) -> None:
        self.request()
        code = self.last_code()
        wrong = f"{(int(code) + 1) % 10 ** 6:06d}"
        for left in (4, 3, 2, 1):
            user, error = self.accounts.verify_password_code(self.email, wrong)
            self.assertIsNone(user)
            self.assertIn(f"{left} attempt", error)
        user, error = self.accounts.verify_password_code(self.email, wrong)
        self.assertIn("Too many wrong attempts", error)
        user, error = self.accounts.verify_password_code(self.email, code)  # even the right code is dead now
        self.assertIsNone(user)

    def test_only_the_newest_code_works(self) -> None:
        self.request()
        first = self.last_code()
        self.age_codes(61)
        self.request()
        second = self.last_code()
        if first != second:
            self.assertIsNone(self.accounts.verify_password_code(self.email, first)[0])
        self.assertEqual(self.accounts.verify_password_code(self.email, second)[0]["id"], self.user["id"])

    def test_malformed_codes_are_refused_without_spending_tries(self) -> None:
        self.request()
        for bad in ("", "12345", "1234567", "abcdef"):
            self.assertIn("6-digit", self.accounts.verify_password_code(self.email, bad)[1])
        self.assertEqual(self.rows(db.password_reset_codes)[0]["attempts"], 0)

    def test_optional_new_password_after_the_code(self) -> None:
        self.request()
        user, _ = self.accounts.verify_password_code(self.email, self.last_code())
        here = self.accounts.create_session(user["id"])
        other = self.accounts.create_session(user["id"])
        self.accounts.set_password_after_code(user["id"], "Fresh-start-77", keep_token=here)
        self.assertIsNone(self.accounts.authenticate(self.email, PASSWORD)[0])
        self.assertEqual(self.accounts.authenticate(self.email, "Fresh-start-77")[0]["id"], user["id"])
        self.assertIsNotNone(self.accounts.user_for_session(here))
        self.assertIsNone(self.accounts.user_for_session(other))
        with self.assertRaises(ValueError):
            self.accounts.set_password_after_code(user["id"], "weak")

    def test_skipping_the_new_password_keeps_the_old_one_and_the_session(self) -> None:
        self.request()
        user, _ = self.accounts.verify_password_code(self.email, self.last_code())
        token = self.accounts.create_session(user["id"])
        self.assertEqual(self.accounts.user_for_session(token)["id"], user["id"])
        self.assertEqual(self.accounts.authenticate(self.email, PASSWORD)[0]["id"], user["id"])

    def test_a_right_code_clears_a_password_lockout(self) -> None:
        for _ in range(self.accounts.MAX_FAILED):
            self.accounts.authenticate(self.email, "Wrong-pass-1")
        self.request()
        self.accounts.verify_password_code(self.email, self.last_code())
        self.assertIsNotNone(self.accounts.authenticate(self.email, PASSWORD)[0])

    def test_single_sign_on_accounts_get_no_code(self) -> None:
        self.accounts.sso_user("google.user@example.com", "G User", subject="sub-g", email_verified=True)
        self.assertTrue(self.request("google.user@example.com")[0])
        self.assertEqual(self.outbox, [])

    def test_codes_never_reach_the_log(self) -> None:
        with self.assertLogs(level="DEBUG") as logs:
            self.request()
            logging_marker = __import__("logging").getLogger("satyasetu.test")
            logging_marker.debug("marker")  # assertLogs needs at least one record
        code = self.last_code()
        self.assertFalse(any(code in line for line in logs.output))


class AdminRuleUnchanged(AuthTestCase):
    def test_admin_emails_never_reach_password_accounts(self) -> None:
        with mock.patch.dict(os.environ, {"ADMIN_EMAILS": "boss@example.com"}):
            local = self.accounts.create_account("Boss Local", "boss@example.com", PASSWORD)
            self.assertEqual(local["role"], "member")
            self.assertFalse(self.accounts.unlimited_quota(local))
            self.assertFalse(self.accounts.unlimited_quota({**local, "role": "admin"}))  # even if promoted
            self.request_and_verify_keeps_member("boss@example.com")
            sso = self.accounts.sso_user("Boss@Example.com", "Boss", subject="sub-boss", email_verified=True)
            self.assertEqual(sso["role"], "admin")
            self.assertTrue(self.accounts.unlimited_quota(sso))
            unverified = self.accounts.sso_user("boss@example.com", "Boss 2", subject="sub-other",
                                                email_verified=None)
            self.assertFalse(self.accounts.unlimited_quota(unverified))

    def request_and_verify_keeps_member(self, email: str) -> None:
        self.age_codes(3600)
        self.accounts.request_password_code(email)
        user, _ = self.accounts.verify_password_code(email, self.last_code())
        self.assertEqual(user["role"], "member")
        self.assertFalse(self.accounts.unlimited_quota(user))

    def test_first_account_rule_without_a_list_is_unchanged(self) -> None:
        db.reset_for_tests()
        with mock.patch.dict(os.environ, {"DATABASE_URL": f"sqlite:///{(self.tmp / 'fresh.db').as_posix()}"}):
            first = self.accounts.create_account("First Person", "first@example.com", PASSWORD)
            second = self.accounts.create_account("Second Person", "second@example.com", PASSWORD)
        self.assertEqual(first["role"], "admin")
        self.assertEqual(second["role"], "member")


class SchemaAndSender(AuthTestCase):
    def test_tables_exist_and_missing_columns_are_added(self) -> None:
        names = set(sa.inspect(db.engine()).get_table_names())
        self.assertTrue({"auth_sessions", "password_reset_codes", "users"} <= names)
        with db.engine().begin() as conn:  # an older database: the table without a later nullable column
            conn.execute(sa.text('ALTER TABLE "auth_sessions" DROP COLUMN "last_seen"'))
        db._add_missing_columns(db.resolved_url())
        cols = {c["name"] for c in sa.inspect(db.engine()).get_columns("auth_sessions")}
        self.assertIn("last_seen", cols)

    def test_provider_choice_and_placeholders(self) -> None:
        email_sender.capture(None)
        self.assertEqual(email_sender.provider(), "")
        with mock.patch.dict(os.environ, {"SMTP_USER": "your-gmail@gmail.com", "SMTP_PASS": "your-app-password"}):
            self.assertEqual(email_sender.provider(), "")  # template placeholders count as not set
        with mock.patch.dict(os.environ, {"SMTP_USER": "me@gmail.com", "SMTP_PASS": "abcd efgh ijkl mnop"}):
            self.assertEqual(email_sender.provider(), "smtp")
        with mock.patch.dict(os.environ, {"RESEND_API_KEY": "re_test_123", "SMTP_FROM": "codes@mydomain.in"}):
            self.assertEqual(email_sender.provider(), "resend")

    def test_smtp_send_uses_starttls_and_never_leaks_the_login(self) -> None:
        email_sender.capture(None)
        env = {"SMTP_USER": "me@gmail.com", "SMTP_PASS": "abcd efgh ijkl mnop", "SMTP_PORT": "587"}
        with mock.patch.dict(os.environ, env), mock.patch.object(email_sender.smtplib, "SMTP") as smtp:
            server = smtp.return_value.__enter__.return_value
            email_sender.send_otp("to@example.com", "123456", "Asha")
            smtp.assert_called_once_with("smtp.gmail.com", 587, timeout=email_sender.TIMEOUT_S)
            server.starttls.assert_called_once()
            server.login.assert_called_once_with("me@gmail.com", "abcd efgh ijkl mnop")
            sent = server.send_message.call_args[0][0]
            self.assertIn("123456", sent["Subject"])
            server.send_message.side_effect = email_sender.smtplib.SMTPAuthenticationError(535, b"bad abcd efgh")
            with self.assertRaises(email_sender.EmailSendError) as ctx:
                email_sender.send_otp("to@example.com", "654321")
            self.assertNotIn("abcd", str(ctx.exception))
            self.assertNotIn("654321", str(ctx.exception))

    def test_offline_e2e_outbox_only_inside_its_temp_folder(self) -> None:
        email_sender.capture(None)
        outside = self.tmp / "outbox.jsonl"  # not a satyasetu_e2e_ folder: never written
        with mock.patch.object(email_sender, "_offline_test", return_value=True), \
                mock.patch.dict(os.environ, {"SATYASETU_E2E_OUTBOX": str(outside)}):
            self.assertEqual(email_sender.provider(), "offline-test")
            email_sender.send_otp("to@example.com", "111222")
        self.assertFalse(outside.exists())
        self.assertEqual(email_sender._e2e_outbox[-1]["code"], "111222")


if __name__ == "__main__":
    unittest.main()
