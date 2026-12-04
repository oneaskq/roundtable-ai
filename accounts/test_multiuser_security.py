import ipaddress
import json
from unittest.mock import patch

import pyotp
from django.test import Client, TestCase, override_settings
from django.utils import timezone

from .models import DeviceSession, MFADevice, User
from .views import ip


PASSWORD = "SafePassword-2026!#"


class MultiUserSecurityTests(TestCase):
    def post(self, path, data=None, client=None, **extra):
        return (client or self.client).post(
            f"/api/auth/{path}",
            json.dumps(data or {}),
            content_type="application/json",
            **extra,
        )

    @override_settings(REGISTRATION_MODE="closed")
    def test_closed_registration_blocks_self_signup_and_reports_mode(self):
        me = self.client.get("/api/auth/me").json()
        self.assertEqual(me["registration_mode"], "closed")
        response = self.post("register", {"email": "blocked@example.com", "password": PASSWORD})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["code"], "registration_closed")
        self.assertFalse(User.objects.filter(email="blocked@example.com").exists())

    @override_settings(REGISTRATION_MODE="invite", REGISTRATION_INVITE_CODE="INVITE-2026-SECRET")
    def test_invite_registration_requires_valid_code_and_throttles_guesses(self):
        missing = self.post("register", {"email": "u1@example.com", "password": PASSWORD})
        self.assertEqual(missing.status_code, 403)
        self.assertEqual(missing.json()["code"], "invalid_invite")
        wrong = self.post("register", {"email": "u1@example.com", "password": PASSWORD, "invite_code": "wrong"})
        self.assertEqual(wrong.status_code, 403)
        self.assertEqual(wrong.json()["code"], "invalid_invite")
        ok = self.post("register", {
            "email": "invited@example.com",
            "password": PASSWORD,
            "invite_code": "INVITE-2026-SECRET",
        })
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(User.objects.filter(email="invited@example.com").exists())

    @override_settings(REGISTRATION_MODE="unexpected")
    def test_unknown_registration_mode_fails_closed(self):
        response = self.post("register", {"email": "failclosed@example.com", "password": PASSWORD})
        self.assertEqual(response.status_code, 403)

    def test_trusted_proxy_ip_extraction_ignores_spoofed_headers(self):
        from django.test import RequestFactory
        rf = RequestFactory()
        req = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="1.2.3.4, 198.51.100.7, 10.0.0.9")
        # Without TRUSTED_PROXY_NETS, X-Forwarded-For is ignored.
        with override_settings(TRUSTED_PROXY_NETS=()):
            self.assertEqual(ip(req), "10.0.0.5")
        # With TRUSTED_PROXY_NETS matching the peer and inner hop, the real edge client IP is extracted.
        with override_settings(TRUSTED_PROXY_NETS=(ipaddress.ip_network("10.0.0.0/8"),)):
            self.assertEqual(ip(req), "198.51.100.7")
            untrusted = rf.get("/", REMOTE_ADDR="203.0.113.10", HTTP_X_FORWARDED_FOR="198.51.100.7")
            self.assertEqual(ip(untrusted), "203.0.113.10")
            malformed = rf.get("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="198.51.100.7, not-an-ip")
            self.assertEqual(ip(malformed), "10.0.0.5")

    def test_mfa_enable_and_verify_rotate_session_key(self):
        user = User.objects.create_user("rotate@example.com", PASSWORD)
        self.post("login", {"email": user.email, "password": PASSWORD})
        before_enable = self.client.session.session_key
        setup = self.post("mfa/setup", {"password": PASSWORD}).json()
        with patch("accounts.views.time.time", return_value=1700000000):
            res = self.post("mfa/enable", {"code": pyotp.TOTP(setup["secret"]).at(1700000000)})
        self.assertEqual(res.status_code, 200)
        after_enable = self.client.session.session_key
        self.assertNotEqual(before_enable, after_enable)
        self.assertTrue(DeviceSession.objects.filter(user=user, session_key=after_enable, revoked_at__isnull=True).exists())

        self.post("logout")
        self.post("login", {"email": user.email, "password": PASSWORD})
        before_verify = self.client.session.session_key
        with patch("accounts.views.time.time", return_value=1700000060):
            res = self.post("mfa/verify", {"code": pyotp.TOTP(setup["secret"]).at(1700000060)})
        self.assertEqual(res.status_code, 200)
        after_verify = self.client.session.session_key
        self.assertNotEqual(before_verify, after_verify)
        self.assertTrue(DeviceSession.objects.filter(user=user, session_key=after_verify, revoked_at__isnull=True).exists())

    def test_password_reset_confirm_throttles_repeated_invalid_tokens(self):
        for _ in range(5):
            res = self.post("password-reset/confirm", {"uid": "MQ", "token": "bad-token", "password": PASSWORD})
            self.assertEqual(res.status_code, 400)
        blocked_res = self.post("password-reset/confirm", {"uid": "MQ", "token": "bad-token", "password": PASSWORD})
        self.assertEqual(blocked_res.status_code, 429)

    @override_settings(
        EMAIL_DELIVERY_ENABLED=True,
        EMAIL_BACKEND="django.core.mail.backends.smtp.EmailBackend",
        EMAIL_HOST="mail.example.com",
        EMAIL_USE_TLS=True,
        EMAIL_USE_SSL=False,
        DEFAULT_FROM_EMAIL="roundtable@example.com",
        PUBLIC_BASE_URL="https://roundtable.example.com",
        TRUSTED_PROXY_NETS=(ipaddress.ip_network("10.0.0.0/8"),),
    )
    @patch("accounts.views.send_mail", return_value=1)
    def test_password_reset_request_throttles_per_email_across_ips(self, _send):
        User.objects.create_user("target@example.com", PASSWORD)
        for index in range(5):
            res = self.post(
                "password-reset/request",
                {"email": "target@example.com"},
                REMOTE_ADDR="10.0.0.1",
                HTTP_X_FORWARDED_FOR=f"198.51.100.{index + 1}",
            )
            self.assertEqual(res.status_code, 200)
        blocked_res = self.post(
            "password-reset/request",
            {"email": "target@example.com"},
            REMOTE_ADDR="10.0.0.1",
            HTTP_X_FORWARDED_FOR="198.51.100.99",
        )
        self.assertEqual(blocked_res.status_code, 429)
