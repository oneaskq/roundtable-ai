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


class TradeoffTests(SimpleTestCase):
    offers = ['甲线可以直达，但是每天只有两班。', '乙线每小时一班，中途需要换车。']
    request = '我看重少换车，也很在意时间灵活。只给各自适用条件和一个帮我取舍的问题。'
    pairs = [{'priority': '时间灵活', 'option_quote': offers[1]}, {'priority': '少换车', 'option_quote': offers[0]}]

    def test_two_supported_matches_in_user_order_do_not_add_a_winner(self):
        check = DecisionCheck([''.join(self.offers), '【协作过程中的用户发言】\n' + self.request], {})
        value = {'recommendation': '备用简答', 'priority_pairs': self.pairs, 'unknowns': []}
        self.assertTrue(check.prepare_summary(value))
        advice = value['recommendation']
        self.assertLess(advice.index('少换车'), advice.index('时间灵活'))
        self.assertIn('「少换车」而言，' + self.offers[0], advice)
        self.assertIn('「时间灵活」而言，' + self.offers[1], advice)
        self.assertEqual(advice.count('？'), 1)
        self.assertFalse(check.prepare_summary(value))

    def test_partial_or_inapplicable_quotes_preserve_the_model_fallback(self):
        a, b = self.pairs
        base = ''.join(self.offers)
        for pairs in ([], [b], [b, b], [None, b], [dict(a, priority={}), b], [a, dict(b, priority='最便宜')],
                      [a, dict(b, option_quote='甲线可以直达')], [a, dict(b, option_quote='甲线每小时两班。')],
                      [a, dict(b, option_quote=a['option_quote'])]):
            self.assertFalse(DecisionCheck([base, self.request], {}).prepare_summary(
                {'recommendation': '备用简答', 'priority_pairs': pairs}))
        for words in ([base, '谁更好？'], [base, '甲线时刻表更正。', self.request],
                      ['别人问“' + base + '”', self.request],
                      [base, '我不看重少换车，也很在意时间灵活。只给各自适用条件和一个帮我取舍的问题。'],
                      [base, self.request, '重新回答，我已决定只比较价格。']):
            self.assertFalse(DecisionCheck(words, {}).prepare_summary(
                {'recommendation': '备用简答', 'priority_pairs': self.pairs}))

    def test_open_questions_are_preserved_separately_from_the_comparison(self):
        value = {'recommendation': '简答', 'priority_pairs': self.pairs, 'unknowns': ['末班车几点？']}
        self.assertTrue(DecisionCheck([''.join(self.offers), self.request], {}).prepare_summary(value))
        self.assertEqual(value['unknowns'], ['末班车几点？'])
        self.assertNotIn('末班车', value['recommendation'])

    def test_a_conflict_or_additional_condition_is_never_shortened_to_a_pair_of_quotes(self):
        for state, extra in (({'conflicting_claim_groups': [['P1C1']]}, {}),
                             ({}, {'next_steps': ['须先核对末班车的时间。']}), ({}, {'conditions': ['仅限周六。']})):
            value = {'recommendation': '需再核实风险。', 'priority_pairs': self.pairs, **extra}
            self.assertFalse(DecisionCheck([''.join(self.offers), self.request], state).prepare_summary(value))
            self.assertEqual(value['recommendation'], '需再核实风险。')


class FixedSessionTests(SimpleTestCase):
    limit = '预订两间直播间之一。都不能提前进场或延时。'

    def test_shortening_preparation_before_an_explicit_wait_does_not_save_time(self):
        check = DecisionCheck([self.limit, '讲师最早 09:15 到，到了才能开始。'], {})
        keep = {'name': '与讲师商量提前到场', 'tradeoffs': '还需要本人同意。'}
        value = {
            'recommendation': '布置到08:40后须等讲师09:15到。可以商量提前到场，或前期准备能否压缩到足以提前开始。',
            'next_steps': ['问能否压缩准备来补上缺口。', '问讲师能否提前到场。'],
            'unknowns': ['准备能否缩短？', '能否缩短准备以降低成本？'],
            'options': [keep, {'name': '商量压缩前序环节', 'tradeoffs': '声称能提前结束。'}],
        }
        self.assertTrue(check.prepare_summary(value))
        self.assertIn('可以商量提前到场。', value['recommendation'])
        self.assertIn('等 35 分钟', value['recommendation'])
        self.assertNotIn('足以提前', value['recommendation'])
        self.assertEqual(value['options'], [keep])
        self.assertEqual(value['unknowns'], ['能否缩短准备以降低成本？'])
        self.assertEqual(value['next_steps'], ['问讲师能否提前到场。'])
        self.assertFalse(check.prepare_summary(value))

    def test_do_not_infer_a_fixed_wait_from_a_question_or_stale_arrival_time(self):
        from .decision_arithmetic import recorded_wait
        wait = '流程到08:40后等待讲师09:15到。'
        for latest in ('讲师最早09:15到？', '如果讲师最早09:15到，可以吗？', '讲师最早09:05到。',
                       '讲师最早09:15到，主持人最早09:30到。', '听说讲师最早09:15到。'):
            self.assertFalse(recorded_wait(wait, [latest]))
        self.assertFalse(recorded_wait(wait, ['讲师最早09:15到。', '这条作废。']))
        for example in ('08:40准备完，可能要等。', '23:40后要等讲师09:15到。', '08:40后要等次日09:15到。'):
            self.assertFalse(recorded_wait(example, ['讲师最早09:15到。']))

    def test_remove_impossible_extensions_without_reopening_the_booking(self):
        check = DecisionCheck([self.limit, '第一位改为 50 分钟。', '刚才那条作废。现在还没人同意提前。'], {})
        self.assertTrue(check.fixed_end)
        keep = {'name': '问来宾能否提前', 'tradeoffs': '不用加时，但需要本人同意。'}
        wrong = {'name': '向场地方延长乙档5分钟', 'tradeoffs': '需场地方同意。'}
        reply = {
            'recommendation': '最早14:50退场。先和场地方商量乙延长5分钟；甲要延长20分钟；或来宾提前5分钟。尚未谈妥。',
            'next_steps': ['若来宾不能提前，问场地方能否延长 5 分钟，或另找 14:50 后结束的新档期。',
                           '与来宾确认能否提前。'],
            'conditions': ['不能延时，第一位仍然需要35分钟。', '若不能提前，需场地方允许续用5分钟。'],
            'unknowns': ['场地方是否允许加时、费用多少；来宾能否提前', '场地方能否延时或另给结束更晚的档期？'],
            'options': [wrong, keep], 'sendable_text': '您好，请问场地方是否允许加时？',
            'basis': [{'text': self.limit}],
        }
        self.assertTrue(check.prepare_summary(reply))
        self.assertFalse(check.prepare_summary(reply))
        self.assertEqual(reply['basis'], [{'text': self.limit}])
        self.assertNotIn('sendable_text', reply)
        self.assertNotIn('延长', reply['recommendation'])
        for word in ('14:50', '来宾提前5分钟', '尚未谈妥'):
            self.assertIn(word, reply['recommendation'])
        self.assertEqual(reply['options'], [keep])
        self.assertEqual(reply['conditions'], ['不能延时，第一位仍然需要35分钟。'])
        self.assertEqual(reply['next_steps'], ['若来宾不能提前，另找 14:50 后结束的新档期。', '与来宾确认能否提前。'])
        self.assertEqual(reply['unknowns'], ['来宾能否提前', '场地方能否另给结束更晚的档期？'])

    def test_mixed_list_keeps_a_guest_alternative_and_the_actual_deadlines(self):
        check = DecisionCheck([self.limit], {})
        value = {
            'recommendation': '两边都订不了。可以商量：乙房延长5分钟； 甲房延长20分钟；或者第二位提前到14:05。仍需同意。',
            'next_steps': ['先向场地方问：乙能否延到约14:50，甲能否延到约14:50。', '问来宾能否提前。'],
            'unknowns': ['场地方是否允许甲或乙延长到14:50？', '来宾能否提前？'],
            'conditions': ['如果场地能获同意延长：乙需延长至少5分钟。', '第二位目前最早14:10到。'],
        }
        self.assertTrue(check.prepare_summary(value))
        self.assertEqual(value['recommendation'], '两边都订不了。可以先商量第二位提前到14:05。仍需同意。')
        self.assertEqual(value['next_steps'], ['问来宾能否提前。'])
        self.assertEqual(value['unknowns'], ['来宾能否提前？'])
        self.assertEqual(value['conditions'], ['第二位目前最早14:10到。'])

    def test_an_offer_to_negotiate_is_not_an_unconditional_venue_rule(self):
        for statements in (['甲场地不能延时。乙还不知道。'], ['场地还没确认是否可以延时。'],
                           ['群里有人说“所有场地均不允许加时”。'], ['两个嘉宾都不能延时。'],
                           [self.limit, '现在场地方允许延长5分钟。'], [self.limit, '上一条作废。'],
                           [self.limit, '如果乙能加时呢？'], [self.limit, '改为另一家，已经同意延长。']):
            with self.subTest(statements=statements):
                check = DecisionCheck(statements, {})
                self.assertFalse(check.fixed_end)
                self.assertFalse(check.prepare_summary({'recommendation': '先问场地方是否允许加时。'}))

    def test_preserve_rejections_separate_personal_schedules_and_other_slots(self):
        check = DecisionCheck(['两家场地均不允许加时。'], {})
        self.assertTrue(check.fixed_end)
        for text in ('两家场地都不能加时，不用再问了。', '请不要问场地方能否延长5分钟。',
                     '场地方已拒绝加时，请问嘉宾能否提前。', '可以先联系另一家，另找可加时的场地。',
                     '先确认嘉宾到场时间，可以另订更长的档期。', '场地还有空余，来宾是否同意延长5分钟？',
                     '有人问“场地方能否加时”。'):
            value = {'recommendation': text, 'next_steps': [text]}
            self.assertFalse(check.prepare_summary(value), text)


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
    def test_releasing_a_requirement_preserves_advice_draft_and_history(self):
        goal = '我们14人，甲限12人，必须同场。'
        proposal = {'recommendation': '建议选甲，分两场，每场7人。', 'sendable_text': '想预订甲场地，分两场，每场7人。'}
        run = SimpleNamespace(task=SimpleNamespace(goal=goal), decision_state={'summary': proposal}, source_snapshot=[])
        for update in ('不需要同场', '不再要求同场', '无需同场', '可以分场', '不用同场', '我们不必同场了。',
                       '更正，我们不再需要全部同场。', '现在允许分场', '不强制同场。'):
            with self.subTest(update=update):
                result = proposal.copy()
                self.assertFalse(DecisionCheck([goal, update], {}).prepare_summary(result))
                self.assertEqual(result, proposal)
                self.assertEqual(display_summary(run, [(update, '')]), proposal)
                self.assertTrue(DecisionCheck([goal, update, '又改回必须同场。'], {}).issue('建议选甲。'))

    def test_split_prohibitions_and_what_ifs_do_not_invert_constraints(self):
        fact = '我们14人，甲场地只能容纳12人。'
        for rule in ('不能分场', '不可以分场', '不可分场', '不允许分场', '禁止分场', '不得分场', '必须同场'):
            for hypothetical in ('', '如果可以分场就好了。', '可以分场吗？', '他认为“可以分场”。',
                                 '原先可以分场。', '能否不需要同场？', '假设预算改变，可以分场。',
                                 '可以分场的话该选谁？', '听说现在可以分场。', '如果不需要同场呢？'):
                with self.subTest(rule=rule, hypothetical=hypothetical):
                    check = DecisionCheck([fact, rule, hypothetical], {})
                    self.assertIn('少2个座位', check.issue('建议选甲。'))
        for clause in ('“必须同场”是另一组的要求。', '如果不能分场，选谁？', '需要同场吗？', '假如大家都要同场。'):
            self.assertFalse(DecisionCheck([fact, clause], {}).issue('建议选甲。'), clause)
        self.assertTrue(DecisionCheck(['我们14人不能分场，甲限12人。'], {}).issue('建议选甲。'))

    def test_current_numbers_are_not_replaced_by_a_hypothetical_or_a_different_scope(self):
        original = '我们14人，甲限12人，必须同场，预算300元。'
        for update in (
            '如果改成周五，我们12人，预算200元，可以分场。', '假如甲限20人，预算200元，能选谁？',
            '之前我们12人，预算200元。', '听说甲限20人，现在我们14人。', '我们12人可以分场吗？',
            '甲现在12人，乙现在13人。', '人均预算200元。每场预算200元。', '甲限14人还是12人？',
            '甲容纳人数为12人。', '我们12人左右。预算200元到400元。', '预算200元或300元。',
            '不需要同场了，但不能分场。', '其他人说“我们12人，预算200元，可以分场”。',
        ):
            with self.subTest(update=update):
                check = DecisionCheck([original, update], {})
                self.assertEqual(check.counts[-1], 14)
                self.assertEqual(check.budgets[-1], 300)
                self.assertIn('少2个座位', check.issue('建议选甲。'))

    def test_explicit_corrections_replace_only_the_corresponding_constraint(self):
        base = '我们14人，甲限12人，必须同场，预算300元。'
        for update in ('人数更正为12人。', '人数从14人改为12人。', '现在一共12个人。', '总共12人。'):
            with self.subTest(update=update):
                check = DecisionCheck([base, update], {})
                self.assertEqual(check.counts[-1], 12)
                self.assertFalse(check.issue('建议选甲。'))
                self.assertIn('人数已更新为12人', check.issue('我们14人，建议选乙。'))
        for update in ('甲的容量改为16人。', '甲容量从12人改为14人。', '之前必须同场，现在可以分场。', '更正：无需在同一场地。'):
            with self.subTest(update=update):
                check = DecisionCheck([base, update], {})
                self.assertEqual(check.counts[-1], 14)
                self.assertFalse(check.issue('建议选甲。'))
        check = DecisionCheck([base, '总预算从300元调整到250元。'], {})
        self.assertTrue(check.issue('预算300元，足够。'))
        self.assertFalse(check.issue('人均预算300元。'))
        self.assertTrue(DecisionCheck(['14人不能分场，甲限12人。'], {}).issue('选甲。'))
        self.assertTrue(DecisionCheck(['我们14个人必须在同一个会场，甲限12人。'], {}).issue('选甲。'))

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
