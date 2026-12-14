import json
import uuid
from dataclasses import replace
from datetime import timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from workspace.models import Conversation, Message, Task
from .background import process_next_run
from .catalog import connection_revision
from .models import AgentStep, TeamRun
from .team_config import select_team, team_summary
from .test_adaptive_team import plan_fixture
from .test_decision_team import connections, fixture


class NamedMembersTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(email='roster@example.test', password='ExamplePass123!')
        self.client.force_login(user)
        self.conversation = Conversation.objects.create(owner=user)
        self.task = Task.objects.create(owner=user, conversation=self.conversation, goal='比较两种方案', status='waiting')
        Message.objects.create(conversation=self.conversation, role='user', content=self.task.goal)
        self.team = connections()
        self.base = f'/api/conversations/{self.conversation.pk}'
        self.ids = [connection_revision(self.team[role]) for role in ('challenger', 'reviewer')]
        # The standard synthesizer is not accepted and must never see this round.
        self.denied = {'deepseek'}
        self.enterContext(patch('delivery.team_config.chat_available', side_effect=lambda c: c.provider not in self.denied))
        self.enterContext(patch('delivery.team_config.resolve_team', return_value=self.team))
        self.revision = team_summary(self.team)['revision']
        self.body = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
                     'expected_team': self.revision, 'workflow': 'decision_v1', 'delivery_mode': 'text',
                     'expected_max_calls': 14, 'expected_task': str(self.task.pk),
                     'expected_task_updated_at': self.task.updated_at.isoformat(), 'participant_ids': self.ids}

    def submit(self, **overrides):
        return self.client.post(self.base + '/collaborate', {**self.body, **overrides}, content_type='application/json')

    def mention(self, run, name):
        return self.client.post(self.base + '/team-messages',
            {'run_id': str(run.pk), 'client_request_id': str(uuid.uuid4()), 'content': '这个条件怎么理解？',
             'target_provider': name, 'intent': 'clarification_mention'}, content_type='application/json')

    def test_choices_deduplicate_roles_and_distinguish_models_from_the_same_provider(self):
        other_kimi = replace(self.team['challenger'], model='another-kimi-model')
        self.team['verifier'] = other_kimi
        summary = team_summary(self.team)
        self.assertEqual([m['model'] for m in summary['members']], ['synthetic-a', 'synthetic-b', 'synthetic-c', other_kimi.model])
        self.assertEqual(summary['default_member_ids'], self.ids + [connection_revision(other_kimi)])
        self.assertFalse(summary['members'][0]['ready'])
        self.assertNotIn(other_kimi.fingerprint, json.dumps(summary))

    def test_reassigning_a_verifier_uses_a_different_selected_member(self):
        # The default verifier is excluded, while the original writer is kept.
        retained = [connection_revision(self.team[role]) for role in ('proposer', 'reviewer')]
        projected = select_team(self.team, retained)
        self.assertEqual(projected['synthesizer'].provider, 'deepseek')
        self.assertEqual(projected['verifier'].provider, 'qwen')
        self.assertEqual(projected['challenger'].provider, 'qwen')

    def test_frozen_roster_applies_to_clarification_followups_and_worker(self):
        response = self.submit()
        self.assertEqual(response.status_code, 202, response.content)
        run = TeamRun.objects.get()
        members = response.json()['run']['decision']['selected_members']
        self.assertEqual([m['id'] for m in members], self.ids)
        self.assertEqual({p['provider'] for p in run.decision_state['participants']}, {'kimi', 'qwen'})
        self.assertEqual(set(run.steps.values_list('provider', flat=True)), {'kimi', 'qwen'})
        self.assertTrue(self.submit().json()['replayed'])
        self.assertEqual(self.submit(participant_ids=list(reversed(self.ids))).status_code, 409)

        def generate(messages, **kwargs):
            self.assertIn(kwargs['connection'].provider, {'kimi', 'qwen'})
            stage = AgentStep.objects.get(status='running').role
            return json.dumps(fixture(stage), ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            self.assertEqual(process_next_run(), run.pk)
        run.refresh_from_db()
        self.assertEqual(run.status, 'awaiting_input')
        self.assertEqual(self.mention(run, 'deepseek').status_code, 400)
        self.assertEqual(self.mention(run, 'qwen').status_code, 201)
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"已收到。"}') as reply:
            self.assertEqual(process_next_run(), run.pk)
            self.assertEqual(reply.call_args.kwargs['connection'].provider, 'qwen')
        answer = self.client.post(self.base + '/confirm-decision',
            {'run_id': str(run.pk), 'answer': '按实际预算比较', 'confirm_continue': True,
             'expected_max_calls': 14}, content_type='application/json')
        self.assertEqual(answer.status_code, 202, answer.content)

    def test_file_planner_synthesis_and_verification_all_use_the_selected_roster(self):
        self.assertEqual(self.submit(workflow='adaptive', delivery_mode='files', expected_max_calls=10).status_code, 202)
        bundle = {'summary': '说明文件。', 'files': [{'path': 'README.md', 'content': '使用说明。'}]}
        with patch('delivery.adaptive_team_engine.generate_reply',
                   side_effect=[json.dumps(plan_fixture()), '提案甲', '提案乙', '审查']) as planning, \
             patch('delivery.file_team_engine.generate_reply',
                   side_effect=[json.dumps(bundle), '{"approved":true,"issues":[]}']) as files:
            process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed', run.error)
        observed = [call.kwargs['connection'].provider for call in planning.call_args_list + files.call_args_list]
        self.assertEqual(set(observed), {'kimi', 'qwen'})
        self.assertEqual(run.max_calls, 10)

    def test_member_rotation_after_enqueue_stops_before_a_provider_call(self):
        self.assertEqual(self.submit().status_code, 202)
        self.team['reviewer'] = replace(self.team['reviewer'], api_key='rotated-synthetic-key')
        with patch('delivery.decision_team_engine.generate_reply') as provider:
            process_next_run()
        provider.assert_not_called()
        self.assertEqual(TeamRun.objects.get().status, 'failed')

    def test_invalid_or_unaccepted_selections_cannot_enqueue(self):
        other = connection_revision(self.team['proposer'])
        for ids in (None, self.ids[:1], self.ids * 2, [self.ids[0]] * 2, [{}, self.ids[0]], 'kimi'):
            self.assertEqual(self.submit(participant_ids=ids).status_code, 400)
        self.assertEqual(self.submit(participant_count=2).status_code, 400)
        self.assertEqual(self.submit(expected_team='stale').status_code, 409)
        self.assertEqual(self.submit(participant_ids=['0' * 64, self.ids[0]]).status_code, 409)
        self.assertEqual(self.submit(participant_ids=[other, self.ids[0]]).status_code, 503)
        self.assertFalse(TeamRun.objects.exists())

    def test_addressing_an_excluded_member_rejects_the_one_call_submission(self):
        self.task.goal = '@DeepSeek 帮我核对预算'
        self.task.save(update_fields=['goal'])
        result = self.submit(expected_max_calls=1)
        self.assertEqual(result.status_code, 409, result.content)
        self.assertEqual(result.json()['code'], 'member_unavailable')
        self.assertFalse(TeamRun.objects.exists())

    def test_only_ready_choice_can_receive_one_explicit_call_but_not_a_discussion(self):
        self.denied.add('qwen')
        summary = team_summary(self.team)
        self.assertTrue(summary['quick_ready'])
        self.assertFalse(summary['decision_ready'])
        self.assertEqual(summary['default_member_ids'], self.ids[:1])
        selected = dict(participant_ids=self.ids[:1], expected_max_calls=1,
                        direct_member_id=self.ids[0], round_audience='member', discussion_mode='quick')
        for bad in [dict(expected_max_calls=14), dict(discussion_mode='deep'), dict(round_audience='team'),
                    dict(delivery_mode='files', workflow='adaptive'), dict(direct_member_id=self.ids[1])]:
            self.assertEqual(self.submit(**{**selected, **bad}).status_code, 400)
        self.assertFalse(TeamRun.objects.exists())
        result = self.submit(**selected)
        self.assertEqual(result.status_code, 202, result.content)
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"先核对。"}') as call:
            process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, run.max_calls), ('completed', 1, 1), run.error)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.kwargs['connection'].provider, 'kimi')
        self.assertEqual(len(run.decision_state['participants']), 1)

    def test_ambiguous_address_needs_an_explicit_model_before_spending_a_call(self):
        self.team['verifier'] = replace(self.team['challenger'], model='another-kimi-model')
        summary = team_summary(self.team)
        self.task.goal = '@Kimi 帮我核对这份书单。'
        self.task.save()
        Message.objects.filter(conversation=self.conversation, role='user').update(content=self.task.goal)
        self.body.update(expected_task_updated_at=self.task.updated_at.isoformat(),
                         expected_team=summary['revision'], participant_ids=summary['default_member_ids'])
        response = self.submit(round_audience='auto')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['code'], 'member_unavailable')
        self.assertFalse(TeamRun.objects.exists())
        self.check_selected_member(self.team['verifier'])

    def test_single_choice_routes_to_exact_model_even_when_provider_is_shared(self):
        alternate = replace(self.team['challenger'], model='another-kimi-model')
        self.team['verifier'] = alternate
        self.body['expected_team'] = team_summary(self.team)['revision']
        selected = [self.ids[0], connection_revision(alternate)]
        self.body['participant_ids'] = selected
        self.check_selected_member(alternate)
        self.assertEqual(self.task.goal, '比较两种方案')

    def _ask_kimi(self, selection, recipient, *, followup=None):
        if followup:
            Message.objects.create(conversation=self.conversation, role='user', content=followup)
            self.task = Task.objects.create(owner=self.conversation.owner, conversation=self.conversation,
                                            goal=followup, status='waiting')
        response = self.submit(expected_team=team_summary(self.team)['revision'],
                               participant_ids=selection, direct_member_id=recipient, round_audience='member',
                               discussion_mode='quick', expected_max_calls=1, client_request_id=str(uuid.uuid4()),
                               expected_task=str(self.task.pk), expected_task_updated_at=self.task.updated_at.isoformat())
        self.assertEqual(response.status_code, 202, response.content)
        return self.task.runs.get()

    def test_mention_during_a_single_call_keeps_the_model_already_chosen(self):
        self.team['verifier'] = replace(self.team['challenger'], model='another-kimi-model')
        first, second = self.ids[0], connection_revision(self.team['verifier'])
        run = self._ask_kimi([first, second], second)
        text = '@Kimi 请只改地点。'
        note = self.client.post(self.base + '/team-messages',
            {'run_id': str(run.pk), 'client_request_id': str(uuid.uuid4()), 'content': text},
            content_type='application/json')
        self.assertEqual(note.status_code, 201, note.content)
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"收到。"}') as call:
            process_next_run()
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.kwargs['connection'].model, self.team['verifier'].model)
        self.assertIn(text, call.call_args.args[0][0]['content'])
        self.assertEqual(run.interjections.get().status, 'answered')

    @patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"收到。"}')
    def test_pending_mention_waits_for_its_variant_and_plain_notes_can_follow_a_change(self, call):
        self.team['verifier'] = replace(self.team['challenger'], model='another-kimi-model')
        first, second = self.ids[0], connection_revision(self.team['verifier'])
        run = self._ask_kimi([first], first)
        process_next_run()
        named = run.interjections.create(target_provider='kimi', content='@Kimi 保留原句。',
                                         client_request_id=uuid.uuid4(), public_order=run.next_public_order())
        general = run.interjections.create(content='时间改成周二。', client_request_id=uuid.uuid4(),
                                           public_order=run.next_public_order())
        changed = self._ask_kimi([second], second, followup='换个说法。')
        process_next_run()
        self.assertNotIn(named.content, call.call_args.args[0][0]['content'])
        self.assertIn(general.content, call.call_args.args[0][0]['content'])
        self.assertEqual(changed.interjections.get().content, general.content)
        named.refresh_from_db()
        self.assertEqual(named.status, 'pending')
        again = self._ask_kimi([second, first], first, followup='再问原来的型号。')
        process_next_run()
        self.assertEqual(call.call_count, 3)
        self.assertEqual(call.call_args.kwargs['connection'].model, self.team['challenger'].model)
        self.assertEqual(call.call_args.args[0][0]['content'].count(named.content), 1)
        self.assertEqual(again.interjections.get().status, 'answered')

    def check_selected_member(self, alternate):
        selected_id = connection_revision(alternate)
        result = self.submit(direct_member_id=selected_id, round_audience='member',
                             discussion_mode='quick', expected_max_calls=1)
        self.assertEqual(result.status_code, 202, result.content)
        visible = result.json()['run']['decision']['selected_members']
        self.assertEqual([p['id'] for p in visible], [selected_id])
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"先核对两个条件。"}') as send:
            process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.max_calls, run.calls_used), ('completed', 1, 1), run.error)
        self.assertEqual(run.steps.get().model, alternate.model)
        self.assertEqual(send.call_args.kwargs['connection'].model, alternate.model)
        self.assertEqual(send.call_count, 1)

    def test_audience_and_budget_must_agree_and_team_can_override_a_written_mention(self):
        for override in [
            {'round_audience':'member', 'direct_member_id':self.ids[0]},
            {'round_audience':'member', 'direct_member_id':'x' * 64, 'expected_max_calls':1},
            {'round_audience':'team', 'expected_max_calls':1},
            {'round_audience':'team', 'direct_member_id':self.ids[0]},
            {'round_audience':'other'},
        ]:
            self.assertEqual(self.submit(**override).status_code, 400, override)
        self.assertFalse(TeamRun.objects.exists())
        self.task.goal = '@Kimi 你怎么看？'
        self.task.save()
        result = self.submit(round_audience='team', expected_task_updated_at=self.task.updated_at.isoformat())
        self.assertEqual(result.status_code, 202, result.content)
        run = TeamRun.objects.get()
        self.assertFalse(run.decision_state.get('direct_provider'))
        self.assertEqual(run.max_calls, 14)

    def test_usage_examples_match_owner_completed_mode_and_actual_models(self):
        other = get_user_model().objects.create_user(email='other@example.test')
        other_task = Task.objects.create(owner=other, conversation=Conversation.objects.create(owner=other))
        now = timezone.now()
        members = [{'id':'p1','provider':'kimi','model':'test-a'}, {'id':'p2','provider':'qwen','model':'test-b'}]
        def sample(task, calls, state):
            run = TeamRun.objects.create(task=task, status='completed', execution_id=uuid.uuid4(), workflow='decision_v1',
                                         calls_used=calls, finished_at=now, decision_state=state)
            TeamRun.objects.filter(pk=run.pk).update(created_at=now-timedelta(seconds=83))
        sample(self.task, 1, {'direct_provider':'kimi','participants':members})  # Prior-version run.
        sample(self.task, 11, {'participants':members})
        sample(self.task, 7, {'participants':members, 'discussion_mode':'roundtable'})
        sample(self.task, 10, {'participants':members, 'discussion_mode':'deep'})
        sample(other_task, 9, {'participants':members})
        sample(self.task, 8, {})  # Old records without attribution cannot be matched.
        response = self.client.get('/api/capabilities')
        self.assertEqual(response.status_code, 200)
        examples = response.json()['recent_round_usage']
        self.assertEqual({item['calls'] for item in examples}, {1, 7, 10, 11})
        self.assertEqual({item['discussion_mode']:item['calls'] for item in examples if 'discussion_mode' in item},
                         {'roundtable':7, 'deep':10})
        self.assertTrue(all(item['seconds'] == 83 for item in examples))
        self.assertEqual(next(item['models'] for item in examples if item['calls'] == 1), [['kimi','test-a']])
