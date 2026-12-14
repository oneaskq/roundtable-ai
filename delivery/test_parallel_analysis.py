"""Threaded provider simulation: no network, no ORM access from workers."""
import json
import threading
import time
import uuid
from dataclasses import replace
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TransactionTestCase

from .decision_team_engine import _parallel_analyses, make_state, run_decision
from .decision_recovery import retry_details
from .background import process_next_run
from .models import AgentStep, TeamRun
from .provider import ProviderError
from .test_decision_team import connections, fixture
from workspace.models import Conversation, Message, SourceMaterial, Task
from workspace.sources import sources_revision


class ParallelAnalysisTests(SimpleTestCase):
    def setUp(self):
        self.team = connections()
        self.state = make_state(self.team, [])
        self.state.update(phase='confirmed', brief={'goal': '比较方案', 'unknowns': '', 'assumptions': ''})
        self.main_thread = threading.get_ident()

    def test_serial_and_parallel_discussions_use_fast_member_calls_and_full_synthesis(self):
        kimi = replace(self.team['challenger'], model='kimi-k3.1-pro')
        qwen = replace(self.team['reviewer'], model='qwen3.7-plus', reasoning_effort='low', service_platform='bailian')
        team = dict(self.team, challenger=kimi, reviewer=qwen, verifier=kimi, synthesizer=qwen)

        for parallel in (False, True):
            with self.subTest(parallel=parallel):
                state = make_state(team, [])
                state.update(phase='confirmed', brief=self.state['brief'].copy())
                stages, payloads = {}, {}

                def before(stage, label, connection):
                    stages[connection.model] = stage

                def transport(connection, endpoint, payload, **kwargs):
                    stage = stages[connection.model]
                    payloads[stage] = payload
                    message = {'role': 'assistant', 'content': json.dumps(fixture(stage), ensure_ascii=False)}
                    return {'choices': [{'finish_reason': 'stop', 'message': message}]}

                with patch('delivery.provider._request', side_effect=transport):
                    run_decision([{'role': 'user', 'content': '比较方案'}], team, state,
                                 before, lambda *_: None, lambda _: None, parallel_analysis=parallel)
                self.assertEqual(state['phase'], 'completed')
                for stage in ('analysis', 'review', 'response'):
                    self.assertEqual(payloads[stage + '_p2']['reasoning_effort'], 'low')
                    self.assertEqual(payloads[stage + '_p3']['thinking_budget'], 512)
                self.assertEqual(payloads['synthesizer']['thinking_budget'], 2048)

    def test_three_requests_overlap_and_share_frozen_input(self):
        barrier = threading.Barrier(3, timeout=2)
        packets, workers, authorized = [], [], []

        def before(stage, label, connection):
            self.assertEqual(threading.get_ident(), self.main_thread)
            authorized.append(stage)

        def generate(messages, **kwargs):
            packets.append(messages[0]['content'])
            workers.append(threading.get_ident())
            barrier.wait()
            time.sleep(0.12)
            return '{}'

        started = time.monotonic()
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            result = _parallel_analyses(self.state['participants'], self.team, {'goal': '相同输入'}, '分析',
                                        before, lambda: None, lambda: 3)
        elapsed = time.monotonic() - started
        self.assertEqual(len(result), 3)
        self.assertEqual(len(set(packets)), 1)
        self.assertEqual(len(set(workers)), 3)
        self.assertNotIn(self.main_thread, workers)
        self.assertEqual(authorized, ['analysis_p1', 'analysis_p2', 'analysis_p3'])
        self.assertLess(elapsed, 0.34)

    def test_parallel_writes_are_ordered_and_evidence_ids_stable(self):
        stage = ''
        stages, committed, packets = [], [], []
        barrier = threading.Barrier(3, timeout=2)
        fast_committed = threading.Event()
        mapping = {'deepseek': 'p1', 'kimi': 'p2', 'qwen': 'p3'}

        def before(current, label, connection):
            nonlocal stage
            self.assertEqual(threading.get_ident(), self.main_thread)
            stage = current
            stages.append(current)

        def after(current, output):
            self.assertEqual(threading.get_ident(), self.main_thread)
            committed.append(current)
            if current == 'analysis_p3':
                fast_committed.set()

        def generate(messages, **kwargs):
            if '只依据同一份问题说明独立分析' in kwargs['system_instruction']:
                packets.append(messages[0]['content'])
                part = mapping[kwargs['connection'].provider]
                barrier.wait()
                if part == 'p1' and not fast_committed.wait(2):
                    raise AssertionError('fast member was not published before slow member finished')
                value = fixture('analysis_' + part)
                quote = {'p1': '报价100元', 'p2': '预算200元', 'p3': '限期30天'}[part]
                value['claims'][0]['evidence'] = [{'source': 'U1', 'quote': quote, 'scope': '用户提供条件'}]
            else:
                value = fixture(stage)
            return json.dumps(value, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            run_decision([{'role': 'user', 'content': '报价100元，预算200元，限期30天'}], self.team, self.state,
                         before, after, lambda _: None, parallel_analysis=True)
        self.assertEqual(len(set(packets)), 1)
        self.assertLess(committed.index('analysis_p3'), committed.index('analysis_p1'))
        self.assertEqual([a['participant'] for a in self.state['analyses']], ['p1', 'p2', 'p3'])
        self.assertEqual([a['claims'][0]['evidence_ids'] for a in self.state['analyses']], [['E1'], ['E2'], ['E3']])

    def test_failure_does_not_commit_late_outputs_or_replay(self):
        barrier = threading.Barrier(3, timeout=2)
        release = threading.Event()
        calls = []

        def generate(messages, **kwargs):
            calls.append(kwargs['connection'].provider)
            barrier.wait()
            if kwargs['connection'].provider == 'kimi':
                raise ProviderError('模拟失败')
            release.wait(2)
            return '{}'

        try:
            with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
                with self.assertRaises(ProviderError):
                    _parallel_analyses(self.state['participants'], self.team, {}, '分析',
                                       lambda *_: None, lambda: None, lambda: 3)
        finally:
            release.set()
        self.assertCountEqual(calls, ['deepseek', 'kimi', 'qwen'])
        self.assertEqual(self.state['analyses'], [])

    def test_cancellation_rejects_returned_batch_before_any_state_write(self):
        barrier = threading.Barrier(3, timeout=2)
        committed = []

        def generate(messages, **kwargs):
            barrier.wait()
            return json.dumps(fixture('analysis_p1'), ensure_ascii=False)

        def after(stage, output):
            raise ProviderError('本轮已暂停')

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            with self.assertRaises(ProviderError):
                run_decision([{'role': 'user', 'content': '比较方案'}], self.team, self.state,
                             lambda *_: None, after, lambda value: committed.append(value['phase']),
                             parallel_analysis=True)
        self.assertEqual(self.state['analyses'], [])
        self.assertEqual(committed, ['analysis'])

    def test_cancel_after_fast_result_does_not_accept_slow_late_results(self):
        barrier = threading.Barrier(3, timeout=2)
        release = threading.Event()
        finished = threading.Event()
        guard = threading.Lock()
        late = []
        attempts = []

        def generate(messages, **kwargs):
            provider = kwargs['connection'].provider
            barrier.wait()
            if provider != 'deepseek':
                release.wait(2)
                with guard:
                    late.append(provider)
                    if len(late) == 2:
                        finished.set()
            return json.dumps(fixture('analysis_p1'), ensure_ascii=False)

        def after(stage, output):
            attempts.append(stage)
            raise ProviderError('本轮已暂停')

        try:
            with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
                with self.assertRaises(ProviderError):
                    run_decision([{'role': 'user', 'content': '比较方案'}], self.team, self.state,
                                 lambda *_: None, after, lambda _: None, parallel_analysis=True)
        finally:
            release.set()
            self.assertTrue(finished.wait(3))
        self.assertEqual(attempts, ['analysis_p1'])
        self.assertEqual(self.state['analyses'], [])


class ParallelDatabaseTests(TransactionTestCase):
    def test_background_run_uses_parallel_providers_and_sequential_database_updates(self):
        self.run_parallel()

    def test_only_unfinished_analyses_are_retried_after_explicit_confirmation(self):
        self.run_parallel(interrupted=('analysis_p1',))

    def test_out_of_order_completed_sibling_survives_multiple_invalid_results(self):
        self.run_parallel(interrupted=('analysis_p1', 'analysis_p3'))

    def test_connection_drop_keeps_slow_valid_analyses_and_needs_owner_confirmation(self):
        self.run_parallel(interrupted=('analysis_p2',), transport_error=True)

    def run_parallel(self, interrupted=(), *, transport_error=False):
        user = get_user_model().objects.create_user(email='parallel@example.test', password='ExamplePass123!')
        self.client.force_login(user)
        conversation = Conversation.objects.create(owner=user, title='讨论')
        Message.objects.create(conversation=conversation, role='user', content='比较方案')
        task = Task.objects.create(owner=user, conversation=conversation, goal='比较方案', status='waiting')
        team = connections()
        team['reviewer'] = replace(team['reviewer'], model='qwen3.7-plus')
        barrier = threading.Barrier(3, timeout=3)
        worker_threads = []
        payload_styles = {}
        analysis_calls = []
        continuing = False

        def transport(connection, endpoint, payload, **kwargs):
            system = payload['messages'][0]['content']
            if '只依据同一份问题说明独立分析' in system:
                worker_threads.append(threading.get_ident())
                stage = 'analysis_' + {'deepseek': 'p1', 'kimi': 'p2', 'qwen': 'p3'}[connection.provider]
                analysis_calls.append(stage)
                if not continuing:
                    barrier.wait()
                self.assertEqual('用户确认继续之前中断的讨论' in system, continuing)
                self.assertNotIn('p2 的条件建议', payload['messages'][-1]['content'])
            else:
                stage = AgentStep.objects.get(status='running').role
            payload_styles[stage] = '用英文回复、回答简短一些' in system
            if not continuing and stage in interrupted:
                if transport_error:
                    raise ProviderError('连接失败。', diagnostic_code='transport_error')
                return {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '{"claims":'}}]}
            return {'choices': [{'finish_reason': 'stop', 'message': {
                'role': 'assistant', 'content': json.dumps(fixture(stage), ensure_ascii=False)}}]}

        body = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
                'expected_team': 'a' * 64, 'workflow': 'decision_v1', 'delivery_mode': 'text',
                'expected_max_calls': 14, 'expected_task': str(task.id),
                'expected_task_updated_at': task.updated_at.isoformat(),
                'expected_sources': sources_revision(SourceMaterial.objects.filter(conversation=conversation))}
        with patch('delivery.team_config.resolve_team', return_value=team), \
             patch('delivery.team_config.team_summary', return_value={'readiness': 'available', 'revision': 'a' * 64}), \
             patch('delivery.provider._request', side_effect=transport):
            response = self.client.post(f'/api/conversations/{conversation.id}/collaborate',
                                        json.dumps(body), content_type='application/json')
            self.assertEqual(response.status_code, 202)
            process_next_run()
            run = TeamRun.objects.get()
            self.assertEqual(self.client.post(f'/api/conversations/{conversation.id}', {
                'content': '用英文回答，回答短一点', 'client_message_id': str(uuid.uuid4())},
                content_type='application/json').status_code, 201)
            response = self.client.post(f'/api/conversations/{conversation.id}/confirm-decision',
                json.dumps({'run_id': str(run.id), 'answer': '优先速度', 'confirm_continue': True,
                            'expected_max_calls': 14}), content_type='application/json')
            self.assertEqual(response.status_code, 202)
            process_next_run()
            if interrupted:
                run.refresh_from_db()
                self.assertEqual(run.status, 'failed')
                self.assertEqual(len(analysis_calls), 3)
                completed = run.steps.filter(status='completed', role__startswith='analysis_')
                saved = dict(completed.values_list('role', 'public_order'))
                self.assertEqual(set(saved), set(analysis_calls) - set(interrupted))
                self.assertEqual(retry_details(run)['needed'], 4 + len(interrupted))
                self.assertEqual(retry_details(run).get('kind'), 'temporary_provider' if transport_error else None)
                self.assertFalse(run.steps.filter(role__startswith='review_', status='completed').exists())
                url = f'/api/conversations/{conversation.id}/runs/{run.pk}/continue'
                request = {'revision': run.updated_at.isoformat(), 'confirm_cost': False}
                self.assertEqual(self.client.post(url, request, content_type='application/json').status_code, 400)
                continuing = True
                request['confirm_cost'] = True
                self.assertEqual(self.client.post(url, request, content_type='application/json').status_code, 202)
                self.assertEqual(self.client.post(url, request, content_type='application/json').status_code, 409)
                process_next_run()
                self.assertCountEqual(analysis_calls[3:], interrupted)
                self.assertEqual(saved, dict(completed.filter(role__in=saved).values_list('role', 'public_order')))
                run.refresh_from_db()
                self.assertEqual([a['participant'] for a in run.decision_state['analyses']], ['p1', 'p2', 'p3'])
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 12 + len(interrupted)), run.error)
        self.assertEqual(len(set(worker_threads[:3])), 3)
        self.assertEqual(run.steps.filter(role__startswith='analysis_', status='completed').count(), 3)
        self.assertFalse(payload_styles['clarifier'])
        for stage in ('analysis', 'review', 'response'):
            self.assertTrue(all(payload_styles[f'{stage}_p{n}'] for n in (1, 2, 3)))
        self.assertTrue(payload_styles['synthesizer'])
