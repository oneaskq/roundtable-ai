"""Exercise brief replies without contacting an external model."""
import hashlib
import json
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase

from workspace.models import Conversation, Message, SourceMaterial, Task
from workspace.sources import sources_revision
from .background import process_next_run
from .models import AgentStep, TeamInterjection, TeamRun
from .test_decision_team import connections, fixture


class QuickChatTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email='quick@example.test', password='ExamplePass123!')
        self.client.force_login(self.user)
        self.conversation = Conversation.objects.create(owner=self.user, title='聊天')
        self.message = Message.objects.create(conversation=self.conversation, role='user', content='hello')
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal='hello', status='waiting')
        self.revision = 'a' * 64
        self.team_patch = patch('delivery.team_config.resolve_team', return_value=connections())
        self.summary_patch = patch('delivery.team_config.team_summary', return_value={'readiness': 'available', 'revision': self.revision})
        self.team_patch.start()
        self.summary_patch.start()
        self.addCleanup(self.team_patch.stop)
        self.addCleanup(self.summary_patch.stop)

    def start(self, content, *, calls=14, count=None, expected_status=202, **options):
        self.message.content = content
        self.message.save(update_fields=['content'])
        self.task.goal = content
        self.task.save()
        body = {'background': True, 'client_request_id': str(uuid.uuid4()), 'confirm_cost': True,
                'expected_team': self.revision, 'workflow': 'decision_v1', 'delivery_mode': 'text',
                'expected_max_calls': calls, 'expected_task': str(self.task.id),
                'expected_task_updated_at': self.task.updated_at.isoformat(),
                'expected_sources': sources_revision(SourceMaterial.objects.filter(conversation=self.conversation))}
        if count:
            body['participant_count'] = count
        body.update(options)
        result = self.client.post(f'/api/conversations/{self.conversation.id}/collaborate',
                                  json.dumps(body), content_type='application/json')
        self.assertEqual(result.status_code, expected_status, result.content)
        return result

    @patch('delivery.decision_team_engine.generate_reply')
    def test_long_history_rolls_back_before_billing_and_can_continue_with_the_current_question(self, generate):
        for _ in range(3):
            Message.objects.create(conversation=self.conversation, role='user', content='旧条件' * 3600)
        self.message = Message.objects.create(conversation=self.conversation, role='user', content='新任务')
        self.material('新材料每次640元。')
        self.material('不发送的附件', included=False)
        question = '@Kimi 这次材料的费用是多少？'
        failure = self.start(question, calls=1, expected_status=409)
        self.assertEqual(failure.json()['code'], 'history_too_long')
        self.task.refresh_from_db()
        self.assertEqual(self.task.status, 'waiting')
        self.assertFalse(TeamRun.objects.exists())
        self.assertFalse(AgentStep.objects.exists())
        generate.assert_not_called()
        generate.return_value = '{"reply":"640 元。"}'
        self.start(question, calls=1, question_only=True, pause_memory=True, round_sources_only=True)
        run = TeamRun.objects.get()
        self.assertEqual(run.input_context, [{'role':'user','content':question}])
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1), run.error)
        packet = generate.call_args.args[0][0]['content']
        self.assertIn('新材料每次640元', packet)
        self.assertTrue(json.loads(packet)['question_only'])
        self.assertIn('仅带当前问题', generate.call_args.kwargs['system_instruction'])
        self.assertNotIn('不发送的附件', packet)
        self.assertNotIn('旧条件', packet)
        self.assertTrue(run.decision_state['question_only'])
        self.assertEqual(self.conversation.messages.filter(content__startswith='旧条件').count(), 3)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_saved_instruction_omits_old_messages_and_style_without_client_flags(self, generate):
        from workspace.reply_style import active_style
        Message.objects.create(conversation=self.conversation, role='system', content='更换语言',
                               reply_style={'language':'en'})
        question = '@Kimi 别参考之前的对话，解释一下光合作用。'
        self.message = Message.objects.create(conversation=self.conversation, role='user', content=question)

        seen = []

        def answer(messages, **kwargs):
            seen.append(active_style.get())
            return '{"reply":"植物利用光能合成有机物。"}'

        generate.side_effect = answer
        self.start(question, calls=1)
        run = TeamRun.objects.get()
        for key in ('question_only', 'pause_memory', 'round_sources_only'):
            self.assertTrue(run.decision_state[key])
        self.assertEqual(run.input_context, [{'role':'user','content':question}])
        process_next_run()
        run.refresh_from_db()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1), run.error)
        self.assertEqual(seen, [{}])
        packet = json.loads(generate.call_args.args[0][0]['content'])
        self.assertTrue(packet['question_only'])
        self.assertEqual([row['content'] for row in packet['conversation']], [question])
        self.assertTrue(self.conversation.messages.filter(content='hello').exists())

    def test_current_only_file_instruction_skips_previous_conversation(self):
        question = '只看这条消息，生成一个 hello.txt。'
        self.message = Message.objects.create(conversation=self.conversation, role='user', content=question)
        self.start(question, delivery_mode='files', workflow='adaptive', calls=10)
        run = TeamRun.objects.get()
        self.assertEqual(run.input_context, [{'role':'user','content':question}])
        self.assertTrue(run.decision_state['pause_memory'])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_scoped_panel_uses_only_the_frozen_question_at_all_stages(self, generate):
        self.message.content = '旧问题不应进入请求。'
        self.message.save(update_fields=['content'])
        Message.objects.create(conversation=self.conversation, role='assistant', content='旧答案也不能带入。')
        self.message = Message.objects.create(conversation=self.conversation, role='user', content='新问题')

        def respond(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            packet = json.loads(messages[0]['content'])
            self.assertTrue(packet['question_only'], stage)
            self.assertIn('仅带当前问题', kwargs['system_instruction'])
            self.assertNotIn('旧问题', messages[0]['content'])
            self.assertNotIn('旧答案', messages[0]['content'])
            self.assertNotIn('preceding_public_reply', packet)
            self.assertNotIn('followup_report', packet)
            if stage == 'clarifier':
                return json.dumps({'mode':'discussion','goal':'比较当前条件','questions':[]})
            return json.dumps(fixture(stage), ensure_ascii=False)

        generate.side_effect = respond
        self.start('请比较当前两项方案的风险。', question_only=True, pause_memory=True, round_sources_only=True)
        process_next_run()
        run = self.task.runs.get()
        self.assertEqual(run.status, 'completed', run.error)
        self.assertGreater(generate.call_count, 3)

    def test_shorter_history_requires_explicit_boolean_and_matching_memory_and_search_scope(self):
        for choice in ({'question_only':'true'}, {'question_only':1}, {'question_only':None},
                       {'question_only':True, 'pause_memory':True}, {'question_only':True, 'round_sources_only':True}):
            self.start('千问呢？', calls=1, expected_status=400, **choice)
        self.assertFalse(TeamRun.objects.exists())

    @patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"收到。"}')
    def test_current_question_does_not_retrieve_old_reports_or_consume_previous_pending_corrections(self, generate):
        self.start('@Kimi 请把旧约定写成通知。', calls=1)
        old = self.task.runs.get()
        process_next_run()
        note = old.interjections.create(client_request_id=uuid.uuid4(), public_order=old.next_public_order(),
                                         content='旧的待办改到周一。')
        self.message = Message.objects.create(conversation=self.conversation, role='user', content='新的问题')
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal='新的问题', status='waiting')
        self.start('@Kimi 改写这次通知。', calls=1, question_only=True, pause_memory=True, round_sources_only=True)
        run = self.task.runs.get()
        self.assertEqual(run.interjections.count(), 0)
        process_next_run()
        note.refresh_from_db()
        self.assertEqual(note.status, 'pending')
        packet = generate.call_args.args[0][0]['content']
        self.assertNotIn('旧的待办', packet)
        self.assertNotIn('旧约定', packet)
        self.assertEqual(json.loads(packet)['conversation'], [{'role':'user', 'content':'@Kimi 改写这次通知。'}])
        later = self.followup('@Kimi 接着处理上一次的补充。')
        self.assertTrue(later.interjections.filter(content=note.content).exists())

    def test_address_syntax_is_narrow_and_group_requests_are_preserved(self):
        from .member_address import addressed_provider
        for text, provider in [('千问呢？', 'qwen'), ('那 Kimi 呢？', 'kimi'),
                               ('DeepSeek，为什么？', 'deepseek'), ('千问：为何？', 'qwen'),
                               ('Kimi，能帮我解释一下吗？','kimi'),
                               ('@DeepSeek 你怎么看？', 'deepseek'), ('Kimi，你觉得可行吗？', 'kimi')]:
            self.assertEqual(addressed_provider(text), provider, text)
        for text in ['千问的接口价格是多少', 'Kimi 和千问呢？', 'Kimi.ai 靠谱吗', 'https://example.org/@Kimi',
                     'a@kimi.example', 'DeepSeek为什么比Kimi快？', '@Kimi，千问请一起回答',
                     '@Kimi 请整个团队一起分析', '@Kimi @千问 你们怎么看', '资料里写着千问呢']:
            self.assertEqual(addressed_provider(text), '', text)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_member_round_calls_only_named_provider_with_prior_visible_history(self, generate):
        Message.objects.create(conversation=self.conversation, role='assistant', content='DeepSeek：方案 A 的通勤更长')
        generate.return_value = '{"reply":"如果每周返校，先核对通勤时间。"}'
        self.start('千问呢？', calls=1)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.max_calls, run.calls_used), ('completed', 1, 1))
        self.assertEqual((run.steps.get().provider, run.decision_state['response_kind']), ('qwen', 'direct_member'))
        self.assertEqual(generate.call_count, 1)
        self.assertEqual(generate.call_args.kwargs['connection'].provider, 'qwen')
        self.assertIn('通勤更长', generate.call_args.args[0][0]['content'])
        self.assertIn('核对通勤时间', Message.objects.get(pk=run.decision_state['result_message_id']).content)

    def test_direct_address_outside_selected_team_or_one_call_consent_for_full_team_is_rejected(self):
        self.start('千问呢', count=2, expected_status=409)
        self.start('请整个团队聊聊', calls=1, expected_status=400)
        self.assertFalse(TeamRun.objects.exists())

    def followup(self, goal):
        self.message = Message.objects.create(conversation=self.conversation, role='user', content=goal)
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal=goal, status='waiting')
        self.start(goal, calls=1)
        return self.task.runs.get()

    @patch('delivery.decision_team_engine.generate_reply', return_value='{"reply":"收到。"}')
    def test_forwarded_correction_precedes_new_goal_in_the_call_and_later_history(self, generate):
        from .run_presentation import serialize_run
        self.start('@Kimi 写一条通知。', calls=1)
        run = self.task.runs.get()
        process_next_run()
        original = run.interjections.create(client_request_id=uuid.uuid4(), public_order=run.next_public_order(),
                                            content='改到周一。')
        wrong_recipient = run.interjections.create(client_request_id=uuid.uuid4(), public_order=run.next_public_order(),
                                                   content='另一个问题', target_provider='qwen')
        goal = '@Kimi 最后确定为周二。'
        second = self.followup(goal)
        process_next_run()
        second.refresh_from_db()
        self.assertEqual(second.status, 'completed')
        copied = second.interjections.get()
        self.assertEqual(copied.status, 'answered')
        public = serialize_run(second)
        self.assertNotIn('_forwarded_from', public['decision'])
        self.assertEqual(public['discussion'][0]['forwarded_from'], str(original.id))
        self.assertNotEqual(public['discussion'][0]['id'], str(original.id))
        self.followup('@Kimi 再写一版。')
        process_next_run()
        self.assertEqual(generate.call_count, 3)
        for call in generate.call_args_list[1:]:
            context = json.loads(call.args[0][0]['content'])['conversation']
            words = [row['content'].splitlines()[-1] for row in context if row['role'] == 'user']
            self.assertEqual(words[1:3], [original.content, goal])
            self.assertEqual(words.count(original.content), 1)
            self.assertNotIn(wrong_recipient.content, words)
        wrong_recipient.refresh_from_db()
        self.assertEqual(wrong_recipient.status, 'pending')

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_retry_keeps_original_order_and_a_deliberately_repeated_note(self, generate):
        from .provider import ProviderError
        generate.side_effect = [ProviderError('暂不可用'), ProviderError('暂不可用'), '{"reply":"收到。"}']
        self.start('@Kimi 安排活动。', calls=1)
        first = self.task.runs.get()
        original = first.interjections.create(client_request_id=uuid.uuid4(), public_order=first.next_public_order(),
                                              content='改到周一。')
        process_next_run()
        second = self.followup('@Kimi 再试一次。')
        process_next_run()
        latest = self.followup('@Kimi 改到周二。')
        copied = latest.interjections.get()
        self.assertEqual(latest.decision_state['_forwarded_from'], {str(copied.id): str(original.id)})
        latest.interjections.create(client_request_id=uuid.uuid4(), public_order=latest.next_public_order(),
                                    content=original.content)
        process_next_run()
        self.assertEqual(generate.call_count, 3)
        context = json.loads(generate.call_args.args[0][0]['content'])['conversation']
        words = [row['content'].splitlines()[-1] for row in context if row['role'] == 'user']
        self.assertEqual(words, [first.task.goal, original.content, second.task.goal, latest.task.goal, original.content])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_switching_members_preserves_the_actual_notice_for_copy_review_and_edits(self, generate):
        from .answer_review import _public_text
        from .published_reports import artifact_report, report_for_run
        from .run_presentation import serialize_run
        note = '我把时间写错了，改到周一上午十点。'
        draft = '各位书友，本次读书会改至周二下午三点在青禾书屋举行。'
        reason = '好的，已为您更新通知。'
        generate.side_effect = ['{"reply":"周日下午两点。"}',
                                json.dumps({'reply': reason, 'sendable_text': draft + '我会另行通知。'}),
                                '{"reply":"收到。"}']
        self.start('@Kimi 请帮我写一句能直接发到群里的读书会改期通知，周日下午两点在青禾书屋。', calls=1)
        process_next_run()
        first = self.task.runs.get()
        first.interjections.create(client_request_id=uuid.uuid4(), public_order=first.next_public_order(), content=note)
        second = self.followup('@千问 最后确认改到周二下午三点，地点不变。请重新写一句可以直接转发的通知，不用提旧时间。')
        process_next_run()
        second.refresh_from_db()
        shown = serialize_run(second)
        item, = [row for row in shown['discussion'] if row['kind'] == 'assistant']
        self.assertEqual(item.get('sendable_text'), draft)
        self.assertTrue(item.get('draft_first'))
        self.assertIn(reason, item['full_text'])
        self.assertEqual(item['full_text'].count(draft), 1)
        target = {'id': str(second.pk), 'role': item['role'], 'kind': 'turn'}
        self.assertEqual(_public_text(self.conversation, target), item['full_text'])
        answer = Message.objects.get(id=shown['decision']['result_message_id'])
        original = answer.content
        public = report_for_run(original, second)
        self.assertEqual(artifact_report(second.task.artifacts.get()), public)
        self.assertIn(item['full_text'], public)
        self.assertNotIn('另行通知', public)
        self.followup('@DeepSeek 只把刚才通知里的青禾书屋改成青禾书屋二楼，保留其他文字。')
        process_next_run()
        context = json.loads(generate.call_args.args[0][0]['content'])['conversation']
        self.assertEqual([row['content'] for row in context if row['role'] == 'assistant'][-1], public)
        answer.refresh_from_db()
        self.assertEqual(answer.content, original)
        self.assertEqual(generate.call_count, 3)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_short_draft_keeps_the_explanation_separate_when_reopened(self, generate):
        from .run_presentation import serialize_run
        reason = '按约定比较总场租，两边都达标，周三便宜。'
        draft = '两个班都达到人数要求，周三少270元，建议选周三。'
        generate.return_value = json.dumps({'reply': reason, 'sendable_text': draft + '选定后，我另行处理。'})
        self.start('@Kimi，给我一小段能直接发给他的话。', calls=1)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed')
        self.assertEqual(generate.call_count, 1)
        for state in (serialize_run(run), serialize_run(TeamRun.objects.get())):
            item, = state['discussion']
            self.assertEqual((item['content'], item['sendable_text']), (reason, draft))
            self.assertTrue(item['draft_first'])
        run.task.goal = '请详细分析，给我一小段能直接发给他的话。'
        self.assertNotIn('draft_first', serialize_run(run)['discussion'][0])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_member_failure_does_not_fall_back_or_claim_a_reply(self, generate):
        from .provider import ProviderError
        generate.side_effect = ProviderError('模拟网络超时')
        self.start('@Kimi 你怎么看？')
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('failed', 1, 1))
        self.assertEqual(run.steps.get().provider, 'kimi')
        self.assertFalse(Message.objects.filter(conversation=self.conversation, role='assistant').exists())

    @patch('delivery.team_runner.generate_reply')
    @patch('delivery.decision_team_engine.generate_reply')
    def test_named_followup_during_quick_group_goes_to_requested_member_only(self, first, target):
        from .team_runner import TeamExecution

        def posted(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            payload = {'run_id': str(step.run_id), 'content': '千问呢？', 'client_request_id': str(uuid.uuid4())}
            endpoint = f'/api/conversations/{self.conversation.id}/team-messages'
            for status in (201, 200):
                response = self.client.post(endpoint, json.dumps(payload), content_type='application/json')
                self.assertEqual(response.status_code, status, response.content)
            return '{"mode":"quick","quick_reply":"先听大家意见。"}'
        # A new round may forward pending notes as soon as publication returns.
        after_step = TeamExecution.after_step
        published = []

        def observe_publication(execution, role, *args, **kwargs):
            after_step(execution, role, *args, **kwargs)
            if role.startswith('mention_'):
                published.append((execution.run.steps.get(role=role).status, execution.run.interjections.get().status))

        first.side_effect = posted
        target.return_value = '我的看法是先明确时间。'
        self.start('hello')
        with patch.object(TeamExecution, 'after_step', observe_publication):
            process_next_run()
        self.assertEqual(published, [('completed', 'answered')])
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used), ('completed', 2))
        self.assertEqual(first.call_count, 1)
        self.assertEqual(target.call_count, 1)
        self.assertEqual(target.call_args.kwargs['connection'].provider, 'qwen')
        mention = run.interjections.get()
        self.assertEqual((mention.status, mention.target_provider), ('answered', 'qwen'))
        self.assertFalse(run.steps.filter(provider='kimi', status='completed').exists())

    def assert_quick_result(self, content, answer, generate):
        def generate_member(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            value = {'mode': 'quick', 'quick_reply': answer} if step.role == 'clarifier' else {'reply': step.provider + ' 的回复'}
            return json.dumps(value, ensure_ascii=False)
        generate.side_effect = generate_member
        self.start(content)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, run.decision_state.get('response_kind')), ('completed', 3, 'quick_group'))
        self.assertIn(answer, Message.objects.get(conversation=self.conversation, role='assistant').content)
        self.assertEqual(generate.call_count, 3)
        from .team_views import serialize_run
        discussion = serialize_run(run)['discussion']
        self.assertEqual({item['provider'] for item in discussion}, {'deepseek', 'kimi', 'qwen'})
        self.assertEqual(len(discussion), 3)
        self.assertTrue(run.decision_state.get('result_message_id'))
        self.assertFalse(run.steps.filter(status='pending').exists())
        self.assertEqual(run.steps.filter(status='completed').count(), 3)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_greeting_receives_each_members_natural_reply(self, generate):
        self.assert_quick_result('hello', '你好！', generate)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_simple_question_can_receive_direct_answer(self, generate):
        self.assert_quick_result('1+1等于几？', '等于 2。', generate)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_one_sentence_price_question_corrects_and_groups_new_and_saved_replies(self, generate):
        from workspace.models import Artifact
        from .team_views import serialize_run
        wrong_start = '选乙店：22张时乙店120元，甲店共98元。等等，这样甲店反而更便宜22元——按你给的计价，22张应选甲店，省22元。'
        second = '选甲店，22张共98元，比乙店的120元便宜22元。'
        generate.side_effect = [json.dumps({'mode': 'quick', 'quick_reply': wrong_start}), json.dumps({'reply': second})]
        self.start('乙店说30张以内都收120元，甲的套餐不变。选哪家、便宜多少，一句话就好。', count=2)
        process_next_run()
        run = TeamRun.objects.get()
        expected = '22张应选甲店，省22元。'
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(run.calls_used, 2)
        step = run.steps.get(role='clarifier')
        self.assertEqual(json.loads(step.output)['quick_reply'], expected)
        result = Message.objects.get(pk=run.decision_state['result_message_id'])
        self.assertEqual(result.content, expected)
        # An older database still contains the original member output and the
        # transcript published at the time. Reopening or downloading is read-only.
        step.output = json.dumps({'mode': 'quick', 'quick_reply': wrong_start})
        step.save(update_fields=['output'])
        old = 'DeepSeek：' + wrong_start + '\n\nKimi：' + second
        result.content = old
        result.save(update_fields=['content'])
        artifact = Artifact.objects.get(task=self.task)
        artifact.content = old
        artifact.save(update_fields=['content'])
        public = serialize_run(run)
        self.assertEqual(public['decision']['concise_reply'], expected)
        self.assertEqual([item['content'] for item in public['discussion']], [expected, second])
        response = self.client.get(f'/api/conversations/{self.conversation.id}').json()
        self.assertEqual(response['messages'][-1]['content'], expected)
        self.assertEqual(self.client.get(f'/api/artifacts/{artifact.id}/download').content.decode(), expected)
        result.refresh_from_db()
        self.assertEqual(result.content, old)
        self.assertIn('选乙店', json.loads(run.steps.get(role='clarifier').output)['quick_reply'])

        # A follow-up must see the same answer the user just read, even on an old archive.
        question = '@Kimi 现在应该选哪个？'
        self.message = Message.objects.create(conversation=self.conversation, role='user', content=question)
        self.task = Task.objects.create(owner=self.user, conversation=self.conversation, goal=question, status='waiting')
        generate.side_effect = [json.dumps({'reply': expected})]
        self.start(question, calls=1)
        process_next_run()
        self.assertEqual(generate.call_count, 3)
        packet = json.loads(generate.call_args.args[0][0]['content'])
        self.assertEqual([item['content'] for item in packet['conversation'] if item['role'] == 'assistant'], [expected])
        result.refresh_from_db()
        self.assertEqual(result.content, old)

    def test_explicit_total_mismatch_is_flagged_without_overriding_other_preferences(self):
        from .quick_answers import final_quick_text
        wrong = '选乙：甲总价41元（18×2+5），比乙的50元省9元，且周三交付也早于周五前的要求。'
        notice = final_quick_text(wrong)
        self.assertIn('甲为41元，比乙的50元低9元', notice)
        self.assertIn('推荐的却是乙', notice)
        self.assertEqual(final_quick_text(notice), notice)
        self.assertIn('待确认', final_quick_text('推荐选B，A合计12.50元，比B的14元少花1.5元。'))
        self.assertIn('差额不一致', final_quick_text('选乙，甲共计50元，比乙的48元便宜2元。'))
        for other in (wrong.replace('选乙', '选甲'), '选乙，甲总价41元，比乙的50元省9元，但乙更快。',
                      '选乙，甲总价41元，比乙的50元省9元，且乙有保修。', '选乙，如果甲总价41元，比乙的50元省9元。',
                      '选乙，“甲总价41元，比乙的50元省9元”只是旧报价。', '选丙，甲总价41元，比乙的50元省9元。'):
            self.assertEqual(final_quick_text(other), other)

    def test_opposed_choices_qualifiers_amounts_and_quotes_never_become_consensus(self):
        from .quick_answers import concise_group_reply, final_quick_text
        good = '选甲店，22张共98元，比乙店的120元便宜22元。'
        for other in ('选乙店，省22元。', '选甲店，省12元。', '选甲店，24张共98元，比乙店的120元便宜22元。',
                      '选甲店，22张共110元，比乙店的120元便宜22元。', '如果周四能取，选甲店，省22元。'):
            self.assertFalse(concise_group_reply('一句话就好。', [other, good]), other)
        self.assertFalse(concise_group_reply('不用一句话回答，分别解释。', [good, good]))
        for request in ('不要只用一句话。', '请分别介绍两位成员的判断，一句话就好。', '这段文字是“一句话回答”。'):
            self.assertFalse(concise_group_reply(request, [good, good]))
        other_unit = '选乙方案，需120元。\n等等，按新报价，22份应选甲方案，省22元。'
        self.assertEqual(final_quick_text(other_unit), '22份应选甲方案，省22元。')
        self.assertEqual(concise_group_reply('一句话就好。',
                         [final_quick_text(other_unit), '选甲方案，22份共98元，比乙方案的120元便宜22元。']), '22份应选甲方案，省22元。')
        for text in ('选乙店，如果要周三取。等等，如果改成周四，应选甲店。',
                     '选甲店，省22元。例句写着“等等，应选乙店”。'):
            self.assertEqual(final_quick_text(text), text)
        self.assertIn('待确认', final_quick_text('选甲店，便宜22元。选乙店，便宜22元。'))
        wrong_sum = '选甲店，22张共110元，比乙店的120元便宜22元。'
        self.assertIn('待确认', final_quick_text(wrong_sum))
        self.assertFalse(concise_group_reply('一句话就好。', [wrong_sum, wrong_sum]))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_checked_package_breakdown_can_stay_in_member_detail(self, generate):
        from .team_views import serialize_run
        with_math = '选甲店，24张共106元（90元20张加4张×4元），比乙店的120元便宜14元。'
        plain = '选甲店，24张共106元，比乙店的120元便宜14元。'
        generate.side_effect = [json.dumps({'mode': 'quick', 'quick_reply': with_math}), json.dumps({'reply': plain})]
        self.start('改成24张，哪家便宜、差多少，一句话就好。', count=2)
        process_next_run()
        run = TeamRun.objects.get()
        result = serialize_run(run)
        self.assertEqual(result['decision']['concise_reply'], plain)
        self.assertEqual([entry['content'] for entry in result['discussion']], [with_math, plain])
        self.assertEqual(Message.objects.get(pk=run.decision_state['result_message_id']).content, plain)
        self.assertEqual(run.calls_used, 2)

    def test_incompatible_or_unchecked_package_explanations_remain_separate(self):
        from .quick_answers import concise_group_reply, final_quick_text
        plain = '选甲店，24张共106元，比乙店的120元便宜14元。'
        priced = lambda formula: plain.replace('106元', '106元（' + formula + '）')
        goal = '一句话回答。'
        for unknown in ('按会员价', '90元20张加4张×4元，若免配送费', '90元20张加4份×4元'):
            self.assertFalse(concise_group_reply(goal, [plain, priced(unknown)]))
            self.assertEqual(final_quick_text(priced(unknown)), priced(unknown))
        for invalid in ('90元20张加4张×5元', '90元19张加4张×4元'):
            self.assertFalse(concise_group_reply(goal, [plain, priced(invalid)]))
            self.assertIn('待确认', final_quick_text(priced(invalid)))
        # Both equations give 24 items and 106 yuan but describe different contracts.
        with_math = priced('90元20张加4张×4元')
        self.assertFalse(concise_group_reply(goal, [with_math, priced('100元22张加2张×3元')]))
        self.assertFalse(concise_group_reply(goal, [with_math, plain.replace('甲店', '丙店')]))
        ascii_math = plain.replace('106元', '106元(90元20张+4张*4元)')
        self.assertEqual(concise_group_reply(goal, [plain, ascii_math]), plain)
        self.assertFalse(concise_group_reply('改成22张，一句话就好。', [plain, with_math]))
        only_chosen_price = '24张选甲店，106元（90元20张+4张×4元），省14元。'
        only_other_price = '选甲店，比乙店130元便宜14元。'
        self.assertFalse(concise_group_reply(goal, [only_chosen_price, only_other_price, '24张选甲店，省14元。']))
        for invalid in ('24张选甲店，22张共106元，比乙店120元便宜14元。',
                        '选甲店，24张共106元，比甲店120元便宜14元。',
                        '选乙店：22张时乙店120元。等等，22张应选甲店，22张共106元，比乙店的120元便宜18元。'):
            self.assertIn('待确认', final_quick_text(invalid))
            self.assertFalse(concise_group_reply(goal, [final_quick_text(invalid)] * 2))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_ordinary_followup_keeps_referent_for_the_first_member(self, generate):
        self.message.content = '给我两个名字'
        self.message.save(update_fields=['content'])
        Message.objects.create(conversation=self.conversation, role='assistant', content='River 和 Cloud')
        question = '把第二个名字译成法语'
        self.message = Message.objects.create(conversation=self.conversation, role='user', content=question)

        def answer(messages, **kwargs):
            packet = json.loads(messages[0]['content'])
            if AgentStep.objects.get(status='running').role == 'clarifier':
                self.assertEqual(packet['preceding_public_reply'], 'River 和 Cloud')
                self.assertEqual(packet['conversation'][-1]['content'], question)
                return json.dumps({'mode': 'quick', 'quick_reply': 'Cloud 可以译作 Nuage。'})
            return json.dumps({'reply': 'Nuage。'})

        generate.side_effect = answer
        self.start(question)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed')
        self.assertIn('Cloud 可以译作 Nuage', Message.objects.get(pk=run.decision_state['result_message_id']).content)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_failed_member_keeps_earlier_reply_without_inventing_others(self, generate):
        from .provider import ProviderError
        from .team_views import serialize_run
        def answer(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            if step.role == 'clarifier':
                return json.dumps({'mode': 'quick', 'quick_reply': '你好！'}, ensure_ascii=False)
            raise ProviderError('模拟连接失败')
        generate.side_effect = answer
        self.start('hello')
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used), ('failed', 2))
        self.assertEqual([item['provider'] for item in serialize_run(run)['discussion']], ['deepseek'])
        self.assertFalse(Message.objects.filter(conversation=self.conversation, role='assistant').exists())

    @patch('delivery.decision_team_engine.generate_reply')
    def test_explicit_complex_question_cannot_be_bypassed_by_quick_classification(self, generate):
        def reply(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            value = {'mode': 'quick', 'quick_reply': '随便选一个。'} if stage == 'clarifier' else fixture(stage)
            return json.dumps(value, ensure_ascii=False)
        generate.side_effect = reply
        text = '请比较两个方案的风险'
        self.start(text)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed')
        self.assertEqual(run.steps.filter(role__startswith='analysis_', status='completed').count(), 3)
        self.assertEqual(run.decision_state['brief_draft']['goal'], text)
        self.assertNotIn('随便选一个', Message.objects.get(conversation=self.conversation, role='assistant').content)

    def material(self, content, *, included=True):
        SourceMaterial.objects.create(owner=self.user, conversation=self.conversation, kind='file',
            name='本轮说明', media_type='text/plain', content=content, byte_size=len(content.encode()),
            sha256=hashlib.sha256(content.encode()).hexdigest(), included=included, metadata={})

    @patch('delivery.decision_team_engine.generate_reply')
    def test_local_replacement_preserves_punctuation_and_time_across_two_models(self, generate):
        from .run_presentation import serialize_run
        from .published_reports import report_for_run
        original = '各位书友，读书会改至周二下午三点，\n地点为青禾书屋。'
        target = original.replace('青禾书屋', '青禾书屋二楼')
        generate.side_effect = [
            json.dumps({'reply':'可直接转发。','sendable_text':original}),
            json.dumps({'reply':'已修改。','sendable_text':target.replace('周二', '周一').replace('，\n', '，')}),
            '{"reply":"收到了。"}',
        ]
        self.start('@Kimi 写一条能直接发给书友的群通知。地点青禾书屋，周二下午三点。', calls=1)
        process_next_run()
        second = self.followup('@DeepSeek 只把刚才通知里的青禾书屋改成青禾书屋二楼，保留其他文字。')
        process_next_run()
        second.refresh_from_db()
        self.assertEqual((second.status, second.calls_used, generate.call_count), ('completed', 1, 2), second.error)
        row, = serialize_run(second)['discussion']
        self.assertEqual(row['sendable_text'], target)
        self.assertIn('系统逐字替换', row['full_text'])
        self.assertEqual(row['draft_change'], {'start':original.index('青禾书屋'),'before':'青禾书屋','after':'青禾书屋二楼'})
        self.assertNotIn('周一', row['full_text'])
        saved = Message.objects.get(id=second.decision_state['result_message_id'])
        public = report_for_run(saved.content, second)
        self.assertEqual(public.count(target), 1)
        self.assertEqual(json.loads(generate.call_args.args[0][0]['content'])['exact_edit']['old'], '青禾书屋')
        self.followup('@千问 请解释刚才的修改。')
        process_next_run()
        next_input = json.loads(generate.call_args.args[0][0]['content'])['conversation']
        self.assertEqual(next_input[-2]['content'], public)
        self.assertNotIn('周一', next_input[-2]['content'])
        self.assertEqual(generate.call_count, 3)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_material_is_sent_once_and_bound_to_the_real_source_snapshot(self, generate):
        from .run_presentation import serialize_run
        self.material('附注中有特殊说明。\n工作日每小时120元，周末另计。')
        self.material('未勾选的机密材料', included=False)
        generate.return_value = json.dumps({'reply': '工作日每小时120元。[S1]',
            'source_quotes': [{'source': 'S1', 'quote':'工作日每小时120元', 'name':'模型伪造资料名'}]}, ensure_ascii=False)
        self.start('@Kimi 资料里工作日的价格是多少？', calls=1)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1), run.error)
        request = generate.call_args.args[0][0]['content']
        packet = json.loads(request)
        self.assertEqual(request.count('附注中有特殊说明'), 1)
        self.assertNotIn('未勾选的机密材料', request)
        self.assertNotIn('附注中有特殊说明', str(packet['conversation']))
        self.assertEqual(packet['sources'][0]['reference'], 'S1')
        self.assertNotIn('source_quotes', json.loads(run.steps.get().output))
        presented = serialize_run(run)
        self.assertNotIn('模型伪造资料名', str(presented))
        row, = presented['discussion'][0]['source_quotes']
        self.assertEqual((row['name'], row['excerpt'], row['line']), ('本轮说明', '工作日每小时120元', 2))
        self.assertNotIn('sources', run.decision_state)
        self.assertNotIn('_direct_references', presented['decision'])

    @patch('delivery.decision_team_engine.generate_reply')
    def test_requested_quote_missing_in_a_positive_answer_is_disclosed_even_without_an_id(self, generate):
        from .run_presentation import serialize_run
        self.material('工作日每小时120元，周末另计。')
        generate.return_value = json.dumps({'reply':'票价是20元。','sendable_text':'工作日按20元结算。'}, ensure_ascii=False)
        self.start('@Kimi 工作日的价格是多少？请附上出处，替我拟一条给客户的消息。', calls=1)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, generate.call_count), ('completed', 1, 1), run.error)
        self.assertTrue(json.loads(generate.call_args.args[0][0]['content'])['needs_quote'])
        self.assertIn('明确要求出处', generate.call_args.kwargs['system_instruction'])
        row, = serialize_run(run)['discussion']
        self.assertIn('没有可定位的原文', row['source_warning'])
        self.assertIn(row['source_warning'], row['full_text'])
        self.assertIn(row['source_warning'], Message.objects.get(role='assistant').content)
        self.assertNotIn('sendable_text', json.loads(run.steps.get().output))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_an_unmatched_direct_quote_cannot_support_a_copyable_draft(self, generate):
        from .run_presentation import serialize_run
        self.material('本周价格为120元。')
        generate.return_value = json.dumps({'reply': '本周20元。[S1]', 'sendable_text': '本周价格20元。',
            'source_quotes': [{'source': 'S1', 'quote':'20元'}]}, ensure_ascii=False)
        self.start('@Kimi 给我一句可直接发给同事的报价。', calls=1)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed', run.error)
        row, = serialize_run(run)['discussion']
        self.assertNotIn('source_quotes', row)
        self.assertNotIn('sendable_text', row)
        self.assertNotIn('sendable_text', json.loads(run.steps.get().output))
        self.assertIn('逐字匹配', row['source_warning'])
        self.assertIn(row['source_warning'], row['full_text'])
        self.assertIn(row['source_warning'], Message.objects.get(role='assistant').content)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_attached_source_prevents_quick_bypass(self, generate):
        content = '模拟资料'
        SourceMaterial.objects.create(owner=self.user, conversation=self.conversation, kind='file',
            name='资料', media_type='text/plain', content=content, byte_size=len(content.encode()),
            sha256=hashlib.sha256(content.encode()).hexdigest(), included=True, metadata={})
        def reply(messages, **kwargs):
            stage = AgentStep.objects.get(status='running').role
            value = {'mode': 'quick', 'quick_reply': '你好！'} if stage == 'clarifier' else fixture(stage)
            return json.dumps(value, ensure_ascii=False)
        generate.side_effect = reply
        self.start('hello')
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(run.status, 'completed')
        self.assertEqual(run.steps.filter(role__startswith='analysis_', status='completed').count(), 3)
        self.assertNotIn('你好！', Message.objects.get(conversation=self.conversation, role='assistant').content)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_reply_style_arriving_during_greeting_keeps_the_quick_route(self, generate):
        from workspace.reply_style import style_instruction

        def answer(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            if step.role == 'clarifier':
                url = f'/api/conversations/{self.conversation.id}/team-messages'
                payload = {'run_id': str(step.run_id), 'content': '鸡毛的，说中文', 'client_request_id': str(uuid.uuid4())}
                for _ in range(2):
                    response = self.client.post(url, payload, content_type='application/json')
                    self.assertTrue(response.json()['reply_style_applied'], response.content)
                return '{"mode":"quick","quick_reply":"你好！"}'
            self.assertIn('用中文回复', style_instruction())
            return '{"reply":"你好！"}'

        generate.side_effect = answer
        self.start('hello')
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual((run.status, run.calls_used, run.decision_state['response_kind']), ('completed', 3, 'quick_group'))
        self.assertEqual(generate.call_count, 3)
        self.assertFalse(run.interjections.exists())
        self.assertEqual(self.conversation.messages.filter(reply_style__isnull=False).count(), 1)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_new_interjection_during_quick_call_is_not_lost_or_answered_by_stale_reply(self, generate):
        def reply(messages, **kwargs):
            step = AgentStep.objects.get(status='running')
            payload = {'run_id': str(step.run_id), 'content': '我还有补充', 'target_provider': '',
                       'client_request_id': str(uuid.uuid4())}
            result = self.client.post(f'/api/conversations/{self.conversation.id}/team-messages',
                                      json.dumps(payload), content_type='application/json')
            self.assertEqual(result.status_code, 201)
            return json.dumps({'mode': 'quick', 'quick_reply': '你好！'}, ensure_ascii=False)
        generate.side_effect = reply
        self.start('hello')
        process_next_run()
        run = TeamRun.objects.get()
        self.assertNotEqual(run.status, 'completed')
        self.assertEqual(TeamInterjection.objects.get().status, 'pending')
        self.assertFalse(Message.objects.filter(conversation=self.conversation, role='assistant').exists())
