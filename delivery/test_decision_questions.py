import json
import uuid
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase

from workspace.models import Conversation, Message, Task
from .decision_questions import compact_report_questions, unique_open_questions
from .decision_synthesis import ReviewedClaims, SynthesisRequest, record_summary
from .decision_team_engine import make_state, render_result, run_decision
from .models import TeamRun
from .test_decision_team import connections, fixture


REVIEW = ('待核实主张：E6只说明乙“周三前可免费取消”，E7只说明“周二晚要定”，两份材料没有交代'
          '周三前免费取消的截止时刻，也没有说明周二晚确定后是否仍在免费取消窗口内。'
          '因此，“主要提供确定后的调整空间”是把两个时间点联系起来得出的推断，缺少解释两者关系的原文，'
          '不能当作已确立事实；应把截止时刻列为待问。')
SHORT = '乙“周三前可免费取消”的具体截止时刻（具体日期及当天几点）'
REFUND = '乙免费取消截止后能否改期或退费、退多少'


class OpenQuestionTests(SimpleTestCase):
    def _scope_case(self, unknowns, *, repeated=True, correction=''):
        state = make_state(connections(), [])
        rule = '我们只能和一家签约'
        value = {'recommendation': '比较两家的到货时间。', 'unknowns': unknowns,
                 'scope_match': {'rule_quote': rule, 'link_quote': '你要求同一辆车'},
                 'scope_notes': {'伪造': ['不得采用']}}
        packet = {'repeated_review_targets': ['P1C1']} if repeated else {}
        request = SynthesisRequest(packet, '', {}, False)
        record_summary(state, ReviewedClaims({}, [], [], []), request, value, source_map={},
                       user_statements=[rule + '。送货由对方安排。', correction], pending_count=0,
                       user_updated=bool(correction))
        self.assertEqual(value['unknowns'], unknowns)
        return state

    def test_scope_projection_keeps_the_question_and_labels_the_conditional_in_the_report(self):
        question = '乙的“统一配送”是一次到齐还是分批送达'
        notes = ['若分批送达而你又坚持一次到齐，乙就不合适。', '如果你允许分批送达，可以再比较运费。']
        state = self._scope_case([question + '；' + notes[0], question + '; ' + notes[1], REFUND])
        self.assertEqual(state['summary']['unknowns'], [question + '？', REFUND])
        self.assertEqual(state['unresolved'], [question + '？', REFUND])
        report = render_result(state)
        self.assertIn('你曾提到「我们只能和一家签约」', report)
        self.assertEqual(report.count(question), 1)
        for note in notes:
            self.assertEqual(report.count(note), 1)
            self.assertIn('  模型推演（请核对前提是否适用）　' + note, report)
        self.assertNotIn('伪造', report)
        self.assertNotIn('你要求同一辆车', report)
        self.assertIn('- ' + REFUND, report)

    def test_conditional_split_requires_a_current_rule_and_unambiguous_prose(self):
        original = '甲是否送货；如果你希望当天到，应先问到货时间。'
        for args in ({'repeated': False}, {'correction': '签约限制取消。'}):
            summary = self._scope_case([original], **args)['summary']
            self.assertEqual(summary['unknowns'], [original])
            self.assertNotIn('scope_notes', summary)
        preserved = [
            '甲“是否送货；如果你希望当天到，应先问到货时间。”',
            '原文写“甲是否送货”；如果你希望当天到，应先问到货时间。',
            '甲是否送货；若你要求送达，运费是多少？',
            '甲是否送货；如果不送货，还需确认能否自取。',
            '甲是否送货；若你希望当天收到，需核实司机何时出发。',
            '《甲是否送货；如果你允许延期，可以再商量。》',
            '？；如果你接受延期，就继续合作。',
            '甲能否送达；如果你坚持自取，可忽略送达时间；另需核实运费。',
            '甲是否送货；如果你要求当天到，\n需另行协商。',
            '甲是否送货；乙明确可以送货。',
            '甲是否送货；若你允许延期，两个来源关于期限的说法仍有冲突。',
        ]
        state = self._scope_case(preserved)
        self.assertEqual(state['summary']['unknowns'], preserved)
        self.assertEqual(state['unresolved'], preserved)
        self.assertNotIn('scope_notes', state['summary'])

    def test_one_evidence_explanation_covers_only_the_scoped_deadline(self):
        for owner, when in [('乙', '周三'), ('青石书屋', '3月8日')]:
            review, short = (value.replace('乙', owner).replace('周三', when) for value in (REVIEW, SHORT))
            for notes in ([review, REFUND, short], [short, review, REFUND]):
                self.assertEqual(unique_open_questions(notes), [review, REFUND])
        direct = '待核实主张：E2写明乙“周三前可免费取消”，但未说明具体截止时间。'
        self.assertEqual(unique_open_questions([SHORT, direct]), [direct])
        for different in (SHORT.replace('乙', '甲'), SHORT.replace('周三', '周四'), SHORT + '以及退款金额',
                          SHORT.replace('可免费取消', '不可免费取消'), '免费取消的截止时间', '王老师何时到？'):
            self.assertEqual(unique_open_questions([REVIEW, different]), [REVIEW, different])
        for ambiguous in (REVIEW.replace('E6只说明乙', 'E6只说明甲乙'), REVIEW + '另一材料与此矛盾。',
                          REVIEW.replace('两份材料', '甲的材料'), REVIEW.replace('截止时刻，也没有', '手续费，也没有'),
                          REVIEW.replace('E7只说明', '甲也说“周三前免费取消”。E7只说明'),
                          REVIEW + '需核对两方依据的适用条件。'):
            self.assertEqual(unique_open_questions([ambiguous, SHORT]), [ambiguous, SHORT])
        self.assertEqual(unique_open_questions([REVIEW, REVIEW + '另一审查意见。', SHORT]),
                         [REVIEW, REVIEW + '另一审查意见。', SHORT])

    def test_stored_markdown_preserves_other_sections_and_line_endings(self):
        start = '## 当前建议与条件\r\n- ' + SHORT + '\r\n\r\n## 重要分歧与核验\r\n依据原文\r\n\r\n未决事项：\r\n'
        end = '\r\n## 插话前的问题说明\r\n- ' + SHORT + '\r\n'
        stored = start + '- ' + REVIEW + '\r\n- ' + SHORT + '\r\n- ' + REFUND + '\r\n' + end
        expected = start + '- ' + REVIEW + '\r\n- ' + REFUND + '\r\n' + end
        self.assertEqual(compact_report_questions(stored), expected)
        self.assertEqual(compact_report_questions(expected), expected)
        for unrelated in (stored.replace('## 重要分歧与核验', '## 用户原文'),
                          stored.replace('## 插话前的问题说明', '## 自定义章节'),
                          stored.replace('- ' + REFUND, '  引述\r\n- ' + REFUND)):
            self.assertEqual(compact_report_questions(unrelated), unrelated)

    def test_completed_synthesis_and_full_report_keep_original_evidence(self):
        routes = connections()
        state = make_state(routes, [])
        state.update(phase='confirmed', brief={'goal': '选择场地'})
        stage = ''

        def before(key, *_):
            nonlocal stage
            stage = key

        def generate(*args, **kwargs):
            output = fixture(stage)
            if stage == 'review_p1':
                output['findings'][0].update(verdict='unverified', open_question=REVIEW.removeprefix('待核实主张：'))
            if stage == 'synthesizer':
                output['unknowns'] = [SHORT, REFUND]
            return json.dumps(output, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            report = run_decision([{'role': 'user', 'content': '乙说“周三前可免费取消”，周二晚要定。'}],
                                  routes, state, before, lambda *_: None, lambda *_: None)
        self.assertEqual(state['phase'], 'completed')
        self.assertIn(REVIEW, state['unresolved'])
        self.assertIn(REFUND, state['unresolved'])
        self.assertNotIn(SHORT, state['unresolved'])
        self.assertIn('- ' + REVIEW, report)
        self.assertIn('- ' + REFUND, report)
        self.assertNotIn('- ' + SHORT, report)
        state['unresolved'].append(SHORT)
        self.assertEqual(render_result(state), report)


class HistoricalQuestionsTests(TestCase):
    def test_reopening_completed_conversation_projects_report_and_run_without_rewriting_history(self):
        user = get_user_model().objects.create_user(email='report-reader@example.test')
        self.client.force_login(user)
        conversation = Conversation.objects.create(owner=user, title='选场地')
        task = Task.objects.create(owner=user, conversation=conversation, goal='比较场地')
        notes = [REVIEW, SHORT, REFUND]
        markdown = ('## 当前建议与条件\n待询问。\n\n## 成员核验记录\n核验记录。\n\n未决事项：\n- '
                    + '\n- '.join(notes) + '\n\n## 成员意见分布\n记录')
        result = Message.objects.create(conversation=conversation, role='assistant', content=markdown)
        run = TeamRun.objects.create(task=task, execution_id=uuid.uuid4(), status='completed', workflow='decision_v1', decision_state={
            'result_message_id': str(result.id), 'unresolved': notes, 'summary': {'recommendation': '待询问。'}})
        reply = self.client.get(f'/api/conversations/{conversation.id}').json()
        public = reply['tasks'][0]['runs'][0]['decision']
        self.assertEqual(public['unresolved'], [REVIEW, REFUND])
        self.assertEqual(reply['messages'][0]['content'], markdown.replace('- ' + SHORT + '\n', ''))
        run.refresh_from_db()
        result.refresh_from_db()
        self.assertEqual(run.decision_state['unresolved'], notes)
        self.assertEqual(result.content, markdown)
