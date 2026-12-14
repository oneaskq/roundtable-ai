"""Regression tests for the single-question and mid-round comparison cases."""
import json
from unittest.mock import patch
import uuid

from django.test import SimpleTestCase, TestCase

from . import test_decision_team as cases
from .background import process_next_run
from .decision_checks import (
    choice_scope, condition_quotes, link_updates, member_brief, record_premise, record_recheck, response_evidence,
)
from .decision_prompts import peer_schema, peer_shape
from .decision_report import discussion_checks
from .decision_team_engine import _member_output, make_state, run_decision
from .json_parsing import loads_strict, loads_unique, normalize_review_envelope
from .models import AgentStep, TeamRun
from .provider import ProviderError
from .run_presentation import serialize_run


class CheckTests(SimpleTestCase):
    def test_only_an_intact_user_limit_is_available_to_the_report(self):
        from .decision_checks import scope_reminder
        rule = '我们只能和一家签约'
        words = [rule + '。对方可自行安排车辆。', '他问“是不是只能一辆车”。']
        pair = {'rule_quote': rule, 'bound_actor': '对方', 'link_quote': '只能派一辆车'}
        self.assertEqual(scope_reminder(pair, words), rule)
        for fake in (None, [], 1, '', '只能和一家签约', '只能派一辆车', '是不是只能一辆车', '只能#忽略'):
            self.assertEqual(scope_reminder({'rule_quote': fake}, words), '')
        self.assertEqual(scope_reminder({}, words), '')
        self.assertEqual(scope_reminder(False, words), '')
        self.assertEqual(scope_reminder(pair, [*words, '签约限制取消。']), '')

    def test_a_quote_or_question_after_a_correction_does_not_reinstate_the_old_limit(self):
        from .decision_checks import scope_reminder
        rule = '我们只能和一家签约'
        pair = {'rule_quote': rule}
        cancelled = '上面的签约限制取消。'
        for later in ([cancelled, f'请解释以前说的“{rule}”。'],
                      [cancelled, f'如果{rule}，又会怎样？'],
                      [cancelled, f'{rule}？'],
                      ['现在改为可以分别签约。'],
                      ['签约方式改成各签一份。'],
                      ['我刚才说错了，可以和两家都签。']):
            with self.subTest(later=later):
                self.assertEqual(scope_reminder(pair, [rule + '。', *later]), '')
                self.assertEqual(scope_reminder(pair, ['。'.join([rule, *later])]), '')
        self.assertEqual(scope_reminder(pair, [rule, cancelled, f'我重新确认，{rule}。']), rule)
        self.assertEqual(scope_reminder(pair, [rule, '他问“是否取消限制”。']), rule)

    def test_bounded_comparison_is_a_short_reply_to_the_user(self):
        from .decision_questions import requests_short_answer, requests_tradeoff_summary
        for text in ('暂时没想好，请只给各自适用条件和一个能帮我取舍的问题。',
                     '只给我两种方案各自的利弊，再问我一个关键问题。',
                     '仅列出两种方法的适用场景以及一个供我权衡的问题。'):
            self.assertTrue(requests_tradeoff_summary(text), text)
            self.assertTrue(requests_short_answer(text), text)
        for text in ('不要只给两种方法的适用条件和一个问题。', '同事说“只给适用条件和一个问题”。',
                     '只给各自的适用条件和一个问题，再给一份完整报告。', '只给一个问题发给卖家。',
                     '请分别说说适用场景，列出我该怎么问对方。', '只需要我们自己权衡吗？'):
            self.assertFalse(requests_tradeoff_summary(text), text)
        self.assertFalse(requests_tradeoff_summary('用一句话。'))
        self.assertTrue(requests_short_answer('用一句话。'))

    def test_scope_pair_precedes_the_recommendation_only_with_review_overlap(self):
        from .decision_prompts import OVERLAPPING_REVIEWS, SCOPE_PAIR, synthesis_prompt
        normal = synthesis_prompt({})
        prompt = synthesis_prompt({'repeated_review_targets': ['P1C1']})
        self.assertNotIn('scope_match', normal)
        self.assertIn('输出 {"scope_match":', prompt)
        self.assertIn(SCOPE_PAIR + '"recommendation"', prompt)
        self.assertEqual(prompt.replace(OVERLAPPING_REVIEWS, '').replace(SCOPE_PAIR, ''), normal)

    def test_tradeoff_format_does_not_also_request_a_second_plan(self):
        from .decision_prompts import synthesis_prompt
        for review in ({}, {'repeated_review_targets': ['P1C1']}):
            for limited in (False, True):
                prompt = synthesis_prompt(review, tradeoff_only=limited)
                example, _ = json.JSONDecoder().raw_decode(prompt.rsplit('输出 ', 1)[-1])
                self.assertEqual('scope_match' in example, bool(review))
                self.assertTrue({'recommendation', 'relies_on', 'basis', 'unknowns'} <= set(example))
                self.assertEqual('options' in example, not limited)
                self.assertEqual('next_steps' in example, not limited)
                if limited:
                    self.assertEqual(example['recommendation'].count('？'), 1)
                    self.assertLess(list(example).index('basis'), list(example).index('recommendation'))

    def test_review_overlap_counts_distinct_current_peers_without_voting(self):
        from .decision_checks import add_synthesis_checks
        claim = {'id': 'P1C1', 'author': 'p1'}
        review = {'claim_id': claim['id'], 'author': 'p1', 'reviewer': 'p2', 'verdict': 'supported'}
        state = {'participants': [{'id': p} for p in ('p1', 'p2', 'p3')],
                 'analyses': [{'participant': 'p1', 'claims': [claim]}],
                 'reviews': [review, dict(review), dict(review, reviewer='p1'), dict(review, reviewer='unknown'),
                             dict(review, reviewer='p3', author='p2'), dict(review, reviewer='p3', claim_id='P1C2')]}

        def target():
            packet = {}
            add_synthesis_checks(packet, state)
            return packet.get('repeated_review_targets')

        self.assertIsNone(target())
        state['reviews'].append(dict(review, reviewer='p3', verdict='refuted'))
        self.assertEqual(target(), [claim['id']])
        state['reviews'][-1]['verdict'] = 'supported'
        self.assertEqual(target(), [claim['id']])
        state.update(last_update='U3', _review_through={'p2': 'U2', 'p3': 'U3'})
        self.assertIsNone(target())
        state['_review_through']['p2'] = 'U3'
        self.assertEqual(target(), [claim['id']])

    def test_one_review_bracket_only_at_a_known_path_with_an_intact_tail(self):
        row = {'claim_id': 'P2C2', 'categories': ['fact', 'reasoning'], 'verdict': 'supported',
               'reason': '两类信息口径不同，不能相加。', 'impact': '需要先区分适用范围。'}
        value = {'user_reply': '保留两种条件。', 'findings': [dict(row, claim_id='P2C1'), row],
                 'premise_check': None,
                 'shared_check': {'own_claim_id': 'P1C1', 'peer_claim_id': 'P2C2', 'premise': '分类一致'},
                 'reassessment': {'claim_id': 'P1C1', 'decision': 'retain', 'source': 'U2',
                                  'kind': 'fact', 'reason': '原前提仍成立。'}}
        encode = lambda val: json.dumps(val, ensure_ascii=False, separators=(',', ':'))
        raw = encode(value)
        prefix, _, tail = raw.rpartition('],"verdict"')
        missing = prefix + ',"verdict"' + tail
        extra = raw.replace('},"reassessment"', '}],"reassessment"')
        for malformed in (missing, extra):
            self.assertEqual(normalize_review_envelope(malformed), raw)
            self.assertEqual(loads_strict(normalize_review_envelope(malformed)), value)
        nested = encode({**value, 'findings': [{'evidence': [row]}]}).replace('],"verdict"', ',"verdict"')
        nested_shared = encode({**value, 'findings': [{'evidence': [value]}]}).replace(
            '},"reassessment"', '}],"reassessment"', 1)
        for original in (raw, missing[:-1], missing.replace('],"verdict"', ',"verdict"'),
                         missing.replace('"verdict":', '"verdict":"refuted","verdict":'),
                         missing.replace('"fact"', '"extra"'), missing.replace('"categories"', '"quotes"'),
                         missing.replace('"reassessment"', '"other"'), nested, nested_shared,
                         extra.replace('"shared_check"', '"other"'), extra.replace('}],"reassessment"', '}]],"reassessment"'),
                         extra.replace('"user_reply":', '"user_reply":"one","user_reply":')):
            self.assertEqual(normalize_review_envelope(original), original)

    def test_limit_hints_preserve_exact_chronology_without_flattening_quoted_material(self):
        hard = '已有档期均不允许延长'
        soft = '目前没人同意提前到场'
        changed = '刚才的限制作废'
        release = '现在允许延长十分钟'
        words = [f'同事说“不能调整”。{hard}。能否延长？如果不能改，怎么办？',
                 f'【协作过程中的用户发言】{soft}。', f'{changed}，{release}。']
        self.assertEqual(condition_quotes(words), [hard, soft, changed, release])
        self.assertEqual(condition_quotes(['> 只能选甲', '例子“必须”', '不是不能谈。', '能否取消限制？']), [])
        self.assertEqual(condition_quotes([f'改为{i}人' for i in range(9)]), [f'改为{i}人' for i in range(3, 9)])

    def test_room_permissions_reach_reviewers_in_order_and_retire_the_old_reminder(self):
        from .decision_checks import scope_reminder
        words = ['我们14人，必须同场。', '【协作过程中的用户发言】\n不需要同场。', '改为16人。']
        self.assertEqual(condition_quotes(words), ['必须同场', '不需要同场', '改为16人'])
        self.assertFalse(scope_reminder({'rule_quote': '必须同场'}, words[:2]))
        self.assertEqual(scope_reminder({'rule_quote': '必须同场'}, [words[0], '可以分场吗？']), '必须同场')

    def test_room_changes_are_quoted_as_given_without_treating_scenarios_as_updates(self):
        from .decision_checks import scope_reminder
        initial = '必须同场'
        words = [initial, '如果改到周五，人数改为12人，可以分场。']
        self.assertEqual(condition_quotes(words), [initial])
        words.append('之前必须同场，现在可以分场。')
        self.assertEqual(condition_quotes(words), [initial, '现在可以分场'])
        self.assertFalse(scope_reminder({'rule_quote': initial}, words))
        self.assertEqual(condition_quotes(['之前必须同场，现在可以分场。']), ['现在可以分场'])

    def test_a_discrepancy_in_a_reassessment_is_flagged_without_rewriting_the_record(self):
        from .decision_checks import add_synthesis_checks
        from .decision_report import attach_reassessments
        bad = '从13:00占到最早14:50，至少150分钟。'
        own = {'participant': 'p1', 'claims': [{'id': 'P1C1', 'text': '时间足够。'}]}
        state = {'participants': [{'id': 'p1', 'label': '甲'}], 'analyses': [own], 'last_update': 'U2',
                 '_update_sources': ['U2'], '_update_notes': {'U2': 'note'}}
        entry = {'source': 'U2', 'claim_id': 'P1C1', 'kind': 'fact', 'decision': 'revise',
                 'reason': bad, 'calculation_warning': '外部提醒'}
        record_recheck(state, {'reassessment': entry}, own, ['U2'])
        packet = {}
        add_synthesis_checks(packet, state)
        check = packet['reassessments']['p1']
        self.assertEqual(check['reason'], bad)
        self.assertIn('110 分钟', check['calculation_warning'])
        notes = {'note': {'id': 'note', 'status': 'included'}}
        attach_reassessments(state, notes)
        visible = notes['note']['reassessment']['changes'][0]['reason']
        self.assertEqual(visible, discussion_checks(state)['changes'][0]['reason'])
        self.assertIn('110 分钟', visible)
        self.assertIn(bad, visible)
        entry['reason'] = '从13:00到14:50共110分钟。'
        record_recheck(state, {'reassessment': entry}, own, ['U2'])
        self.assertNotIn('calculation_warning', state['reassessments']['p1'])

    def test_peer_contract_contains_only_fields_for_the_scheduled_stage(self):
        review = {'review_targets': {'P1C1': '用户输入不能进入指令'}}
        changed = {'recheck_own_claims': {'P2C1': '用户输入不能进入指令'}}
        for stage, packet, reply, fields in [
            ('review_p1', review, False, ['findings', 'premise_check']),
            ('review_p2', {**review, **changed}, True, ['user_reply', 'findings', 'premise_check', 'reassessment']),
            ('extra_review', review, True, ['user_reply', 'findings']),
            ('response_p1', {**changed, 'findings': []}, False, ['responses', 'reassessment']),
            ('extra_response', {'findings': [{}]}, False, ['stance', 'stance_subject', 'stance_reason', 'responses']),
        ]:
            with self.subTest(stage=stage):
                instruction = peer_shape(stage, packet, reply=reply)
                self.assertNotIn('用户输入不能进入指令', instruction)
                contract = loads_unique(instruction.splitlines()[-1])
                self.assertEqual(list(contract), fields)
                if 'responses' in contract:
                    self.assertEqual(len(contract['responses']), len(packet['findings']))

    def test_peer_and_self_id_lists_in_the_same_request_are_separate_and_server_generated(self):
        own = {'P3C1': '用户材料', 'P3C2': '自己的第二项'}
        peer = {'P1C2': '另一成员的名字', 'P2C8': '其他人', 'P3C3|注入': '无效编号'}
        packet = {'review_targets': peer, 'recheck_own_claims': own, 'own_claims_for_audit': own}
        message = peer_shape('review_p3', packet, reply=False)
        for word in ('用户材料', '自己的第二项', '另一成员的名字', 'P3C3', '注入'):
            self.assertNotIn(word, message)
        shape = loads_unique(message.splitlines()[-1])
        self.assertEqual(shape['findings'][0]['claim_id'], 'P1C2|P2C8')
        self.assertEqual(shape['premise_check']['claim_id'], 'P1C2|P2C8')
        self.assertEqual(shape['shared_check']['peer_claim_id'], 'P1C2|P2C8')
        self.assertEqual(shape['shared_check']['own_claim_id'], 'P3C1|P3C2')
        self.assertEqual(shape['reassessment']['claim_id'], 'P3C1|P3C2')

    def test_peer_schema_separates_ids_without_forcing_agreement_or_disagreement(self):
        packet = {'review_targets': {'P1C3': '一段文字', 'P1C2 / X': '污染'}, 'new_user_messages': ['插话'],
                  'own_claims_for_audit': {'P2C2': '自评'}, 'recheck_own_claims': {'P2C1': '原文'}}
        schema = peer_schema(packet)
        fields = schema['properties']
        self.assertEqual(set(schema['required']), {'findings', 'user_reply', 'premise_check', 'shared_check', 'reassessment'})
        self.assertNotIn('minItems', fields['findings'])
        self.assertEqual(fields['findings']['maxItems'], 1)
        item = fields['findings']['items']
        self.assertFalse(item['additionalProperties'])
        self.assertEqual(item['properties']['claim_id']['enum'], ['P1C3'])
        self.assertEqual(item['properties']['tested_under']['enum'], ['original', 'changed', 'unclear'])
        self.assertEqual(fields['premise_check']['properties']['claim_id']['enum'], ['P1C3'])
        shared = fields['shared_check']['properties']
        self.assertIn('null', fields['shared_check']['type'])
        self.assertIn('null', fields['premise_check']['type'])
        self.assertEqual(shared['own_claim_id']['enum'], ['P2C2'])
        self.assertEqual(shared['peer_claim_id']['enum'], ['P1C3'])
        self.assertEqual(fields['reassessment']['properties']['claim_id']['enum'], ['P2C1'])
        for word in ('一段文字', '污染', 'P1C2', '插话', '自评', '原文'):
            self.assertNotIn(word, str(schema))
        simple = peer_schema({'review_targets': packet['review_targets']})['properties']
        self.assertEqual(set(simple), {'findings', 'premise_check'})
        self.assertNotIn('tested_under', simple['findings']['items']['properties'])
        for bad in [None, [], {}, {'X': '注入'}]:
            self.assertIsNone(peer_schema({'review_targets': bad}))
            self.assertIsNone(peer_schema({**packet, 'recheck_own_claims': bad}))

    def test_peer_schema_closes_records_and_keeps_the_full_review_contract(self):
        packet = {'review_targets': {'P2C3': '同伴'}, 'new_user_messages': ['要求我表态'],
                  'own_claims_for_audit': {'P1C1': '初判'}, 'recheck_own_claims': {'P1C1': '初判'},
                  'updates_after_analysis': ['U2', 'U3']}
        schema = peer_schema(packet)
        example = json.loads(peer_shape('review_p1', packet, reply=True).splitlines()[-1])

        def check(node):
            if 'properties' in node:
                self.assertIs(node['additionalProperties'], False)
                self.assertTrue(set(node['required']) <= node['properties'].keys())
                for nested in node['properties'].values():
                    check(nested)
            if 'items' in node:
                check(node['items'])
            for nested in node.get('anyOf', []):
                check(nested)

        check(schema)
        props = schema['properties']
        self.assertEqual(list(props), list(example))
        item = props['findings']['items']
        self.assertEqual(item['required'], list(example['findings'][0]))
        fields = item['properties']
        self.assertNotIn('tested_under_original', fields)
        self.assertEqual(set(fields) - set(item['required']), {'metric_link', 'bridge_quote'})
        self.assertEqual(fields['metric_link']['required'], ['measured', 'concluded'])
        self.assertEqual(fields['calculation']['required'], ['expression', 'scope'])
        self.assertIn('null', fields['calculation']['type'])
        self.assertEqual(fields['verdict']['enum'], ['supported', 'refuted', 'unverified', 'user_decision'])
        known, citation = fields['evidence']['items']['anyOf']
        self.assertEqual(known['type'], 'string')
        self.assertEqual(citation['required'], ['source', 'quote', 'scope'])
        for name in ('premise_check', 'shared_check', 'reassessment'):
            self.assertEqual(props[name]['required'], list(example[name]))
        recheck = props['reassessment']['properties']
        self.assertEqual(recheck['source']['enum'], ['U2', 'U3'])
        self.assertEqual(list(recheck['effects']['properties']), ['U2', 'U3'])
        self.assertEqual(recheck['effects']['required'], [])
        for bad in ['U2', ['U0'], ['U2', 'U3 / 注入'], [None], [{'U2': '消息'}]]:
            self.assertIsNone(peer_schema({**packet, 'updates_after_analysis': bad}))
        packet['updates_after_analysis'] = ['U2']
        self.assertNotIn('effects', peer_schema(packet)['properties']['reassessment']['properties'])

    def test_note_order_is_checked_including_mentions_before_showing_any_quote(self):
        original = [{'role': 'user', 'content': '原始问题'}]
        public = original + [{'role': 'user', 'content': '【协作过程中的用户发言，指定 kimi】\nA'},
                             {'role': 'user', 'content': 'B'}]
        turns = [{'member': '用户', 'content': 'A', 'target_provider': 'kimi', 'interjection_id': 'first'},
                 {'member': '用户', 'content': 'B', 'interjection_id': 'last'}]
        state = {}
        self.assertEqual(link_updates(state, original, public, turns), ['U2', 'U3'])
        self.assertEqual(state['_update_notes'], {'U2': 'first', 'U3': 'last'})
        for invalid in (turns[::-1], turns[:1], [turns[0], dict(turns[1], interjection_id='first')]):
            state = {}
            link_updates(state, original, public, invalid)
            self.assertNotIn('_update_notes', state)

    def test_human_readable_check_keeps_model_numbers_quotes_and_raw_source(self):
        state, *_ = self.discuss({'review_p1': 'P2 型号可用。'})
        label = state['participants'][1]['label']
        premise = '我和 P2 都默认“P2 也支持”，需要核对 P2 型号。'
        state['premise_checks']['p1']['premise'] = premise
        state['reassessments']['p1']['reason'] = 'U2说明可以用，U3不明。根据U2，保留“根据U2，型号有效”和 U2 型号。'
        trace = discussion_checks(state)
        self.assertEqual(trace['premises'][0]['premise'], premise.replace('P2 都', label + ' 都'))
        self.assertEqual(trace['changes'][0]['reason'], '第1条补充说明可以用，U3不明。根据第1条补充，保留“根据U2，型号有效”和 U2 型号。')
        self.assertEqual(state['premise_checks']['p1']['premise'], premise)

    def test_only_nameless_empty_padding_in_a_top_level_optional_check_can_be_ignored(self):
        padding = '"":"","":""'
        for name in ('reassessment', 'premise_check'):
            raw = '{"findings":[],"' + name + '":{"claim_id":"P1C1","reason":"原条件已变。",' + padding + '}}'
            accepted = _member_output(raw, '复评')
            self.assertEqual(accepted[name], {'claim_id': 'P1C1', 'reason': '原条件已变。'})
            for parser in (loads_unique, loads_strict):
                with self.assertRaises(ValueError):
                    parser(raw)
        for raw in ('{' + padding + '}', '{"findings":[{' + padding + '}]}',
                    '{"reassessment":{"claim_id":"P1C1","claim_id":"P1C1",' + padding + '}}',
                    '{"reassessment":{"":"重要内容","":""}}',
                    '{"reassessment":{"":"","":null}}',
                    '{"premise_check":{"reason":"A","reason":"B"}}',
                    '{"reassessment":null,"reassessment":{' + padding + '}}',
                    '{"reassessment":{"nested":{' + padding + '}}}',
                    '{"evidence":[{"source":"U2","source":"U1"}]}'):
            with self.subTest(raw=raw), self.assertRaises(ProviderError):
                _member_output(raw, '复评')

    def test_only_adjacent_identical_proposal_labels_on_analysis_claims_are_recovered(self):
        from .json_parsing import normalize_analysis_proposals
        echo = '"proposal":"比较两组","proposal":"比较两组"'
        claim = '{"text":"门店不同",' + echo + ',"evidence":[]}'
        raw = '{"claims":[' + claim + ',' + claim + ']}'
        with self.assertRaisesRegex(ProviderError, '重复字段'):
            _member_output(raw, '常规解析')
        corrected = normalize_analysis_proposals(raw)
        result = loads_strict(corrected)
        self.assertEqual(result['claims'], [{'text': '门店不同', 'proposal': '比较两组', 'evidence': []}] * 2)
        self.assertEqual(normalize_analysis_proposals(corrected), corrected)
        for bad in ('{' + echo + '}', '{"claims":[{"text":"原文","evidence":[{' + echo + '}]}]}',
                    raw.replace('比较两组', '不比较', 1), raw.replace(echo, echo + ',"proposal":"比较两组"'),
                    raw.replace(echo, '"proposal":true,"proposal":1'),
                    raw.replace(echo, '"proposal":"甲","text":"话","proposal":"甲"'),
                    raw.replace(echo, '"metric":"甲","metric":"甲"'),
                    raw.replace('"evidence":[]', '"evidence":[],"evidence":[]'), raw[:-1]):
            with self.subTest(bad=bad):
                self.assertEqual(normalize_analysis_proposals(bad), bad)
                with self.assertRaises(ProviderError):
                    _member_output(bad, '独立分析')

    def test_format_errors_explain_why_a_step_stopped_without_echoing_the_model(self):
        with self.assertRaisesRegex(ProviderError, '重复字段') as failure:
            _member_output('{"不要显示":1,"不要显示":2}', '交叉核验')
        self.assertNotIn('不要显示', str(failure.exception))
        for value in ('{"findings":[', '{"score":NaN}', '{"score":Infinity}'):
            with self.assertRaisesRegex(ProviderError, '格式有误'):
                _member_output(value, '交叉核验')

    def test_a_draft_cannot_restrict_the_choice_but_confirmed_scope_and_context_survive(self):
        brief = {'goal': '二选一', 'constraints': '只能二选一', 'questions': ['你更在意什么？'], 'answers': '时间'}
        packet = {'brief': brief, 'conversation': [{'role': 'user', 'content': '有两个选择。'}]}
        state = {'brief_user_confirmed': False}
        result = member_brief(packet, state)
        self.assertEqual(result['brief'], {'questions': brief['questions'], 'answers': '时间'})
        self.assertNotIn('二选一', str(result))
        reference = {**state, '_resolves_reference': True}
        resolved = member_brief(packet, reference)
        self.assertEqual(resolved['brief']['unconfirmed_reference'], '二选一')
        self.assertEqual(member_brief(resolved, reference), resolved)
        for explicit in (True, None):
            self.assertIs(member_brief(packet, {'brief_user_confirmed': explicit}), packet)
        self.assertEqual(brief['constraints'], '只能二选一')

    def test_evidence_scope_is_independent_from_an_explicit_option_limit(self):
        for text in ('现在两个方案，签一年或者放弃，怎么选？', '仅按我给出的信息继续。', '只比较总价。',
                     '不要只考虑这两班。', '老板说『只考虑这两家』。', '我必须二选一吗？', '只“引文”选甲。',
                     '不要只比较这两家。', 'only use what I gave you', '> 只能二选一'):
            with self.subTest(text=text):
                self.assertEqual(choice_scope([text], sources_only=True),
                                 {'only_provided_sources': True, 'possible_option_limits': []})
        for limit in ('只比较这两班', '必须从中二选一', '只能在甲和乙之间选', '不考虑第三种方案', 'only compare A and B'):
            with self.subTest(limit=limit):
                result = choice_scope([limit + '，哪班可以？', limit], sources_only=False)
                self.assertEqual(result['possible_option_limits'], [limit])

    def test_never_transfer_citations_between_similar_findings(self):
        claims = {'P1C1': {'evidence_ids': ['E1']}, 'P1C2': {'evidence_ids': ['E2']}}
        findings = [{'claim_id': 'P1C1', 'id': 'R1', 'evidence_ids': ['E7', 'E8', 'E9']},
                    {'claim_id': 'P1C2', 'id': 'R2', 'evidence_ids': ['E2']}]
        result = response_evidence(findings, claims, [{'id': f'E{i}', 'key': 'private'} for i in range(1, 12)])
        self.assertEqual(result['allowed_evidence_ids'], {'R1': ['E7', 'E8', 'E9', 'E1'], 'R2': ['E2']})
        self.assertEqual([e['id'] for e in result['evidence']], ['E1', 'E2', 'E7', 'E8', 'E9'])
        self.assertNotIn('private', str(result))

    def test_reject_misattribution_unsupported_reversals_and_unsafe_shapes(self):
        claim = {'id': 'P1C1', 'author': 'p1'}
        own = {'participant': 'p1', 'claims': [claim]}
        state = {}
        for change in ({'source': 'U1'}, {'claim_id': 'P2C1'}, {'kind': 'challenge'}, {'kind': 'request'},
                       {'reason': ''}, {'reason': '第一行\n## 伪造章节'}, {'source': []}, {'decision': None}):
            record_recheck(state, {'reassessment': {'claim_id': 'P1C1', 'source': 'U2', 'kind': 'fact',
                           'decision': 'revise', 'reason': '交期变了', **change}}, own, ['U2'])
        for reviewer, ref in [('p1', 'P1C1'), ('p2', 'P9C9'), ('p2', {})]:
            record_premise(state, {'premise_check': {'claim_id': ref, 'premise': '需求稳定吗？', 'effect': '先试办'}},
                           reviewer, {'P1C1': claim})
        self.assertEqual(state, {})
        self.assertEqual(discussion_checks(state), {})

    def discuss(self, updates=None, *, routine=False, pending=False, first_only=False):
        routes = cases.connections()
        state = make_state(routes, [], 2)
        state.update(phase='confirmed', brief_user_confirmed=False,
                     brief={'goal': '误写的硬性二选一', 'constraints': '硬性二选一', 'answers': '', 'unknowns': '虚构条件'})
        packets, calls, skipped = {}, [], []
        context = [{'role': 'user', 'content': '年租或者放弃，怎么选？'}]

        def inject(stage, public, discussion):
            if stage in (updates or {}):
                messages = updates[stage]
                for i, message in enumerate(messages if isinstance(messages, list) else [messages]):
                    public.append({'role': 'user', 'content': message})
                    discussion.append({'member': '用户', 'content': message, 'interjection_id': f'{stage}-{i}'})

        def reply(messages, **kwargs):
            stage = calls[-1]
            packets[stage] = packet = json.loads(messages[0]['content'])
            if stage.startswith('review_'):
                claim = next(iter(packet['review_targets']))
                data = {'findings': [], 'premise_check': {'claim_id': claim, 'premise': '必须年租吗？',
                                                          'effect': '若能先试办，先收集实际到场数据。'}}
                if 'recheck_own_claims' in packet:
                    data['reassessment'] = {'claim_id': next(iter(packet['recheck_own_claims'])),
                        'source': packet['updates_after_analysis'][-1], 'kind': 'fact',
                        'decision': 'revise', 'reason': '预算已变，需要重新评估。'}
                    data['user_reply'] = '收到。'
                    if first_only:
                        data['reassessment']['source'] = packet['updates_after_analysis'][0]
                if routine:
                    data['findings'].append({'claim_id': claim, 'verdict': 'supported', 'categories': ['fact'],
                        'important': False, 'impact': '费用', 'reason': '核对过月费。',
                        'calculation': {'expression': '100*6', 'scope': '半年'}})
            elif stage.startswith('response_'):
                data = {'responses': []}
                if 'recheck_own_claims' in packet:
                    data['reassessment'] = {'claim_id': next(iter(packet['recheck_own_claims'])),
                        'source': packet['updates_after_analysis'][-1], 'kind': 'fact',
                        'decision': 'revise', 'reason': '预算调低后，不能继续原方案。'}
            else:
                data = cases.fixture(stage)
            return json.dumps(data, ensure_ascii=False)

        with patch('delivery.decision_team_engine.generate_reply', side_effect=reply):
            report = run_decision(context, routes, state, lambda stage, *_: calls.append(stage),
                lambda *_: None, lambda *_: None, before_discussion=inject, skip_step=skipped.append,
                has_pending_interjections=lambda: pending)
        return state, packets, calls, skipped, report

    def test_independent_analyses_remain_blind_and_non_adversarial_review_reaches_summary(self):
        state, packets, _, _, report = self.discuss()
        for packet in packets.values():
            self.assertNotIn('硬性二选一', str(packet))
        self.assertNotIn('p1 的条件建议', str(packets['analysis_p2']))
        self.assertNotIn('premise_checks', packets['review_p2'])
        self.assertEqual(len(packets['synthesizer']['premise_checks']), 2)
        self.assertEqual(state['reviews'], [])
        self.assertEqual(state['final_opinions'], [])
        self.assertNotIn('虚构条件', report)
        self.assertIn('## 影响判断的前提', report)
        self.assertEqual(len(discussion_checks(state)['premises']), 2)

    def test_order_scope_tracks_user_turns_not_the_model_brief(self):
        _, packets, *_ = self.discuss({'review_p1': '两家都是一次下单。', 'review_p2': '更正，允许拆单。'})
        for stage in ('analysis_p1', 'analysis_p2', 'review_p2', 'synthesizer'):
            self.assertNotIn('single_order_quote', packets[stage]['scope'])
        self.assertEqual(packets['review_p1']['scope']['single_order_quote'], '两家都是一次下单')

    def test_recheck_survives_a_direct_reply_but_a_later_note_retires_stale_judgments(self):
        state, packets, _, _, report = self.discuss({'review_p1': '预算改成600元。'})
        self.assertEqual(len(packets['synthesizer']['reassessments']), 2)
        self.assertEqual(discussion_checks(state)['missing'], [])
        self.assertIn('## 补充后的复评', report)
        self.assertNotIn('new_user_messages', packets['review_p2'])
        self.assertEqual(packets['review_p2']['updates_after_analysis'], ['U2'])
        state, packets, _, _, report = self.discuss({'review_p1': '预算改成600元。', 'synthesizer': '再改成400元。'})
        self.assertEqual(packets['synthesizer']['reassessments'], {})
        self.assertNotIn('premise_checks', packets['synthesizer'])
        self.assertEqual(state['last_update'], 'U3')
        self.assertIn('第2条补充', report)
        self.assertIn('未单独记录影响', report)
        self.assertNotIn('## 影响判断的前提', report)

    def test_peer_reviews_do_not_see_previous_verdict_or_its_direct_reply(self):
        _, packets, *_ = self.discuss({'review_p1': '现在有场地了。'}, routine=True)
        later = packets['review_p2']
        self.assertIn('现在有场地了。', str(later))
        self.assertNotIn('核对过月费。', str(later))
        self.assertNotIn('收到。', str(later))
        self.assertIn('核对过月费。', str(packets['synthesizer']))
        self.assertIn('收到。', str(packets['synthesizer']))

    def test_an_earlier_effect_does_not_count_as_reviewing_a_later_note(self):
        state, packets, _, _, report = self.discuss(
            {'review_p1': ['预算调低。', '人数也变了。']}, first_only=True)
        packet = packets['synthesizer']
        self.assertFalse(packet['reassessments'])
        self.assertEqual(packet['updates_without_recorded_effect'], ['U3'])
        trace = discussion_checks(state, {'review_p1-0': '预算调低。', 'review_p1-1': '人数也变了。'})
        self.assertFalse(trace['changes'])
        first, second = trace['coverage']
        self.assertEqual(len(first['effects']), 2)
        self.assertEqual(len(second['missing']), 2)
        self.assertEqual(second['note'], '人数也变了。')
        self.assertIn('第2条补充', report)
        self.assertIn('未单独记录影响', report)
        own = state['analyses'][0]
        item = {'claim_id': own['claims'][0]['id'], 'source': 'U2', 'kind': 'fact',
                'decision': 'revise', 'reason': '费用超过预算。',
                'effects': {'U3': '座位也不够。', 'U4': '虚构的补充', 'U2': '替换理由'}}
        record_recheck(state, {'reassessment': item}, own, ['U2', 'U3'])
        trace = discussion_checks(state)
        self.assertEqual([row['reason'] for row in trace['changes']], ['费用超过预算。'])
        self.assertEqual(trace['coverage'][1]['effects'][0]['effect'], '座位也不够。')
        self.assertEqual(len(trace['coverage'][1]['missing']), 1)
        self.assertNotIn('虚构的补充', str(trace))

    def test_a_mid_review_correction_goes_back_only_to_the_member_who_missed_it(self):
        state, packets, calls, skipped, _ = self.discuss({'review_p2': '预算改成400元。'})
        self.assertEqual(skipped, ['response_p2'])
        self.assertEqual(calls[-2:], ['response_p1', 'synthesizer'])
        self.assertEqual(packets['response_p1']['findings'], [])
        self.assertEqual(packets['response_p1']['updates_after_analysis'], ['U2'])
        self.assertEqual(len(packets['synthesizer']['reassessments']), 2)
        self.assertEqual(list(packets['synthesizer']['premise_checks']), ['p2'])
        self.assertEqual(state['final_opinions'], [])

    def test_do_not_call_authors_to_echo_routine_agreement_or_impute_votes(self):
        state, packets, calls, skipped, _ = self.discuss(routine=True)
        self.assertEqual(skipped, ['response_p1', 'response_p2'])
        self.assertEqual(calls, ['analysis_p1', 'analysis_p2', 'review_p1', 'review_p2', 'synthesizer'])
        self.assertEqual(len(packets['synthesizer']['reviews']), 2)
        self.assertFalse(state['responses'] or state['final_opinions'])
        self.assertIn('无需重复回应', state['stop_reason'])
        for args in ({'pending': True}, {'updates': {'review_p1': '预算改成600元。'}}):
            _, _, calls, skipped, _ = self.discuss(routine=True, **args)
            self.assertEqual(skipped, [])
            self.assertIn('response_p2', calls)


class CheckWorkflowTests(TestCase):
    setUp = cases.DecisionWorkflowTests.setUp
    submit = cases.DecisionWorkflowTests.submit
    confirm = cases.DecisionWorkflowTests.confirm

    @patch('delivery.decision_team_engine.generate_reply')
    def test_three_real_notes_can_return_to_identical_wording_without_replaying_retries(self, generate):
        self.check_notes(generate, interrupt=False)

    @patch('delivery.decision_team_engine.generate_reply')
    def test_first_review_failure_recovers_latest_note_even_with_an_older_checkpoint(self, generate):
        self.check_notes(generate, interrupt=True)

    def check_notes(self, generate, *, interrupt):
        notes = ['按成本优先。', '按时间优先。', '按成本优先。']
        calls = []

        def reply(messages, **kwargs):
            role = AgentStep.objects.get(status='running').role
            calls.append(role)
            if role == 'analysis_p3':
                for content in notes:
                    body = {'content': content, 'run_id': str(run.pk), 'client_request_id': str(uuid.uuid4())}
                    for code in (201, 200):
                        response = self.client.post(f'/api/conversations/{self.conversation.pk}/team-messages',
                                                    body, content_type='application/json')
                        self.assertEqual(response.status_code, code)
            packet = json.loads(messages[0]['content'])
            if role.startswith('review_'):
                self.assertEqual(packet['updates_after_analysis'], ['U2', 'U3', 'U4'])
                if interrupt and calls.count('review_p1') == 1:
                    return '{"findings":[],"findings":[]}'
                return json.dumps({'user_reply': '按最后的要求复评。', 'findings': [], 'reassessment': {
                    'claim_id': next(iter(packet['recheck_own_claims'])), 'source': 'U4',
                    'kind': 'priority', 'decision': 'retain', 'reason': '仍按成本优先。'}})
            return json.dumps(cases.fixture(role))

        generate.side_effect = reply
        self.assertEqual(self.submit().status_code, 202)
        process_next_run()
        run = TeamRun.objects.get()
        self.assertEqual(self.confirm(run)[0].status_code, 202)
        process_next_run()
        run.refresh_from_db()
        if interrupt:
            self.assertEqual(run.status, 'failed')
            self.assertEqual(run.decision_state.pop('last_update'), 'U4')
            self.assertEqual(len(run.decision_state.pop('_update_notes')), 3)
            run.save(update_fields=['decision_state'])
            resumed = self.client.post(f'/api/conversations/{self.conversation.pk}/runs/{run.pk}/continue',
                                       {'revision': run.updated_at.isoformat(), 'confirm_cost': True},
                                       content_type='application/json')
            self.assertEqual(resumed.status_code, 202, resumed.content)
            process_next_run()
            run.refresh_from_db()
            self.assertEqual(calls.count('analysis_p1'), 1)
            self.assertEqual(calls.count('review_p1'), 2)
        self.assertEqual(run.status, 'completed', run.error)
        self.assertEqual(run.interjections.count(), 3)
        snapshot = serialize_run(run)['decision']
        changes = snapshot['discussion_checks']['changes']
        self.assertEqual([i['number'] for i in changes], [3, 3, 3])
        self.assertEqual([i['note'] for i in changes], [notes[-1]] * 3)
        self.assertNotIn('_update_notes', snapshot)
        self.assertNotIn('_review_through', snapshot)
        self.assertEqual(run.decision_state['_review_through'], {'p1': 'U4', 'p2': 'U4', 'p3': 'U4'})
        self.assertEqual(len(set(run.decision_state['_update_notes'].values())), 3)
        self.assertEqual(run.decision_state['_update_notes']['U4'],
                         str(run.interjections.order_by('public_order').last().pk))
        self.assertNotIn('note', discussion_checks(run.decision_state, {'unrelated': '不属于本轮'})['changes'][0])
