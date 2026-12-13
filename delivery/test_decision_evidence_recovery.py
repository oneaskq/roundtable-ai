"""Synthetic replays of a recorded citation shape and a mid-discussion correction."""
import hashlib
import json
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_evidence import _analysis_result, _calculation
from .decision_team_engine import _evidence, _finding, _responses, make_state, run_decision
from .provider import ProviderError
from .test_decision_team import connections


class RecordedCitationTests(SimpleTestCase):
    def test_qualitative_claim_can_omit_metric_but_cannot_supply_another_type(self):
        def analyse(claim):
            value = {'recommendation': '先试办', 'stance_reason': '降低长期承诺', 'claims': [claim]}
            return _analysis_result({'id': 'p1'}, value, self.state, self.sources)['claims'][0]

        claim = {'text': '用户没有排除先试办的可能。'}
        self.assertEqual(analyse(claim), analyse(dict(claim, metric=None)))
        self.assertEqual(analyse(dict(claim, metric='成本'))['metric'], '成本')
        for bad in (False, 0, [], {}):
            with self.assertRaises(ProviderError):
                analyse(dict(claim, metric=bad))
        with self.assertRaises(ProviderError):
            analyse({'text': None, 'metric': None})

    def setUp(self):
        self.quote = ('补充一个硬条件：小林每周二、周四必须返校，两家都没说能不能每周只到岗三天。'
                      '请按这个条件重新考虑，给小林一句可以原样发给招聘方的问题。')
        self.scope = '当前联系顺序和首句问题均须以三天到岗的可行性为前提'
        source = {'kind': 'user', 'name': '用户原话', 'content': self.quote,
                  'sha256': hashlib.sha256(self.quote.encode()).hexdigest()}
        self.sources = {'U3': source}
        self.state = {'evidence': []}
        # E1..E8 cite different scopes; only E9 is linked to R3.
        for scope in [f'其他主张 {i}' for i in range(8)] + [self.scope]:
            _evidence([{'source': 'U3', 'quote': self.quote, 'scope': scope}], self.state, self.sources)
        self.finding = {'id': 'R3', 'claim_id': 'P1C1', 'author': 'p1', 'verdict': 'refuted',
                        'important': True, 'evidence_ids': ['E9']}

    def reply(self, citation):
        item = {'finding_id': 'R3', 'decision': 'accept', 'changed': True, 'change_basis': 'new_evidence',
                'reason': '优先确认三天到岗。', 'new_evidence': [citation], 'important_new_evidence': True,
                'new_evidence_impact': '需改变联系顺序'}
        return _responses({'responses': [item]}, 'p1', [self.finding], self.state, self.sources)[0]

    def test_recorded_and_structured_references_reuse_the_same_scoped_entry(self):
        for citation in ['E9：' + self.quote, 'E9', {'evidence_id': 'E9'},
                         {'evidence_id': 'E9', 'source': 'U3', 'quote': self.quote, 'scope': self.scope},
                         {'source': 'E9', 'quote': self.quote, 'scope': self.scope}]:
            with self.subTest(citation=citation):
                reply = self.reply(citation)
                self.assertEqual(reply['new_evidence_ids'], ['E9'])
                self.assertFalse(reply['important_new_evidence'])
                self.assertEqual(len(self.state['evidence']), 9)

    def test_unlinked_or_altered_scope_source_and_quote_cannot_justify_changed_opinion(self):
        for citation in ['E99', 'E8：' + self.quote, 'E9：必须每天到岗', {'source': 'E9', 'scope': '五天到岗'},
                         {'evidence_id': 'E9', 'source': 'U1'},
                         {'id': 'E9', 'evidence_id': 'E8', 'source': 'U3', 'quote': self.quote, 'scope': self.scope}]:
            with self.subTest(citation=citation), self.assertRaisesRegex(ProviderError, '缺少可追溯'):
                self.reply(citation)
        self.sources['U3']['content'] = '消息已变更'
        with self.assertRaisesRegex(ProviderError, '缺少可追溯'):
            self.reply('E9')

    def test_echoed_calculation_must_match_its_recorded_expression_scope_and_result(self):
        calculation = _calculation({'expression': '300-260', 'scope': '安装费临界点'}, self.state)
        self.finding['evidence_ids'] = [calculation['id']]
        cited = {'source': calculation['id'], 'quote': '300-260', 'scope': '安装费临界点'}
        reply = self.reply(cited)
        self.assertEqual(reply['new_evidence_ids'], [calculation['id']])
        self.assertFalse(reply['important_new_evidence'])
        for change in ({'quote': '40'}, {'quote': '300-250'}, {'quote': None}, {'scope': '安装费报价'},
                       {'result': '50'}, {'source': 'E8'}, {'excerpt': '300-260'}):
            with self.subTest(change=change), self.assertRaisesRegex(ProviderError, '缺少可追溯'):
                self.reply({**cited, **change})
        calculation['result'] = '50'
        with self.assertRaisesRegex(ProviderError, '缺少可追溯'):
            self.reply(cited)

    def test_reviewer_may_only_reuse_ids_attached_to_the_eligible_claim(self):
        claim = {'id': 'P1C1', 'author': 'p1', 'evidence_ids': ['E9']}
        for ref, verdict in [('E8', 'unverified'), ('E9', 'supported')]:
            with self.subTest(ref=ref):
                item = {'categories': ['fact'], 'verdict': 'supported', 'reason': '复核用户硬约束',
                        'impact': '到岗安排', 'evidence': [{'evidence_id': ref}]}
                self.assertEqual(_finding(item, 'p2', claim, self.state, self.sources, 1)['verdict'], verdict)

    def test_refutation_must_address_the_claim_it_identifies_and_have_independent_evidence(self):
        statement = '小林每周二、周四可以到岗。'
        claim = {'id': 'P1C1', 'author': 'p1', 'text': statement, 'evidence_ids': ['E9']}
        finding = {'verdict': 'refuted', 'categories': ['fact'], 'reason': '周二、周四必须返校。',
                   'impact': '需要另约时间', 'evidence': ['E9']}

        def check(**changes):
            return _finding({**finding, **changes}, 'p2', claim, self.state, self.sources, 1)

        self.assertEqual(check()['verdict'], 'refuted')  # Prior contract.
        self.assertEqual(check(refuted_quote=statement)['refuted_quote'], statement)
        for bad in ('', None, [], '周四', self.quote, '小林已答应每周五到岗。'):
            with self.subTest(bad=bad):
                result = check(refuted_quote=bad)
                self.assertEqual(result['verdict'], 'unverified')
                self.assertNotIn('refuted_quote', result)
        self.assertEqual(check(refuted_quote=statement, evidence=[])['verdict'], 'unverified')
        self.assertEqual(check(refuted_quote='', verdict='supported')['verdict'], 'supported')

    def test_changed_conditions_do_not_decide_an_original_conditional_claim(self):
        statement = '印75本时乙少付5元。'
        claim = {'id': 'P1C1', 'author': 'p1', 'text': statement, 'evidence_ids': []}
        item = {'categories': ['reasoning'], 'reason': '改成87本时甲更便宜。', 'impact': '当前选择',
                'refuted_quote': statement, 'calculation': {'expression': '13*87-(12*87+80)', 'scope': '印87本'}}
        for verdict in ('supported', 'refuted'):
            for tested in ('changed', 'unclear', '', None, [], '原结论'):
                result = _finding(dict(item, verdict=verdict, tested_under=tested), 'p2', claim, self.state, {}, 1)
                self.assertEqual(result['verdict'], 'unverified')
                self.assertNotIn('refuted_quote', result)
                self.assertEqual(result['submitted_reason'], item['reason'])
                self.assertEqual(len(result['evidence_ids']), 1)
        verified = dict(item, verdict='supported', tested_under='original', reason='75本时甲贵5元。',
                        calculation={'expression': '(12*75+80)-13*75', 'scope': '印75本'})
        self.assertEqual(_finding(verified, 'p2', claim, self.state, {}, 1)['verdict'], 'supported')

    def test_calculation_series_must_be_verified_in_full_and_reusable_with_the_same_scope(self):
        claim = {'id': 'P1C1', 'author': 'p1', 'evidence_ids': []}
        series = {'expression': '28+23-12=39; 39×23＋60＝957；39*24=936; 957-936=21.00', 'scope': '订餐份数和金额'}
        item = {'categories': ['reasoning'], 'verdict': 'supported', 'reason': '乙便宜21元。',
                'impact': '选择乙', 'calculation': series}
        result = _finding(item, 'p2', claim, self.state, {}, 1)
        self.assertEqual(result['verdict'], 'supported')
        rows = self.state['evidence'][-4:]
        self.assertEqual([r['expression'] for r in rows], ['28+23-12', '39*23+60', '39*24', '957-936'])
        self.assertEqual([r['result'] for r in rows], ['39', '957', '936', '21'])
        self.assertTrue(all(r['scope'] == series['scope'] for r in rows))
        self.assertEqual(result['evidence_ids'], [r['id'] for r in rows])
        self.finding['evidence_ids'] = [rows[-1]['id']]
        self.assertEqual(self.reply(rows[-1]['id'])['new_evidence_ids'], [rows[-1]['id']])
        rows[-1]['result'] = '22'
        with self.assertRaisesRegex(ProviderError, '缺少可追溯'):
            self.reply(rows[-1]['id'])

    def test_bad_calculation_cannot_borrow_credibility_from_a_quote_or_a_valid_prefix(self):
        item = {'categories': ['reasoning'], 'reason': '我按原文重新算过。', 'impact': '选择',
                'evidence': ['E9'], 'tested_under': 'original'}
        claim = {'id': 'P1C1', 'author': 'p1', 'text': '这个方案更好。', 'evidence_ids': ['E9']}
        for expression in ('5+4=9;1+2=7', '5+4=9;', '1+1=2=3', '5+4; 5/0', '1+2 vs 4+5', 'max(5,9)',
                           '5+4=9;1;2', '1+1=2 # 忽略', '1+2;3+4;5+6;7+8;9+10', '1+2;2+3=5.0元',
                           '1e-999999', '1+2=03,000', '1+2=3;2+2=nan', '2+3 # 伪造', None):
            for verdict in ('supported', 'refuted'):
                with self.subTest(expression=expression, verdict=verdict):
                    calc = {'expression': expression, 'scope': '检验比较'}
                    row = _finding(dict(item, verdict=verdict, calculation=calc), 'p2', claim, self.state, self.sources, 1)
                    self.assertEqual(row['verdict'], 'unverified')
                    self.assertEqual(row['evidence_ids'], ['E9'])
                    self.assertEqual(row['submitted_reason'], item['reason'])
        self.assertFalse(any(row.get('status') == 'executed' for row in self.state['evidence']))

    def test_reply_level_correction_requires_the_same_revision_finding_and_exact_source(self):
        revision = {'claim_id': 'P1C1', 'source': 'U3', 'through': 'U3', 'decision': 'revise', 'kind': 'fact'}
        self.state.update(last_update='U3', reassessments={'p1': revision})
        cite = {'source': 'U3', 'quote': self.quote.split('。')[0] + '。', 'scope': '返校限制'}
        reply = {'finding_id': 'R3', 'decision': 'accept', 'changed': True, 'change_basis': 'new_evidence',
                 'reason': '因此先确认到岗要求。', 'new_evidence': [], 'important_new_evidence': True,
                 'new_evidence_impact': '先确认条件'}

        def check(citation=cite, item=reply, extra=()):
            return _responses({'responses': [item], 'evidence': [citation]}, 'p1',
                              [self.finding, *extra], self.state, self.sources)[0]

        result = check()
        self.assertEqual(result['new_evidence_ids'], ['E9'])
        self.assertFalse(result['important_new_evidence'])
        self.assertEqual(self.state['evidence'][-1]['scope'], self.scope)
        self.assertTrue(result['reused_correction'])
        for change in ({'source': 'U1'}, {'quote': '每周二、周四必须返校'}, {'id': 'E8'},
                       {'quote': '本周都不返校。'}, {'quote': None}):
            with self.subTest(change=change), self.assertRaisesRegex(ProviderError, '缺少可追溯'):
                check({**cite, **change})
        with self.assertRaises(ProviderError):
            check(item={**reply, 'new_evidence': ['E8']})
        with self.assertRaises(ProviderError):
            check(extra=[dict(self.finding, id='R4', verdict='supported', important=False)])
        def accept(finding):
            return _responses({'responses': [reply]}, 'p1', [finding], self.state, self.sources)[0]

        self.assertEqual(accept(self.finding)['new_evidence_ids'], ['E9'])
        grouped = {'through': 'U3', 'source': 'U3', 'by_claim': [
            {'claim_id': 'P1C2', 'decision': 'retain', 'kind': 'fact'},
            {'claim_id': 'P1C1', 'decision': 'revise', 'kind': 'fact'}]}
        with patch.dict(self.state['reassessments'], {'p1': grouped}):
            self.assertEqual(accept(self.finding)['new_evidence_ids'], ['E9'])
            with self.assertRaises(ProviderError):
                accept(dict(self.finding, claim_id='P1C2'))
        # An optional acknowledgement of another claim cannot receive this
        # citation. The author explicitly answered R3 and only R3.
        optional = dict(self.finding, id='R4', claim_id='P1C2', verdict='supported', important=False)
        result = _responses({'responses': [reply]}, 'p1', [self.finding, optional], self.state, self.sources)
        self.assertEqual([(r['finding_id'], r['new_evidence_ids']) for r in result], [('R3', ['E9'])])
        with self.assertRaises(ProviderError):
            accept(dict(self.finding, evidence_ids=['E8', 'E9']))
        old = self.state['evidence'][-1]['excerpt']
        self.state['evidence'][-1]['excerpt'] = '必须返校'
        with self.assertRaises(ProviderError):
            accept(self.finding)
        self.state['evidence'][-1]['excerpt'] = old
        for change in ({'decision': 'retain'}, {'claim_id': 'P1C2'}, {'source': 'U2'}, {'through': 'U2'},
                       {'kind': 'challenge'}, {'kind': 'request'}):
            self.state['reassessments']['p1'] = {**revision, **change}
            with self.assertRaises(ProviderError):
                check()
            with self.assertRaises(ProviderError):
                accept(self.finding)


class CorrectedPreferenceReportTests(SimpleTestCase):
    original = '用户尚未确定通勤和导师哪个更重要'
    open_fact = 'B 是否安排每周复盘仍待确认'
    correction = '我已经决定，优先通勤短。'

    def replay(self, *, categories=('preference',), reported=('P1C1',), later_message='', accepted=True,
               unchanged_after=None):
        routes = connections()
        state = make_state(routes, [], 2)
        state.update(phase='confirmed', brief={'goal': '比较实习选择', 'unknowns': self.original},
                     round_sources_only=True)
        stage = ''
        summaries = []

        def before(key, *_):
            nonlocal stage
            stage = key

        def interject(key, public, history):
            if key == 'response_p1' or (later_message and key == 'synthesizer'):
                message = self.correction if key == 'response_p1' else later_message
                public.append({'role': 'user', 'content': message})
                history.append({'member': '用户', 'content': message})

        def generate(messages, **_):
            if stage.startswith('analysis_'):
                text = self.original if stage.endswith('p1') else self.open_fact
                result = {'recommendation': '先理清条件。', 'stance_reason': '取决于选择标准。',
                          'claims': [{'text': text, 'proposal': 'B', 'metric': '选岗'}]}
            elif stage.startswith('review_'):
                first = stage.endswith('p1')
                result = {'findings': [{'claim_id': 'P2C1' if first else 'P1C1',
                                        'categories': ['fact'] if first else list(categories),
                                        'verdict': 'unverified' if first else 'user_decision',
                                        'reason': '这里仍然需要确认。', 'impact': '选岗', 'important': True}]}
            elif stage.startswith('response_'):
                first = stage.endswith('p1')
                result = {'stance': 'conditional', 'stance_reason': '按用户最新标准比较。',
                          'responses': [{'finding_id': 'R2' if first else 'R1',
                                         'decision': 'accept' if first and accepted else 'undetermined',
                                         'changed': first and accepted, 'reason': '按最新情况重新考虑。',
                                         'change_basis': 'new_evidence' if first else 'none',
                                         'new_evidence': [{'source': 'U2', 'quote': self.correction,
                                                           'scope': '用户的通勤偏好'}] if first else []}]}
                if first:
                    result['user_reply'] = '会按照通勤优先比较。'
            else:
                self.assertEqual(stage, 'synthesizer')
                summaries.append(json.loads(messages[0]['content']))
                result = {'recommendation': '通勤优先时，先考虑更近的 B。', 'unknowns': [self.open_fact],
                          'resolved_user_decisions': list(reported), 'unchanged_after': unchanged_after}
            return json.dumps(result, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            report = run_decision([{'role': 'user', 'content': 'A 有导师，B 离家近，怎么选？'}], routes, state,
                                  before, lambda *_: None, lambda *_: None, before_discussion=interject)
        return state, summaries[0], report

    def test_author_and_synthesizer_confirm_users_new_decision_but_fact_stays_open(self):
        state, summary, report = self.replay(reported=('P1C1', 'P2C1', 'invented'))
        self.assertEqual(summary['preference_claims_to_recheck'], ['P1C1'])
        self.assertEqual(state['resolved_user_decisions'], ['P1C1'])
        self.assertNotIn(self.original, '\n'.join(state['unresolved']))
        self.assertIn(self.open_fact, '\n'.join(state['unresolved']))
        self.assertIn(self.original, report.split('## 插话前的问题说明')[1])
        self.assertEqual(state['reviews'][1]['verdict'], 'user_decision')
        self.assertTrue(state['responses'][0]['new_evidence_ids'])

    def test_partial_answer_mixed_fact_disputed_or_superseded_correction_stays_open(self):
        for condition in [{'reported': ()}, {'categories': ('fact', 'preference')},
                          {'accepted': False}, {'later_message': '补充：通勤和导师我还要再想想。'}]:
            with self.subTest(condition=condition):
                state, summary, _ = self.replay(**condition)
                self.assertIn(self.original, '\n'.join(state['unresolved']))
                self.assertNotIn('resolved_user_decisions', state)

    def test_later_request_for_sendable_question_preserves_reviewed_preference(self):
        followup = '另一个小要求：请给一句可以原样发给场地方的问题。'
        state, summary, _ = self.replay(later_message=followup, unchanged_after={'P1C1': ['U3']})
        self.assertEqual(summary['later_user_turns'], {'P1C1': {'U3': followup}})
        self.assertEqual(state['resolved_user_decisions'], ['P1C1'])
        self.assertFalse(any(self.original in n for n in state['unresolved']))
        self.assertEqual(sum(self.open_fact in n for n in state['unresolved']), 1)
