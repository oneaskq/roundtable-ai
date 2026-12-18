"""Selected source text is evidence only for a literal quotation."""
from django.test import SimpleTestCase

from .direct_sources import direct_references, requests_passage


class DirectSourcesTests(SimpleTestCase):
    def setUp(self):
        self.source = {'name': '说明书', 'reference': 'S1', 'content': '第一行\n不支持当天退票，价格 120 元。\n仅工作日。'}

    def check(self, *quotes, reply='见 [S1]。'):
        return direct_references({'source_quotes': list(quotes), 'reply': reply}, [self.source])

    def test_uses_real_name_position_and_surrounding_conditions_once(self):
        record = {'source':'S1', 'quote':'支持当天退票', 'name':'伪造的来源', 'line':42, 'url':'https://test.invalid/'}
        result = self.check(record, record)
        self.assertIn('否定或限制词', result['warning'])
        row, = result['quotes']
        self.assertEqual((row['name'], row['line'], row['excerpt']), ('说明书', 2, '支持当天退票'))
        self.assertEqual(row['prefix'] + row['excerpt'] + row['suffix'], self.source['content'])
        self.assertNotIn('url', row)

    def test_slide_location_comes_only_from_an_unambiguous_presentation_match(self):
        self.source.update(content='【第 1 页】\n样本情况\n\n【第 2 页】\n样本情况\n问卷共 80 份。')
        quote = {'source':'S1', 'quote':'问卷共 80 份', 'slide':57}
        self.assertNotIn('slide', self.check(quote)['quotes'][0])
        self.source['presentation'] = {'slide_count': 2}
        self.assertEqual(self.check(quote)['quotes'][0]['slide'], 2)
        for ambiguous in ('样本情况', '样本情况\n\n【第 2 页】', '【第 1 页】'):
            with self.subTest(ambiguous=ambiguous):
                result = self.check({**quote, 'quote':ambiguous})
                self.assertNotIn('slide', result['quotes'][0])

    def test_explicit_requests_and_absence_are_not_conflated(self):
        for text in ('请引用原文。', '请指出文件中的原句。', '说明书的说法来自哪一行？', '资料怎么写的？',
                     '列出两条原文', '用中文回答，标注出处。', 'Please cite the source.', 'Quote the exact text.'):
            self.assertTrue(requests_passage(text), text)
        for text in ('不需要引用原文。', '不用附出处。', '复制“附上出处”这几个字。', '解释一下这些数据。',
                     '不用引用原文，别列出来源。', 'Do not cite the source.'):
            self.assertFalse(requests_passage(text), text)
        for body in ('工作日票价为120元。', '资料没有说明，所以定价为120元。', '这里可以免费退票。'):
            result = direct_references({'reply':body}, [self.source], needs_quote=True)
            self.assertIn('没有可定位的原文', result['warning'])
        for body in ('所选资料未提及儿童价格。', '我没有找到退费例外。', '文档中没有说明周末价格。',
                     'The text does not state a price.'):
            self.assertEqual(direct_references({'reply':body}, [self.source], needs_quote=True), {}, body)

    def test_bind_only_adjacent_literal_passages_without_source_metadata(self):
        for body in ('原文为“不支持当天退票”[S1]。', '「不支持当天退票」。 【S1】', '"不支持当天退票" [s1]'):
            item = self.check(reply=body)
            self.assertEqual(item['quotes'][0]['line'], 2)
            self.assertNotIn('warning', item)
        for body in ('“不支持当天退票” 资料 [S1]', '“可免费退票”[S1]', '“价格 12”[S1]', '“不支持当天退票”[S2]'):
            self.assertNotIn('quotes', self.check(reply=body))
            self.assertIn('warning', self.check(reply=body))
        self.assertIn('否定', self.check(reply='“支持当天退票”[S1]')['warning'])
        self.assertIn('warning', self.check({'source':'S1','quote':'价格 120 元'}, reply='“价格 12 元”[S1]'))
        for body in ('{"ref":"[S9]"}', '照抄“可免费退票”[S1]'):
            self.assertEqual(direct_references({'reply':body}, [self.source], literal=True), {})

    def test_no_truncated_number_mismatched_source_or_model_only_attribution(self):
        for fragment in ('20 元', '价格 12', '价格 12.0', '价格 1200 元', '特价票', '', '  ', None, [1]):
            result = self.check({'source':'S1', 'quote':fragment})
            self.assertNotIn('quotes', result)
            self.assertIn('warning', result)
        self.source['content'] = '套餐 120.50 元，限 1,000 人。'
        for fragment in ('套餐 120', '50 元', '限 1', '000 人'):
            self.assertNotIn('quotes', self.check({'source':'S1', 'quote':fragment}))
        self.assertIn('warning', self.check({'source':'S2', 'quote':'1,000 人'}))
        self.assertIn('warning', self.check())
        self.assertEqual(self.check(reply='收到。'), {})

    def test_keeps_signs_percentage_marks_and_times_in_their_original_context(self):
        self.source['content'] = '变化 −30%，入场 14:30，结算 -200 元。最多 25 人。'
        for fragment in ('30%', '变化 −30', '入场 14', '30，结算', '200 元'):
            self.assertNotIn('quotes', self.check({'source':'S1', 'quote':fragment}), fragment)
        for valid in ('−30%', '14:30', '-200 元', '最多 25 人'):
            self.assertNotIn('warning', self.check({'source':'S1', 'quote':valid}), valid)
        self.assertIn('否定或限制词', self.check({'source':'S1', 'quote':'25 人'})['warning'])
        self.source['content'] = '价格 120，20 元是单项税费。'
        self.assertNotIn('warning', self.check({'source':'S1', 'quote':'20 元是单项税费'}))

    def test_keeps_the_correct_match_alongside_a_partial_mismatch_and_an_extraction_note(self):
        self.source['extraction_note'] = '部分页面未识别'
        valid = {'source': 'S1', 'quote':'120 元'}
        for mismatch in ('[S2]', '【S27】', '[s0]'):
            result = self.check(valid, reply='[S1] 与 ' + mismatch)
            self.assertIn('warning', result)
            self.assertEqual(result['quotes'][0]['extraction_note'], '部分页面未识别')
        self.assertIn('warning', self.check(valid, {'source':'S1', 'quote':'伪造原文'}))


class GroupQuotationTests(SimpleTestCase):
    def review(self, source_text, quote, *, refuted=None):
        from .decision_evidence import _finding
        source = {'kind': 'file', 'name': '通告', 'content': source_text, 'sha256': 'b' * 64}
        claim = {'id':'P1C1', 'author':'p1', 'text':'不允许免费退票，原价1200元。', 'evidence_ids': []}
        finding = {'categories':['fact'], 'verdict':'supported', 'reason':'核对价格和退款规则。',
                   'impact':'费用', 'evidence':[{'source':'S1', 'quote':quote, 'scope':'本周价格'}]}
        if refuted:
            finding.update(verdict='refuted', refuted_quote=refuted)
        return _finding(finding, 'p2', claim, {'evidence': []}, {'S1':source}, 1)

    def test_no_clipped_number_or_lost_negation_can_back_a_group_verdict(self):
        for material, fragment in [('每晚 1290 元。', '290 元'), ('差额 21.52 元。', '差额 21'),
                                   ('不允许免费退票。', '允许免费退票'), ('We do not accept changes.', 'accept changes'),
                                   ('最多接待人数不超过 18 人。', '18 人'), ('下降 -15%。', '15%'),
                                   ('Up to 50 tickets.', '50 tickets'), ('Non-refundable.', 'refundable'),
                                   ('14：30 开始。', '30 开始'), ('价格是 1,280 元。', '280 元')]:
            with self.subTest(fragment=fragment):
                finding = self.review(material, fragment)
                self.assertEqual(finding['verdict'], 'unverified')
                self.assertFalse(finding['evidence_ids'])
                self.assertEqual(self.review(material, material)['verdict'], 'supported')
        self.assertEqual(self.review('原价120元，现价20元。', '20元')['verdict'], 'supported')
        self.assertEqual(self.review('甲不接受预约。乙接受预约。', '接受预约')['verdict'], 'supported')

    def test_refutation_must_quote_the_actual_claim_without_cutting_off_a_digit(self):
        for fragment in ['200元。', '允许免费退票']:
            finding = self.review('本月价格 650 元。', '本月价格 650 元。', refuted=fragment)
            self.assertEqual(finding['verdict'], 'unverified')
            self.assertNotIn('refuted_quote', finding)
        self.assertEqual(self.review('本月价格 650 元。', '本月价格 650 元。', refuted='原价1200元')['verdict'], 'refuted')

    def test_old_clipped_excerpt_cannot_be_reused_as_current_evidence(self):
        from .decision_evidence import _evidence
        old = {'id':'E1', 'type':'file', 'source':'S1', 'source_sha256':'b' * 64,
               'excerpt':'20元', 'scope':'价格'}
        sources = {'S1': {'sha256':'b' * 64, 'content':'120元'}}
        self.assertEqual(_evidence(['E1'], {'evidence':[old]}, sources, related_ids=['E1']), [])
