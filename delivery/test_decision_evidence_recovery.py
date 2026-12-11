"""Synthetic replays of a recorded citation shape and a mid-discussion correction."""
import hashlib
import json
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_team_engine import _evidence, _finding, _responses, make_state, run_decision
from .provider import ProviderError
from .test_decision_team import connections


class RecordedCitationTests(SimpleTestCase):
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

    def test_reviewer_may_only_reuse_ids_attached_to_the_eligible_claim(self):
        claim = {'id': 'P1C1', 'author': 'p1', 'evidence_ids': ['E9']}
        for ref, verdict in [('E8', 'unverified'), ('E9', 'supported')]:
            with self.subTest(ref=ref):
                item = {'categories': ['fact'], 'verdict': 'supported', 'reason': '复核用户硬约束',
                        'impact': '到岗安排', 'evidence': [{'evidence_id': ref}]}
                self.assertEqual(_finding(item, 'p2', claim, self.state, self.sources, 1)['verdict'], verdict)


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
