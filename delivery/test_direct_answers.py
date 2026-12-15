import json

from django.test import SimpleTestCase

from .decision_team_engine import _validate_reply
from .json_parsing import normalize_direct_envelope
from .provider import ProviderError

from .direct_answers import length_advice, text_transformation


class DirectTaskTests(SimpleTestCase):
    def test_text_change_or_recommendation(self):
        for question in (
            '翻译：选甲。更正，选乙。', '帮我润色“预算有错误，核查价格”。',
            '原样复制：“检查这个结论”。', '将原句改用简体中文，数字不用更正。',
            'Please translate “Check which item is cheaper” into French.',
            '把“选甲，价格 100 元”改成更正式的语气。',
            '请翻译：“换个模型，再核对原始数据”。', '把这句译成中文：How should I verify risk?'
        ):
            self.assertTrue(text_transformation(question), question)
        for question in (
            '别再润色，请核对报价。', '不要翻译，请检查价格。', '预算改成 200 元，买哪家？',
            '翻译并核对报价：“选甲”。', '比较两个翻译的优缺点。', '我改用方案乙，能省多少？',
            'A翻译公司和B翻译公司的报价，谁更便宜？', '稿件翻译报价太高，有什么办法？',
            '翻译机构哪家好？', '改成英文，按照原来的想法对比两份方案。',
            '跳过“把价格翻译成英文”，选哪一个？', '翻译：甲比乙便宜，然后验证数字是否正确。',
            '把这句译成中文：How should I verify risk，再核对原始数据',
            '翻译这段话：“@Kimi，帮我比较A和B”，但需要查证来源',
            '翻译这段话：“@Kimi，帮我比较A和B”，并给出三个模型可能都忽略的前提'
        ):
            self.assertFalse(text_transformation(question), question)

    def test_length_hints_do_not_use_quoted_instructions(self):
        self.assertIn('分成3项时每项平均约50个汉字', length_advice('写三条建议，总计120到180个汉字。'))
        self.assertEqual(length_advice('翻译“给我三条建议，总计120到180个汉字”。'), '')
        self.assertEqual(length_advice('什么是引力？'), '')


class DirectEnvelopeTests(SimpleTestCase):
    def test_complete_only_and_preserve_literal_characters(self):
        answer = '第一行\r\n第二行\t"标题"\\路径，😀。'
        raw = '{"reply":"第一行\r\n第二行\t\\"标题\\"\\\\路径，😀。","source_quotes":[{"source":"S1","quote":"原文\n第一行"}], \n}'
        parsed = json.loads(normalize_direct_envelope(raw))
        self.assertEqual(parsed['reply'], answer)
        self.assertEqual(parsed['source_quotes'][0]['quote'], '原文\n第一行')
        fenced = '\x60\x60\x60JSON {"reply":{"a":1.2300}} \x60\x60\x60'
        value, _ = _validate_reply('quick_p1', '成员', fenced, {'member':'甲', 'output_rules':{'json_only':True}})
        self.assertEqual(value['reply'], '{"a":1.2300}')

    def test_never_guess_the_missing_value_or_overwrite_other_fields(self):
        for raw in (
            '{"reply":"不完整\n"} 后附说明', '{"reply":"内容', '{"reply":"没有结束}', '{"reply":"错误\\x"}',
            '{"reply":"内容",,}', '{"reply":"甲","reply":"乙",}', '{"reply":"甲","reply":"甲",}',
            '{"reply":"甲","source_quotes":[{"source":"S1","source":"S2"}],}',
            '{"reply":"甲","source_quotes":[{"source":"S1",}]}', '{"reply":"甲","ignored":1,}',
            '{"reply":"甲\x00乙"}', '{"reply":"甲","source_quotes":[NaN]}', '{"reply":"\\udc00"}',
            '{"reply":"甲","source_quotes":[1e400]}', '{"answer":"甲",}', '答复\n{"reply":"甲"}',
        ):
            with self.subTest(raw=repr(raw)), self.assertRaises(ProviderError):
                _validate_reply('quick_p1', '成员', raw, {'member':'甲'})

    def test_repair_is_local_to_explicit_single_replies_and_still_checks_action_claims(self):
        for stage, packet in [('quick_p1',{}), ('analysis_p2',{'member':'乙'}), ('clarifier',{'member':'丙'})]:
            with self.subTest(stage=stage), self.assertRaises(ProviderError):
                _validate_reply(stage, '成员', '{"reply":"甲\n乙",}', packet)
        with self.assertRaisesRegex(ProviderError, '执行了本轮不可用'):
            _validate_reply('quick_p1', '成员', '{"reply":"说明\n我已部署到测试环境。",}', {'member':'甲'})
