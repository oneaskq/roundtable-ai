import json

from django.test import SimpleTestCase

from .direct_format import inspect_output, literal_json_reply, output_rules


class DirectFormatTests(SimpleTestCase):
    def test_only_count_simple_lists_and_explicit_restrictions(self):
        rules = output_rules('请列出三条建议，每条单独一行。')
        self.assertEqual(rules, {'items':3})
        for reply in ('1. 甲\n2. 乙', '- 甲\n- 乙', '1、甲\n2、乙'):
            result = inspect_output(reply, rules)
            self.assertIn('2 个列表项', result['issues'][0])
            self.assertEqual(output_rules('@Kimi 请按上次要求重写。' + result['request']), rules)
        for reply in ('1. 甲\n2. 乙\n3. 丙', '1. 甲\n   - 子项\n2. 乙',
                      'A、甲，B、乙', '1.25元\n2.13元', '1. 甲\n3. 乙', '说明\n- 甲\n- 乙'):
            self.assertEqual(inspect_output(reply, rules), {}, reply)
        for request in ('比较三条建议', '请至少给三条建议', '请写三条建议，每条 30 字以内',
                        '前三条是否成立？', '翻译“只输出 JSON”', '把“给我三条建议”翻成中文',
                        '请写三条，另列两条', '不要只输出 JSON，请解释字段', '只输出 JSON 文件。'):
            self.assertEqual(output_rules(request), {}, request)

    def test_conservative_length_and_combined_range(self):
        rules = output_rules('写一句问候，不超过 5 字。')
        self.assertEqual(rules, {'max_hanzi':5})
        self.assertEqual(inspect_output('早安，Amy。😊', rules), {})
        result = inspect_output('你好𠀀今天愉快！', rules)
        self.assertIn('7 个', result['issues'][0])
        self.assertEqual(output_rules(result['request']), rules)
        both = output_rules('请写三条理由，合计120至150个汉字')
        self.assertEqual(both, {'items':3,'hanzi':[120,150]})
        self.assertEqual(len(inspect_output('1. 甲\n2. 乙', both)['issues']), 2)
        self.assertEqual(inspect_output('\n'.join('- ' + c * 42 for c in '甲乙丙'), both), {})

    def test_json_is_only_unwrapped_when_exact_without_loss_of_precision(self):
        rules = output_rules('请只输出 JSON。')
        self.assertEqual(rules, {'json_only':True})
        self.assertEqual(output_rules('Return only valid JSON.'), rules)
        exact = '{"price":0.12345678901234567890123456789,"text":"<b>原文</b>"}'
        fenced = {'reply':'\x60\x60\x60json\n' + exact + '\n\x60\x60\x60'}
        self.assertTrue(literal_json_reply(fenced, json.dumps(fenced)))
        self.assertEqual(fenced, {'reply':exact})
        nested = {'reply':json.loads(exact)}
        self.assertTrue(literal_json_reply(nested, '{"reply": ' + exact + '}'))
        self.assertEqual(nested['reply'], exact)
        self.assertEqual(inspect_output(exact, rules), {'type':'json'})
        for raw in ('{"id":"one","id":"two"}', '[NaN]', 'not JSON', '{"malformed":1,}', '供参考：' + exact):
            reply = {'reply':raw}
            self.assertFalse(literal_json_reply(reply, json.dumps(reply)))
            result = inspect_output(raw, rules)
            self.assertIn('issues', result)
            self.assertNotIn(raw, str(result))
            self.assertEqual(output_rules(result['request']), rules)
