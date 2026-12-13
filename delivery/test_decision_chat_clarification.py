import json
import uuid
import hashlib
import os
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.contrib.auth import get_user_model
from django.test import TestCase

from workspace.models import Conversation, Message, SourceMaterial, Task
from workspace.sources import sources_revision
from .background import process_next_run
from .decision_team_engine import _sources
from .models import AgentStep, TeamRun
from .test_decision_team import connections, fixture


class ChatClarificationTests(TestCase):
    def mention(self, run, *, request_id=None, target='qwen', content='千问呢', guarded=True):
        body = {'run_id': str(run.id), 'client_request_id': request_id or str(uuid.uuid4()),
                'content': content, 'target_provider': target}
        if guarded:
            body['intent'] = 'clarification_mention'
        return self.client.post(f'/api/conversations/{self.conversation.id}/team-messages',
                                 json.dumps(body), content_type='application/json')

    def test_waiting_member_replies_once_without_confirmation_and_real_answer_then_resumes(self):
        from .team_views import serialize_run
        run = self.start(peer_question='你能接受多久？')
        questions = run.decision_state['brief_draft']['questions']
        request_id = str(uuid.uuid4())
        self.assertEqual(self.mention(run, request_id=request_id).json()['status'], 'mention_queued')
        self.assertEqual(self.mention(run, request_id=request_id).status_code, 200)

        def reply(messages, **kwargs):
            self.assertEqual(kwargs['connection'].provider, 'qwen')
            packet = json.loads(messages[0]['content'])
            self.assertEqual(packet['question_to_you'], '千问呢')
            self.assertEqual(packet['brief']['questions'], questions)
            # Concurrent workers and repeated submissions may not re-dispatch this claimed call.
            self.assertIsNone(process_next_run())
            self.assertEqual(self.mention(run, request_id=request_id).json()['status'], 'mention_running')
            return json.dumps({'reply': '我会先看你能接受的期限。'})

        with patch('delivery.decision_team_engine.generate_reply', side_effect=reply) as provider:
            self.assertEqual(process_next_run(), run.id)
            self.assertIsNone(process_next_run())
        self.assertEqual(provider.call_count, 1)
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('awaiting_input', 3))
        self.assertEqual(run.decision_state['brief_draft']['questions'], questions)
        self.assertFalse(run.steps.filter(role__startswith='analysis_', status='completed').exists())
        self.assertTrue(any(turn['provider'] == 'qwen' and turn['content'] == '我会先看你能接受的期限。'
                            for turn in serialize_run(run)['discussion']))
        self.assertEqual(self.mention(run, request_id=request_id).json()['status'], 'answered')
        self.assertEqual(self.answer(run, '优先成本').status_code, 202)
        self.assertEqual(self.mention(run).status_code, 409)
        with patch('delivery.decision_team_engine.generate_reply',
                   side_effect=lambda *a, **kw: json.dumps(fixture(AgentStep.objects.get(status='running').role))):
            self.assertEqual(process_next_run(), run.id)
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 13))

    def test_restricted_round_skips_memory_for_clarification_mentions_and_resumption(self):
        from workspace.models import Memory
        Memory.objects.create(owner=self.user, content='我每次回答都喜欢分点')
        with patch('workspace.personal_memory.recall', side_effect=AssertionError('unexpected recall')):
            run = self.start(submission={'round_sources_only': True})
            self.assertEqual(self.mention(run, content='选实习时我更看重通勤').status_code, 201)
            with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"收到。"}'):
                self.assertEqual(process_next_run(), run.id)
            self.assertEqual(self.answer(run, '我喜欢散步').status_code, 202)
            self.finish_waiting_run(run)
        self.assertEqual(Memory.objects.count(), 1)

    def test_failed_mention_keeps_provider_reported_usage(self):
        run = self.start()
        self.assertEqual(self.mention(run, target='deepseek', content='请帮我比较成本').status_code, 201)
        limited = {'choices': [{'message': {'content': '半句'}, 'finish_reason': 'length'}],
                   'usage': {'prompt_tokens': 100, 'completion_tokens': 80}}
        with patch('delivery.provider._request', return_value=limited) as request:
            self.assertEqual(process_next_run(), run.id)
            self.assertIsNone(process_next_run())
        request.assert_called_once()
        run.refresh_from_db()
        self.assertEqual(run.interjections.get().status, 'mention_failed')
        self.assertEqual(run.decision_state['token_usage'],
                         {'prompt_tokens': 100, 'completion_tokens': 80,
                          'total_tokens': 180, 'calls_with_usage': 1})

    def test_member_addressed_during_clarifier_is_picked_up_once_it_pauses(self):
        def early_mention():
            self.assertEqual(self.mention(TeamRun.objects.get(), guarded=False).json()['status'], 'pending')
        run = self.start(on_peer=early_mention)
        self.assertEqual(run.interjections.get().status, 'mention_queued')
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"我在。"}') as provider:
            process_next_run()
        self.assertEqual(provider.call_count, 1)
        self.assertEqual(provider.call_args.kwargs['connection'].provider, 'qwen')
        run.refresh_from_db()
        self.assertEqual((run.status, run.interjections.get().status), ('awaiting_input', 'answered'))

    def test_mention_reserves_the_remaining_work_and_an_hourly_denial_is_not_charged(self):
        from .models import RequestBudget
        run = self.start()
        self.assertEqual(self.mention(run).status_code, 201)
        self.assertEqual(self.mention(run).status_code, 201)
        self.assertEqual(self.mention(run).status_code, 429)
        RequestBudget.objects.filter(user=self.user).update(attempts=RequestBudget.HOURLY_LIMIT)
        with patch('delivery.decision_team_engine.generate_reply') as provider:
            process_next_run()
            process_next_run()
            provider.assert_not_called()
        run.refresh_from_db()
        self.assertEqual(run.calls_used, 2)
        self.assertEqual(run.interjections.filter(status='mention_failed').count(), 2)
        self.assertEqual(self.answer(run, '按预算比较').status_code, 429)
        run.refresh_from_db()
        self.assertEqual((run.status, run.decision_state['brief']['answers']), ('awaiting_input', '按预算比较'))

    def test_clarification_answer_cancels_late_mention_but_preserves_user_input(self):
        run = self.start()
        self.mention(run, content='@千问 帮我考虑维护成本')
        def concurrent_answer(*args, **kwargs):
            self.assertEqual(self.answer(run, '预算优先').status_code, 202)
            return '{"reply":"迟到的结果"}'
        with patch('delivery.decision_team_engine.generate_reply', side_effect=concurrent_answer):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('queued', 3))
        self.assertEqual(run.interjections.get(target_provider='qwen').status, 'mention_cancelled')
        self.assertFalse(run.steps.filter(output__contains='迟到的结果').exists())
        self.assertTrue(any('维护成本' in m['content'] for m in run.input_context))

    def test_waiting_mention_rejects_nonparticipant_and_foreign_owner(self):
        run = self.start()
        run.decision_state['participants'] = run.decision_state['participants'][:2]
        run.save(update_fields=['decision_state'])
        self.assertIn(self.mention(run).status_code, (400, 409))
        other = get_user_model().objects.create_user(email='mention-other@example.test', password='ExamplePass123!')
        self.client.force_login(other)
        self.assertEqual(self.mention(run).status_code, 404)
        self.assertFalse(run.interjections.exists())

    def test_pause_during_the_addressed_call_discards_reply(self):
        run = self.start()
        self.mention(run)

        def pause(*args, **kwargs):
            result = self.client.post(f'/api/tasks/{self.task.id}/transition', json.dumps({'action': 'pause'}),
                                      content_type='application/json')
            self.assertEqual(result.status_code, 200)
            return '{"reply":"已经暂停"}'

        with patch('delivery.decision_team_engine.generate_reply', side_effect=pause) as provider:
            process_next_run()
            self.assertIsNone(process_next_run())
        run.refresh_from_db()
        self.assertEqual(provider.call_count, 1)
        self.assertEqual((run.status, run.calls_used), ('paused', 3))
        self.assertEqual(run.interjections.get().status, 'mention_cancelled')
        self.assertFalse(run.steps.filter(output__contains='已经暂停').exists())

    def test_abandoned_claim_is_failed_without_replay_or_losing_the_questions(self):
        from django.utils import timezone
        run = self.start()
        self.mention(run)
        def crash(*args, **kwargs):
            raise RuntimeError('模拟 worker 退出')
        with patch('delivery.decision_team_engine.generate_reply', side_effect=crash):
            with self.assertRaises(RuntimeError):
                process_next_run()
        stale = timezone.now() - timezone.timedelta(minutes=11)
        run.interjections.update(created_at=stale)
        run.steps.filter(role__startswith='mention_').update(updated_at=stale)
        with patch('delivery.decision_team_engine.generate_reply') as provider:
            self.assertIsNone(process_next_run())
            provider.assert_not_called()
        run.refresh_from_db()
        self.assertEqual((run.status, run.interjections.get().status, run.calls_used), ('awaiting_input', 'mention_failed', 3))
        self.assertEqual(self.answer(run, '预算优先').status_code, 202)

    def setUp(self):
        self.user = get_user_model().objects.create_user(email='clarify@example.test', password='ExamplePass123!')
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(owner=self.user, title='讨论')
        Message.objects.create(conversation=self.conversation, role='user', content='选择方案')
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal='选择方案', status='waiting')
        self.team = connections()
        for path, value in [('delivery.team_config.resolve_team', self.team),
                            ('delivery.team_config.team_summary', {'readiness': 'available', 'revision': 'a' * 64})]:
            patcher = patch(path, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.url = f'/api/conversations/{self.conversation.id}/confirm-decision'

    def start(self, peer_question='', on_peer=None, *, clarifier=None, submission=None):
        body = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
                'expected_team': 'a' * 64, 'workflow': 'decision_v1', 'delivery_mode': 'text',
                'expected_max_calls': 14, 'expected_task': str(self.task.id),
                'expected_task_updated_at': self.task.updated_at.isoformat(),
                'expected_sources': sources_revision(SourceMaterial.objects.filter(conversation=self.conversation))}
        body.update(submission or {})
        response = self.client.post(f'/api/conversations/{self.conversation.id}/collaborate',
                                    json.dumps(body), content_type='application/json')
        self.assertEqual(response.status_code, 202)
        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            if stage == 'clarifier_peer' and on_peer:
                on_peer()
            value = {'question': peer_question} if stage == 'clarifier_peer' else fixture(stage)
            if stage == 'clarifier' and clarifier:
                value.update(clarifier)
            return json.dumps(value, ensure_ascii=False)
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        return TeamRun.objects.get()

    @patch.dict(os.environ, {'BRAVE_SEARCH_API_KEY': ''})
    @patch('delivery.public_research._get_json')
    def test_public_lookup_finishes_without_confirmation_and_keeps_the_source(self, get_json):
        query = '实习岗位要求'
        get_json.return_value = {'query': {'pages': [{'title': '公开岗位说明', 'extract': '所需技能', 'lastrevid': 42}]}}
        run = self.start(clarifier={'questions': [], 'public_search_query': query})
        self.assertEqual(run.status, 'completed')
        self.assertFalse(run.decision_state['brief_user_confirmed'])
        get_json.assert_called_once()
        self.assertEqual(parse_qs(urlsplit(get_json.call_args.args[0]).query)['gsrsearch'], [query])
        research = run.decision_state['public_research']
        self.assertEqual(research['status'], 'found')
        url = research['sources'][0]['url']
        self.assertTrue(url.endswith('oldid=42'))
        self.assertIn(url, Message.objects.get(pk=run.decision_state['result_message_id']).content)
        self.assertIsNone(process_next_run())
        get_json.assert_called_once()

    @patch.dict(os.environ, {'BRAVE_SEARCH_API_KEY': ''})
    @patch('delivery.public_research._get_json', side_effect=TimeoutError)
    def test_search_timeout_continues_to_a_report_with_the_limitation(self, get_json):
        run = self.start(clarifier={'questions': [], 'public_search_query': '公开学费标准'})
        self.assertEqual(run.status, 'completed')
        self.assertEqual(run.decision_state['public_research']['status'], 'unavailable')
        self.assertIn('检索未完成', Message.objects.get(pk=run.decision_state['result_message_id']).content)
        get_json.assert_called_once()

    @patch('delivery.public_research._get_json')
    def test_no_safe_keywords_does_not_pause_or_send_the_user_message(self, get_json):
        Message.objects.filter(conversation=self.conversation, role='user').update(content='帮我查最新实习岗位')
        run = self.start(clarifier={'questions': [], 'public_search_query': '联系 user@example.org'})
        self.assertEqual(run.status, 'completed')
        get_json.assert_not_called()

    @patch.dict(os.environ, {'BRAVE_SEARCH_API_KEY': ''})
    @patch('delivery.public_research._get_json', return_value={})
    def test_real_question_waits_for_the_answer_then_searches_automatically(self, get_json):
        run = self.start(clarifier={'public_search_query': '实习岗位要求'})
        self.assertEqual(run.status, 'awaiting_input')
        get_json.assert_not_called()
        body = {'run_id': str(run.id), 'answer': '优先成本', 'confirm_continue': True,
                'expected_max_calls': run.max_calls, 'auto_public_search': True}
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 202)
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 200)
        self.finish_waiting_run(run)
        self.assertEqual(run.decision_state['public_research']['status'], 'empty')
        self.assertIn('没有返回', Message.objects.get(pk=run.decision_state['result_message_id']).content)
        get_json.assert_called_once()

    @patch('delivery.public_research._get_json')
    def test_answer_can_decline_the_automatic_search(self, get_json):
        run = self.start(clarifier={'public_search_query': '公开岗位要求'})
        body = {'run_id': str(run.id), 'answer': '只看附件，不要在网上查', 'confirm_continue': True,
                'expected_max_calls': run.max_calls, 'auto_public_search': True}
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 202)
        self.finish_waiting_run(run)
        get_json.assert_not_called()

    @patch('delivery.decision_team_engine.lookup_public_sources')
    def test_round_sources_only_survives_confirmation_replay_and_queued_query(self, lookup):
        run = self.start(clarifier={'public_search_query': '公开岗位要求'}, submission={'round_sources_only': True})
        self.assertTrue(run.decision_state['round_sources_only'])
        self.assertNotIn('public_search_query', run.decision_state['brief_draft'])
        body = {'run_id': str(run.id), 'answer': '比较岗位要求', 'confirm_continue': True,
                'expected_max_calls': run.max_calls, 'auto_public_search': True}
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 202)
        self.assertTrue(self.client.post(self.url, body, content_type='application/json').json()['replayed'])
        # A queued round may contain old search fields. The worker enforces the saved scope.
        run.refresh_from_db()
        run.decision_state.update(public_search_query='公开岗位要求', public_search_provider='维基百科')
        run.save(update_fields=['decision_state'])
        self.finish_waiting_run(run)
        lookup.assert_not_called()
        self.assertNotIn('public_search_query', run.decision_state)

    @patch('delivery.decision_team_engine.lookup_public_sources')
    def test_initial_text_declines_lookup_without_a_scope_field_or_followup_question(self, lookup):
        question = '请比较岗位，只看附件，不要在网上查'
        Message.objects.filter(conversation=self.conversation, role='user').update(content=question)
        Task.objects.filter(pk=self.task.pk).update(goal=question)
        run = self.start(clarifier={'questions': [], 'public_search_query': '公开岗位要求'})
        self.assertEqual(run.status, 'completed')
        self.assertTrue(run.decision_state['round_sources_only'])
        lookup.assert_not_called()

    @patch('delivery.decision_team_engine.lookup_public_sources')
    def test_later_answer_cannot_widen_the_scope_set_by_the_initial_question(self, lookup):
        question = '只看附件，不要在网上查，给两个候选岗位排个序。'
        Message.objects.filter(conversation=self.conversation, role='user').update(content=question)
        Task.objects.filter(pk=self.task.pk).update(goal=question)
        run = self.start(clarifier={'public_search_query': '公开岗位要求'})
        self.assertTrue(run.decision_state['round_sources_only'])
        self.assertNotIn('public_search_query', run.decision_state['brief_draft'])
        body = {'run_id': str(run.id), 'answer': '再查一下最新岗位要求', 'confirm_continue': True,
                'expected_max_calls': run.max_calls, 'auto_public_search': True}
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 202)
        self.assertTrue(self.client.post(self.url, body, content_type='application/json').json()['replayed'])
        self.finish_waiting_run(run)
        self.assertTrue(run.decision_state['round_sources_only'])
        lookup.assert_not_called()

    def finish_waiting_run(self, run):
        with patch('delivery.decision_team_engine.generate_reply',
                   side_effect=lambda *a, **kw: json.dumps(fixture(AgentStep.objects.get(status='running').role))):
            self.assertEqual(process_next_run(), run.id)
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed')

    @patch.dict(os.environ, {'BRAVE_SEARCH_API_KEY': ''})
    @patch('delivery.public_research._get_json', return_value={})
    def test_old_lookup_only_wait_resumes_once_without_skipping_real_questions(self, get_json):
        run = self.start(clarifier={'public_search_query': '公开岗位条件'})
        body = {'run_id': str(run.id), 'answer': '', 'expected_max_calls': run.max_calls,
                'confirm_continue': True, 'auto_public_search': True, 'resume_lookup_only': True}
        self.assertGreaterEqual(self.client.post(self.url, body, content_type='application/json').status_code, 400)
        run.refresh_from_db()
        self.assertEqual(run.status, 'awaiting_input')
        # An older client could leave an empty question list waiting solely for lookup approval.
        run.decision_state['brief_draft']['questions'] = []
        run.decision_state.pop('clarification_questions', None)
        run.save(update_fields=['decision_state'])
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 202)
        self.assertEqual(self.client.post(self.url, body, content_type='application/json').status_code, 200)
        self.finish_waiting_run(run)
        self.assertFalse(run.interjections.exists())
        self.assertIsNone(process_next_run())
        get_json.assert_called_once()

    def test_older_client_can_still_edit_and_confirm_the_offered_query(self):
        run = self.start(clarifier={'public_search_query': '实习岗位要求'})
        self.assertEqual(run.status, 'awaiting_input')
        draft = run.decision_state['brief_draft']
        provider = draft['public_search_provider']
        self.assertEqual(draft['public_search_query'], '实习岗位要求')
        payload = {'run_id': str(run.id), 'answer': '', 'confirm_continue': True,
                   'expected_max_calls': run.max_calls, 'public_search_query': '公开岗位条件',
                   'public_search_provider': provider}
        self.assertEqual(self.client.post(self.url, payload, content_type='application/json').status_code, 400)
        payload['public_search_consent'] = True
        self.assertEqual(self.client.post(self.url, payload, content_type='application/json').status_code, 202)
        run.refresh_from_db()
        self.assertEqual(run.decision_state['public_search_query'], '公开岗位条件')
        self.assertEqual(run.decision_state['public_search_provider'], provider)
        self.assertGreaterEqual(run.decision_state['clarification_wait_ms'], 0)
        self.assertEqual(self.client.post(self.url, payload, content_type='application/json').status_code, 200)
        self.assertEqual(self.answer(run, '').status_code, 409)

    def test_reply_style_leaves_the_clarification_open(self):
        run = self.start()
        initial_calls = run.calls_used
        initial_state = run.decision_state
        response = self.answer(run, '后面都用中文，短一点就好。')
        self.assertTrue(response.json()['reply_style_applied'], response.content)
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, run.decision_state), ('awaiting_input', initial_calls, initial_state))
        self.assertFalse(run.interjections.exists())
        self.assertIsNone(process_next_run())

    def answer(self, run, text):
        return self.client.post(self.url, json.dumps({'run_id': str(run.id), 'answer': text,
                                'confirm_continue': True, 'expected_max_calls': run.max_calls}),
                                content_type='application/json')

    def test_answer_is_recorded_once_in_frozen_context_and_not_as_confirmed_draft(self):
        run = self.start()
        self.assertEqual(self.answer(run, '速度更重要，预算改为 800 元').status_code, 202)
        self.assertEqual(self.answer(run, '速度更重要，预算改为 800 元').status_code, 200)
        self.assertEqual(self.answer(run, '不同的回答').status_code, 409)
        run.refresh_from_db()
        self.assertEqual(run.interjections.count(), 1)
        self.assertEqual(run.interjections.first().status, 'included')
        self.assertIn({'role': 'user', 'content': '速度更重要，预算改为 800 元'}, run.input_context)
        self.assertFalse(run.decision_state['brief_user_confirmed'])
        source_map = _sources(run.input_context, run.decision_state)
        self.assertNotIn('B1', source_map)
        self.assertTrue(any('预算改为 800 元' in source['content'] for source in source_map.values()))
        self.assertEqual(run.calls_used, 2)
        self.assertEqual(run.max_calls, 14)

    def test_skip_is_idempotent_and_does_not_invent_answer(self):
        run = self.start()
        self.assertEqual(self.answer(run, '').status_code, 202)
        self.assertEqual(self.answer(run, '').status_code, 200)
        run.refresh_from_db()
        self.assertFalse(run.interjections.exists())
        self.assertTrue(run.decision_state['brief']['unknowns'])
        self.assertEqual(AgentStep.objects.filter(run=run, status='completed').count(), 2)

    def test_interjection_arriving_during_clarification_stays_pending_until_answer(self):
        run = self.start()
        url = f'/api/conversations/{self.conversation.id}/team-messages'
        body = json.dumps({'run_id': str(run.id), 'client_request_id': str(uuid.uuid4()),
                           'target_provider': '', 'content': '预算还有硬上限'})
        self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 201)
        self.assertEqual(self.client.post(url, body, content_type='application/json').status_code, 200)
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, run.interjections.count()), ('awaiting_input', 2, 1))
        self.assertEqual(self.answer(run, '偏好成本').status_code, 202)
        run.refresh_from_db()
        self.assertTrue(any('预算还有硬上限' in item['content'] for item in run.input_context))

    def test_answer_reaches_all_independent_analysts_without_peer_outputs(self):
        run = self.start()
        self.assertEqual(self.answer(run, '预算 800 元，优先速度').status_code, 202)
        packets = {}

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packets[stage] = json.loads(messages[0]['content'])
            return json.dumps(fixture(stage), ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed')
        self.assertEqual(packets['analysis_p1'], packets['analysis_p2'])
        self.assertEqual(packets['analysis_p2'], packets['analysis_p3'])
        self.assertIn('预算 800 元，优先速度', json.dumps(packets['analysis_p1'], ensure_ascii=False))
        self.assertNotIn('p1 的条件建议', json.dumps(packets['analysis_p2'], ensure_ascii=False))

    def test_no_questions_continues_without_claiming_user_confirmed_draft(self):
        body = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
                'expected_team': 'a' * 64, 'workflow': 'decision_v1', 'delivery_mode': 'text',
                'expected_max_calls': 14, 'expected_task': str(self.task.id),
                'expected_task_updated_at': self.task.updated_at.isoformat(),
                'expected_sources': sources_revision(SourceMaterial.objects.filter(conversation=self.conversation))}
        response = self.client.post(f'/api/conversations/{self.conversation.id}/collaborate',
                                    json.dumps(body), content_type='application/json')
        self.assertEqual(response.status_code, 202)
        packets = {}

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packets[stage] = json.loads(messages[0]['content'])
            value = fixture(stage)
            if stage == 'clarifier':
                value['questions'] = []
            return json.dumps(value, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed')
        self.assertFalse(run.steps.filter(role='clarifier_peer').exists())
        self.assertFalse(run.decision_state['brief_user_confirmed'])
        self.assertNotIn('confirmed_at', run.decision_state['brief'])
        self.assertNotIn('B1', [source['reference'] for source in packets['analysis_p1']['sources']])
        self.assertEqual(packets['analysis_p1'], packets['analysis_p2'])

    def test_first_question_is_visible_while_peer_is_still_working(self):
        from .team_views import serialize_run
        snapshots = []
        def read_pending_discussion():
            run = TeamRun.objects.get()
            snapshots.append((run.status, [(item['role'], item['content'])
                              for item in serialize_run(run)['discussion'] if item['content']]))

        run = self.start('多久需要决定？', on_peer=read_pending_discussion)
        self.assertEqual(snapshots, [('running', [('clarifier', '成本和速度哪个更重要？')])])
        self.assertEqual(run.status, 'awaiting_input')
        self.assertEqual([item['role'] for item in serialize_run(run)['discussion'] if item['content']],
                         ['clarifier', 'clarifier_peer'])

    def test_duplicate_peer_question_is_not_attributed_as_second_question(self):
        from .team_views import serialize_run
        run = self.start('成本和速度哪个更重要？')
        discussion = serialize_run(run)['discussion']
        self.assertEqual(len(run.decision_state['brief_draft']['questions']), 1)
        self.assertEqual([item['role'] for item in discussion if item['content']], ['clarifier'])

    def test_skipped_questions_remain_visible_as_unresolved(self):
        run = self.start('方案需要多久实施？')
        self.assertEqual(self.answer(run, '').status_code, 202)
        def generate(messages, **kwargs):
            return json.dumps(fixture(AgentStep.objects.get(status='running').role), ensure_ascii=False)
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual(run.status, 'completed')
        self.assertTrue(any('成本和速度' in item for item in run.decision_state['unresolved']))
        self.assertTrue(any('多久实施' in item for item in run.decision_state['unresolved']))

    def test_legacy_waiting_run_without_peer_step_resumes(self):
        run = self.start()
        run.steps.filter(role='clarifier_peer').delete()
        state = dict(run.decision_state)
        for key in ('clarification_calls', 'clarification_questions', 'clarify_peer_enabled'):
            state.pop(key, None)
        TeamRun.objects.filter(pk=run.pk).update(calls_used=1, decision_state=state)
        run.refresh_from_db()
        self.assertEqual(self.answer(run, '成本优先').status_code, 202)
        def generate(messages, **kwargs):
            return json.dumps(fixture(AgentStep.objects.get(status='running').role), ensure_ascii=False)
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 11))

    def test_late_user_input_reuses_reserved_response_slots_without_inventing_a_dispute(self):
        run = self.start()
        self.assertEqual(self.answer(run, '优先速度').status_code, 202)
        packets = {}

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packets[stage] = json.loads(messages[0]['content'])
            if stage == 'review_p3':
                response = self.client.post(f'/api/conversations/{self.conversation.id}/team-messages',
                    json.dumps({'run_id': str(run.id), 'content': '预算现在改为 500 元', 'target_provider': '',
                                'client_request_id': str(uuid.uuid4())}), content_type='application/json')
                self.assertEqual(response.status_code, 201)
            if stage.startswith('response_'):
                self.assertEqual(packets[stage]['findings'], [])
                return json.dumps({'responses': [], 'reassessment': {
                    'claim_id': next(iter(packets[stage]['recheck_own_claims'])),
                    'source': packets[stage]['updates_after_analysis'][-1], 'kind': 'fact',
                    'decision': 'open', 'reason': '预算改为 500 元，需先确认能否覆盖。'}})
            value = {'findings': []} if stage.startswith('review_') else fixture(stage)
            return json.dumps(value, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 12))
        self.assertEqual(run.steps.filter(role__startswith='review_', status='completed').count(), 3)
        self.assertEqual(run.steps.filter(role__startswith='response_', status='completed').count(), 3)
        self.assertEqual(len(packets['synthesizer']['reassessments']), 3)
        self.assertFalse(run.decision_state['responses'] or run.decision_state['reviews'])
        self.assertEqual(run.decision_state['final_opinions'], [])
        self.assertEqual(len(run.decision_state['analyses']), 3)
        self.assertIn('预算现在改为 500 元', json.dumps(packets['synthesizer'], ensure_ascii=False))
        self.assertTrue(run.decision_state['user_updates_during_discussion'])
        self.assertFalse(any('重新开展独立分析' in item for item in run.decision_state['unresolved']))
        result = Message.objects.get(conversation=self.conversation, role='assistant').content
        self.assertIn('部分意见可能基于补充前的条件', result)
        self.assertIn('独立分析时的初始建议，未作回应后表态', result)
        self.assertIn('p1 的条件建议', result)

    def test_only_actual_findings_trigger_a_response_and_final_opinion(self):
        run = self.start()
        self.assertEqual(self.answer(run, '优先速度').status_code, 202)
        packets = {}

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packets[stage] = json.loads(messages[0]['content'])
            value = {'findings': []} if stage in ('review_p2', 'review_p3') else fixture(stage)
            return json.dumps(value, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 10))
        self.assertEqual(run.steps.get(role='response_p2').status, 'completed')
        self.assertEqual(run.steps.filter(role__in=['response_p1', 'response_p3'], status='skipped').count(), 2)
        self.assertEqual([x['participant'] for x in run.decision_state['final_opinions']], ['p2'])
        self.assertEqual(len(run.decision_state['responses']), 1)
        result = Message.objects.get(conversation=self.conversation, role='assistant').content
        self.assertIn('p1 的条件建议', result)
        self.assertIn('p3 的条件建议', result)

    def test_empty_extra_review_does_not_fabricate_an_extra_response(self):
        content = '额外费用200元；报价有效30天'
        SourceMaterial.objects.create(owner=self.user, conversation=self.conversation, kind='file',
            name='报价', media_type='text/plain', content=content, byte_size=len(content.encode()),
            sha256=hashlib.sha256(content.encode()).hexdigest(), included=True, metadata={})
        run = self.start()
        self.assertEqual(self.answer(run, '优先速度').status_code, 202)
        stages = []

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            stages.append(stage)
            value = {'findings': []} if stage == 'extra_review' else fixture(stage, extra=True)
            return json.dumps(value, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 13))
        self.assertEqual(run.steps.get(role='extra_review').status, 'completed')
        self.assertEqual(run.steps.get(role='extra_response').status, 'skipped')
        self.assertNotIn('extra_response', stages)
        self.assertEqual(run.decision_state['extra_round']['responses'], [])
        self.assertEqual(len(run.decision_state['final_opinions']), 3)

    def test_two_real_questioners_and_extra_review_fit_confirmed_budget(self):
        from .team_views import serialize_run
        content = '额外费用200元；报价有效30天'
        SourceMaterial.objects.create(owner=self.user, conversation=self.conversation, kind='file',
            name='报价', media_type='text/plain', content=content, byte_size=len(content.encode()),
            sha256=hashlib.sha256(content.encode()).hexdigest(), included=True, metadata={})
        run = self.start('方案需要多久实施？')
        self.assertEqual(run.calls_used, 2)
        discussion = [item for item in serialize_run(run)['discussion'] if item['content']]
        self.assertEqual([item['role'] for item in discussion], ['clarifier', 'clarifier_peer'])
        self.assertNotEqual(discussion[0]['provider'], discussion[1]['provider'])
        self.assertIn('成本和速度', discussion[0]['content'])
        self.assertNotIn('多久实施', discussion[0]['content'])
        self.assertIn('多久实施', discussion[1]['content'])
        self.assertEqual(self.answer(run, '优先速度，期限两周').status_code, 202)
        packets = {}

        def generate(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packets[stage] = json.loads(messages[0]['content'])
            if stage == 'analysis_p1':
                response = self.client.post(f'/api/conversations/{self.conversation.id}/team-messages',
                    json.dumps({'run_id': str(run.id), 'content': '请千问考虑维护成本', 'target_provider': 'qwen',
                                'client_request_id': str(uuid.uuid4())}), content_type='application/json')
                self.assertEqual(response.status_code, 201)
            return json.dumps(fixture(stage, extra=True), ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate), \
             patch('delivery.team_runner.generate_reply') as mention:
            process_next_run()
        mention.assert_not_called()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, run.max_calls), ('completed', 14, 14))
        self.assertEqual(packets['analysis_p1'], packets['analysis_p2'])
        self.assertIn('期限两周', json.dumps(packets['analysis_p3'], ensure_ascii=False))
        self.assertIn('考虑维护成本', json.dumps(packets['review_p1'], ensure_ascii=False))
        self.assertEqual(run.interjections.get(target_provider='qwen').status, 'included')
        self.assertIn('extra_review', packets)
        self.assertIn('extra_response', packets)
