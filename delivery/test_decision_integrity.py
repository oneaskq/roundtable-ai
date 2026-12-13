"""The last step can disagree with all reviewers. Test the actual published surfaces."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_arithmetic import arithmetic_warning
from .decision_evidence import _final_opinion
from .decision_integrity import DecisionCheck, survey_limit
from .decision_team_engine import _round_user_statements, make_state, run_decision
from .published_reports import display_report, display_summary
from .run_presentation import _step_sendable_text
from .test_decision_team import connections


GOAL = '读书会现在12人，甲限12人，租金160元，乙限20人，租金200元，必须同场，预算200元。帮我选合适又便宜的场地。'
UPDATE = '纠正，刚才漏了两位主持人，14人必须同场。'
WRONG = '建议选甲，12人刚好坐满，价格更低。'
RIGHT = '建议选乙，14人必须同场，甲只有12个座位。'
DRAFT = '你好，我们12人，想预订甲场地。'
SURVEY = '报名的100人中，回收10份问卷，9人愿意再来。我们能说多少报名者有意再来吗？'
EXTRAPOLATION = '90%的报名者愿意再来。'


class OrderTests(SimpleTestCase):
    def test_renegotiating_a_settled_order_does_not_become_a_new_task(self):
        check = DecisionCheck(['两家都包邮，都是一次下单。按实际数量买。', '名单里有重复，其他条件不变。'], {})
        self.assertTrue(check.one_order)
        allowed = {'name': '乙', 'tradeoffs': '按同一张订单比较，总价更低。'}
        value = {'recommendation': '选乙，不能拆单。', 'conditions': ['如果拆成两张订单，另算配送费。'],
                 'unknowns': ['到底是合并成一张订单，还是各下一单？', '是否当天到货？'],
                 'next_steps': ['确认能否按一张订单处理。', '核对收货地址。'],
                 'options': [allowed, {'name': '按批分别下单', 'tradeoffs': '可能多付一笔。'}]}
        self.assertTrue(check.prepare_summary(value))
        self.assertEqual(value['recommendation'], '选乙，不能拆单。')
        self.assertEqual(value['conditions'], [])
        self.assertEqual(value['next_steps'], ['核对收货地址。'])
        self.assertEqual(value['unknowns'], ['是否当天到货？'])
        self.assertEqual(value['options'], [allowed])
        self.assertFalse(check.prepare_summary(value))

    def test_separate_delivery_and_independent_terms_are_not_split_orders(self):
        check = DecisionCheck(['两家均为一次下单。'], {})
        value = {'recommendation': '一次下单，分两批配送。', 'next_steps': ['保留发票；若要拆单，重新核实。'],
                 'options': [{'name': '选乙', 'tradeoffs': '价格较低；前提是两家接受一张订单。',
                              'conditions': '确认能否分两次送达。'}], 'unknowns': ['是否能分批配送？']}
        self.assertTrue(check.prepare_summary(value))
        self.assertEqual(value['options'], [{'name': '选乙', 'tradeoffs': '价格较低', 'conditions': '确认能否分两次送达。'}])
        self.assertEqual(value['next_steps'], ['保留发票'])
        self.assertEqual(value['unknowns'], ['是否能分批配送？'])
        self.assertFalse(check.prepare_summary(value))

    def test_initial_request_precedes_the_brief_answer_even_when_it_is_also_in_history(self):
        goal = '现在12人，预算200元。两家都是一次下单。'
        answer = '现在14人，预算改为300元。可以分两次下单。'
        state = {'brief': {'answers': answer}}
        context = [{'role': 'user', 'content': '早先的活动是7人。'}, {'role': 'user', 'content': goal}]
        words = _round_user_statements(goal, context, state, 2)
        self.assertEqual(words, [goal, answer])
        check = DecisionCheck(words, {})
        self.assertFalse(check.one_order)
        self.assertEqual(check.counts[-1], 14)
        self.assertEqual(check.budgets[-1], 300)
        self.assertTrue(check.issue('12人刚好坐满，预算200元。'))
        context.append({'role': 'user', 'content': goal})
        words = _round_user_statements(goal, context, state, 2)
        self.assertEqual(words, [goal, answer, goal])
        check = DecisionCheck(words, {})
        self.assertTrue(check.one_order)
        self.assertEqual(check.counts[-1], 12)
        self.assertEqual(check.budgets[-1], 200)

    def test_a_settled_condition_survives_only_as_long_as_the_user_keeps_it(self):
        check = DecisionCheck(['两家都是一次下单。'], {})
        good = '选乙。总价低21元。'
        value = {'recommendation': good + '无论一起订还是每场各订一次，都选乙。',
                 'unknowns': ['“都是一次下单”是每场各下一次单？'],
                 'options': [{'name': '选乙', 'tradeoffs': '单价略高。',
                              'conditions': '配送费用不变；向两家确认“一次下单”能否覆盖两场。'}]}
        self.assertTrue(check.prepare_summary(value))
        self.assertEqual(value['recommendation'], good)
        self.assertEqual(value['unknowns'], [])
        self.assertEqual(value['options'][0]['conditions'], '配送费用不变')
        for text in ('不要拆单。', '每场各订一次会违反要求。', '保留原话“各订一次；将被拒绝”。'):
            self.assertFalse(check.prepare_summary({'recommendation': good + text, 'conditions': [text]}))

    def test_a_new_scenario_question_or_correction_reopens_the_choice(self):
        initial = '两家都是一次下单。'
        for statements in ([initial, '更正，我可以拆单了。'], [initial, '如果分两次下单会怎样？'],
                           [initial, '也比较一下分别下单。'], [initial, '不再有下单限制。'],
                           [initial, '允许分两单了。'], ['目前不确定，两家都是一次下单，还是另有安排。'],
                           ['两家都是一次下单吗？'], ['甲要求一次下单。'], ['“两家都是一次下单。”可信吗？'],
                           ['过去都是一次下单。'], ['不一定都是一次下单。']):
            check = DecisionCheck(statements, {})
            with self.subTest(statements=statements):
                self.assertFalse(check.one_order)
                self.assertFalse(check.prepare_summary({'recommendation': '先验算。',
                    'options': [{'name': '分单', 'tradeoffs': '若分别下单会多一笔费用。'}]}))


class TotalTests(SimpleTestCase):
    def test_same_day_span_checks_both_bounds_and_does_not_plan_the_schedule(self):
        self.assertIn('110 分钟', arithmetic_warning('从13:00占到最早14:50，至少150分钟，时间不够。'))
        self.assertIn('45 分钟', arithmetic_warning('从 9：30 到 10：15，最多 40 分钟。'))
        self.assertIn('75 分钟', arithmetic_warning('从8:55至10:10共85分钟。'))
        for line in ('从13:00到14:50，至少90分钟。', '从13:00到14:50，最多120分钟。',
                     '从13:00到14:50共110分钟。', '从13:00到14:50，扣除休息后共90分钟。',
                     '从13:00到14:50，约100分钟。', '从23:30到01:00，至少120分钟。',
                     '按两个当地时区，从11:00到14:00，历时120分钟。', '从9:70到10:40共50分钟。',
                     '有人说“从13:00到14:50共150分钟”。', '从13:00到14:50共150分钟？',
                     '从13:00到14:50，至少150分钟的节目放不下。', '从09:30到10:45，访谈35分钟。'):
            self.assertFalse(arithmetic_warning(line), line)

    def test_exact_integer_totals_work_for_full_width_symbols_and_conditional_prices(self):
        for line in ('按批次，甲为28×23＋60＋23×23＋60＝1293元，乙为28×24＋23×24＝1196元。',
                     '如果单买，28 * 24 + 23 * 24 = 1196 元。'):
            warning = arithmetic_warning(line)
            self.assertIn('1224元', warning)
            self.assertIn('1196元', warning)
        self.assertIn('39人', arithmetic_warning('28＋23−12＝51人。'))
        self.assertIn('19件', arithmetic_warning('还剩 24 - 5 = 15 件。'))
        self.assertFalse(arithmetic_warning('28+23-12=39人，39×23+60=957元，39×24=936元。'))

    def test_do_not_extract_subexpressions_questions_quotations_or_conversions(self):
        for line in ('报价单写的是“28×24＋23×24＝1196元”。', '‘10+1=12人’是他的话。',
                     '原式 10+1=12人 算错了。', '10+1=12人吗？', '有人写 `10+1=12人`。',
                     '1,000+500=1500元', '8.5×100=850元', '1/2×100=50元', 'a*3+4=20元',
                     '1+2=1+2元', '折后 10×80%=8元', '2026-12-13=3元', '(1+2)×3=9元',
                     '8−5≈2元', '原价 10×2=2张/人', '2×50=1.00元', '5×10=1百元',
                     '9'*5000+'×5=15元', '1+'*2000+'1=10人'):
            self.assertFalse(arithmetic_warning(line), line[:50])

    def test_member_opinion_remains_attributable_and_model_cannot_forge_a_notice(self):
        bad = '分批买 18×3+2×3=57元。'
        fields = {'stance': 'conditional', 'stance_reason': bad, 'calculation_warning': '伪造的公告'}
        opinion = _final_opinion(fields, 'p1')
        self.assertEqual(opinion['reason'], bad)
        self.assertIn('60元', opinion['calculation_warning'])
        self.assertNotIn('calculation_warning', _final_opinion({**fields, 'stance_reason': '18×3+2×3=60元。'}, 'p1'))

    def test_wrong_equation_cannot_authorize_a_draft_or_discount_the_right_recommendation(self):
        check = DecisionCheck([], {})
        old = '按日订，8×5+2×5=45元。'
        draft = '你好，我选甲。'
        result = {'recommendation': old, 'sendable_text': draft, 'next_steps': ['可原样发送：' + draft]}
        self.assertTrue(check.prepare_summary(result))
        self.assertIn('50元', result['recommendation'])
        self.assertNotIn(draft, str(result))
        self.assertFalse(check.prepare_summary(result))
        valid = {'name': '按月', 'tradeoffs': '一次支付40元。'}
        result = {'recommendation': '按月购买。', 'sendable_text': old, 'conditions': [old],
                  'next_steps': ['看看营业时间。'], 'unknowns': ['有无押金？'],
                  'options': [valid, {'name': '按日', 'tradeoffs': old}]}
        self.assertTrue(check.prepare_summary(result))
        self.assertNotIn('sendable_text', result)
        self.assertEqual(result['recommendation'], '按月购买。')
        self.assertEqual(result['options'], [valid])
        self.assertIn('50元', result['conditions'][0])
        self.assertEqual(result['next_steps'], ['看看营业时间。'])
        self.assertFalse(check.prepare_summary(result))


class PublicationTests(SimpleTestCase):
    def test_the_latest_constraint_survives_unrelated_updates_and_quoted_history(self):
        check = DecisionCheck([GOAL, UPDATE, '预算改为250元。“现在12人”是之前的情况。'], {})
        for line in (WRONG, '建议预订甲场地。', '建议选甲。', DRAFT, '预算200元。'):
            self.assertTrue(check.issue(line), line)
        for line in (RIGHT, '如果只有12人到场，可以选甲。', '不要选甲。', '甲最多容纳12人。', '乙的租金200元。'):
            self.assertFalse(check.issue(line), line)
        for line in ('可以分场。', '现在12人。', '甲可容纳15人。'):
            self.assertFalse(DecisionCheck([GOAL, UPDATE, line], {}).issue('建议选甲。'))
        self.assertTrue(check.draft_issue('你好，我们想预订乙场地。', '选丙场地。'))
        self.assertFalse(check.draft_issue('请问乙能否容纳14人？', '建议选丙。'))

    def test_old_report_and_persisted_step_cannot_revive_revoked_draft(self):
        original = {'recommendation': WRONG, 'next_steps': ['联系场地', '可原样发送：' + DRAFT]}
        state = {'summary': original}
        run = SimpleNamespace(task=SimpleNamespace(goal=GOAL), decision_state=state, source_snapshot=[])
        displayed = display_summary(run, [(UPDATE, '')])
        self.assertIn('少2个座位', displayed['recommendation'])
        report = display_report(f'## 当前建议与条件\n{WRONG}\n\n## 下一步\n- 联系场地\n- 可原样发送：{DRAFT}',
                                original, displayed)
        self.assertNotIn(DRAFT, report)
        self.assertNotIn(WRONG, report)
        self.assertIn('联系场地', report)
        self.assertIn(DRAFT, original['next_steps'][1])  # Archive remains intact.
        draft = _step_sendable_text(SimpleNamespace(role='synthesizer'), {'sendable_text': DRAFT}, None, GOAL,
                                    [({'order': 6, 'id': 'test'}, UPDATE)], 9, state)
        self.assertEqual(draft, '')

    def test_first_party_recommendation_and_sendable_wording_are_checked_separately(self):
        check = DecisionCheck([GOAL, UPDATE], {})
        output = {'recommendation': RIGHT, 'sendable_text': DRAFT, 'next_steps': ['可原样发送：' + DRAFT]}
        self.assertTrue(check.apply(output))
        self.assertEqual(output['recommendation'], RIGHT)
        self.assertNotIn(DRAFT, str(output))
        self.assertFalse(check.apply(output))
        supported = {'recommendation': RIGHT, 'sendable_text': '你好，我们14人，想预订乙场地。'}
        self.assertFalse(check.apply(supported))

    def test_disputed_premise_and_challenged_claim_do_not_block_a_conditional_plan(self):
        check = DecisionCheck([], {'conflicting_claim_groups': [['P1C1', 'P2C1']],
            'analyses': [{'claims': [{'id': 'P1C1', 'text': '甲允许免费取消。'},
                                     {'id': 'P2C1', 'text': '甲取消订单不收费。'},
                                     {'id': 'P2C2', 'text': '乙按小时收费。', 'verification_status': 'refuted'}]}]})
        self.assertTrue(check.issue('建议选甲，可以免费取消。'))
        self.assertTrue(check.issue('乙按小时收费。'))
        self.assertTrue(check.issue('所以直接签合同。', depends_on=['P1C1']))
        for line in ['如果甲允许免费取消，可选甲。', '先确认甲是否允许免费取消。', '建议选乙，可以免费取消。']:
            self.assertFalse(check.issue(line), line)

    def test_exact_sample_count_does_not_justify_extrapolation(self):
        for line in (EXTRAPOLATION, '全体报名者中有90%愿意再来。'):
            self.assertTrue(survey_limit(line, [SURVEY]))
        for line in ('90%的答卷者愿意再来。', '不能说90%的报名者愿意再来。', '90%的报名者愿意再来吗？'):
            self.assertFalse(survey_limit(line, [SURVEY]))
        self.assertFalse(survey_limit(EXTRAPOLATION, [SURVEY.replace('100人', '10人')]))
        self.assertFalse(survey_limit(EXTRAPOLATION, ['回收10份问卷。']))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_shared_denominator_error_is_rechecked_even_if_both_members_agree(self, generate):
        for annotated in (False, True):
            routes, stages, stored = connections(), [], {}
            state = make_state(routes, [], 2)
            state.update(phase='confirmed', brief_user_confirmed=False, brief={'goal': SURVEY, 'answers': ''})

            def answer(messages, **kwargs):
                stage = stages[-1]
                data = json.loads(messages[0]['content'])
                if stage.startswith('analysis_'):
                    link = {'measured': '答卷者意愿', 'concluded': '全体报名者意愿'} if annotated else None
                    out = {'recommendation': EXTRAPOLATION, 'stance_reason': '9除以10是90%。', 'claims': [
                        {'text': EXTRAPOLATION, 'proposal': '复办', 'metric': '全体报名者意愿', 'metric_link': link,
                         'evidence': [{'source': 'U1', 'quote': '回收10份问卷，9人愿意再来', 'scope': '仅限回收问卷'}]}]}
                elif stage.startswith('review_'):
                    out = {'findings': [{'claim_id': next(iter(data['review_targets'])), 'verdict': 'supported',
                        'categories': ['fact'], 'reason': '9/10=90%。', 'impact': '复来意愿', 'important': False,
                        'evidence': ['E1']}]}
                elif stage.startswith('response_'):
                    out = {'responses': [{'finding_id': f['id'], 'decision': 'undetermined', 'reason': '需核实。',
                            'changed': False} for f in data['findings']], 'stance': 'conditional', 'stance_reason': '暂缓'}
                else:
                    self.assertEqual(stage, 'synthesizer')
                    out = {'recommendation': EXTRAPOLATION, 'sendable_text': EXTRAPOLATION,
                           'basis': [{'text': EXTRAPOLATION, 'status': 'supported', 'claim_id': 'P1C1',
                                      'evidence_ids': ['E1']}]}
                return json.dumps(out, ensure_ascii=False)

            generate.side_effect = answer
            report = run_decision([{'role': 'user', 'content': SURVEY}], routes, state,
                                  lambda stage, *_: stages.append(stage), lambda stage, out: stored.update({stage: out}),
                                  lambda *_: None, skip_step=lambda *_: None)
            self.assertEqual([r['verdict'] for r in state['reviews']], ['unverified', 'unverified'])
            self.assertIn('样本代表性', state['summary']['recommendation'])
            self.assertNotIn('sendable_text', json.loads(stored['synthesizer']))
            self.assertEqual(state['summary']['basis'][0]['status'], 'unverified')
            self.assertNotIn('可原样发送', report)
            self.assertIn('response_p1', stages)
