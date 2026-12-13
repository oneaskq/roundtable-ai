"""Regression cases for real provider envelopes, changed facts and shorter rounds."""
import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_integrity import DecisionCheck
from .decision_synthesis import ReviewedClaims, synthesis_request
from .decision_team_engine import _call, _Discussion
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
