"""Check the conclusions a reader sees, including in archived text exports."""
from copy import deepcopy
from types import SimpleNamespace

from django.test import SimpleTestCase

from .decision_constraints import qualify_response_choice
from .decision_integrity import DecisionCheck
from .draft_wording import guard_draft, guard_suggested_quote
from .published_reports import display_report, display_summary


class PublicConditionTests(SimpleTestCase):
    goal = '比较甲和乙，乙能否按时送到还不确定。'
    question = '联系乙，问能否按时送达。'
    premature = '如果收到明确回复，就选乙。'

    def show(self, goal, recommendation, conditions=(), steps=()):
        summary = {'recommendation': recommendation, 'conditions':list(conditions), 'next_steps':list(steps)}
        run = SimpleNamespace(task=SimpleNamespace(goal=goal), decision_state={'summary':deepcopy(summary)},
                              source_snapshot=[])
        displayed = display_summary(run, [])
        self.assertEqual(summary, run.decision_state['summary'])
        raw = '## 当前建议与条件\n' + recommendation + '\n\n## 主要依据\n- 用户原文：“' + recommendation + '”'
        exported = display_report(raw, summary, displayed)
        self.assertTrue(exported.startswith('## 当前建议与条件\n' + displayed['recommendation']))
        self.assertTrue(exported.endswith('“' + recommendation + '”'))
        return displayed

    def test_yes_no_question_needs_a_favourable_answer(self):
        original = self.question + self.premature
        condition = '今晚前能收到乙对配送时间的明确回复'
        shown = self.show(self.goal, original, [condition])
        self.assertIn('答复表明乙符合', shown['recommendation'])
        self.assertIn('乙符合要求', shown['conditions'][0])
        value = {'recommendation':original, 'conditions':[condition]}
        self.assertTrue(DecisionCheck([self.goal], {}).apply(value))
        self.assertEqual(value['recommendation'],shown['recommendation'])
        self.assertFalse(DecisionCheck([self.goal], {}).apply(value))
        for condition in ('若能在回信前得到明确答复，选乙；问不到再商量。',
                          '一旦取得乙方的书面答复，建议选择乙。', '只要乙回应就选乙。'):
            updated, choice = qualify_response_choice(self.question + condition, [self.goal])
            if condition.startswith('只要乙'):
                self.assertEqual(choice, '')
            else:
                self.assertEqual(choice,'乙')
                self.assertNotIn('，选乙；', updated)

    def test_passage_response_priority_or_substantive_reply_remain_intact(self):
        for statement in (
            self.question + '如果收到肯定答复，就选乙。', self.question + '若确认按时送达，选乙。',
            self.question + '得到明确回复后再决定。', self.question + '若收到甲方答复，选乙。',
            self.question + '若收到回复，选乙，这种建议不可靠。',
            '问乙能否在今晚前回复。收到明确回复后再决定。', '问乙能否及时回复。若能得到答复，选乙。',
            '这里有个反例：“' + self.question + self.premature + '”', '> ' + self.question + self.premature,
            self.question + '如果收到乙方的明确回复并且符合截止时间，选择乙。', self.premature,
        ):
            self.assertEqual(qualify_response_choice(statement,[self.goal]), (statement,''), statement)
        for user in ('谁先回复我就选谁。','能答复就行，不管内容。','我只看回复速度。'):
            statement = self.question + self.premature
            self.assertEqual(qualify_response_choice(statement,[self.goal,user]), (statement,''))

    def test_inline_progress_does_not_turn_a_plan_into_an_action(self):
        goal = '几篇报道引用同一则传闻，能写进社区的欢迎信吗？'
        advice = '消息未核实。欢迎信不要写“确定加班次”，可以写“社区正在向公交公司核实，有确定消息再通知”。'
        step = '若暂时无法确认，欢迎信按“正在核实、有消息再通知”表述。'
        shown = self.show(goal, advice, steps=[step])
        self.assertIn('不要写“确定加班次”', shown['recommendation'])
        self.assertIn('可先省略', shown['recommendation'])
        self.assertNotIn('正在核实', shown['next_steps'][0])
        self.assertNotIn('再通知', shown['recommendation'])
        self.assertEqual(guard_draft(advice, {'conversation':[{'role':'user','content':goal}]}),
                         shown['recommendation'])
        self.assertEqual(guard_suggested_quote('公告可写“日期尚未确认，我再通知。”',[goal]),'公告可写“日期尚未确认。”')

    def test_never_censor_explicit_progress_or_a_quoted_counterexample(self):
        quote = '“我们正在向运营方核实。”'
        phrase = '公告可以写' + quote
        for text in ('公告不建议写' + quote, '公告不可以写' + quote, '错误示范：公告可以写' + quote,
                     '如果已经开始核实，公告可以写' + quote, '公告可以写' + quote + '吗？',
                     '对方说公告可以写' + quote, '> ' + phrase, '\x60' + phrase + '\x60',
                     '欢迎信可以写“请问运营方正在核实吗？”'):
            self.assertEqual(guard_suggested_quote(text,['考虑对外公告。']), text)
        self.assertEqual(guard_suggested_quote(phrase,['我们正在向运营方核实。']), phrase)
        self.assertEqual(guard_draft(phrase,{'conversation':[{'role':'user','content':'翻译公告示例'}],
                                             'text_transformation':True}), phrase)
