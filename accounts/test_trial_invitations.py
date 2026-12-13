from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.management import call_command, CommandError
from django.db import IntegrityError
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import TrialInvitation, User
from .trial_invitations import issue


@override_settings(INVITED_TRIAL=True, REGISTRATION_MODE='invite', REGISTRATION_INVITE_CODE='unused-shared-code')
class TrialInvitationTests(TestCase):
    email = 'invited@example.org'

    def register(self, code, **kwargs):
        return self.client.post('/api/auth/register', {
            'email': self.email, 'password': 'ExamplePass2026!', 'invite_code': code, **kwargs,
        }, content_type='application/json')

    def test_email_bound_single_use_and_no_legacy_backdoor(self):
        code = issue(' Invited@EXAMPLE.org ', 48)
        fields = str(TrialInvitation.objects.values().get())
        self.assertNotIn(code, fields)
        self.assertNotIn(self.email, fields)
        self.assertTrue(self.client.get('/api/auth/me').json()['invited_trial'])
        for bad in ('unused-shared-code', '其他邀请码', '', [], code + 'a'):
            response = self.register(bad)
            self.assertEqual(response.status_code, 403, response.content)
            self.assertNotIn(code, str(response.content))
        self.assertEqual(self.register(code, email='wrong@example.org').status_code, 403)
        self.assertEqual(self.register(code, password='weak').status_code, 400)
        self.assertEqual(self.register(' ' + code + ' ').status_code, 201)
        self.assertFalse(self.client.get('/api/memories').json()['enabled'])
        self.assertEqual(TrialInvitation.objects.get().token_hash, '')
        self.client.logout()
        self.assertEqual(self.register(code).status_code, 403)
        self.assertEqual(User.objects.count(), 1)
        with self.assertRaises(CommandError):
            call_command('invite_trial', self.email, stdout=StringIO())

    def test_reissue_revocation_and_expiry(self):
        out = StringIO()
        call_command('invite_trial', self.email, '--hours', '24', stdout=out)
        original = out.getvalue().strip()
        self.assertTrue(original)
        replacement = issue(self.email, 1)
        self.assertNotEqual(original, replacement)
        self.assertEqual(self.register(original).status_code, 403)
        call_command('invite_trial', self.email, '--revoke', stdout=StringIO())
        self.assertEqual(self.register(replacement).status_code, 403)
        expired = issue(self.email, 1)
        TrialInvitation.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.register(expired).status_code, 403)
        self.assertFalse(User.objects.exists())
        for value in ('0', '169'):
            with self.assertRaises(CommandError):
                call_command('invite_trial', self.email, '--hours', value, stdout=StringIO())

    def test_account_failure_rolls_back_redemption(self):
        code = issue(self.email, 1)
        with patch.object(User.objects, 'create_user', side_effect=IntegrityError):
            self.assertEqual(self.register(code).status_code, 409)
        self.assertIsNone(TrialInvitation.objects.get().redeemed_at)
        self.assertEqual(self.register(code).status_code, 201)

    def test_closed_or_inconsistent_policy_cannot_open_signup(self):
        code = issue(self.email, 1)
        for mode in ('closed', 'open', 'unknown'):
            with self.settings(REGISTRATION_MODE=mode):
                self.assertEqual(self.client.get('/api/auth/me').json()['registration_mode'], 'closed')
                self.assertEqual(self.register(code).json()['code'], 'registration_closed')
                with self.assertRaises(CommandError):
                    call_command('invite_trial', self.email, stdout=StringIO())
        self.assertEqual(self.register(code).status_code, 201)

    def test_trial_page_communicates_data_use_without_local_setup(self):
        response = self.client.get('/')
        self.assertContains(response, '受邀试用')
        self.assertContains(response, '新账号默认关闭跨对话记忆')
        self.assertNotContains(response, '配置模型.cmd')
        self.assertNotContains(response, '本地内测')
        self.assertNotContains(response, '管理员配好的默认模型')
