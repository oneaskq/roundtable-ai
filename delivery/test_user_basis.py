import hashlib
import json
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_team_engine import make_state, report_references, run_decision
from .test_decision_team import connections, fixture
from .user_basis import basis_quote, complete_user_quote, recorded_user_basis


QUOTE = '90元是20张的套餐，再加一张4元，我们需要30张。乙的120元确实含30张。'
PREFERENCE = '两家都能按时取，选总价低的。'
SOURCE = '【协作过程中的用户发言】\n等等，我把甲的报价看错了。' + QUOTE + PREFERENCE


class UserBasisTests(SimpleTestCase):
    def test_restore_the_full_user_sentence_never_an_isolated_qualifier(self):
        for fragment, sentence in [
            ('周五早上活动，周四晚上必须拿到。', '读书会要印手册，周五早上活动，周四晚上必须拿到。'),
            ('两家都能按时取', '如果没下雨，两家都能按时取，否则两家都不行。'),
            ('甲能坐20人，免费', '甲能坐20人，免费；乙能坐26人，费用80元。'),
            ('下周到货，免运费。最多订30本。', '卖家说，下周到货，免运费。最多订30本。'),
        ]:
            source = '只考虑以下规定。' + sentence + '你怎么看？'
            with self.subTest(fragment=fragment):
                self.assertFalse(basis_quote(fragment, [source]))
                self.assertEqual(complete_user_quote(fragment, [source, source]), sentence)
                self.assertEqual(complete_user_quote(fragment, [source, '又一条。' + sentence]), '')

    def test_no_clause_repair_from_ambiguous_conditional_question_or_truncated_number(self):
        for fragment, source in [
            ('甲店是90元', '并不是甲店是90元。'), ('甲店是90元', '假如甲店是90元。'),
            ('甲店是90元', '听说，甲店是90元，是真的吗？'), ('甲店是90元', '甲店是90元，甲店是90元。'),
            ('200元包邮', '这是1200元包邮，不能议价。'), ('20能出门', '最早8:20能出门。'),
            ('甲店是90元', '甲店是90元起，具体等通知。')]:
            with self.subTest(source=source):
                self.assertEqual(complete_user_quote(fragment, [source]), '')

    def test_new_basis_uses_the_full_quote_only_with_one_matching_user_turn(self):
        from .decision_evidence import _user_source
        from .decision_synthesis import _user_statement
        state = {'evidence': []}
        source = '你看，乙店230元，周三晚上取。'
        sources = {'U1': _user_source('U1', '用户原话', source)}
        fragment = '乙店230元，周三晚上取'
        basis = _user_statement(fragment, state, sources, [source])
        self.assertEqual(basis, {'status': 'user_stated', 'text': source, 'evidence_ids': ['E1']})
        self.assertEqual(state['evidence'][0]['excerpt'], source)
        self.assertEqual(_user_statement(fragment, state, {**sources, 'U2': sources['U1']},
                                         [source])['status'], 'unverified')
        self.assertEqual(_user_statement(fragment, state, sources, ['这是上次的话。'])['status'], 'unverified')

    def test_legacy_summary_uses_matching_whole_user_statement_and_same_source_hash(self):
        evidence = [{'id': 'E1', 'type': 'user', 'source': 'U3', 'excerpt': QUOTE + PREFERENCE,
                     'source_sha256': hashlib.sha256(SOURCE.encode()).hexdigest()}]
        evidence.extend([{**evidence[0], 'id': 'E2', 'excerpt': QUOTE},
                         {**evidence[0], 'id': 'E3', 'excerpt': PREFERENCE}])
        for text, quote, ref in [('用户更正：' + QUOTE, QUOTE, 'E2'),
                                 ('两家都能按时取，用户明确要求选总价低的。', PREFERENCE, 'E3')]:
            original = {'text': text, 'status': 'unverified', 'evidence_ids': []}
            revised = recorded_user_basis(original, evidence, [SOURCE])
            self.assertEqual(revised, {'text': quote, 'status': 'user_stated', 'evidence_ids': [ref]})
            self.assertIs(recorded_user_basis(original, evidence, ['上周的资料。' + SOURCE]), original)
            self.assertIs(recorded_user_basis(original, evidence, []), original)
        self.assertFalse(basis_quote('甲店是90元。', ['假如甲店是90元。']))
        self.assertFalse(basis_quote('甲店是90元。', ['不是甲店是90元。']))
        self.assertFalse(basis_quote('两家都能按时取。', [PREFERENCE]))
        self.assertFalse(basis_quote('甲店是90元。', ['甲店是90元？']))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_synthesis_validates_current_user_words_separately_from_review_verdicts(self, generate):
        team = connections()
        state = make_state(team, [])
        state.update(phase='confirmed', brief={'goal': '比较印刷报价', 'answers': '', 'questions': []})
        old = '上次的商家报价是50元。'
        original = '打印展签。' + QUOTE + PREFERENCE
        context = [{'role': 'user', 'content': old}, {'role': 'user', 'content': original}]
        stages = []

        def generate_stage(*args, **kwargs):
            result = fixture(stages[-1])
            if stages[-1] == 'synthesizer':
                result['basis'] = [{'text': text, 'status': 'user_stated', 'evidence_ids': ['E999']}
                                   for text in (QUOTE, '所以乙店质量更好。', old)]
            return json.dumps(result)

        generate.side_effect = generate_stage
        report = run_decision(context, team, state, lambda stage, *_: stages.append(stage),
                              lambda *_: None, lambda _: None, round_goal=original)
        supplied, inferred, stale = state['summary']['basis']
        self.assertEqual(supplied['status'], 'user_stated')
        self.assertEqual(len(supplied['evidence_ids']), 1)
        ref = supplied['evidence_ids'][0]
        entry = next(e for e in state['evidence'] if e['id'] == ref)
        self.assertEqual((entry['source'], entry['excerpt']), ('U2', QUOTE))
        self.assertIn(f'[用户提供（未经外部核实）] {QUOTE}（依据 {ref}）', report)
        self.assertTrue(any(row['ids'] == [ref] and row['section'] == '主要依据' for row in report_references(state)))
        for invalid in (inferred, stale):
            self.assertEqual((invalid['status'], invalid['evidence_ids']), ('unverified', []))
