import json
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_review import deadline_source_texts, draft_deadlines_supported, guard_public_deadlines, guard_quoted_deadlines
from .decision_team_engine import make_state, run_decision
from .test_decision_team import connections, fixture


ADVICE = '确认费用以及“周三前”免费取消的具体截止时刻；“28号前”这类相对说法要问清到几点。甲可同时问同样的问题。'
GOAL = '乙表示周三前可以免费取消，具体几点没说。甲可以同时问。'


class QuotedDeadlineTests(SimpleTestCase):
    def test_an_unambiguous_shift_in_forecast_period_pauses_copy_without_changing_user_facts(self):
        original = '下月预计 1000 单，简单 200 单，复杂 800 单。'
        draft = '按下周预计200单简单、800单复杂估算，建议先试乙。'
        value = {'recommendation': '考虑先试乙。', 'sendable_text': draft,
                 'next_steps': ['可原样发送：' + draft, '跟踪解决率。'], 'evidence': [{'quote': original}]}
        self.assertTrue(guard_public_deadlines(value, [original]))
        self.assertNotIn('sendable_text', value)
        self.assertNotIn(draft, str(value))
        self.assertIn('下月', value['next_steps'][-1])
        self.assertIn('下周', value['next_steps'][-1])
        self.assertEqual(value['evidence'], [{'quote': original}])
        self.assertEqual(value['next_steps'][0], '跟踪解决率。')
        self.assertFalse(guard_public_deadlines(value, [original]))
        self.assertFalse(draft_deadlines_supported(draft, [original]))
        for sentence in (draft.replace('下周', '下个月'), draft.replace('800单', '800人'),
                         '下周预计接到200单。', '建议改为下周预计完成200单、800单。',
                         '如果下周预计200单简单、800单复杂，也试乙吗？', '示例“' + draft + '”'):
            self.assertTrue(draft_deadlines_supported(sentence, [original]), sentence)
        self.assertTrue(draft_deadlines_supported(draft, [original, '预计下星期有200单和800单。']))

    def test_real_must_receive_time_and_separate_pickup_clause_are_not_invented_deadlines(self):
        sources = ['周五早上活动，周四晚上必须拿到。', '甲店写的是周五下午才能取，乙店没变。']
        text = '用户更正“甲店写的是周五下午才能取”，而硬截止是“周四晚上必须拿到”。'
        self.assertEqual(guard_quoted_deadlines(text, sources), text)
        for source in ('周四晚上可能拿到。', '周四晚上必须参加会议。', '周四晚上无需拿到。'):
            self.assertIn('尚不能确认', guard_quoted_deadlines('取件截止是“周四晚上”。', [source]))
        self.assertIn('尚不能确认', guard_quoted_deadlines('免费取消的期限是“周四晚上”。', sources))

    def test_removes_only_the_unsupported_example(self):
        revised = guard_quoted_deadlines(ADVICE, [GOAL])
        self.assertEqual(revised, ADVICE.replace('“28号前”', ''))
        self.assertEqual(guard_quoted_deadlines(revised, [GOAL]), revised)

    def test_incomplete_archive_or_actual_claim_retains_text_with_uncertainty(self):
        for text, complete in [(ADVICE, False), ('对方规定了“28号前”免费取消。', True)]:
            with self.subTest(text=text):
                revised = guard_quoted_deadlines(text, [GOAL], sources_complete=complete)
                self.assertIn('“28号前”（本轮可核对材料尚不能确认这项截止时间）', revised)
                self.assertEqual(guard_quoted_deadlines(revised, [GOAL], sources_complete=complete), revised)

    def test_source_scope_cutoff_negations_and_digit_boundaries(self):
        for quote, source in [('8号前', '28号前取消'), ('周三前', '实际不是“周三前”，是周四前'),
                              ('28号前', '28号前付款；20号前取消。'), ('28号前', '活动就在28号举行。'), ('周三', '活动就在周三举行。')]:
            with self.subTest(quote=quote, source=source):
                text = f'免费取消的期限是“{quote}”。'
                self.assertIn('尚不能确认', guard_quoted_deadlines(text, [source]))
        material = [{'reference': 'S1', 'content': '付款截止时间不是28号前，是30号前。'}]
        sources = deadline_source_texts([], material, [{'source': 'S1', 'excerpt': '28号前'}])
        self.assertIn('尚不能确认', guard_quoted_deadlines('付款截止“28号前”。', sources))

    def test_real_materials_or_archived_excerpts_and_round_user_notes_count(self):
        inputs = deadline_source_texts(['引用第 1 份圆桌报告：\n> 截止是28号前。\n\n补充为9号前。'],
            [{'reference': 'S1', 'content': '周三前取消。'}, {'reference': 'B1', 'content': '28号前。'}],
            [{'source': 'W2', 'excerpt': '17号前截止。'}, {'source': 'U1', 'excerpt': '28号前。'}])
        self.assertNotIn('28号前', ''.join(inputs))
        for date in ('9号前', '周三前', '17号前'):
            text = f'确认“{date}”的具体时刻。'
            self.assertEqual(guard_quoted_deadlines(text, inputs), text)

    def test_explicit_proposals_hypotheticals_and_normal_dates(self):
        for text in ('建议把反馈期限改为“28号前”。', '建议在“28号前”答复。', '请问可以改到“28号前”回复吗？', '如果截止是“周五下午5点前”，来得及吗？',
                     '“28号前”只是一个建议。', '约好28号下午见。', '“周三”场的活动是否有空位？'):
            with self.subTest(text=text):
                self.assertEqual(guard_quoted_deadlines(text, []), text)

    def test_writes_no_internal_annotation_to_sendable_text_or_source_excerpts(self):
        draft = {'recommendation': ADVICE, 'sendable_text': '请确认贵方所说的“28号前”指几点？',
                 'findings': [{'reason': ADVICE, 'evidence': [{'source': 'S1', 'quote': '28号前'}]}]}
        self.assertTrue(guard_public_deadlines(draft, (GOAL,)))
        self.assertNotIn('sendable_text', draft)
        self.assertNotIn('28号前', draft['findings'][0]['reason'])
        self.assertEqual(draft['findings'][0]['evidence'][0]['quote'], '28号前')

    @patch('delivery.decision_team_engine.generate_reply')
    def test_run_publishes_checked_steps_and_report_using_only_current_round(self, generate):
        members = connections()
        state = make_state(members, [])
        state.update(phase='confirmed', brief={'goal': '比较场地', 'answers': '', 'questions': []})
        context = [{'role': 'user', 'content': '上次的条款是28号前取消。'}, {'role': 'user', 'content': GOAL}]
        stages = []
        published = {}

        def generated(*args, **kwargs):
            stage = stages[-1]
            value = fixture(stage)
            if stage in ('analysis_p1', 'synthesizer'):
                value['recommendation'] = ADVICE
            return json.dumps(value)

        generate.side_effect = generated
        report = run_decision(context, members, state, lambda stage, *_: stages.append(stage),
            lambda stage, raw: published.update({stage: json.loads(raw)}), lambda _: None, round_goal=GOAL)
        for advice in (published['analysis_p1']['recommendation'], published['synthesizer']['recommendation'],
                       state['summary']['recommendation'], report):
            self.assertIn('“周三前”免费取消', advice)
            self.assertNotIn('“28号前”', advice)
