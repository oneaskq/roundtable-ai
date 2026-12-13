import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_questions import unique_open_questions
from .decision_review import review_contact_inference
from .decision_team_engine import _call, _finding, _summarize_claim_reviews, guard_public_wording


class ReviewScopeTests(SimpleTestCase):
    def finding(self, sentence, bridge, alternate=None):
        ref = {'id': 'E1', 'excerpt': sentence, 'source': 'U1', 'scope': '冷却', 'type': 'user',
               'source_sha256': 'source', 'key': 'example'}
        sources = {'U1': {'content': sentence, 'sha256': 'source'}}
        claim = {'id': 'P1C1', 'author': 'p1', 'text': '温度可用于判断冷却时间',
                 'evidence_ids': ['E1'], 'metric_link': {'measured': '温度', 'concluded': '冷却时间'}}
        review = {'verdict': 'supported', 'evidence': ['E1'], 'categories': ['reasoning'],
                  'reason': '两者相关', 'impact': '排期', 'bridge_quote': bridge, 'metric_link': alternate}
        return _finding(review, 'p2', claim, {'evidence': [ref]}, sources, 1)

    def test_causal_explanation_that_switches_metrics_keeps_original_and_flags_discrepancy(self):
        question = '换了招牌，客流就涨了 30%。怎么验证？'
        text = '没有同期对照，所以涨价既可能是招牌的作用，也可能是天气影响。先比较类似门店。'
        data = {'analyses': [], 'conversation': [{'role': 'user', 'content': question}]}
        summary = {'recommendation': text}
        self.assertTrue(guard_public_wording(summary, data))
        self.assertIn('百分比描述的是客流', summary['recommendation'])
        self.assertIn('价格变化缺少原始数据', summary['recommendation'])
        self.assertTrue(summary['recommendation'].endswith(text))
        self.assertFalse(guard_public_wording(summary, data))
        for replacement in ('客流增长', '如果涨价', '可能涨价'):
            self.assertFalse(guard_public_wording({'recommendation': text.replace('涨价', replacement)}, data))
        for extra in ({'sources': [{'content': '门店已涨价。'}]}, {'answer_for_review': {'origin': 'pasted'}},
                      {'conversation': [{'role': 'user', 'content': question + '利润增长 25%。'}]}):
            self.assertFalse(guard_public_wording({'recommendation': text}, {**data, **extra}))
        other = {'recommendation': '利润上涨主要是因为新首页。'}
        self.assertTrue(guard_public_wording(other, {'analyses': [], 'conversation': [
            {'role': 'user', 'content': '访问量增长了30%，能说明什么？'}]}))
        self.assertIn('利润变化缺少原始数据', other['recommendation'])

    def test_support_requires_a_cited_bridge_for_the_original_claim(self):
        supported = '材料温度越高，冷却时间越长。'
        self.assertEqual(self.finding(supported, supported)['verdict'], 'supported')
        for evidence, quote in [('温度高。', supported), ('温度高。冷却时间长。', '温度高。冷却时间长。'),
                                ('温度不能决定冷却时间。', '温度不能决定冷却时间。'),
                                ('没有证据表明温度决定冷却时间。', '温度决定冷却时间')]:
            with self.subTest(evidence=evidence):
                finding = self.finding(evidence, quote, {'measured': '原料', 'concluded': '温度'})
                self.assertEqual(finding['verdict'], 'unverified')
                self.assertEqual(finding['unproven_metric_link']['concluded'], '冷却时间')
                summary = {'recommendation': '温度决定冷却时间。请先询问厂家。'}
                self.assertTrue(guard_public_wording(summary, {'reviews': [finding]}))
                self.assertNotIn('温度决定冷却时间', summary['recommendation'])
                self.assertIn('先询问厂家', summary['recommendation'])

    def test_transfer_introduced_only_in_response_or_summary_is_checked_before_publication(self):
        question = '两家均可在线发消息。'
        bad = '若只能先发一家，可先发 B，仅因步行 15 分钟、沟通成本低，这不代表 B 更合适。'
        report = '同一天分别向两家问到岗安排。B 的交通便利只是联系成本，不代表更合适。'
        for stage, field, text in [('response_p1', 'stance_reason', bad), ('synthesizer', 'recommendation', report)]:
            after = Mock()
            with self.subTest(stage=stage), patch('delivery.decision_team_engine.generate_reply',
                                                  return_value=json.dumps({field: text})):
                value = _call(stage, '分析', Mock(), {'conversation': [{'role': 'user', 'content': question}]},
                              '核对范围', Mock(), after)
                self.assertIn('用户已说明可以在线联系', value[field])
                self.assertNotIn('联系是否必须到场', value[field])
                self.assertNotIn('可先发 B', value[field])
                self.assertEqual(json.loads(after.call_args.args[1])[field], value[field])
                if stage == 'synthesizer':
                    self.assertIn('问到岗安排', value[field])

    def test_distinct_metrics_conditions_corrections_and_onsite_contact_survive(self):
        for text in ('B 离家近，去现场面试更方便。', 'A 通勤短，B 有专人接电话所以沟通成本低。',
                     '通勤时间并不能推出联系成本较低。', '若必须到现场咨询，交通便利意味着联系成本较低。',
                     '把通勤时间当成沟通成本是错误的。'):
            self.assertEqual(review_contact_inference(text), text)
        tied = '交通便利意味着联系成本较低。'
        self.assertEqual(review_contact_inference(tied, ['两家都要求到现场递交材料。']), tied)
        self.assertNotEqual(review_contact_inference(tied, ['两家都要求到现场面试。']), tied)
        draft = {'sendable_text': tied}
        self.assertTrue(guard_public_wording(draft, {'conversation': []}))
        self.assertNotIn('sendable_text', draft)

    def test_unreviewed_price_and_arithmetic_are_not_pending_questions(self):
        def claim(ident, text):
            return {'id': ident, 'text': text, 'proposal': '书屋', 'metric': '价格'}
        claims = {'P1C1': claim('P1C1', '两家租金分别为 160 和 240 元。'),
                  'P2C1': claim('P2C1', '价格优先时，桥东便宜 80 元。')}
        findings = [{'id': 'R1', 'claim_id': 'P2C1', 'verdict': 'unverified', 'evidence_ids': [],
                     'open_question': '价格是否含清洁费？'}]
        open_claims = []
        _summarize_claim_reviews(claims, findings, open_claims)
        self.assertEqual(open_claims, [(['P2C1'], '待核实主张：价格是否含清洁费？')])
        self.assertEqual(unique_open_questions([open_claims[0][1], '价格是否含清洁费']),
                         ['待核实主张：价格是否含清洁费？'])

    def test_an_unknown_in_a_reason_is_not_automatically_a_new_question(self):
        for extra, reason in [({'open_question': ''}, '还需确认这点是否有关。'),
                              ({}, '不能根据未知需求决定要不要年租。仍需考虑低成本试办。')]:
            claim = {'id': 'P1C1', 'text': '需求未知时先试用。能否年租取决于实际参与人数。',
                     'proposal': '试办', 'metric': '需求'}
            finding = {'id': 'R1', 'claim_id': 'P1C1', 'verdict': 'unverified',
                       'reason': reason, 'evidence_ids': [], **extra}
            questions = []
            _summarize_claim_reviews({'P1C1': claim}, [finding], questions)
            self.assertEqual(questions, [])
            self.assertEqual(claim['verification_status'], 'unverified')
