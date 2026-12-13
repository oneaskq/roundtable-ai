"""The last step can disagree with all reviewers. Test the actual published surfaces."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_integrity import DecisionCheck, survey_limit
from .decision_team_engine import make_state, run_decision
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
