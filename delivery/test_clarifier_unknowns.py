import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_team_engine import prepare_brief
from .provider import ProviderError


# Public clarifier output saved in the 2026-12-02 quote comparison.
# Keep a copy in the test so CI does not depend on local experiment outputs.
QUOTE_REPLY = (
    '{"mode": "discussion", "quick_reply": "", '
    '"goal": "比较A和B两份报价的总价、与预算差额及两者差额，推荐合规方案并引用决定总价的短句。", '
    '"metrics": "各方案实际含税总价、与11000元硬上限的差额、两方案总价差额、是否违反硬约束。", '
    '"constraints": "一次性含税总支出硬上限为11000元；只根据两份报价附件比较；不联网查询；必须引用决定总价的短句。", '
    '"preferences": "推荐不违反硬约束的方案。", '
    '"assumptions": "A方案总价为服务包报价与首次实施费之和；B方案总价即为项目一口价。", '
    '"unknowns": [], "questions": [], "assignments": [{"member": "p1", "angle": "evidence", '
    '"focus": "计算A和B的实际含税总价、预算差额及两者差额"}, {"member": "p2", "angle": "criteria", '
    '"focus": "评估方案是否违反11000元硬上限并给出推荐及引用短句"}]}')


class ClarifierUnknownsTests(SimpleTestCase):
    def replay(self, reply):
        state = {'participants': [{'id': 'p1'}, {'id': 'p2'}], 'round_sources_only': True}
        context = [{'role': 'user', 'content': '只根据两份报价附件比较A和B，不要上网查。'}]
        with patch('delivery.decision_team_engine.generate_reply', return_value=reply) as provider:
            after = Mock()
            draft = prepare_brief(context, {'synthesizer': object()}, state, Mock(), after)
            provider.assert_called_once()
            after.assert_called_once_with('clarifier', reply)
        return draft

    def test_recorded_quote_reply_keeps_brief_text_and_no_open_questions(self):
        draft = self.replay(QUOTE_REPLY)
        saved = json.loads(QUOTE_REPLY)
        for key in ('mode', 'goal', 'metrics', 'constraints', 'preferences', 'assumptions', 'questions'):
            self.assertEqual(draft[key], saved[key])
        self.assertEqual(draft['unknowns'], '')

    def test_real_open_question_is_preserved(self):
        question = '是否需要另付费用？'
        draft = self.replay(json.dumps({**json.loads(QUOTE_REPLY), 'questions': [question]}))
        self.assertEqual((draft['questions'], draft['unknowns']), ([question], question))

    def test_listed_criteria_keep_every_line_without_another_model_request(self):
        value = {**json.loads(QUOTE_REPLY), 'metrics': ['新听众听懂程度', '内容完整度'],
                 'constraints': ['没有实验数据', '只有两位听众提到时长']}
        draft = self.replay(json.dumps(value, ensure_ascii=False))
        self.assertEqual(draft['metrics'], '新听众听懂程度\n内容完整度')
        self.assertEqual(draft['constraints'], '没有实验数据\n只有两位听众提到时长')

    def test_malformed_and_oversized_bullet_lists_remain_invalid(self):
        for key in ('metrics', 'constraints'):
            for lines in ([], [''], ['有效', None], [{}], [['嵌套']], [True], [1], ['字'] * 13, ['字' * 1000] * 2):
                with self.subTest(key=key, size=len(lines)), self.assertRaisesRegex(ProviderError, key):
                    self.replay(json.dumps({**json.loads(QUOTE_REPLY), key: lines}, ensure_ascii=False))

    def test_other_invalid_unknowns_and_array_fields_are_still_rejected(self):
        for key, value in [('unknowns', x) for x in (None, False, 0, {}, ['尚不确定'], '字' * 2001)] + [
                ('constraints', []), ('goal', []), ('questions', '')]:
            with self.subTest(key=key, value=value):
                reply = json.dumps({**json.loads(QUOTE_REPLY), key: value}, ensure_ascii=False)
                with self.assertRaises(ProviderError):
                    self.replay(reply)

    def test_quick_to_discussion_fallback_does_not_mask_invalid_unknowns(self):
        for value in (None, False, 0, {}):
            with self.subTest(value=value):
                reply = json.dumps({'mode': 'quick', 'quick_reply': '好的', 'unknowns': value})
                with self.assertRaisesRegex(ProviderError, 'unknowns'):
                    self.replay(reply)
