"""A new confirmation and a new person have different effects on the total."""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase

from .decision_counts import confirmed_overlap, wants_distinct_count
from .decision_integrity import DecisionCheck
from .decision_team_engine import _call, _count_inputs
from .published_reports import display_report, display_summary
from .run_presentation import _step_sendable_text
from .test_decision_team import connections


SNAPSHOT = ('逐一联系后，已有 13 人确认三个周三都能来，16 人确认三个周日都能来。'
            '其中的 10 人两个班都能来，两个数字里各算了他们一次。其他还在等回复，先不计。')
CHANGE = '刚又有两名之前只确认了周日的人回复，他们周三也确认能来齐三次了，周日的确认照旧。'
REQUEST = '按原先定的规则，给我一小段能直接发给他的话，提到两边各有几人、两边合起来不重复有几人。'
OLD = '周三15人、周日16人，两边合起来不重复21人（15+16−10）。'
GOOD = '周三15人、周日16人，重合12人，合起来不重复共19人。'


class CountTests(SimpleTestCase):
    def test_interjections_and_one_message_give_the_same_result(self):
        check = confirmed_overlap([SNAPSHOT, CHANGE + REQUEST])
        self.assertEqual((check.first, check.a, check.second, check.b), ('周三', 15, '周日', 16))
        self.assertEqual((check.both, check.distinct), (12, 19))
        self.assertEqual(check, confirmed_overlap([SNAPSHOT + '\n' + CHANGE + REQUEST]))
        self.assertEqual(check, confirmed_overlap(['原来的问题', '', '【协作过程中的用户发言】\n' + SNAPSHOT,
                                                   '【协作过程中的用户发言，指定成员】\n' + CHANGE + REQUEST]))

    def test_first_or_second_list_can_grow_without_changing_union(self):
        for origin, other in (('甲组', '乙组'), ('乙组', '甲组')):
            for a, b, shared in ((7, 18, 0), (31, 7, 2), (16, 15, 9)):
                base = f'甲组确认{a}人，乙组确认{b}人，其中重合{shared}人。'
                for delta in (1, (a if origin == '甲组' else b) - shared):
                    note = f'{delta}人原先仅确认{origin}，现在{other}也确认了，{origin}确认仍有效。去重有多少人？'
                    result = confirmed_overlap([base, note])
                    self.assertEqual(result.a, a + (delta if other == '甲组' else 0))
                    self.assertEqual(result.b, b + (delta if other == '乙组' else 0))
                    self.assertEqual((result.both, result.distinct), (shared + delta, a + b - shared))

    def test_unknown_identity_transfer_retraction_extra_or_impossible_counts_abstain(self):
        for changed in (CHANGE.replace('只确认', '确认'), CHANGE.replace('两名', '七名'),
                        CHANGE.replace('两名', '0名'), CHANGE.replace('周三', '周四'),
                        CHANGE.replace('周三', '周日'), CHANGE.replace('照旧', '取消'),
                        CHANGE.replace('周日的确认照旧', '周三的确认照旧'), CHANGE.split('，周日')[0] + '。',
                        CHANGE.replace('齐三次', '一次'), CHANGE.replace('来齐三次', '来'),
                        '假设' + CHANGE, '“' + CHANGE + '”', CHANGE + '更正，以上作废。',
                        CHANGE + '另外还有一名新成员。', CHANGE + '先排除负责人。', '两人新报名。'):
            self.assertIsNone(confirmed_overlap([SNAPSHOT, changed + REQUEST]), changed)
        for prior in ('“' + SNAPSHOT + '”', '> ' + SNAPSHOT, '例如，' + SNAPSHOT, SNAPSHOT + '周一确认4人。',
                      SNAPSHOT.replace('10', '14'), SNAPSHOT.replace('13', '13.5'), SNAPSHOT.replace('10', '9或10'),
                      SNAPSHOT.replace('三都能', '日都能'), SNAPSHOT + '其中有人退出。'):
            self.assertIsNone(confirmed_overlap([prior, CHANGE + REQUEST]), prior)
        self.assertIsNone(confirmed_overlap([SNAPSHOT, CHANGE + REQUEST, '请按更正后的名单去重。']))

    def test_hints_are_scoped_to_people_and_computed_only_from_user_turns(self):
        for msg in ('整理一下图片并去重。', '这份文章提到“去重人数”。', '预约两组，时间不重复。'):
            self.assertFalse(wants_distinct_count([msg]))
        self.assertTrue(wants_distinct_count(['有两份名单，去重后几人？']))
        for role in ('assistant', 'user'):
            packet = {'conversation': [{'role': role, 'content': SNAPSHOT}, {'role': 'user', 'content': CHANGE + REQUEST}]}
            peer, hint, _ = _count_inputs(packet, '核验')
            self.assertNotIn('roster_check', peer)
            self.assertIn('合并人数不变', hint)
            direct, instruction, count = _count_inputs(packet, '回答', direct=True)
            self.assertNotIn('roster_check', packet)
            self.assertNotIn(SNAPSHOT, instruction)
            self.assertEqual('roster_check' in direct, role == 'user')
            self.assertEqual(bool(count), role == 'user')

    def test_history_explanations_and_user_evidence_are_not_current_claims(self):
        check = DecisionCheck([SNAPSHOT, CHANGE + REQUEST], {})
        for text in (GOOD, '原有重合10人，现在重合人数为12人。', '去重21人吗？', '他说“去重21人”。',
                     '不是去重21人。', '若按旧名单会误算为去重21人。', '这句话 \x60重合人数为10人\x60 过期了。'):
            self.assertFalse(check.issue(text), text)
        self.assertIn('19人', check.issue(OLD))
        self.assertTrue(check.draft_issue('两边都确认的有10人。', GOOD))
        self.assertTrue(check.draft_issue('去重后共 21 人。', GOOD))
        self.assertTrue(check.draft_issue('不重复人数为15＋16－10＝21人。', GOOD))
        self.assertFalse(check.draft_issue(GOOD))

    @patch('delivery.decision_team_engine.generate_reply')
    def test_direct_answer_preserves_original_without_publishing_obsolete_draft(self, generate):
        raw = '原有10人中含这2人吗？若包含，去重总人数为21人；若不包含，去重总人数为19人。'
        packet = {'conversation': [{'role': 'user', 'content': SNAPSHOT + '\n' + CHANGE + REQUEST}]}
        for role, key in [('quick_p1', 'reply'), ('clarifier', 'quick_reply')]:
            saved = {}
            generate.return_value = json.dumps({key: raw, 'sendable_text': OLD}, ensure_ascii=False)
            result = _call(role, '直接回答', connections()['proposer'], packet, '', lambda *args: None,
                           lambda stage, output: saved.update(json.loads(output)))
            self.assertEqual(result, saved)
            self.assertEqual(result['original_reply'], raw)
            self.assertIn('19人', result[key])
            self.assertNotIn('21人', result[key])
            self.assertNotIn('sendable_text', result)
            self.assertIn('19人', json.loads(generate.call_args.args[0][0]['content'])['roster_check'])

    def test_correct_recommendation_survives_disagreement_in_draft_and_options(self):
        check = DecisionCheck([SNAPSHOT, CHANGE + REQUEST], {})
        value = {'recommendation': GOOD, 'sendable_text': OLD, 'options': [{'name': '报名', 'tradeoffs': OLD}],
                 'next_steps': ['可原样发送：' + OLD]}
        self.assertTrue(check.prepare_summary(value))
        self.assertEqual(value['recommendation'], GOOD)
        self.assertNotIn('21人', str(value))
        self.assertNotIn('sendable_text', value)
        self.assertFalse(check.prepare_summary(value))

    def test_saved_report_draft_and_inference_are_checked_without_rewriting_the_archive(self):
        basis = [{'text': OLD, 'status': 'inference', 'evidence_ids': ['E3']},
                 {'text': '原先的确认名单重合10人。', 'status': 'unverified', 'evidence_ids': []}]
        original = {'recommendation': OLD, 'next_steps': ['可原样发送：' + OLD], 'basis': basis}
        state = {'summary': original}
        run = SimpleNamespace(task=SimpleNamespace(goal=SNAPSHOT), decision_state=state, source_snapshot=[])
        displayed = display_summary(run, [(CHANGE + REQUEST, '')])
        self.assertEqual(displayed['basis'][1], original['basis'][1])
        report = display_report(f'## 当前建议与条件\n{OLD}\n\n## 下一步\n- 可原样发送：{OLD}'
                                f'\n\n## 主要依据\n- [模型推断] {OLD}（依据 E3）', original, displayed)
        self.assertIn('19人', report)
        self.assertNotIn('21人', report)
        self.assertNotIn('依据 E3', report)
        self.assertIn('21人', original['basis'][0]['text'])
        self.assertEqual(original['recommendation'], OLD)
        draft = _step_sendable_text(SimpleNamespace(role='synthesizer'), {'sendable_text': OLD}, None, SNAPSHOT,
                                    [({'order': 6, 'id': 'test'}, CHANGE + REQUEST)], 9, state)
        self.assertEqual(draft, '')
