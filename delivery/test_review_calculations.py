from django.test import SimpleTestCase

from .review_calculations import review_calculation_line, review_calculations


class ReviewArithmeticTests(SimpleTestCase):
    def test_rate_product_is_a_conditional_comparison_not_a_source(self):
        for text, result, delta in [
            ('☀️ 产品说明。\n每月100元，6个月只要500元。', '600', '100'),
            ('每小时收费 12.50 元，租 3 个小时合计 30 元。', '37.5', '7.5'),
            ('每人 0.10 元，共3人总计0.31元。', '0.3', '0.01'),
            ('每张票价是9元，买20张总共需要200元。', '180', '20'),
        ]:
            row, = review_calculations(text)
            self.assertEqual(row['calculated'], result, text)
            self.assertEqual(row['difference'], delta, text)
            self.assertTrue(text[row['start']:row['end']].startswith('每'))
            self.assertIn('单价不变',review_calculation_line(row))
            self.assertIn('计价条件',review_calculation_line(row))
            self.assertNotIn('错误',review_calculation_line(row))

    def test_do_not_infer_full_price_or_override_a_correction(self):
        sample = '每月100元，6个月只要500元'
        for text in [sample.replace('500','600'),sample.replace('6个月','6天'),sample+'吗？',
                     sample+'？', sample+'起。', '有首月免费。'+sample, sample+'，有优惠。',
                     '“'+sample+'”', '> '+sample, '\x60\x60\x60\n'+sample+'\n\x60\x60\x60',
                     '假设他说的'+sample+'是错误的。', sample+'。更正为600元。', '不是'+sample+'。',
                     '每月100元，6个月要付500美元。', '每周100元，1.5周总计500元。',
                     '每小时120元，6小时总价500元（满减）。', sample + '。'+'字'*24000, {}, None]:
            self.assertEqual(review_calculations(text),[],text[:50] if isinstance(text,str) else None)

    def test_duplicate_or_many_examples_are_bounded(self):
        rows=review_calculations('每周90元，2周合计160元。'*12+'每月10元，2个月共10元。每晚90元，3晚共180元。')
        self.assertEqual([r['calculated'] for r in rows],['180','20'])
