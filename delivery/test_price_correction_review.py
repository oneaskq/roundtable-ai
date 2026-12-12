"""A changed opinion can reuse a price correction that the reviewers already examined."""
from copy import deepcopy
import json
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_questions import requests_short_answer
from .decision_review import additional_review_candidates
from .decision_team_engine import make_state, run_decision
from .test_decision_team import connections, fixture


class PriceCorrectionTests(SimpleTestCase):
    quote = '90元是20张的套餐，每加一张4元。'
    terms = '两家都能按时取，选总价低的。'
    request = '最后给我两句能直接发给社长的话，说清推荐哪家、差多少钱就行。'

    def replay(self, *, late_message=False):
        routes = connections()
        state = make_state(routes, [], 2)
        state.update(phase='confirmed', brief={'goal': '选店', 'unknowns': '两家质量是否相同？', 'answers': '', 'questions': []},
                     brief_user_confirmed=False)
        calls, packets = [], {}

        def interject(stage, public, discussion):
            notes = {'review_p1': self.quote + self.terms, 'response_p1': self.request,
                     ('extra_review' if late_message else 'synthesizer'): '补充：请给我两句，若有取件限制也要提醒。'}
            if stage in notes:
                public.append({'role': 'user', 'content': notes[stage]})
                discussion.append({'member': '用户', 'content': notes[stage], 'interjection_id': stage})

        def generate(messages, **kwargs):
            stage = calls[-1]
            packets[stage] = json.loads(messages[0]['content'])
            if stage.startswith('analysis_'):
                return json.dumps(fixture(stage))
            if stage.startswith('review_'):
                first = stage == 'review_p1'
                item = {'claim_id': 'P2C1' if first else 'P1C1', 'verdict': 'refuted', 'important': True,
                        'categories': ['fact'], 'reason': '用户已明确两家都能按时取并要求选总价低的，应改选乙。',
                        'impact': '选店', 'evidence': [{'source': 'U2', 'scope': '计价',
                            'quote': self.quote + self.terms if first else self.quote}]}
                return json.dumps({'findings': [item], 'user_reply': '收到。'})
            if stage.startswith('response_'):
                first = stage == 'response_p1'
                refs = [{'source': 'U2', 'quote': self.terms, 'scope': '取舍'}] if first else []
                return json.dumps({'responses': [{'finding_id': 'R2' if first else 'R1', 'decision': 'accept',
                    'reason': '更正后乙便宜10元。', 'changed': True, 'change_basis': 'new_evidence' if first else 'corrected_reasoning',
                    'new_evidence': refs, 'important_new_evidence': first, 'new_evidence_impact': '改选乙。'}],
                    'stance': 'support', 'stance_subject': '乙', 'stance_reason': '乙便宜10元。', 'user_reply': '给社长选乙。'})
            if stage == 'extra_review':
                self.assertIn('若有取件限制', packets[stage]['new_user_messages'][0]['content'])
                return json.dumps({'findings': [], 'user_reply': '会保留取件限制。'})
            self.assertEqual(stage, 'synthesizer')
            result = fixture(stage)
            result.update(unknowns=['取件是否需要特别证件？'], user_reply='已另列取件限制。')
            return json.dumps(result)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
            run_decision([{'role': 'user', 'content': '甲乙哪家价格低？'}], routes, state,
                         lambda stage, *_: calls.append(stage), lambda *_: None, lambda _: None, before_discussion=interject,
                         has_pending_interjections=lambda: late_message)
        return state, calls, packets['synthesizer']

    def test_covered_price_correction_needs_no_optional_call_and_late_question_reaches_synthesis(self):
        state, calls, packet = self.replay()
        self.assertNotIn('extra_review', calls)
        self.assertNotIn('extra_response', calls)
        self.assertIsNone(state['extra_round'])
        self.assertNotIn('unknowns', packet['brief'])
        self.assertIn('两家质量是否相同？', state['brief']['unknowns'])
        self.assertNotIn('质量', str(state['unresolved']))
        self.assertIn('取件是否需要特别证件？', state['unresolved'])
        self.assertIn('若有取件限制', packet['new_user_messages'][0]['content'])
        self.assertEqual(state['user_replies']['synthesizer']['interjection_ids'], ['synthesizer'])

    def test_same_source_does_not_cover_new_fact_scope_disagreement_or_calculation(self):
        state, _, _ = self.replay()
        original = state['responses'][0]
        for scenario in ('different_source', 'new_clause', 'new_calculation', 'uncertain', 'reject', 'qualified_reason'):
            with self.subTest(scenario=scenario):
                rows, findings, answers = deepcopy((state['evidence'], state['reviews'], state['responses']))
                new = next(e for e in rows if e['id'] == original['new_evidence_ids'][0])
                if scenario == 'different_source':
                    new['source'] = 'U7'
                if scenario == 'new_clause':
                    new['excerpt'] += '只能转账。'
                if scenario == 'new_calculation':
                    new['type'] = 'calculation'
                if scenario == 'uncertain':
                    findings[0]['verdict'] = 'unverified'
                if scenario == 'reject':
                    answers[1]['decision'] = 'reject'
                if scenario == 'qualified_reason':
                    findings[1]['reason'] = '如果用户已明确两家都能按时取并要求选总价低的，应改选乙。'
                self.assertEqual(additional_review_candidates(answers, findings, rows), [original])

    def test_message_arriving_during_last_response_has_an_opportunity_for_peer_review(self):
        state, calls, _ = self.replay(late_message=True)
        self.assertEqual(calls[-2:], ['extra_review', 'synthesizer'])
        self.assertEqual(state['user_replies']['extra_review']['interjection_ids'], ['extra_review'])

    def test_short_answer_intent_belongs_to_latest_user_request(self):
        for msg in (self.request, '只告诉我选哪家、便宜多少，一句话就好。', '请用两句话说明差额。', '给我两句话，不用详细分析。'):
            self.assertTrue(requests_short_answer(msg))
        for msg in ('他问“一句话就好”，你帮我详细分析。', '不要只给我结论', '两句话里哪个准确？', '不要给我两句就算了。'):
            self.assertFalse(requests_short_answer(msg))

    def test_resumed_optional_review_keeps_its_original_target(self):
        saved, _, _ = self.replay()
        context = [{'role': 'user', 'content': '甲乙哪家价格低？'}]
        for scheduled, expected in ((None, 'R2'), (['R1'], 'R1')):
            with self.subTest(scheduled=scheduled):
                state = deepcopy(saved)
                state.update(phase='confirmed', sources=[])
                state['responses'][1]['important_new_evidence'] = True
                if scheduled is not None:
                    state['_extra_review_candidates'] = scheduled
                restart = {'stage': 'extra_review', 'completed': [f'{role}_p{n}' for role in
                           ('analysis', 'review', 'response') for n in (1, 2)], 'discussion': []}
                calls = []
                def generate(messages, **kwargs):
                    if calls[-1] == 'extra_review':
                        self.assertEqual(json.loads(messages[0]['content'])['response']['finding_id'], expected)
                        return '{"findings":[]}'
                    return json.dumps(fixture(calls[-1]))

                with patch('delivery.decision_team_engine.generate_reply', side_effect=generate):
                    run_decision(context, connections(), state, lambda stage, *_: calls.append(stage),
                                 lambda *_: None, lambda _: None, restart=restart)
                self.assertEqual(calls, ['extra_review', 'synthesizer'])
