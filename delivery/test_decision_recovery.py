import json
import uuid
from unittest.mock import patch

from django.test import TestCase
from .background import process_next_run
from .decision_recovery import retry_details
from .models import AgentStep, RequestBudget, TeamRun
from .provider import ProviderError
from . import test_decision_team as cases


class DecisionRecoveryTests(TestCase):
    setUp = cases.DecisionWorkflowTests.setUp
    submit = cases.DecisionWorkflowTests.submit
    confirm = cases.DecisionWorkflowTests.confirm

    def start_failure(self, generate, *, legacy=False, routine=False):
        seen = []

        def reply(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            seen.append(step.role)
            value = cases.fixture(step.role)
            if routine and step.role == 'review_p1':
                value['findings'][0].update(verdict='supported', important=False, categories=['fact'],
                                            calculation={'expression': '100*5', 'scope': '成本'})
            if step.role == 'response_p1' and not legacy:
                value['responses'][0]['finding_id'] = 'missing'
            return json.dumps(value, ensure_ascii=False)

        generate.side_effect = reply
        self.assertEqual(self.submit().status_code, 202)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(self.confirm(run)[0].status_code, 202)
        if legacy:
            with patch(
                'delivery.decision_team_engine._responses',
                side_effect=ProviderError('回应格式无效，本轮未标记完成。'),
            ):
                process_next_run()
        else:
            process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        return run

    def continue_run(self, run, confirm=True):
        return self.client.post(
            f'/api/conversations/{self.conversation.pk}/runs/{run.pk}/continue',
            {'revision': run.updated_at.isoformat(), 'confirm_cost': confirm},
            content_type='application/json',
        )

    @patch('delivery.decision_team_engine.generate_reply')
    def test_bad_response_retry_keeps_steps_and_enforces_budget_and_consent(self, generate):
        run = self.start_failure(generate)
        self.assertTrue(run.input_context)
        self.assertEqual(run.decision_state['_recovery']['stage'], 'response_p1')
        old_calls = run.calls_used
        self.assertEqual(self.continue_run(run, False).status_code, 400)
        RequestBudget.objects.filter(user=self.user).update(attempts=RequestBudget.HOURLY_LIMIT)
        self.assertEqual(self.continue_run(run).status_code, 429)
        RequestBudget.objects.filter(user=self.user).update(attempts=0)
        self.assertEqual(self.continue_run(run).status_code, 202)
        self.assertEqual(self.continue_run(run).status_code, 409)
        calls = []

        def valid_reply(*args, **kwargs):
            role = AgentStep.objects.get(status='running').role
            self.assertEqual('用户确认继续之前中断的讨论' in kwargs['system_instruction'], role == 'response_p1')
            calls.append(role)
            return json.dumps(cases.fixture(role), ensure_ascii=False)

        generate.side_effect = valid_reply
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(calls, ['response_p1', 'response_p2', 'response_p3', 'synthesizer'])
        self.assertEqual(run.calls_used, old_calls + len(calls))
        self.assertEqual(run.input_context, [])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_recovery_does_not_bill_or_schedule_an_already_skipped_agreement(self, generate):
        run = self.start_failure(generate, routine=True)
        self.assertEqual(run.decision_state['skipped_agreements'], ['p2'])
        self.assertEqual(retry_details(run)['needed'], 3)
        self.assertEqual(self.continue_run(run).status_code, 202)
        calls = []

        def reply(*args, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            calls.append(stage)
            return json.dumps(cases.fixture(stage))

        generate.side_effect = reply
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(calls, ['response_p1', 'response_p3', 'synthesizer'])
        self.assertEqual(run.steps.get(role='response_p2').status, 'skipped')
        self.assertNotIn('p2', [op['participant'] for op in run.decision_state['final_opinions']])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_simple_legacy_run_revalidates_saved_response_offline(self, generate):
        self.task.goal = self.conversation.messages.get().content
        self.task.save()
        run = self.start_failure(generate, legacy=True)
        old_calls = run.calls_used
        state = dict(run.decision_state)
        state.pop('_recovery')
        state.pop('sources', None)
        TeamRun.objects.filter(pk=run.pk).update(input_context=[], decision_state=state)
        run.steps.filter(role='response_p1').update(status='completed')
        run.refresh_from_db()
        self.assertEqual(self.continue_run(run).status_code, 202)
        calls = []

        def output(*args, **kwargs):
            role = AgentStep.objects.get(status='running').role
            calls.append(role)
            return json.dumps(cases.fixture(role), ensure_ascii=False)

        generate.side_effect = output
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(calls, ['response_p2', 'response_p3', 'synthesizer'])
        self.assertEqual(run.calls_used, old_calls + len(calls))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_incomplete_archive_remains_readable_without_offering_continuation(self, generate):
        self.task.goal = self.conversation.messages.get().content
        self.task.save()
        run = self.start_failure(generate, legacy=True)
        state = dict(run.decision_state)
        state.pop('_recovery')
        run.decision_state = state
        run.input_context = []
        run.save(update_fields=['decision_state', 'input_context'])
        run.steps.filter(role='analysis_p1').delete()
        run.steps.filter(role='review_p1').update(public_order=None)
        response = self.client.get(f'/api/conversations/{self.conversation.pk}')
        self.assertEqual(response.status_code, 200)
        decision = response.json()['tasks'][0]['runs'][0]['decision']
        self.assertNotIn('recovery', decision)
        self.assertTrue(decision['recovery_unavailable'])
        self.assertEqual(self.continue_run(run).status_code, 409)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_changed_sources_do_not_enqueue_or_consume_calls(self, generate):
        run = self.start_failure(generate)
        from workspace.models import SourceMaterial

        SourceMaterial.objects.create(
            owner=self.user,
            conversation=self.conversation,
            kind='text',
            name='新材料',
            content='新约束',
            byte_size=9,
            sha256='1' * 64,
        )
        old_calls = run.calls_used
        self.assertEqual(self.continue_run(run).status_code, 409)
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('failed', old_calls))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_late_note_requires_confirmation_and_only_replaces_the_unpublished_summary(self, generate):
        from .run_presentation import serialize_run
        note = '预算改为450元。'
        calls, packets = [], []

        def reply(messages, **kwargs):
            role = AgentStep.objects.get(status='running').role
            calls.append(role)
            value = cases.fixture(role)
            if role == 'synthesizer':
                packets.append(json.loads(messages[0]['content']))
                if len(packets) == 1:
                    res = self.client.post(f'/api/conversations/{self.conversation.pk}/team-messages',
                        {'run_id': str(run.pk), 'content': note, 'client_request_id': str(uuid.uuid4())},
                        content_type='application/json')
                    self.assertEqual(res.status_code, 201, res.content)
                    value['recommendation'] = '已过期的旧建议不能再显示。'
                else:
                    value['recommendation'] = '当前预算450元，原报价超过预算。'
                    value['user_reply'] = '预算变化使原报价超限。'
            return json.dumps(value, ensure_ascii=False)

        generate.side_effect = reply
        self.assertEqual(self.submit().status_code, 202)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(self.confirm(run)[0].status_code, 202)
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed', run.error)
        self.assertEqual(run.interjections.get().status, 'pending')
        public = serialize_run(run)
        self.assertNotIn('已过期的旧建议', str(public))
        self.assertNotIn('summary', public['decision'])
        self.assertEqual(public['decision']['recovery']['kind'], 'late_update')
        self.assertEqual(public['decision']['recovery']['needed'], 1)
        self.assertEqual(self.conversation.messages.filter(role='assistant').count(), 0)
        used = run.calls_used
        self.assertEqual(self.continue_run(run, confirm=False).status_code, 400)
        self.assertEqual(self.continue_run(run).status_code, 202)
        self.assertEqual(self.continue_run(run).status_code, 409)
        before = len(calls)
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(run.calls_used, used + 1)
        self.assertEqual(calls[before:], ['synthesizer'])
        self.assertNotIn(note, str(packets[0]))
        self.assertIn(note, packets[1]['conversation'][-1]['content'])
        self.assertEqual(packets[1]['analyses'], packets[0]['analyses'])
        self.assertEqual(packets[1]['reviews'], packets[0]['reviews'])
        self.assertEqual(run.interjections.get().status, 'included')
        self.assertNotIn('_restart', run.decision_state)
        self.assertNotIn('_recovery', run.decision_state)
        self.assertIn('450元', run.decision_state['summary']['recommendation'])
        self.assertEqual(self.conversation.messages.filter(role='assistant').count(), 1)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_synthesis_format_failure_only_retries_synthesis(self, generate):
        called = []

        def malformed_synthesis(*args, **kwargs):
            role = AgentStep.objects.get(status='running').role
            called.append(role)
            value = cases.fixture(role)
            if role == 'synthesizer' and called.count(role) == 1:
                value['basis'] = [42]
            return json.dumps(value, ensure_ascii=False)

        generate.side_effect = malformed_synthesis
        self.assertEqual(self.submit().status_code, 202)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(self.confirm(run)[0].status_code, 202)
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'failed')
        before = len(called)
        self.assertEqual(self.continue_run(run).status_code, 202)
        process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(called[before:], ['synthesizer'])
