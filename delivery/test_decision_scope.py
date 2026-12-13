import json
from unittest.mock import Mock, patch

from django.test import SimpleTestCase

from .decision_questions import unique_open_questions
from .decision_report import report_references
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

    def test_acknowledging_an_evidence_limit_does_not_create_a_causal_question(self):
        state = {'evidence': [], 'participants': [{'id': 'p1', 'label': '甲'}, {'id':'p2', 'label': '乙'}]}
        sources = {'U1': {'kind': 'user', 'content': '两组由新人自选。', 'name': '背景', 'sha256': 'abc'}}
        claim = {'id': 'P1C1', 'author': 'p1', 'text': '两组自选，差距不能全部归因于讲解方式。',
                 'proposal': '保留两种', 'metric': '独立完成率', 'evidence_ids': [],
                 'metric_link': {'measured': '完成率差异', 'concluded': '讲解方式的效果'}}
        reason = '参与者自选，差距不能直接证明录播更好。'
        review = {'verdict':'supported', 'categories':['reasoning'], 'reason':reason,
                  'impact':'保留两种方式做对照', 'open_question':'',
                  'evidence':[{'source':'U1', 'quote':'两组由新人自选。', 'scope':'分组方法'}]}
        finding = _finding(review, 'p2', claim, state, sources, 1)
        self.assertEqual(finding['reason'], reason)
        self.assertEqual(finding['verdict'], 'unverified')
        self.assertTrue(finding['metric_limit_explained'])
        self.assertEqual(finding['unproven_metric_link'], claim['metric_link'])
        self.assertEqual(finding['evidence_ids'], ['E1'])
        self.assertEqual(finding['open_question'], '')
        pending = []
        _summarize_claim_reviews({claim['id']: claim}, [finding], pending)
        self.assertEqual(pending, [])
        state.update(analyses=[{'claims':[claim]}], reviews=[finding])
        link, = report_references(state)
        self.assertIn('[指标关系未证实]', link['line'])
        self.assertEqual(link['ids'], ['E1'])
        # Never rewrite the text of a citation locator for archived reports.
        del finding['metric_limit_explained']
        prior, = report_references(state)
        self.assertIn('[暂无法核实]', prior['line'])
        self.assertEqual(prior['ids'], link['ids'])
        question = '两组是否使用同一份测试题？'
        explicit = _finding(dict(review, open_question=question), 'p2', claim, state, sources, 2)
        self.assertEqual(explicit['open_question'], question)
        _summarize_claim_reviews({claim['id']: claim}, [explicit], pending)
        self.assertEqual(pending, [(['P1C1'], '待核实主张：' + question)])
        for status in ({'tested_under': 'changed'}, {'calculation': {'expression': '1/0', 'scope': '比较'}}):
            row = _finding({**review, **status}, 'p2', claim, state, sources, 3)
            self.assertNotIn('metric_limit_explained', row)
            self.assertEqual(row['submitted_reason'], reason)
            self.assertEqual(row['verdict'], 'unverified')

    def test_an_unproven_link_remains_blocked_even_when_the_reviewer_does_not_ask_a_question(self):
        claim = {'id': 'P1C1', 'author': 'p1', 'text': '完课率高说明培训效果好。', 'evidence_ids': [],
                 'metric_link': {'measured': '完课率', 'concluded': '培训效果'}}
        item = {'categories': ['reasoning'], 'verdict': 'supported', 'reason': '我赞同', 'impact': '选现场'}
        legacy = _finding(item, 'p2', claim, {'evidence': []}, {}, 1)
        self.assertIn('还缺什么依据', legacy['open_question'])
        for reason, original in [
                ('不能证明因果。', '完课率高说明培训效果好。'),
                ('引文说“不能证明”，实际上可以证明。', '不能直接证明。'),
                ('不能证明现场好，但是能够证明录播好。', '数据不能证明因果。'),
                ('能证明效果更好。', '差异不能归因于培训。')]:
            with self.subTest(reason=reason):
                finding = _finding(dict(item, reason=reason, open_question=' '), 'p2', dict(claim, text=original),
                                   {'evidence': []}, {}, 1)
                self.assertNotIn('metric_limit_explained', finding)
                self.assertEqual(finding['verdict'], 'unverified')
                self.assertEqual(finding['open_question'], '')
                self.assertEqual(finding['submitted_reason'], reason)
                self.assertIn('培训效果', finding['reason'])
                self.assertIn('unproven_metric_link', finding)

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

    def test_only_an_open_review_can_supply_a_missing_question(self):
        claim = {'id': 'P1C1', 'text': '需要核实转交钥匙是否也受租约的转租条款限制。',
                 'proposal': '书屋', 'metric': '使用条件'}
        blank = {'id': 'R1', 'claim_id': claim['id'], 'verdict': 'unverified', 'open_question': '', 'evidence_ids': []}
        for verdict in ('supported', 'refuted'):
            closed = {'id': 'R2', 'claim_id': claim['id'], 'verdict': verdict, 'evidence_ids': ['E2']}
            for reviews in ([blank, closed], [closed, blank]):
                with self.subTest(verdict=verdict, first=reviews[0]['id']):
                    questions = []
                    conflicts = _summarize_claim_reviews({claim['id']: claim}, reviews, questions)
                    self.assertEqual(questions, [])
                    self.assertEqual(conflicts, [])
                    self.assertEqual(claim['verification_status'], 'unverified')
                    self.assertEqual(claim['verification_ids'], [row['id'] for row in reviews])

    def test_explicit_questions_legacy_gaps_priorities_and_conflicting_evidence_survive(self):
        claim = {'id': 'P1C1', 'text': '是否必须本人到场？', 'proposal': '交接', 'metric': '时间'}
        closed = {'id': 'R1', 'claim_id': claim['id'], 'verdict': 'refuted', 'evidence_ids': ['E1']}
        gap = {'id': 'R2', 'claim_id': claim['id'], 'verdict': 'unverified', 'evidence_ids': []}
        for review, expected in (
            (gap, claim['text']),
            (dict(gap, open_question='可以委托谁？'), '可以委托谁？'),
            (dict(gap, verdict='user_decision', categories=['preference'], open_question=''), claim['text']),
        ):
            with self.subTest(review=review):
                questions = []
                _summarize_claim_reviews({claim['id']: claim}, [closed, review], questions)
                self.assertEqual(questions, [([claim['id']], '待核实主张：' + expected)])
        questions = []
        both = [closed, dict(gap, verdict='supported', evidence_ids=['E2'])]
        conflicts = _summarize_claim_reviews({claim['id']: claim}, both, questions)
        self.assertEqual(conflicts[0]['evidence_by_verdict'], {'supported': ['E2'], 'refuted': ['E1']})
        self.assertEqual(questions, [(['P1C1'], '待核实主张：是否必须本人到场？需核对两方依据的适用条件。')])
