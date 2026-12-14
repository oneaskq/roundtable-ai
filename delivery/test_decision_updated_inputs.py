"""Regression cases for real provider envelopes, changed facts and shorter rounds."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_checks import needs_recheck, record_recheck
from .decision_integrity import DecisionCheck
from .decision_report import attach_reassessments, discussion_checks
from .decision_synthesis import ReviewedClaims, _summary_basis, synthesis_request
from .decision_team_engine import _call, _Discussion
from .json_parsing import loads_strict
from .provider import ProviderError


class ReviewFormatTests(SimpleTestCase):
    def complete(self, raw, stage='review_p1'):
        saved = Mock()
        with patch('delivery.decision_team_engine.generate_reply', return_value=raw) as generate:
            value = _call(stage, '核对', None, {}, '', Mock(), saved)
        generate.assert_called_once()
        self.assertEqual(json.loads(saved.call_args.args[1]), value)
        return value

    def test_unambiguous_array_delimiter_does_not_cost_a_retry_or_edit_any_evidence(self):
        check = {'claim_id': 'P2C1', 'premise': '是否含费？', 'effect': '有附加费就重算。'}
        finding = {'claim_id': 'P2C1', 'reason': '保留 ] 及 “}”', 'calculation': {'expression': '8-5', 'scope': '差额'}}
        raw = json.dumps({'findings': [{**finding, 'premise_check': check}]}, ensure_ascii=False)
        misplaced = raw.replace(', "premise_check":', '], "premise_check":')
        self.assertEqual(self.complete(misplaced), {'findings': [finding], 'premise_check': check})
        with self.assertRaises(ProviderError):
            self.complete(misplaced, 'synthesizer')

    def test_unknown_incomplete_ambiguous_or_duplicate_payload_still_fails_closed(self):
        for raw in (
            '{"findings":[{"claim_id":"P2C1"],"premise_check":{}}]}',
            '{"findings":[{"calculation":{}}],"premise_check":{',
            '{"findings":[{"calculation":{}],"another":{}}]}',
            '{"findings":[{"claim_id":"A","claim_id":"B","calculation":{}],"premise_check":{}}]}',
            '{"findings":[{},{"calculation":{}],"premise_check":{}}]}',
            '{"findings":[{"calculation":{}],"premise_check":{}}]} trailing',
        ):
            with self.subTest(raw=raw), self.assertRaises(ProviderError):
                self.complete(raw)


class GroupedRecheckTests(SimpleTestCase):
    def setUp(self):
        self.items = [
            {'claim_id': 'P1C1', 'source': 'U2', 'kind': 'fact', 'decision': 'revise', 'reason': '不再按整天计算。'},
            {'claim_id': 'P1C2', 'source': 'U2', 'kind': 'reasoning', 'decision': 'retain', 'reason': '仍能分开买。'},
            {'claim_id': 'P1C3', 'source': 'U2', 'kind': 'fact', 'decision': 'open', 'reason': '附加费尚未确认。'},
        ]
        self.claims = {'P1C1': '两天包场', 'P1C2': '可分开买', 'P1C3': '免附加费'}
        self.packet = {'recheck_own_claims': self.claims, 'updates_after_analysis': ['U2']}
        self.own = {'participant': 'p1', 'claims': [
            {'id': key, 'text': text, 'verification_status': 'supported'} for key, text in self.claims.items()]}
        self.state = {'participants': [{'id': 'p1', 'label': '成员甲'}],
                      'last_update': 'U2', '_update_sources': ['U2'], '_update_notes': {'U2': 'note'},
                      'discussion_mode': 'deep', 'brief': {}, 'analyses': [self.own], 'responses': [],
                      'final_opinions': [], 'extra_round': None, 'reviews': [], 'evidence': []}

    @staticmethod
    def combined(rows):
        body = ','.join(json.dumps(item, ensure_ascii=False)[1:-1] for item in rows)
        return '{"findings":[],"reassessment":{' + body + '}}'

    def ask(self, raw, *, packet=None, stage='review_p1'):
        saved = Mock()
        with patch('delivery.decision_team_engine.generate_reply', return_value=raw) as generate:
            value = _call(stage, '核对', None, self.packet if packet is None else packet, '', Mock(), saved,
                          deadline_sources=())
        generate.assert_called_once()
        self.assertEqual(loads_strict(saved.call_args.args[1]), value)
        return value

    def test_distinct_decisions_survive_replay_and_summary_without_extra_votes_or_retries(self):
        value = self.ask(self.combined(self.items) + '}')
        self.assertEqual(value['reassessment'], self.items)
        record_recheck(self.state, value, self.own, ['U2'])
        self.assertFalse(needs_recheck(self.state, 'p1'))
        notes = {'note': {'id': 'note'}}
        attach_reassessments(self.state, notes)
        rows = notes['note']['reassessment']['changes']
        self.assertEqual(len(rows), 1)
        for item in self.items:
            self.assertIn(item['reason'], rows[0]['reason'])
        result = discussion_checks(self.state, {'note': '第二天只用一小时。'})
        self.assertEqual([r['claim'] for r in result['changes']], list(self.claims.values()))
        self.assertEqual({r['member_id'] for r in result['changes']}, {'p1'})
        self.assertEqual([r['label'] for r in result['changes']], ['修正原主张', '维持原主张', '原主张待定'])
        self.assertEqual([r['decision'] for r in result['changes']], ['revise', 'retain', 'open'])
        self.assertTrue(all(r['note'] == '第二天只用一小时。' for r in result['changes']))
        reviewed = ReviewedClaims({c['id']: c for c in self.own['claims']}, [], [], [])
        original = [{'role': 'user', 'content': '按两天算。'}]
        packet = synthesis_request(self.state, reviewed, original,
                                   original + [{'role': 'user', 'content': '第二天只用一小时。'}], [], {}, True).packet
        self.assertEqual(packet['supported_premise_ids'], ['P1C2'])
        self.assertEqual(list(packet['reassessments']), ['p1'])
        self.assertEqual(len(packet['reassessments']['p1']['by_claim']), 3)
        # The model may cite an original statement even after seeing the new allowed IDs.
        reviewed.findings.extend({'claim_id': key, 'verdict': 'supported', 'evidence_ids': [key.replace('P1C', 'E')]}
                                 for key in self.claims)
        self.state['evidence'] = [{'id': f'E{i}', 'type': 'file'} for i in range(1, 4)]
        cited = [{'text': self.claims[key], 'claim_id': key, 'status': 'supported',
                  'evidence_ids': [key.replace('P1C', 'E')]} for key in self.claims]
        saved = _summary_basis(cited, self.state, reviewed, {}, [])
        self.assertEqual([item['status'] for item in saved], ['unverified', 'supported', 'unverified'])
        self.assertEqual([item['evidence_ids'] for item in saved], [[], ['E2'], []])
        self.state.update(last_update='U3', _update_sources=['U2', 'U3'])
        self.assertTrue(needs_recheck(self.state, 'p1'))
        self.assertEqual(discussion_checks(self.state)['changes'], [])

    def test_all_rows_receive_action_and_deadline_checks_before_saving(self):
        rows = self.items[:2]
        rows[0]['reason'] = '我已联网搜索并查到结果。'
        with self.assertRaises(ProviderError):
            self.ask(self.combined(rows))
        rows[0]['reason'] = '确认“28号前”免费取消的具体时刻。'
        rows[1]['reason'] = '仍能分开买。保留引用“}”和“]”。'
        for stage in ('review_p1', 'response_p1', 'reassess_p1_U2'):
            with self.subTest(stage=stage):
                result = self.ask(self.combined(rows), stage=stage)['reassessment']
                self.assertIn('尚不能确认这项截止时间', result[0]['reason'])
                self.assertEqual(result[1], rows[1])

    def test_no_guessing_ownership_update_boundaries_or_conflicting_decisions(self):
        first, second, third = self.items
        raw = self.combined([first, second])
        for change in ({'claim_id': 'p1c1'}, {'claim_id': 'P2C2'}, {'kind': 'challenge', 'decision': 'revise'},
                       {'reason': ' '}, {'reason': 'x' * 361}, {'source': 'U1'}, {'effects': {}}, {'decision': 'ok'}):
            rows = [first, {**second, **change}]
            with self.subTest(change=change):
                with self.assertRaises(ProviderError):
                    self.ask(self.combined(rows))
                record_recheck(self.state, {'reassessment': rows}, self.own, ['U2'])
                self.assertNotIn('reassessments', self.state)
        for invalid in (raw[:-1], raw + '}}', raw + '{}', raw + ' trailing', raw.replace('reassessment', 'other'),
                        '{"evidence":' + raw + '}', raw.replace('[]', '[{"x":1,"x":1}]'),
                        self.combined([first, second, third, dict(third, claim_id='P1C4')]),
                        self.combined([first, dict(reversed(list(second.items())))]),
                        raw.replace('"reason":', '"source":"U2","reason":', 1),
                        raw.replace('"reassessment":', '"reassessment":{},"reassessment":')):
            with self.subTest(invalid=invalid), self.assertRaises(ProviderError):
                self.ask(invalid)
        for packet in ({}, {**self.packet, 'updates_after_analysis': ['U2', 'U3']}):
            with self.assertRaises(ProviderError):
                self.ask(raw, packet=packet)
        with self.assertRaises(ProviderError):
            self.ask(raw, stage='synthesizer')


class UpdatedEvidenceTests(SimpleTestCase):
    def test_summary_whitelist_excludes_unverified_refuted_and_stale_claims(self):
        old = {'id': 'P1C1', 'text': '两天都按包天价格。', 'verification_status': 'refuted'}
        valid = {'id': 'P1C2', 'text': '可以分开购买。', 'verification_status': 'supported'}
        other = {'id': 'P2C1', 'text': '可能另收费用。', 'verification_status': 'unverified'}
        revised = {'id': 'P2C2', 'text': '每天用量相同。', 'verification_status': 'supported'}
        claims = {c['id']: c for c in [old, valid, other, revised]}
        reviewed = ReviewedClaims(claims, [], [], [])
        original = [{'role':'user', 'content':'按两天算。'}]
        ctx = {'brief': {}, 'analyses': [{'claims':list(claims.values())}], 'responses': [], 'final_opinions': [],
               'extra_round': None, 'reviews': [], 'evidence': [], 'last_update': 'U2',
               'reassessments': {'p2': {'through':'U2', 'source':'U2', 'claim_id':'P2C2',
                                         'reason':'两天用量不同。', 'decision':'revise'}}}
        packet = synthesis_request(ctx, reviewed, original, original + [{'role':'user', 'content':'第二天只用一小时。'}],
                                   [], {}, True).packet
        self.assertEqual(packet['supported_premise_ids'], ['P1C2'])
        self.assertEqual(packet['reassessments']['p2']['reason'], '两天用量不同。')
        self.assertTrue(DecisionCheck([], packet).issue('两天都按包天价格。'))
        self.assertTrue(DecisionCheck([], packet).issue('按此选择。', depends_on=['P1C1']))
        self.assertFalse(DecisionCheck([], packet).issue('第二天单独按小时算。'))

    def test_revoked_premises_cannot_support_a_recommendation_draft_or_comparison(self):
        claim = {'id': 'P1C1', 'text': '甲店可以免费取消订单。', 'verification_status': 'supported'}
        active = {'id': 'P1C2', 'text': '乙店按小时收费。', 'verification_status': 'supported'}
        check = {'through': 'U2', 'source': 'U2', 'by_claim': [
            {'decision': 'revise', 'claim_id': 'P1C1'}, {'decision': 'retain', 'claim_id': 'P1C2'}]}
        state = {'last_update': 'U2', 'reassessments': {'p1': check},
                 'analyses': [{'claims': [claim, active]}], 'supported_premise_ids': ['P1C2']}
        rules = DecisionCheck(['刚获知，甲店取消政策已调整。'], state)
        value = {'recommendation': '直接选甲，甲店可以免费取消订单。', 'relies_on': ['P1C1'],
                 'sendable_text': '请帮我们预订甲。', 'next_steps': ['可原样发送：请帮我们预订甲。'],
                 'options': [{'name': '甲', 'tradeoffs': claim['text']}, {'name': '乙', 'tradeoffs': active['text']}]}
        self.assertTrue(rules.prepare_summary(value))
        self.assertIn('核对最新的取消条件和费用', value['recommendation'])
        self.assertNotIn('sendable_text', value)
        self.assertNotIn('帮我们预订', str(value))
        self.assertEqual([o['name'] for o in value['options']], ['乙'])
        self.assertTrue(rules.issue('选甲。', depends_on=[' p1c1 ']))
        self.assertTrue(rules.issue('甲店可以免费取消订单。'))
        for text in ('乙店按小时收费。', '先确认甲店是否允许免费取消。', '如果甲店能免费取消，可以考虑甲。',
                     '“甲店可以免费取消订单”已不再成立。', '甲店不再允许免费取消。'):
            self.assertFalse(rules.issue(text), text)
        self.assertFalse(rules.apply(value))
        check['by_claim'][0]['decision'] = 'open'
        self.assertIn('暂未确认', DecisionCheck([], state).issue('可直接预订。', depends_on=['P1C1']))
        state['last_update'] = 'U3'
        self.assertFalse(DecisionCheck([], state).issue(claim['text']))

    def test_no_unconditional_reservation_when_the_advice_says_to_check_first(self):
        check = DecisionCheck([], {})
        for advice in ['先确认甲店是否能免费取消。', '如果能取消，再考虑甲店。', '先不要预订。']:
            for text in ['我确认订甲店。', '请帮我们预订甲店。', '请问有位置吗？请直接下单。']:
                self.assertTrue(check.draft_issue(text, advice), (text, advice))
            for text in ['甲店可以免费取消吗？', '请问可以帮我们预订吗？', '如果可免费取消，请帮我们预订甲店。']:
                self.assertFalse(check.draft_issue(text, advice), (text, advice))
        self.assertFalse(check.draft_issue('请帮我们预订甲店。', '选择甲店。'))

    def test_only_documented_nonmaterial_checks_can_skip_after_every_correction(self):
        state = {'discussion_mode':'roundtable', '_update_sources':['U2','U3'], 'last_update':'U3',
                 '_review_through':{'p1':'U3'}, 'reviews':[{'author':'p1', 'verdict':'supported',
                                                            'important':False, 'evidence_ids':['E1']}],
                 'reassessments':{'p1':{'through':'U3', 'source':'U3', 'reason':'第二项已采纳。'}}}
        discussion = SimpleNamespace(state=state, updates=['U2','U3'], restart={}, has_updates=True)
        self.assertIn('p1', _Discussion._response_plan(discussion, None))
        state['reassessments']['p1']['effects'] = {'U2':'第一项也已处理。'}
        state['reviews'][0]['important'] = True
        self.assertIn('p1', _Discussion._response_plan(discussion, None))
        state['reviews'][0]['important'] = False
        self.assertEqual(_Discussion._response_plan(discussion, None), {})
        self.assertEqual(state['skipped_agreements'], ['p1'])
        self.assertEqual(state.get('final_opinions', []), [])


class ClarifiedPriorityTests(SimpleTestCase):
    def test_clear_answer_is_current_only_when_it_matches_one_question_and_the_last_user_reply(self):
        from .decision_questions import answered_priority
        pair = '成本和速度哪个更重要？'
        def match(text, latest=None, questions=None):
            return answered_priority({'questions':questions or [pair], 'answers':text}, latest or text)
        for text in ('成本', '我最看重总成本。', '我觉得速度更重要。', '速度优先', '我更在意成本'):
            self.assertEqual(match(text), text)
        for text in ('都重要', '前者', '听说成本更重要', '速度和成本', '我没说速度更重要', '如果够快就选速度',
                     '我更看重速度，但不能超过500元', '我还不确定', '我可能更看重成本', '“速度更重要”',
                     '我更在意通勤', '我最看重总成本？', '那就先这样。'):
            self.assertFalse(match(text), text)
        self.assertFalse(match('成本', '更正，我改主意了'))
        self.assertFalse(match('成本', questions=[pair,'对方能开票吗？']))
        self.assertFalse(match('成本', questions=['能否接受更高的成本？']))

    def test_generic_repeat_drops_only_after_a_matching_confirmation(self):
        quote = '我最看重总成本。'
        base = {'recommendation':'建议先确认报价范围。','conditions':['先核实费用和偏好','交付不能迟于周五。'],
                'next_steps':['确认偏好','确认对方能否开票。'],
                'unknowns':['偏好尚未确定','用户偏好不明确','偏好总成本是否包含运输费？','速度是否足够？']}
        value = dict(base)
        checked = DecisionCheck(['比较两份报价',quote], {'scope':{'priority_quote':quote}})
        self.assertTrue(checked.prepare_summary(value))
        self.assertEqual(value['conditions'],['先核实费用','交付不能迟于周五。'])
        self.assertEqual(value['next_steps'],['确认对方能否开票。'])
        self.assertEqual(value['unknowns'],['偏好总成本是否包含运输费？','速度是否足够？'])
        original = dict(base)
        DecisionCheck([quote,'现在不确定了。'], {'scope':{'priority_quote':quote}}).prepare_summary(original)
        self.assertEqual(original,base)
