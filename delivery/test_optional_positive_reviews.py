"""A routine verified agreement remains a review, even without a reply."""
import json
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_team_engine import _responses, make_state, run_decision
from .provider import ProviderError
from .test_decision_team import connections, fixture


class PositiveReviewResponseTests(SimpleTestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[1] / 'tests/fixtures/roundtable_acceptance/quote_response.json'
        case = json.loads(path.read_text(encoding='utf-8'))
        self.reviews = case['reviews']
        self.reply = json.loads(case['public_response'])

    def replay(self):
        return _responses(self.reply, 'p2', self.reviews, {'evidence': []}, {})

    def test_recorded_quote_reply_preserves_both_reviews_and_only_the_actual_response(self):
        before = json.dumps(self.reviews)
        self.assertEqual([item['finding_id'] for item in self.replay()], ['R1'])
        self.assertEqual(json.dumps(self.reviews), before)
        self.assertEqual(self.reviews[1]['evidence_ids'], ['E12','E13','E14','E15'])

    def test_every_omitted_substantive_review_still_blocks_completion(self):
        review = self.reviews[1]
        for verdict, important in [('supported', True), ('refuted', False),
                                   ('unverified', False), ('user_decision', False)]:
            with self.subTest(verdict=verdict, important=important):
                review.update(verdict=verdict, important=important)
                with self.assertRaisesRegex(ProviderError, '逐项回应'):
                    self.replay()

    def test_wrong_or_duplicate_reference_is_still_rejected(self):
        for finding_id in ('R3','R1'):
            original = self.reply['responses'][:1]
            self.reply['responses'] = [*original,{**original[0], 'finding_id':finding_id}]
            with self.subTest(finding_id=finding_id), self.assertRaisesRegex(ProviderError, '有效质疑'):
                self.replay()

    def test_synthesis_does_not_receive_empty_reply_as_final_opinion(self):
        routes = connections()
        state = make_state(routes, [], 2)
        state.update(phase='confirmed', brief={'goal':'算费用', 'assumptions':'', 'unknowns':''})
        stage = None
        packet = {}
        def before(key, *_):
            nonlocal stage
            stage = key
        def generate(messages, **_):
            if stage == 'review_p1':
                reply = {'findings':[{'claim_id':'P2C1','categories':['fact'],'verdict':'supported',
                    'reason':'确认一加一的结果','impact':'成本','important':False,
                    'calculation':{'expression':'1+1','scope':'示例算术'}}]}
            elif stage == 'review_p2':
                reply = {'findings':[]}
            elif stage == 'response_p2':
                reply = {'stance':'support','stance_reason':'没有逐项回应','responses':[]}
            else:
                if stage == 'synthesizer':
                    packet.update(json.loads(messages[0]['content']))
                reply = fixture(stage)
            return json.dumps(reply, ensure_ascii=False)
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            run_decision([{'role':'user','content':'算费用'}], routes, state, before,
                         lambda *_: None, lambda *_: None)
        self.assertEqual(packet['reviews'][0]['verdict'], 'supported')
        self.assertEqual(packet['responses'], [])
        self.assertEqual(packet['final_opinions'], [])
        self.assertEqual(state['phase'], 'completed')

    def test_optional_extra_review_does_not_replace_previously_expressed_opinion(self):
        routes = connections()
        source = {'reference':'S1', 'kind':'file', 'name':'报价', 'url':'',
                  'sha256':'a' * 64, 'content':'额外费用200元'}
        state = make_state(routes, [source])
        state.update(phase='confirmed', brief={'goal':'算费用', 'assumptions':'', 'unknowns':''})
        stage = None
        def before(key, *_):
            nonlocal stage
            stage = key
        def generate(*_args, **_kwargs):
            reply = fixture(stage, extra=True)
            if stage == 'extra_review':
                reply['findings'][0].update(verdict='supported', important=False,
                    calculation={'expression':'1+1','scope':'示例算术'})
            if stage == 'extra_response':
                reply = {'stance':'oppose','stance_reason':'没有回应','responses':[]}
            return json.dumps(reply, ensure_ascii=False)
        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            run_decision([{'role':'user','content':'算费用'}], routes, state, before,
                         lambda *_: None, lambda *_: None)
        self.assertEqual(state['extra_round']['reviews'][0]['verdict'], 'supported')
        self.assertEqual(state['extra_round']['responses'], [])
        first = next(p for p in state['final_opinions'] if p['participant'] == 'p1')
        self.assertEqual(first['stance'], 'conditional')
        self.assertIn('未收到逐项回应', state['stop_reason'])
