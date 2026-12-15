from django.test import SimpleTestCase

from .decision_arithmetic import checked_numeric_reply, simple_calculation


class DirectArithmeticTests(SimpleTestCase):
    def test_unambiguous_terminating_unit_conversion_only(self):
        for request, result, unit in (
            ('请问 ２．５ 小时等于几分钟？', '150', '分钟'), ('90分钟是几小时？', '1.5', '小时'),
            ('３ 公里等于多少米', '3000', '米'), ('0.003千克合多少克', '3', '克'),
            ('2厘米换算成多少公里', '0.00002', '公里'), ('0.00小时是多少秒钟', '0', '秒钟'),
        ):
            calculation = simple_calculation(request)
            self.assertEqual((calculation['result'], calculation['unit']), (result, unit), request)
            self.assertEqual(checked_numeric_reply(result + unit, calculation), result + unit)
            self.assertIn(result + unit, checked_numeric_reply('结果是 123 ' + unit, calculation))
        for question in ('1分钟等于几小时', '1小时是几克', '1公里是几米，解释一下', '1千米+300米等于多少米',
                         '1 2小时几分钟', '1e6分钟几秒', '翻译“90分钟是几小时”', '18元是多少克',
                         '3平方米是多少厘米', '3公里:1米', '2.5小时有多少分钟的休息时间？'):
            self.assertIsNone(simple_calculation(question), question)
        check = simple_calculation('90分钟是几小时？')
        for answer in ('1.50小时', '1小时30分钟', '90分钟', '1', '约 1 小时', '不是 2 小时。', '60分钟=1小时',
                       '折合 2 小时是错误的。', '2 小时或 3 小时', '1.5h', '0.1+1=1.1小时'):
            self.assertEqual(checked_numeric_reply(answer, check), answer)
        self.assertIn('90分钟 = 1.5小时', checked_numeric_reply('９０ 分钟 ＝ １５ 小时。', check))

    def test_arithmetic_uses_exact_bounded_decimal_math(self):
        for question, expected in [
            ('1024÷8＝？', '128'), ('0.1+0.2', '0.3'), ('请帮我计算：-2 × (5 - 3)', '-4'),
            ('请问 60 除以 5 是多少？', '12'), ('３乘以７等于几？', '21'), ('３０ 减去 ８', '22'),
            ('请计算一下：（２．５ 加上 １．５）乘 ５', '20'), ('求 60／5 = 多少？', '12'),
            ('（8÷2）×（2＋3）是多少？', '20'), ('3 × 4 - 8 / 2 =', '8'), ('2×-0', '0'),
        ]:
            self.assertEqual(simple_calculation(question)['result'], expected, question)

    def test_no_claim_for_ambiguous_input_inexact_division_or_unrelated_instructions(self):
        for question in [
            '1/3=?', '1/0', '100/3*3=', '6**2', '0.1e6+2', '1 2+3', '1+2=4?', '这道题为什么 1+2=4？',
            '3除9', '请问 10/2？', '1除以3', '2²+3', '①＋②', '2⁺³', '三乘二', '两份单价加起来等于几？',
            '翻译“1+2=？”', '2026-12-14', '12/5', '13-15', '2026/1/8', '10+10%', '10+10元',
            '1+2\n请解释', '2+2 & 4', 'len([2])+1', '9' * 5000 + '*2', None,
        ]:
            self.assertIsNone(simple_calculation(question), str(question)[:60])

    def test_preserves_correct_answers_and_does_not_overwrite_nonliteral_answers(self):
        check = simple_calculation('3 × 1.5 =')
        for text in ['4.50', '3×1.5=4.5', '答案是 4.5。', '约为 5。', '“3×1.5=4”不对。',
                     '3×2=6', '4.50 元', '错的是 3。应为 4.5。', '不是 45。', '为 45 吗？', '是 4.5。', None]:
            self.assertEqual(checked_numeric_reply(text, check), text)
        for text in ['45', '是 45。', '为45', '结果为 45', '3 × 1.5 ＝ 45。', '３ 乘以 １．５ ＝ ４５。']:
            self.assertIn('3×1.5 = 4.5', checked_numeric_reply(text, check))


class ProseArithmeticTests(SimpleTestCase):
    def test_expression_inside_an_answer_and_elapsed_time(self):
        from .decision_arithmetic import prose_calculation_warning
        for text, expected in [
            ('合计为 12.5×8=90元，分两次付。', '100元'),
            ('总计（2.5+0.5）×5＝12件。', '15件'),
            ('分给两组，18÷2=10人。', '9人'),
            ('共 ２３ × ３ ＝ ７８ 元。','69元'),
            ('合计 2 × (8 + 6) = 27', '28'),
            ('从13:00到14:00共30分钟。','60 分钟'),
        ]:
            self.assertIn(expected, prose_calculation_warning(text), text)

    def test_ambiguous_and_quoted_material_is_untouched(self):
        from .decision_arithmetic import prose_calculation_warning
        for text in (
            '1,000+2=4元', '10+5=14,500元', '约为 10+5=14元', '1/3 = 0.33',
            '1+2=1+2元', '20×30%=4元','18÷2=10人/组', '按100×6=500元/m²报价。',
            'a*3+4=12元。','2^3+4=12元。','10+5=10万','2026-12-13=3元',
            '如果你看到“18÷2=10人”，请先检查。','\x6010+1=12人\x60','反例：10+1=12人。',
            '4+4=9人不对。','2×3=5人，是这样吗？','> 10+1=12人','\x60\x60\x60txt\n10+1=12人\n\x60\x60\x60',
            '含税 100.5×2 = 201.00 元。','13:00至次日14:00共90分钟。','从13:00到14:00扣除30分钟休息。',
            '9'*4400 + '+4=8元','1+'*1800+'1=5元',None):
            self.assertFalse(prose_calculation_warning(text), str(text)[:40])

    def test_only_one_explicit_address_can_prefix_a_local_calculation(self):
        from .member_address import addressed_body
        for question in ('＠千问，12.5×8', '请问 @Kimi：12.5×8', '@DeepSeek 12.5×8'):
            self.assertEqual(simple_calculation(addressed_body(question))['result'],'100')
        for text in ('@Kimi @千问 5+5', 'Kimi.ai 5+5', '“@Kimi 5+5”', '请翻译 @Kimi 5+5'):
            self.assertEqual(addressed_body(text),text)
