"""Older stored runs and new runs use the same public discussion rendering."""
import json
import uuid
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase

from workspace.models import Conversation, Task
from .models import AgentStep, TeamInterjection, TeamRun
from .team_views import serialize_run


class DiscussionPresentationTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_user(email='presentation@example.test', password='ExamplePass123!')
        conversation = Conversation.objects.create(owner=user, title='讨论')
        task = Task.objects.create(owner=user, conversation=conversation, goal='选择方案', status='waiting')
        self.run = TeamRun.objects.create(task=task, execution_id=uuid.uuid4(), team_revision='test',
            workflow='decision_v1', status='completed', decision_state={'analyses': [
                {'participant': 'p1', 'stance': 'conditional', 'stance_reason': '需要预算',
                 'claims': [{'proposal': '方案A'}]}]})

    def step(self, role, output, position):
        return AgentStep.objects.create(run=self.run, role=role, position=position, label=role,
            provider='deepseek', model='synthetic', status='completed', output=json.dumps(output, ensure_ascii=False))

    def test_empty_rounds_are_not_messages_but_steps_remain_available(self):
        self.step('review_p1', {'findings': []}, 1)
        self.step('response_p1', {'responses': [], 'stance': 'conditional', 'stance_subject': '方案A',
                                  'stance_reason': '预算需要进一步确认', 'note': '补充内容'}, 2)
        data = serialize_run(TeamRun.objects.get(pk=self.run.pk))
        self.assertEqual(data['discussion'], [])
        self.assertEqual([step['role'] for step in data['steps']], ['review_p1', 'response_p1'])

    def test_initial_recommendations_identify_updates_absent_from_the_shared_input(self):
        first = self.step('analysis_p1', {'recommendation': '甲便宜。'}, 1)
        second = self.step('analysis_p2', {'recommendation': '先选甲。'}, 2)
        for step, order in ((first, 4), (second, 6)):
            step.public_order = order
            step.save(update_fields=['public_order'])
        for order, words in ((2, '两家都能取件。'), (3, '乙也开放预约。'), (5, '甲的报价只含20张。')):
            TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
                                          content=words, public_order=order, status='included')

        def missed():
            published = serialize_run(self.run)['discussion']
            by_id = {item['id']: item['content'] for item in published if item['kind'] == 'user'}
            return [[by_id[key] for key in item.get('later_user_notes', [])]
                    for item in published if item['kind'] == 'assistant']

        self.assertEqual(missed(), [['甲的报价只含20张。']] * 2)
        self.run.decision_state['_analysis_input_order'] = 2
        self.assertEqual(missed(), [['乙也开放预约。', '甲的报价只含20张。']] * 2)

    def test_delayed_reviews_mark_only_unseen_notes_between_input_and_publication(self):
        for i in range(1, 4):
            step = self.step(f'review_p{i}', {'findings': [{'reason': '先核实租金。'}]}, i)
            step.public_order = (2, 5, 6)[i - 1]
            step.save(update_fields=['public_order'])
        notes = [TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(), content=words,
                  public_order=order, status='included') for order, words in
                 ((1, '优先同场'), (3, '加两人'), (4, '租金改为200'), (7, '确认预算'))]
        # Public ordering must win even if timestamps sort the other way.
        TeamInterjection.objects.filter(pk=notes[2].pk).update(created_at=notes[1].created_at - timedelta(seconds=1))
        self.run.decision_state.update(_analysis_input_order=1, _turn_inputs={
            'review_p1': [], 'review_p2': [], 'review_p3': [str(notes[1].pk)]})
        data = serialize_run(self.run)
        self.assertNotIn('_turn_inputs', data['decision'])
        rows = {item['role']: item for item in data['discussion'] if item['kind'] == 'assistant'}
        self.assertNotIn('later_user_notes', rows['review_p1'])
        self.assertEqual(rows['review_p2']['later_user_notes'], [str(notes[1].pk), str(notes[2].pk)])
        self.assertEqual(rows['review_p3']['later_user_notes'], [str(notes[2].pk)])
        self.assertIn('依据补充前的信息', rows['review_p2']['full_text'])

    def test_direct_answer_marks_only_unseen_notes_already_visible_when_the_answer_arrived(self):
        self.run.decision_state = {'response_kind': 'direct_member', 'direct_provider': 'deepseek'}
        self.run.task.goal = '给一句可原样发给场地方的问题。'
        step = self.step('quick_p1', {'reply': '请问周日可以预订吗？'}, 1)
        step.public_order = 4
        step.save(update_fields=['public_order'])

        def answer():
            return next(item for item in serialize_run(self.run)['discussion'] if item['role'] == 'quick_p1')

        def note(order, text, status='pending', target=''):
            return TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
                content=text, public_order=order, status=status, target_provider=target)

        note(1, '活动改为周日。', 'answered')
        note(3, '这个问题稍后再问另一位成员。', target='kimi')
        note(5, '下一轮再问退订规则。')
        self.assertNotIn('later_user_notes', answer())
        correction = note(2, '更正，日期改成下周一。')
        for status in ('pending', 'forwarded'):
            correction.status = status
            correction.save(update_fields=['status'])
            shown = answer()
            self.assertEqual(shown['later_user_notes'], [str(correction.pk)])
            self.assertNotIn('sendable_text', shown)
            self.assertNotIn('draft_first', shown)
            self.assertIn('周日', shown['content'])
        self.run.status = 'running'
        self.assertNotIn('later_user_notes', answer())

    def test_late_correction_withholds_separate_text_from_copy_review_and_history(self):
        from .published_reports import report_for_run
        self.run.decision_state = {'response_kind': 'direct_member', 'direct_provider': 'deepseek'}
        self.run.task.goal = '请写一条读书会通知。'
        draft = '周日下午两点在青禾书屋见。'
        original = '请复制下面的内容。'
        step = self.step('quick_p1', {'reply': original, 'sendable_text': draft}, 1)
        step.public_order = 2
        step.save(update_fields=['public_order'])
        note = self.run.interjections.create(client_request_id=uuid.uuid4(), content='更正，改到周一。', public_order=1)
        for status in ('pending', 'forwarded'):
            note.status = status
            note.save(update_fields=['status'])
            shown = serialize_run(self.run)
            item = next(i for i in shown['discussion'] if i['kind'] == 'assistant')
            self.assertTrue(item['draft_withheld'])
            self.assertNotIn(draft, str(item))
            self.assertEqual(item['full_text'], '【依据补充前的信息】\n' + original)
            text = report_for_run(original, self.run, public_run=shown)
            self.assertIn(item['full_text'], text)
            self.assertNotIn(draft, text)

    def test_group_drafts_are_attributed_once_and_contain_only_the_checked_wording(self):
        from .published_reports import report_for_run
        self.run.task.goal = '请写一条群公告。'
        self.run.decision_state = {'response_kind': 'quick_group', 'participants': [
            {'provider': 'deepseek', 'model': 'synthetic', 'label': '甲'},
            {'provider': 'kimi', 'model': 'second', 'label': '乙'}]}
        a = '周二下午三点，青禾书屋见。'
        b = '读书会定在周二下午三点。'
        self.step('clarifier', {'mode': 'quick', 'quick_reply': a, 'sendable_text': a}, 1)
        second = self.step('quick_p2', {'reply': '请查收。', 'sendable_text': b + '我会另行通知。'}, 2)
        second.provider, second.model = 'kimi', 'second'
        second.save(update_fields=['provider', 'model'])
        public = report_for_run('甲：' + a + '\n\n乙：请查收。', self.run)
        self.assertEqual(public, '甲：' + a + '\n\n乙：请查收。\n\n【拟稿】\n' + b)

    def test_historical_message_does_not_offer_unverified_or_annotated_deadlines_for_copy(self):
        self.run.task.goal = '给一句可原样发给场地方的问题。'
        self.run.task.save(update_fields=['goal'])
        question = '请问免费取消截止“28号前”具体是几点？'
        step = self.step('analysis_p1', {'recommendation': '可原样发送：' + question}, 1)
        step.public_order = 1
        step.save(update_fields=['public_order'])
        TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
            content='补充，28号前可免费取消。', public_order=2, status='included')

        def member_draft():
            return next(item.get('sendable_text') for item in serialize_run(self.run)['discussion']
                        if item['role'] == 'analysis_p1')

        self.assertIsNone(member_draft())  # The later note cannot warrant the earlier message.
        self.run.decision_state['brief'] = {'answers': '28号前可免费取消。'}
        self.assertEqual(member_draft(), question)
        step.output = json.dumps({'recommendation': '可原样发送：' +
            question.replace('”', '”（本轮可核对材料尚不能确认这项截止时间）')})
        step.save(update_fields=['output'])
        self.assertIsNone(member_draft())

    def test_historical_pointer_is_omitted_from_the_bubble_and_public_reply_metadata(self):
        note = TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(), public_order=1,
            content='给一句可以原样发给场地方的问题。', status='included')
        question = '请问最晚几点能确认周六场地是否可用？'
        advice = '先确认取消截止时间。'
        original = advice + '原样发给场地方的问题见 sendable_text。'
        self.run.decision_state['user_replies'] = {'review_p1': {'text': original,
                                                                  'interjection_ids': [str(note.pk)]}}
        self.run.save(update_fields=['decision_state'])
        self.step('review_p1', {'user_reply': original, 'findings': [], 'sendable_text': question}, 1)
        data = serialize_run(self.run)
        member = next(item for item in data['discussion'] if item['role'] == 'review_p1')
        self.assertEqual(member['content'], advice)
        self.assertEqual(member['turn']['text'], advice)
        self.assertEqual(member['sendable_text'], question)
        self.assertEqual(data['decision']['user_replies']['review_p1']['text'], advice)
        self.run.refresh_from_db()
        self.assertEqual(self.run.decision_state['user_replies']['review_p1']['text'], original)

    def test_sendable_fields_keep_legacy_output_and_use_only_permissions_received_by_each_stage(self):
        self.run.task.goal = '给我一句可以原样发给场地方的问题。'
        self.run.task.save(update_fields=['goal'])
        q = '请问周六还有空位吗？'
        offer = '我们今天就付订金。'
        note = TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
            content=offer, public_order=1, status='included')
        step = self.step('analysis_p1', {'recommendation': '可原样发送：“' + q + offer + '”'}, 1)
        step.public_order = 2
        step.save(update_fields=['public_order'])
        final = self.step('synthesizer', {'recommendation': '先问场地。', 'sendable_text': q + offer}, 2)
        final.public_order = 3
        final.save(update_fields=['public_order'])
        data = serialize_run(self.run)
        member = next(item for item in data['discussion'] if item['role'] == 'analysis_p1')
        self.assertEqual(member['sendable_text'], q)
        self.assertIn(offer, member['content'])
        self.assertEqual(data['decision']['sendable_text'], q + offer)
        TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
            content='现在不付订金。', public_order=4, status='included')
        self.assertEqual(serialize_run(self.run)['decision']['sendable_text'], q)
        self.assertNotIn('sendable_text', next(item for item in data['discussion'] if item['id'] == str(note.pk)))

    def test_real_findings_responses_and_changed_stance_are_retained(self):
        self.step('review_p1', {'findings': [{'reason': '预算未核实'}]}, 1)
        self.step('response_p2', {'responses': [{'reason': '需要复核', 'decision': 'reject', 'changed': True}]}, 2)
        self.step('response_p1', {'responses': [], 'stance': 'oppose', 'stance_subject': '方案A',
                                  'stance_reason': '预算不足'}, 3)
        discussion = serialize_run(self.run)['discussion']
        self.assertEqual(len(discussion), 3)
        self.assertIn('预算未核实', discussion[0]['content'])
        self.assertIn('不接受', discussion[1]['content'])
        self.assertIn('已调整观点', discussion[1]['content'])
        self.assertIn('反对', discussion[2]['content'])
        self.assertEqual(discussion[2]['role'], 'opinion_update')
        self.assertEqual(discussion[2]['label'], '意见更新')

    def test_malformed_and_unrecognized_content_is_not_silently_suppressed(self):
        self.step('review_p1', {'findings': None}, 1)
        self.step('review_p2', {'findings': [], 'note': '需要额外核实'}, 2)
        data = serialize_run(self.run)
        content = [item['content'] for item in data['discussion']]
        self.assertIn('格式未识别', content[0])
        self.assertEqual(len(content), 1)
        self.assertIn('需要额外核实', data['steps'][1]['output'])

    def test_missing_initial_opinion_does_not_invent_change(self):
        self.step('response_p2', {'responses': [], 'stance': 'oppose', 'stance_reason': '可能超预算'}, 1)
        data = serialize_run(self.run)
        self.assertEqual(data['discussion'], [])
        self.assertIn('可能超预算', data['steps'][0]['output'])

    def test_old_failed_turn_shows_a_whole_reason_and_keeps_all_nine_findings(self):
        self.run.status = 'failed'
        reasons = [f'条件 {i} 需要进一步确认。除非拿到原始报价，否则结论待定。' for i in range(9)]
        self.step('review_p1', {'findings': [{'claim_id': 'UNKNOWN', 'reason': s} for s in reasons]}, 1)
        item = serialize_run(self.run)['discussion'][0]
        self.assertEqual(item['turn'], {'text': reasons[0], 'detail_label': '完整核验（9 条）'})
        for reason in reasons:
            self.assertIn(reason, item['content'])

    def test_evidence_based_agreement_is_not_described_as_an_objection(self):
        state = self.run.decision_state
        state['participants'] = [{'id': 'p1', 'label': '甲'}, {'id': 'p2', 'label': '乙'}]
        state['analyses'] = [{'participant': 'p2', 'claims': [{'id': 'P2C1', 'author': 'p2', 'text': '乙便宜。'}]}]
        state['reviews'] = [{'id': 'R1', 'reviewer': 'p1', 'author': 'p2', 'claim_id': 'P2C1',
                             'reason': '两笔相差 21 元。', 'verdict': 'supported', 'evidence_ids': ['E1']}]
        self.step('review_p1', {'findings': [{'claim_id': 'P2C1', 'reason': '两笔相差 21 元。'}]}, 1)
        self.step('response_p2', {'responses': [{'finding_id': 'R1', 'decision': 'accept', 'reason': '我也算得 21 元。'}]}, 2)
        review, response = serialize_run(self.run)['discussion']
        self.assertIn('核验意见', review['content'])
        self.assertNotIn('质疑', review['content'])
        self.assertEqual(response['turn']['decision'], '接受核验意见')
        self.assertEqual(response['turn']['reply_to']['label'], '甲')
        state['reviews'][0]['verdict'] = 'refuted'
        self.assertEqual(serialize_run(self.run)['discussion'][1]['turn']['decision'], '接受质疑')

    def test_replies_link_to_actual_claim_or_challenge_and_skip_unlinked_findings(self):
        state = self.run.decision_state
        state['participants'] = [{'id': 'p1', 'label': 'DeepSeek', 'provider': 'deepseek', 'model': 'synthetic'},
                                 {'id': 'p2', 'label': 'Kimi', 'provider': 'kimi', 'model': 'synthetic'}]
        state['analyses'] = [{'participant': 'p2', 'claims': [{'id': 'P2C1', 'author': 'p2', 'text': '可以先试一次。'}]}]
        state['reviews'] = [{'id': 'R1', 'reviewer': 'p1', 'author': 'p2', 'claim_id': 'P2C1', 'reason': '先确定试用成本。',
                             'evidence_ids': ['E1']}]
        state['unlinked_review_counts'] = {'review_p1': 1, 'extra_review': 1}
        self.step('review_p1', {'findings': [{'claim_id': 'BAD', 'reason': '错误编号', 'important': True},
                                             {'claim_id': ' p2c1 ', 'reason': '先确定试用成本。'}]}, 1)
        self.step('response_p2', {'responses': [{'finding_id': 'R1', 'reason': '我会先问报价。', 'decision': 'accept'}]}, 2)
        self.step('extra_review', {'findings': [{'claim_id': 'P2C1', 'reason': '不是本次追加核验的对象。'}]}, 3)
        review, response, extra = serialize_run(self.run)['discussion']
        self.assertEqual(review['turn']['text'], '先确定试用成本。')
        self.assertEqual(review['turn']['reply_to'], {'kind': 'member', 'label': 'Kimi', 'text': '可以先试一次。',
                                                      'evidence_ids': ['E1']})
        self.assertIn('错误编号', review['content'])
        self.assertEqual(response['turn']['reply_to'], {'kind': 'member', 'label': 'DeepSeek', 'text': '先确定试用成本。'})
        self.assertEqual(response['turn']['decision'], '接受质疑')
        self.assertFalse(extra['turn']['text'])
        self.assertNotIn('reply_to', extra['turn'])
        self.assertIn('不是本次追加核验的对象。', extra['content'])
        state['reviews'].append({**state['reviews'][0], 'id': 'R2', 'evidence_ids': ['E2']})
        ambiguous = serialize_run(self.run)['discussion'][0]['turn']
        self.assertEqual(ambiguous['reply_to']['text'], '可以先试一次。')
        self.assertNotIn('evidence_ids', ambiguous['reply_to'])

    def test_user_reply_exposes_only_its_own_executed_review_calculation(self):
        note = TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
            content='按新数量计算。', status='included')
        state = self.run.decision_state
        state['participants'] = [{'id': 'p1', 'label': '甲'}, {'id': 'p2', 'label': '乙'}]
        state['analyses'] = [{'participant': 'p2', 'claims': [{'id': 'P2C1', 'author': 'p2', 'text': '数量有变化。'}]}]
        state['user_replies'] = {'review_p1': {'text': '我估计能解决560单。', 'interjection_ids': [str(note.id)]}}
        state['reviews'] = [{'id': 'R1', 'reviewer': 'p1', 'author': 'p2', 'claim_id': 'P2C1',
                             'reason': '分两类算。', 'evidence_ids': ['E1', 'E2', 'E3']}]
        calc = {'type': 'calculation', 'expression': '200*0.9+800*0.4', 'scope': '两类问题',
                'status': 'executed', 'result': '500', 'id': 'E3'}
        state['evidence'] = [{'id': 'E1', 'type': 'user', 'excerpt': '原话'}, {**calc, 'id': 'E2', 'scope': '旧条件'}, calc]
        self.step('review_p1', {'findings': [{'claim_id': 'P2C1', 'reason': '分两类算。',
            'calculation': {'expression': calc['expression'], 'scope': calc['scope']}}]}, 1)

        def turn():
            return next(item['turn'] for item in serialize_run(self.run)['discussion'] if item['role'] == 'review_p1')

        self.assertEqual(turn()['reply_to'], {'kind': 'user', 'label': '你', 'text': note.content, 'evidence_ids': ['E3']})
        self.assertEqual(turn()['text'], '我估计能解决560单。')
        for field, bad in [('status', 'not_run'), ('scope', '其他条件'), ('expression', '2*250')]:
            state['evidence'][-1] = {**calc, field: bad}
            self.assertNotIn('evidence_ids', turn()['reply_to'])
        state['evidence'][-1] = calc
        state['reviews'].append({**state['reviews'][0], 'id': 'R2'})
        self.assertNotIn('evidence_ids', turn()['reply_to'])

    def test_only_state_linked_user_replies_become_messages_even_for_empty_stages(self):
        note = TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
            content='请给出已有的结论。', target_provider='kimi', status='included')
        state = self.run.decision_state
        reply = '现在更倾向按月付费，报价还在核对。'
        state['user_replies'] = {role: {'text': reply, 'interjection_ids': [str(note.id)]}
                                  for role in ['review_p1', 'synthesizer']}
        state['user_replies']['review_p3'] = {'text': '未关联其他轮的回复', 'interjection_ids': [str(uuid.uuid4())]}
        self.step('review_p1', {'findings': []}, 1)
        self.step('review_p2', {'findings': [], 'user_reply': '未关联的答复'}, 2)
        self.step('review_p3', {'findings': []}, 3)
        self.step('synthesizer', {'recommendation': '汇总建议'}, 4)
        items = [item for item in serialize_run(self.run)['discussion'] if item['kind'] == 'assistant']
        self.assertEqual([item['role'] for item in items], ['review_p1', 'synthesizer'])
        for item in items:
            self.assertEqual(item['content'], reply)
            self.assertEqual(item['turn']['reply_to'], {'kind': 'user', 'label': '你', 'text': note.content})

    def test_long_legacy_text_is_kept_whole_and_fenced_json_uses_the_worker_parser(self):
        reason = '原文中的条件和假设都需要保留。' * 18 + '所以目前不能下结论。'
        step = self.step('review_p1', {'findings': [{'reason': '次要条件。'}, {'reason': reason, 'important': True}]}, 1)
        step.output = '```json\n' + step.output + '\n```'
        step.save(update_fields=['output'])
        data = serialize_run(self.run)
        self.assertEqual(data['discussion'][0]['turn']['text'], reason)
        self.assertIn(reason, data['discussion'][0]['content'])
        self.assertEqual(data['steps'][0]['output'], step.output)

    def test_direct_mentions_link_only_to_the_note_for_the_addressed_member(self):
        for position, length, target in [(1, 18, 'deepseek'), (2, 22, 'deepseek'), (3, 18, 'kimi')]:
            note = TeamInterjection.objects.create(run=self.run, client_request_id=uuid.uuid4(),
                content=f'第 {position} 个问题', target_provider=target, status='answered')
            step = self.step('mention_' + note.id.hex[:length], {}, position)
            step.output = '我会先核对导师的时间。'
            step.save(update_fields=['output'])
        messages = [item for item in serialize_run(self.run)['discussion'] if item['kind'] == 'assistant']
        for index, item in enumerate(messages[:2], 1):
            self.assertEqual(item['turn']['reply_to']['text'], f'第 {index} 个问题')
            self.assertEqual(item['turn']['text'], item['content'])
        self.assertNotIn('turn', messages[2])
