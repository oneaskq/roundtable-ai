"""End-to-end tests for per-user encrypted BYOK connections, team switching, and budget separation."""
import json
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings

from workspace.models import Conversation, Message, Task
from workspace.sources import sources_revision
from workspace.views import export_data
from .background import process_next_run
from .models import (
    AgentStep,
    GlobalRequestBudget,
    RequestBudget,
    TeamRun,
    UserProviderConnection,
    UserTeamConfig,
)
from .provider import ProviderError, ProviderReply
from .test_decision_team import fixture


PASSWORD = 'ExamplePass123!'


class UserBYOKTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.alice = User.objects.create_user(email='alice-byok@example.test', password=PASSWORD)
        self.bob = User.objects.create_user(email='bob-byok@example.test', password=PASSWORD)
        self.client.force_login(self.alice)

    def post(self, path, data=None):
        return self.client.post(path, json.dumps(data or {}), content_type='application/json')

    def save_and_verify(self, provider, model, api_key, *, region='cn', platform=''):
        res = self.post('/api/model-settings/connections', {
            'provider': provider,
            'model': model,
            'api_key': api_key,
            'service_region': region,
            'service_platform': platform,
        })
        self.assertEqual(res.status_code, 200, res.content)
        with patch('delivery.user_connections.generate_reply', return_value='已连通') as gen:
            vres = self.post(f'/api/model-settings/connections/{provider}/verify', {'confirm_cost': True})
        self.assertEqual(vres.status_code, 200, vres.content)
        return res.json(), vres.json(), gen

    def test_save_update_delete_encrypts_key_and_isolates_between_users(self):
        secret = 'sk-alice-private-key-9876543210'
        res = self.post('/api/model-settings/connections', {
            'provider': 'deepseek',
            'model': 'deepseek-chat',
            'api_key': secret,
        })
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertNotIn(secret, json.dumps(body))
        self.assertEqual(body['connection']['key_hint'], '****3210')
        self.assertFalse(body['connection']['verified'])

        row = UserProviderConnection.objects.get(owner=self.alice, provider='deepseek')
        self.assertNotIn(secret, row.encrypted_api_key)

        # Verify once, then change model without resending key -> preserves key, clears verified flag.
        with patch('delivery.user_connections.generate_reply', return_value='已连通') as gen:
            vres = self.post('/api/model-settings/connections/deepseek/verify', {'confirm_cost': True})
        self.assertEqual(vres.status_code, 200)
        self.assertEqual(gen.call_args.kwargs['connection'].api_key, secret)
        self.assertFalse(gen.call_args.kwargs['include_memories'])
        self.assertIsNotNone(gen.call_args.kwargs['on_text'])

        updated = self.post('/api/model-settings/connections', {
            'provider': 'deepseek',
            'model': 'deepseek-reasoner',
            'api_key': '',
        })
        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.json()['connection']['model'], 'deepseek-reasoner')
        self.assertFalse(updated.json()['connection']['verified'])
        self.assertEqual(updated.json()['connection']['key_hint'], '****3210')

        # Bob cannot view, verify, or delete Alice's connection.
        self.client.force_login(self.bob)
        bob_settings = self.client.get('/api/model-settings').json()
        self.assertEqual(bob_settings['connections'], [])
        self.assertEqual(self.post('/api/model-settings/connections/deepseek/verify', {'confirm_cost': True}).status_code, 404)
        self.assertEqual(self.client.delete('/api/model-settings/connections/deepseek').status_code, 404)
        self.assertTrue(UserProviderConnection.objects.filter(owner=self.alice, provider='deepseek').exists())

    def test_verify_requires_cost_consent_and_clears_verified_on_failure(self):
        self.post('/api/model-settings/connections', {
            'provider': 'deepseek',
            'model': 'deepseek-chat',
            'api_key': 'sk-test-verify-12345678',
        })
        with patch('delivery.user_connections.generate_reply') as gen:
            no_consent = self.post('/api/model-settings/connections/deepseek/verify', {})
            self.assertEqual(no_consent.status_code, 400)
            gen.assert_not_called()

        with patch('delivery.user_connections.generate_reply', return_value='已连通'):
            self.assertEqual(self.post('/api/model-settings/connections/deepseek/verify', {'confirm_cost': True}).status_code, 200)

        with patch('delivery.user_connections.generate_reply', side_effect=ProviderError('模型服务认证失败，请检查本地密钥。')):
            failed = self.post('/api/model-settings/connections/deepseek/verify', {'confirm_cost': True})
        self.assertEqual(failed.status_code, 502)
        self.assertNotIn('sk-test-verify-12345678', failed.content.decode('utf-8'))
        row = UserProviderConnection.objects.get(owner=self.alice, provider='deepseek')
        self.assertEqual(row.verified_fingerprint, '')

    def check_rotation_during_verify(self, *, old_probe_fails):
        provider = 'deepseek'
        model = 'deepseek-chat'
        self.save_and_verify(provider, model, 'sk-original-test-data')

        def rotate_and_verify(*args, **kwargs):
            self.save_and_verify(provider, model, 'sk-replacement-test-data')
            if old_probe_fails:
                raise ProviderError('旧连接不可用。')
            return '已连通'

        with patch('delivery.user_connections.generate_reply', side_effect=rotate_and_verify):
            response = self.post('/api/model-settings/connections/deepseek/verify', {'confirm_cost': True})
        self.assertEqual(response.status_code, 409, response.content)
        record = UserProviderConnection.objects.get(owner=self.alice, provider=provider)
        from .user_connections import build_user_connection
        current = build_user_connection(record)
        self.assertEqual(current.api_key, 'sk-replacement-test-data')
        self.assertEqual(record.connection_fingerprint, current.fingerprint)
        self.assertEqual(record.verified_fingerprint, current.fingerprint)

    def test_old_success_cannot_overwrite_rotated_key_verification(self):
        self.check_rotation_during_verify(old_probe_fails=False)

    def test_old_failure_cannot_clear_rotated_key_verification(self):
        self.check_rotation_during_verify(old_probe_fails=True)

    def test_qwen_validation_and_model_discovery(self):
        bad_region = self.post('/api/model-settings/connections', {
            'provider': 'qwen',
            'model': 'qwen3.7-plus',
            'api_key': 'sk-qwen-valid-key-1234',
            'service_platform': 'bailian',
            'service_region': 'ap-southeast-1',
        })
        self.assertEqual(bad_region.status_code, 400)

        bad_model = self.post('/api/model-settings/connections', {
            'provider': 'qwen',
            'model': 'qwen-unsupported-99',
            'api_key': 'sk-qwen-valid-key-1234',
            'service_platform': 'bailian',
            'service_region': 'cn-beijing',
        })
        self.assertEqual(bad_model.status_code, 400)

        qwen_models = self.post('/api/model-settings/models', {'provider': 'qwen'})
        self.assertEqual(qwen_models.status_code, 200)
        self.assertIn('qwen3.7-plus', qwen_models.json()['models'])

        with patch('delivery.model_settings_views.list_models', return_value=['deepseek-chat', 'deepseek-reasoner']) as lm:
            ds_models = self.post('/api/model-settings/models', {
                'provider': 'deepseek',
                'api_key': 'sk-list-models-12345678',
            })
        self.assertEqual(ds_models.status_code, 200)
        self.assertEqual(ds_models.json()['models'], ['deepseek-chat', 'deepseek-reasoner'])
        lm.assert_called_once()

    def test_personal_byok_team_runs_end_to_end_and_bypasses_shared_global_budget(self):
        self.check_personal_discussion(clarification=False)

    @override_settings(INVITED_TRIAL=True)
    def test_invited_customers_cannot_switch_to_server_keys_or_fall_back_after_deletion(self):
        from .connections import ConnectionError, get_connection, load_named_connection
        from .team_config import resolve_team_for_owner
        with patch('delivery.team_config.resolve_team', side_effect=AssertionError('server route')):
            for action in (get_connection, lambda: load_named_connection('deepseek'),
                           lambda: resolve_team_for_owner(self.alice, key_source='server')):
                with self.assertRaises(ConnectionError):
                    action()
            config = UserTeamConfig.objects.create(owner=self.alice, mode='server')
            models = self.client.get('/api/model-settings').json()
            self.assertTrue(models['personal_only'])
            self.assertEqual(models['mode'], 'personal')
            self.assertEqual(models['server_members'], [])
            self.assertFalse(models['server_available'])
            self.assertNotIn('切回', models['personal_hint'])
            self.assertEqual(self.post('/api/model-settings/team', {'mode': 'server'}).status_code, 403)
            self.save_and_verify('deepseek', 'deepseek-chat', 'sk-trial-ds-key-0001')
            some = self.client.get('/api/capabilities').json()
            self.assertEqual(some['key_source'], 'personal')
            self.assertFalse(some['team']['decision_ready'])
            self.assertNotIn('切回', some['team']['notice'])
            self.save_and_verify('kimi', 'kimi-k2.5', 'sk-trial-kimi-key-0002')
            self.assertTrue(self.client.get('/api/capabilities').json()['team']['decision_ready'])
            self.assertEqual(self.post('/api/model-settings/team', {'mode': 'personal'}).status_code, 200)
            deleted = self.client.delete('/api/model-settings/connections/kimi').json()
            self.assertEqual(deleted['settings']['mode'], 'personal')
            config.refresh_from_db()
            self.assertEqual(config.mode, 'personal')
            self.assertFalse(self.client.get('/api/capabilities').json()['team']['decision_ready'])
            self.client.force_login(self.bob)
            self.assertEqual(self.client.get('/api/model-settings').json()['connections'], [])
            self.assertFalse(self.client.get('/api/capabilities').json()['team']['decision_ready'])

    @override_settings(INVITED_TRIAL=True)
    def test_invited_customers_can_complete_a_personal_discussion(self):
        with patch('delivery.team_config.resolve_team', side_effect=AssertionError('server route')):
            self.check_personal_discussion(clarification=False)

    def test_personal_mention_and_confirmed_discussion_survive_exhausted_global_budget(self):
        self.check_personal_discussion(clarification=True)

    @override_settings(GLOBAL_HOURLY_REQUEST_LIMIT=1)
    def check_personal_discussion(self, *, clarification):
        # Cannot switch to personal mode before 2 providers are verified.
        self.assertEqual(self.post('/api/model-settings/team', {'mode': 'personal'}).status_code, 400)

        self.save_and_verify('deepseek', 'deepseek-chat', 'sk-alice-ds-key-0001')
        self.save_and_verify('kimi', 'kimi-k2.5', 'sk-alice-kimi-key-0002')

        # Switch Alice to personal BYOK mode.
        switched = self.post('/api/model-settings/team', {
            'mode': 'personal',
            'selected_providers': ['deepseek', 'kimi'],
        })
        self.assertEqual(switched.status_code, 200, switched.content)
        self.assertEqual(switched.json()['settings']['mode'], 'personal')
        self.assertTrue(switched.json()['settings']['personal_team_ready'])

        # Exhaust the server's shared global hourly budget completely!
        GlobalRequestBudget.objects.create(key=GlobalRequestBudget.SERVER_DEFAULT_KEY, attempts=1)

        # Alice's capabilities should report personal mode, team ready, and full personal quota (not blocked by global cap).
        caps = self.client.get('/api/capabilities').json()
        self.assertEqual(caps['key_source'], 'personal')
        self.assertTrue(caps['team']['decision_ready'])
        self.assertEqual(caps['team']['key_source'], 'personal')
        self.assertEqual(caps['hourly_budget']['remaining'], RequestBudget.HOURLY_LIMIT)

        # Create a conversation and run a full decision_v1 discussion using Alice's own keys.
        chat = Conversation.objects.create(owner=self.alice, title='个人密钥测试')
        Message.objects.create(conversation=chat, role='user', content='选择方案')
        task = Task.objects.create(owner=self.alice, conversation=chat, goal='选择方案', status='waiting')

        body = {
            'background': True,
            'client_request_id': str(uuid.uuid4()),
            'confirm_cost': True,
            'expected_team': caps['team']['revision'],
            'workflow': 'decision_v1',
            'delivery_mode': 'text',
            'expected_max_calls': 14,
            'expected_task': str(task.id),
            'expected_task_updated_at': task.updated_at.isoformat(),
            'expected_sources': sources_revision([]),
        }
        started = self.post(f'/api/conversations/{chat.id}/collaborate', body)
        self.assertEqual(started.status_code, 202, started.content)

        used_keys = set()
        per_call_usage = {'prompt_tokens': 7, 'completion_tokens': 3, 'total_tokens': 10}

        def fake_reply(messages, **kwargs):
            conn = kwargs['connection']
            used_keys.add((conn.provider, conn.api_key))
            stage = AgentStep.objects.get(status='running').role
            if stage.startswith('mention_'):
                self.assertEqual(conn.api_key, 'sk-alice-kimi-key-0002')
                return ProviderReply(json.dumps({'reply': '我会先比较费用。'}), usage=per_call_usage)
            val = fixture(stage)
            if stage == 'clarifier' and not clarification:
                val['questions'] = []
            elif stage == 'review_p1':
                val['findings'][0]['claim_id'] = 'P2C1'
            elif stage == 'review_p2':
                val['findings'][0]['claim_id'] = 'P1C1'
            elif stage == 'response_p1':
                val['responses'][0]['finding_id'] = 'R2'
            elif stage == 'response_p2':
                val['responses'][0]['finding_id'] = 'R1'
            return ProviderReply(json.dumps(val, ensure_ascii=False), usage=per_call_usage)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=fake_reply):
            self.assertIsNotNone(process_next_run())
            if clarification:
                run = TeamRun.objects.get(task=task)
                self.assertEqual(run.status, 'awaiting_input')
                queued = self.post(f'/api/conversations/{chat.id}/team-messages', {
                    'run_id': str(run.id), 'client_request_id': str(uuid.uuid4()),
                    'content': 'Kimi 怎么看？', 'target_provider': 'kimi', 'intent': 'clarification_mention',
                })
                self.assertEqual(queued.status_code, 201, queued.content)
                self.assertEqual(process_next_run(), run.id)
                self.assertEqual(run.interjections.get().status, 'answered')
                confirmed = self.post(f'/api/conversations/{chat.id}/confirm-decision', {
                    'run_id': str(run.id), 'answer': '优先成本。', 'confirm_continue': True,
                    'expected_max_calls': run.max_calls,
                })
                self.assertEqual(confirmed.status_code, 202, confirmed.content)
                self.assertEqual(process_next_run(), run.id)

        run = TeamRun.objects.get(task=task)
        self.assertEqual(run.status, 'completed')
        self.assertEqual(run.decision_state.get('key_source'), 'personal')
        self.assertEqual(run.decision_state['token_usage']['calls_with_usage'], run.calls_used)
        self.assertEqual(run.decision_state['token_usage']['total_tokens'], run.calls_used * 10)
        self.assertEqual(used_keys, {('deepseek', 'sk-alice-ds-key-0001'), ('kimi', 'sk-alice-kimi-key-0002')})
        # Shared server global budget MUST remain untouched at 1!
        self.assertEqual(GlobalRequestBudget.objects.get(key=GlobalRequestBudget.SERVER_DEFAULT_KEY).attempts, 1)

        # Bob has not configured a model. In the trial he also has no server fallback.
        self.client.force_login(self.bob)
        bob_caps = self.client.get('/api/capabilities').json()
        if bob_caps['personal_only']:
            self.assertEqual(bob_caps['key_source'], 'personal')
            self.assertFalse(bob_caps['team']['decision_ready'])
            self.assertEqual(bob_caps['hourly_budget']['remaining'], RequestBudget.HOURLY_LIMIT)
        else:
            self.assertEqual(bob_caps['key_source'], 'server')
            self.assertEqual(bob_caps['hourly_budget']['remaining'], 0)

    @override_settings(GLOBAL_HOURLY_REQUEST_LIMIT=1)
    def test_single_model_respond_uses_personal_key_without_touching_global_budget(self):
        self.save_and_verify('deepseek', 'deepseek-chat', 'sk-alice-single-0001')
        self.save_and_verify('kimi', 'kimi-k2.5', 'sk-alice-single-0002')
        self.assertEqual(self.post('/api/model-settings/team', {
            'mode': 'personal', 'selected_providers': ['deepseek', 'kimi'],
        }).status_code, 200)
        GlobalRequestBudget.objects.create(key=GlobalRequestBudget.SERVER_DEFAULT_KEY, attempts=1)

        caps = self.client.get('/api/capabilities').json()
        chat = Conversation.objects.create(owner=self.alice, title='单聊测试')
        Message.objects.create(conversation=chat, role='user', content='你好')
        Task.objects.create(owner=self.alice, conversation=chat, goal='你好', status='waiting')

        with patch('delivery.views.generate_reply', return_value='个人密钥回复') as gen:
            res = self.post(f'/api/conversations/{chat.id}/respond', {
                'confirm_cost': True,
                'expected_connection': caps['connection']['revision'],
            })
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(gen.call_args.kwargs['connection'].api_key, 'sk-alice-single-0001')
        self.assertEqual(GlobalRequestBudget.objects.get(key=GlobalRequestBudget.SERVER_DEFAULT_KEY).attempts, 1)

    def test_delete_connection_auto_falls_back_and_export_never_leaks_keys(self):
        secret_a = 'sk-secret-never-export-aaaa'
        secret_b = 'sk-secret-never-export-bbbb'
        self.save_and_verify('deepseek', 'deepseek-chat', secret_a)
        self.save_and_verify('kimi', 'kimi-k2.5', secret_b)
        self.post('/api/model-settings/team', {'mode': 'personal', 'selected_providers': ['deepseek', 'kimi']})

        exported = json.dumps(export_data(self.alice), ensure_ascii=False)
        self.assertNotIn(secret_a, exported)
        self.assertNotIn(secret_b, exported)

        # Removing one of the two verified connections safely falls back to server mode.
        del_res = self.client.delete('/api/model-settings/connections/kimi')
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(del_res.json()['settings']['mode'], 'server')
        self.assertEqual(UserTeamConfig.objects.get(owner=self.alice).mode, UserTeamConfig.MODE_SERVER)

        # Account deletion cascades and wipes remaining encrypted keys.
        self.alice.delete()
        self.assertFalse(UserProviderConnection.objects.exists())
        self.assertFalse(UserTeamConfig.objects.exists())
