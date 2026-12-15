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

    def recent_options(self, pairs=3):
        older = timezone.now() - timedelta(days=1)
        ids = []
        for i in range(8):
            role = 'assistant' if i % 2 else 'user'
            msg = Message.objects.create(conversation=self.conversation, role=role,
                                         content=f'第{i}条历史记录' if i else '很早的消息' * 5000)
            Message.objects.filter(pk=msg.pk).update(created_at=older + timedelta(minutes=i))
            ids.append(str(msg.pk))
        return dict(direct_member_id=self.ids[0], round_audience='recent_member', discussion_mode='quick',
                    expected_max_calls=1, pause_memory=True, round_sources_only=True,
                    recent_message_ids=ids[-2*pairs:])

    def test_recent_scope_sends_only_the_approved_pairs_and_new_question_once(self):
        from workspace.models import Memory
        Memory.objects.create(owner=self.task.owner, content='请用中文回答。')
        options = self.recent_options()
        result = self.submit(**options)
        self.assertEqual(result.status_code, 202, result.content)
        run = TeamRun.objects.get()
        expected = [f'第{i}条历史记录' for i in range(2, 8)] + [self.task.goal]
        self.assertEqual([row['content'] for row in run.input_context], expected)
        self.assertTrue(run.decision_state['round_sources_only'])
        self.assertTrue(run.decision_state['pause_memory'])
        self.assertNotIn('question_only', run.decision_state)
        self.assertEqual(run.decision_state['recent_pairs'], 3)
        self.assertNotIn('recent_message_ids', result.json()['run']['decision'])
        self.assertLess(self.submit(**options).status_code, 300)
        self.assertEqual(TeamRun.objects.count(), 1)
        with patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"请说明两种方案的区别。"}') as send:
            process_next_run()
        self.assertEqual(send.call_count, 1)
        packet = json.loads(send.call_args.args[0][0]['content'])
        self.assertEqual([row['content'] for row in packet['conversation']], expected)
        self.assertEqual(packet['recent_pairs'], 3)
        self.assertNotIn('很早的消息', str(packet))
        self.assertNotIn('请用中文回答', str(packet))
        self.assertEqual(self.conversation.messages.filter(role='user').count(), 5)

    def test_recent_scope_cannot_widen_an_explicit_current_only_question(self):
        self.task.goal = '不要参考之前的对话，比较两种方案'
        self.task.save(update_fields=['goal'])
        self.conversation.messages.update(content=self.task.goal)
        result = self.submit(**self.recent_options())
        self.assertEqual(result.status_code, 409, result.content)
        self.assertEqual(result.json()['code'], 'recent_context_changed')
        self.assertFalse(TeamRun.objects.exists())

    def test_recent_scope_rejects_stale_foreign_reordered_and_mixed_ranges_before_queue(self):
        options = self.recent_options(2)
        ids = options['recent_message_ids']
        other = Conversation.objects.create(owner=self.task.owner)
        alien = Message.objects.create(conversation=other, role='user', content='第4条历史记录')
        for invalid in ([], None, [ids[0]], [str(alien.pk), *ids[1:]], ids[::-1], ids * 2,
                        [*ids[:2], *ids[:2]], ids[:2], 'wrong'):
            with self.subTest(invalid=invalid):
                result = self.submit(**{**options, 'recent_message_ids': invalid})
                self.assertEqual(result.status_code, 409, result.content)
                self.assertEqual(result.json()['code'], 'recent_context_changed')
        for invalid in (dict(question_only=True), dict(round_sources_only=False), dict(pause_memory=False),
                        dict(round_audience='member'), dict(discussion_mode='deep'), dict(expected_max_calls=14)):
            self.assertEqual(self.submit(**{**options, **invalid}).status_code, 400, invalid)
        Message.objects.filter(pk=ids[-1]).update(superseded_by=self.conversation.messages.last())
        self.assertEqual(self.submit(**options).status_code, 409)
        self.assertFalse(TeamRun.objects.exists())
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'waiting')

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

    def _ask_low(self, goal):
        Message.objects.filter(conversation=self.conversation, role='user').update(content=goal)
        self.task.goal = goal
        self.task.save()
        return self._ask_kimi(self.ids, self.ids[0])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_complete_multiline_envelope_recovers_without_a_second_model_call(self, generate):
        generate.return_value = '\x60\x60\x60json {"reply":"1. 提交样稿\n2. 等待确认",} \x60\x60\x60'
        run = self._ask_low('列出两条建议。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        body = '1. 提交样稿\n2. 等待确认'
        self.assertEqual(json.loads(run.steps.get().output), {'reply':body})
        self.assertTrue(Message.objects.get(pk=run.decision_state['result_message_id']).content.endswith(body))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_low_preserves_a_requested_long_form_answer_in_one_call(self, generate):
        body = '\n\n'.join(f'{n}. {("这是用户要求保留的示例。" * 20)}' for n in range(1, 11))
        self.assertGreater(len(body), 2000)
        generate.return_value = json.dumps({'reply': body}, ensure_ascii=False)
        run = self._ask_low('每段保留原文，按序写出这十段。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, run.max_calls), ('completed', 1, 1))
        self.assertEqual(generate.call_count, 1)
        instruction = generate.call_args.kwargs['system_instruction']
        self.assertIn('单独向你提问', instruction)
        self.assertNotIn('用一两句', instruction)
        self.assertIn('Kimi', json.loads(generate.call_args.args[0][0]['content'])['member'])
        self.assertEqual(json.loads(run.steps.get().output)['reply'], body)
        self.assertTrue(Message.objects.get(pk=run.decision_state['result_message_id']).content.endswith(body))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_low_uses_only_the_last_expression_and_does_not_publish_an_incorrect_draft(self, generate):
        generate.return_value = '{"reply":"答案是 75。", "sendable_text":"75"}'
        run = self._ask_low('算一下（0.2＋0.1）× 2500 等于多少？')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        sent = json.loads(generate.call_args.args[0][0]['content'])
        self.assertEqual(sent['verified_calculation'], {'expression': '(0.2+0.1)*2500', 'result': '750'})
        output = json.loads(run.steps.get().output)
        self.assertEqual(output['original_reply'], '答案是 75。')
        self.assertNotIn('sendable_text', output)
        self.assertIn('系统复算得到 (0.2+0.1)×2500 = 750', output['reply'])
        self.assertIn(output['reply'], Message.objects.get(pk=run.decision_state['result_message_id']).content)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_fraction_uses_one_call_and_restores_an_exact_answer_if_the_member_adds_denominators(self, generate):
        generate.return_value = '{"reply":"答案是 3/5。", "sendable_text":"3/5"}'
        run = self._ask_low('计算一下 1/2 + 2/3')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        sent = json.loads(generate.call_args.args[0][0]['content'])
        self.assertEqual(sent['verified_math']['result'], '7/6')
        self.assertEqual(sent['verified_math']['common_denominator'], 6)
        self.assertNotIn('verified_calculation', sent)
        self.assertIn('LaTeX', generate.call_args.kwargs['system_instruction'])
        output = json.loads(run.steps.get().output)
        self.assertEqual(output['original_reply'], '答案是 3/5。')
        self.assertNotIn('sendable_text', output)
        self.assertIn(r'\frac{7}{6}', output['reply'])
        self.assertIn(output['reply'], Message.objects.get(pk=run.decision_state['result_message_id']).content)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_low_transform_preserves_source_decisions_through_history_and_export(self, generate):
        from .published_reports import report_for_run
        from .run_presentation import serialize_run
        body = '选甲。更正，选乙。\n\n原文：选甲，100元，比乙110元便宜20元。'
        generate.return_value = json.dumps({'reply': body}, ensure_ascii=False)
        run = self._ask_low('请把下面这段话转换为简体中文，别改数字：“' + body + '”')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        instruction = generate.call_args.kwargs['system_instruction']
        self.assertIn('本轮是文字处理', instruction)
        self.assertNotIn('sendable_text', instruction)
        self.assertNotIn('少数成员', instruction)
        self.assertNotIn(body, instruction)
        self.assertTrue(json.loads(generate.call_args.args[0][0]['content'])['text_transformation'])
        saved = Message.objects.get(pk=run.decision_state['result_message_id']).content
        self.assertTrue(saved.endswith(body), saved)
        self.assertEqual(json.loads(run.steps.get().output)['reply'], body)
        public = serialize_run(run)
        self.assertEqual(public['discussion'][0]['content'], body)
        self.assertEqual(report_for_run(saved, run, public_run=public), saved)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_low_transform_and_check_still_flags_a_wrong_price_comparison(self, generate):
        body = '选甲，100元，比乙110元便宜20元。'
        generate.return_value = json.dumps({'reply': body}, ensure_ascii=False)
        run = self._ask_low('先重写并核对差额，原文是“' + body + '”')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 1))
        self.assertNotIn('text_transformation', json.loads(generate.call_args.args[0][0]['content']))
        self.assertIn('差额不一致', json.loads(run.steps.get().output)['reply'])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_low_limits_and_drafts_use_only_relevant_instructions(self, generate):
        generate.return_value = '{"reply":"请问周三能否见面？","sendable_text":"请问周三能否见面？"}'
        run = self._ask_low('帮我写一句可直接发给同事的消息，问周三能否见面。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used), ('completed', 1))
        instruction = generate.call_args.kwargs['system_instruction']
        self.assertIn('sendable_text', instruction)
        self.assertIn('限制针对整个答复', instruction)
        self.assertIn('不能写成用户能做到的事', instruction)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_single_reply_reports_count_mismatch_without_adding_a_call(self, generate):
        from .run_presentation import serialize_run
        original = '1. 从附近出发\n2. 约好时间'
        generate.return_value = json.dumps({'reply':original, 'output_format':{'type':'json'}})
        run = self._ask_low('请给我三条建议，每条单独一行。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        turn = serialize_run(run)['discussion'][0]
        self.assertEqual(turn['content'], original)
        self.assertIn('2 个列表项', turn['output_format']['issues'][0])
        self.assertNotIn('type', turn['output_format'])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_single_reply_literal_json_is_validated_and_preserved_in_history(self, generate):
        from .run_presentation import serialize_run
        payload = '{"fee":0.1234567890123456789,"text":"**保留**"}'
        generate.return_value = '{"reply":' + payload + '}'
        run = self._ask_low('整理成费用明细，只输出 JSON。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        turn = serialize_run(run)['discussion'][0]
        self.assertEqual(turn['content'], payload)
        self.assertEqual(turn['output_format'], {'type':'json'})
        self.assertIn('用户只需要 JSON', generate.call_args.kwargs['system_instruction'])
        self.assertTrue(Message.objects.get(pk=run.decision_state['result_message_id']).content.endswith(payload))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_embedded_arithmetic_warning_survives_history_copy_and_review_without_a_draft(self, generate):
        from .published_reports import report_for_run
        from .run_presentation import serialize_run
        original = '按报价算，12.5×8=90元。'
        generate.return_value = json.dumps({'reply':original, 'sendable_text':'请确认费用是否为90元。'})
        run = self._ask_low('帮我写一条可直接发给同事的消息，请他确认费用。单价12.5元，数量8件。')
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1))
        turn = serialize_run(run)['discussion'][0]
        self.assertEqual(turn['content'], original)
        self.assertIn('100元', turn['output_format']['calculation_warning'])
        self.assertTrue(turn['full_text'].startswith('【复算提示】'))
        self.assertNotIn('sendable_text', turn)
        self.assertNotIn('sendable_text', json.loads(run.steps.get().output))
        saved = Message.objects.get(pk=run.decision_state['result_message_id']).content
        self.assertIn(turn['full_text'],saved)
        self.assertEqual(report_for_run(saved,run),saved)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_embedded_arithmetic_does_not_interfere_with_copying_or_translation(self, generate):
        from .run_presentation import serialize_run
        original = '按报价算，12.5×8=90元。'
        generate.return_value = json.dumps({'reply':original})
        run = self._ask_low('把“' + original + '”改成简体中文，文字和数字都保留。')
        process_next_run()
        run.refresh_from_db()
        turn = serialize_run(run)['discussion'][0]
        self.assertEqual(turn['content'],original)
        self.assertNotIn('output_format',turn)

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
