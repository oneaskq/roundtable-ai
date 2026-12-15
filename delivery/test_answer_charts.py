"""Exercise the representation boundary with no provider, keys or persistent data."""
import json
from pathlib import Path

from django.test import SimpleTestCase

from .answer_charts import answer_view, redraw_reference, redraw_warning, verified_parts
from .decision_synthesis import _summary_details

EXAMPLES = json.loads((Path(__file__).resolve().parents[1] / 'tests/fixtures/answer_charts.json').read_text('utf8'))


def answer_chart(text, request, choice=None):
    return answer_view(text, request, choice).get('answer_chart')


class AnswerChartTests(SimpleTestCase):
    def test_verified_parts_only_use_an_exact_self_contained_list_in_this_turn(self):
        for question in ('甲0.1元，乙0.2元，各占多少？', '@Kimi 算占比，甲：0.1元，乙：0.2元',
                         '看看本月生活开支的构成。\n甲：0.1元\n乙：0.2元'):
            self.assertEqual(verified_parts(question), {'unit':'元','total':'0.3','items':[
                {'label':'甲','value':'0.1','percent':'33.3%'}, {'label':'乙','value':'0.2','percent':'66.7%'}
            ]}, question)
        tiny = verified_parts('看看占比，备料0.00001克，主料999999999999.99999克')
        self.assertEqual([r['percent'] for r in tiny['items']], ['<0.1%','>99.9%'])
        for question in ('乙20元，甲10人，各占多少？','售价10元，单价20元，算占比','房租1000元，交通未知，算占比',
                         '甲2人，乙2人，甲1人，算占比','多选统计，甲1人，乙2人，画饼图','套餐甲3元，套餐乙6元，画饼图',
                         '看看占比。甲1元，乙2元。哪种合适？','两个月前甲1元，乙3元，能不能省钱？',
                         '周一1人，周二2人，画饼图','只用文字，甲3人，乙4人，各占多少','甲0人，乙2人，算占比'):
            self.assertIsNone(verified_parts(question), question)
        self.assertEqual(answer_view('甲：10元，乙：30元','甲10元，乙30元，丙未知，画饼图','share'),{})
        self.assertEqual(answer_view('甲完成率：40%，乙完成率：60%','各自占比','share'), {})

    def test_share_has_only_original_values_and_never_replaces_a_direct_request_for_plain_output(self):
        answer = ('房租占了一半，餐饮排第二。这四项合起来是 3,600 元。\n\n'
                  '房租：1800元\n餐饮：1080元\n交通：450元\n日用品：270元\n\n'
                  '房租和餐饮合计 2,880 元，占这四项的 80%。')
        request = '看看本月生活开支的构成。房租1800元，餐饮1080元，交通450元，日用品270元。'
        for choice in ('share', None):
            chart = answer_chart(answer, request, choice)
            self.assertEqual(chart['kind'], 'share')
            self.assertEqual(chart['unit'], '元')
            self.assertEqual(chart['excerpt'], answer.split('\n\n')[1])
            self.assertEqual(chart['rows'][-1], {'label': '日用品', 'value': '270'})
        self.assertEqual(answer_view(answer, request, 'none'), {})
        for suffix in ['只要文字', '不要图表', '用表格列出', '只给原文']:
            self.assertEqual(answer_view(answer, request+suffix, 'share'), {})
        self.assertIn('number_warning', answer_view(answer.replace('450元', '480元'), request, 'share'))
        self.assertEqual(answer_view(answer.replace('3,600', '3,601'), request, 'share'), {})
        self.assertEqual(answer_view(answer.replace('日用品：270元', ''), request, 'share'), {})
        self.assertEqual(answer_view(answer+'\n\n其他：未计入', request, 'share'), {})

    def test_share_percentages_must_already_sum_to_one_hundred(self):
        text = '早班：37.50%，晚班：25.25%，中班：37.25%。'
        self.assertEqual(answer_chart(text, '三班所占比例', 'share')['unit'], '%')
        for bad in ('37.24%', '37.26%', '37.25人', '超出范围'):
            self.assertEqual(answer_view(text.replace('37.25%', bad), '各班占比', 'share'), {})
        table = '| 分类 | 份额（%） |\n|---|---|\n| 线下 | 80 |\n| 线上 | 20 |'
        chart = answer_chart(table, '看看各渠道的构成', 'share')
        self.assertEqual((chart['kind'],chart['title'],chart['unit']), ('share','份额','%'))

    def test_no_share_for_alternatives_overlaps_scores_periods_or_changing_units(self):
        for text in ['方案甲：50元，方案乙：60元','套餐甲：30元，套餐乙：45元',
                     '甲：10分，乙：90分', '甲：10元/月，乙：30元/月', '甲：20元，乙：10分钟',
                     '甲：0人，乙：10人', '甲：10人，甲：5人', '甲：10人，合计：25人，乙：15人',
                     '甲：10人，其中：5人', '甲：50%，乙：50%。多选题。', '周一：30人，周二：40人',
                     '答对率：90%，通过率：10%', '1月：10人，5月：60人', '甲：20人，乙：10人。总计 40 人。',
                     '\n'.join(f'第{i}组：10人' for i in range(7))]:
            self.assertEqual(answer_view(text,'帮我看占比','share'), {}, text)
        self.assertEqual(answer_view('甲：10元，乙：20元', '哪家更便宜', 'share'), {})
        self.assertEqual(answer_view('甲：10人，乙：20人', '甲有10人，乙花20元，问占比', 'share'), {})
        self.assertEqual(answer_view('先选一份。\n\n甲：10人，乙：20人\n\n丙：25人，丁：15人',
                                     '帮我看占比', 'share'), {})

    def test_share_redraw_of_existing_data_checks_the_previous_values(self):
        original = '散文60本，小说40本。'
        history = [{'role':'user', 'content':original}, {'role':'assistant', 'content':'共100本。'},
                   {'role':'user', 'content':'换成环形图。'}]
        reference = redraw_reference(history)
        self.assertEqual(reference, (original, '你上一条消息'))
        for text in ('散文：60本，小说：50本。','散文：60本，漫画：40本。','散文：60份，小说：40份。'):
            self.assertTrue(redraw_warning(answer_chart(text, '换成环形图', 'share'), reference))
        self.assertFalse(redraw_warning(answer_chart('散文：60本，小说：40本。', '换成环形图','share'), reference))

    def test_study_schedule_from_a_saved_prose_answer(self):
        example = EXAMPLES['schedule']
        answer = example['reply']
        chart = answer_chart(answer, example['request'])
        self.assertEqual(chart, answer_chart(answer, example['request'], 'timeline'))
        self.assertEqual(chart['kind'], 'timeline')
        self.assertEqual(chart['excerpt'], answer[answer.index('14:00'):answer.index('四项任务')])
        rows = chart['rows']
        self.assertEqual((len(rows), rows[0]['start'], rows[-1]['end']), (11, 840, 1100))
        self.assertEqual(sum(row['end'] - row['start'] for row in rows if row['rest']), 50)
        self.assertEqual(sum(row['end'] - row['start'] for row in rows if not row['rest']), 210)
        self.assertEqual(sum(row['end'] - row['start'] for row in rows if row['label'] == '背单词'), 90)

    def test_bullets_bold_full_width_clocks_and_durations(self):
        for bullet in ('', '- ', '* ', '• ', '1. ', '2、'):
            with self.subTest(bullet=bullet):
                text = '\r\n'.join(['日程如下：', bullet + '**9:00–9:45** 阅读（45 分钟）',
                                    bullet + '09：45至09：55 休息', bullet + '9:55 ~ 10:30 练习'])
                chart = answer_chart(text, '排日程', 'timeline')
                self.assertIsNotNone(chart)
                self.assertEqual([r['label'] for r in chart['rows']], ['阅读', '休息', '练习'])
                self.assertIn(chart['excerpt'], text.replace('\r\n', '\n'))
                self.assertTrue(chart['excerpt'].startswith(bullet + '**'))

    def test_rejects_unusable_or_ambiguous_time_blocks(self):
        sample = '14:00–14:30阅读，14:30–14:40休息，14:40–15:30口语。'
        self.assertIsNotNone(answer_chart(sample, '排个计划'))
        for bad in ('14:29–14:40休息', '14:31–14:40休息', '14:30–14:20休息', '14:30–14:30休息',
                    '14:30–14:40', '14:30–14:40休息（20分钟）', '14:30–14:40第二天', '14:30–14:90休息',
                    '14:30–14:40休息，另有方案', '14:30–14:40[A](https://a.test)', '14:30–14:40<svg/>'):
            with self.subTest(bad=bad):
                self.assertIsNone(answer_chart(sample.replace('14:30–14:40休息', bad), '帮忙排日程', 'timeline'))
        self.assertIsNone(answer_chart(sample.replace('15:30', '24:01'), '计划'))
        self.assertIsNone(answer_chart(sample.replace('15:30', '00:30'), '计划'))
        self.assertIsNone(answer_chart('9:00–10:00开会，10:00–11:00上课。', '怎么安排午饭'))

    def test_same_measurement_bars_and_consecutive_date_trends(self):
        for key in ('fees', 'trend'):
            item = EXAMPLES[key]
            self.assertEqual(answer_chart(item['reply'], item['request'])['kind'], item['visual'])
        prices = answer_chart('年费：甲：120.00元，乙：80.5元。乙更便宜。', '比较年费', 'bars')
        self.assertEqual(prices, {'kind':'bars', 'unit':'元', 'excerpt':'甲：120.00元，乙：80.5元。',
                                  'rows':[{'label':'甲', 'value':'120.00'}, {'label':'乙', 'value':'80.5'}]})
        for labels in (['周一','周二','周三'], ['12月30日','12月31日','1月1日'],
                       ['2024-02-28','2024-02-29','2024-03-01'], ['第1周','第2周','第3周'],
                       ['2024年','2025年','2026年'], ['2025年12月','2026年1月','2026年2月']):
            with self.subTest(labels=labels):
                text = '\n'.join(f'{label}：{i*10}%' for i, label in enumerate(labels))
                chart = answer_chart(text, '增长趋势', 'trend')
                if labels[0] == '12月30日':
                    self.assertIsNone(chart)  # No year is specified for this rollover.
                else:
                    self.assertEqual(chart['kind'], 'trend')
                    self.assertEqual(chart['rows'][0]['value'], '0')

    def test_no_mixed_uncertain_partial_unsafe_or_nonconsecutive_data(self):
        for part in ('甲：1小时', '甲：约100元', '甲：-10元', '甲：100～200元', '甲：20美元',
                     '甲：100元左右', '甲：超出预算', '甲：待核实', '乙：120元', '甲：2e9元',
                     '甲：NaN元', '甲：<svg/>', '甲：100元/天', '甲：1,000元'):
            with self.subTest(part=part):
                self.assertIsNone(answer_chart(part + '，乙：150元，丙：160元。', '比较', 'bars'))
        for example in ('乙：150元，旧数据作废，丙：160元。', '总计：150元，丙：160元。',
                        '甲：0元，乙：0元。', '\x60\x60\x60\n甲：20元，乙：30元。\n\x60\x60\x60',
                        '{"甲":"100元","乙":"200元"}', '甲：10元，乙：12元，丙：价格另议。'):
            with self.subTest(example=example):
                self.assertIsNone(answer_chart(example, '对比', 'bars'))
        for periods in (['周三','周二','周一'], ['1月','3月','4月'], ['2月28日','2月30日','3月1日'],
                        ['第一组','第二组','第三组'], ['2025年','2026年','2028年']):
            text = '，'.join(f'{name}：10人' for name in periods)
            self.assertIsNone(answer_chart(text, '趋势', 'trend'))

    def test_explicit_choices_model_and_user_take_precedence(self):
        example = EXAMPLES['schedule']['reply']
        for choice in ('none', 'bars', 'trend', 'bad', {}, ['timeline'], False):
            self.assertIsNone(answer_chart(example, '安排日程', choice))
        for request in ('只要纯文字', '请不要画图表', '不需要任何可视化', '请只给表格', '直接用一句话说清楚',
                        '只输出 JSON', '帮我翻译：这份计划', 'text only', 'Please do not plot a graph'):
            with self.subTest(request=request):
                self.assertIsNone(answer_chart(example, request, 'timeline'))
        self.assertIsNone(answer_chart('你好，随时可以问我。', '你好'))
        self.assertIsNone(answer_chart('已知甲比乙少花20元。', '比较', 'bars'))
        self.assertIsNone(answer_chart('任务 1：100元\n任务 2：200元', '说一下'))
        self.assertIsNone(answer_chart('甲：13元，乙：14元，丙：10元。', '比较', 'none'))

    def test_only_a_known_selection_survives_in_public_summary(self):
        for choice, expected in [('bars','bars'), ('none','none'), ({'label':'<svg/>','value':7}, 'none')]:
            summary = _summary_details({'recommendation':'乙比较便宜。', 'visual':choice}, set(), [], [])
            self.assertEqual(summary['visual'], expected)
            self.assertEqual(summary['recommendation'], '乙比较便宜。')
        self.assertNotIn('visual', _summary_details({'recommendation':'乙比较便宜。'}, set(), [], []))

    def test_check_totals_against_the_exact_same_day_slots(self):
        sample = EXAMPLES['schedule']['reply']
        for old, new, expected in [('3.5小时', '4小时', '任务合计 210 分钟'), ('260分钟', '200分钟', '全程 260 分钟'),
                                   ('18:20结束', '18:40结束', '18:20'), ('3.5小时', '3小时40分钟', '210 分钟')]:
            with self.subTest(recap=new):
                view = answer_view(sample.replace(old, new), '排日程', 'timeline')
                self.assertNotIn('answer_chart', view)
                self.assertIn(expected, view['schedule_warning'])
        self.assertIn('answer_chart', answer_view(sample.replace('3.5小时', '3小时30分钟'), '排日程', 'timeline'))
        self.assertIn('answer_chart', answer_view(sample + '如果改变安排，18:30结束。', '排日程'))
        self.assertEqual(answer_view(sample, '排日程', 'timeline', latest='只用文字列出'), {})

    def test_two_column_tables_preserve_each_exact_row_and_the_header_unit(self):
        table = '|月份|成交额（万元）|\n|:---|---:|\n|1月|40.5|\n|2月|43.0|\n|3月|52|'
        view = answer_chart('春季有增长。\n\n' + table + '\n\n三月最高。', '画趋势图')
        self.assertEqual((view['kind'],view['title'],view['unit'],view['excerpt']), ('trend','成交额','万元',table))
        self.assertEqual([row['value'] for row in view['rows']], ['40.5','43.0','52'])
        self.assertIsNone(answer_chart(table, '只要表格'))
        for bad in (table.replace('43.0','43美元'), table.replace('52','52元'), table.replace('52','约52'),
                    table.replace('43.0',''), table.replace('52','52|多余列'), table.replace('万元','估算'),
                    table.replace('40.5','35-40'), table + '\n|总计|135.5|', table + '\n\n' + table):
            with self.subTest(bad=bad):
                self.assertIsNone(answer_chart(bad, '画趋势图', 'trend'))
        table = '时间段 | 事项\n---|---\n08:00–09:00 | 阅读\n09:00–09:10 | 休息\n09:10–10:00 | 写作'
        view = answer_chart(table, '安排学习任务')
        self.assertEqual(view['kind'], 'timeline')
        self.assertEqual(view['excerpt'], table)
        self.assertEqual(view['rows'][1]['rest'], True)
        self.assertIsNone(answer_chart(table.replace('09:10–10', '09:05–10'), '安排学习任务'))

    def test_schedule_table_validates_the_whole_row_before_charting(self):
        table = ('| 时间段 | 任务 | 时长 |\n| :--- | --- | ---: |\n'
                 '| **14:00–14:30** | 背单词 | 30 分钟 |\n| 14:30–14:40 | 休息 | 10分 |\n'
                 '| 14:40–15:40 | 复习语法 | 1小时 |')
        chart = answer_chart('按以下顺序复习。\n\n' + table + '\n\n有空再回顾。', '帮我排日程', 'timeline')
        self.assertEqual((chart['kind'], chart['excerpt']), ('timeline', table))
        self.assertEqual([(row['label'], row['end']-row['start'], row['rest']) for row in chart['rows']],
                         [('背单词',30,False),('休息',10,True),('复习语法',60,False)])
        self.assertIsNone(answer_chart(table, '只要表格'))
        self.assertIsNone(answer_chart(table, '帮我安排一下', 'none'))
        self.assertIsNone(answer_chart(table, '帮我安排一下', 'bars'))
        conflict = answer_view(table.replace('10分', '15分钟'), '排个复习计划')
        self.assertNotIn('answer_chart', conflict)
        self.assertIn('10 分钟', conflict['schedule_warning'])
        self.assertIn('15 分钟', conflict['schedule_warning'])
        for old, new in [('时长', '建议'), ('时长', '时长（小时）'), ('时长', '任务'), ('时长', '任务备注'),
                         ('10分', '10'), ('10分', ''), ('10分', '10 或 15 分钟'), ('10分', '约10分'),
                         ('10分', '10分|另一项'), ('复习语法', '复习语法，提交作业'), ('休息', '休息（5分）'),
                         ('背单词', '背单词|重点'), ('14:40–15:40','14:50–15:50')]:
            with self.subTest(new=new):
                self.assertIsNone(answer_chart(table.replace(old, new), '请排计划', 'timeline'))

    def test_distinct_start_and_end_columns_include_all_tasks_without_guessing_units(self):
        table = ('内容 | 开始时间 | 结束时间 | 用时（分钟）\n---|---|---|---\n'
                 '阅读 | 9:00 | 9:30 | 30\n休息 | 9:30 | 9:40 | 10\n精读 | 9:40 | 11:10 | 90')
        short = '\n'.join(line.rsplit('|',1)[0].rstrip() for line in table.splitlines())
        for data in (table, short, table.replace('90', '90分钟')):
            with self.subTest(data=data):
                chart = answer_chart(data, '制定学习计划')
                self.assertEqual(chart['excerpt'], data)
                self.assertEqual([(r['start'],r['end']) for r in chart['rows']],[(540,570),(570,580),(580,670)])
        for data in (table.replace('内容','班级'), table.replace('结束时间', '开始时间'), table.replace('9:00','09:61'),
                     table.replace('9:30 | 9:40','9:30 | 次日9:40'), '跨夜安排\n' + table,
                     table.replace('90','1.5小时'), table.replace('90','90%'), table.replace('阅读','')):
            with self.subTest(data=data):
                self.assertIsNone(answer_chart(data, '帮我排计划', 'timeline'))

    def test_schedule_table_never_hides_the_end_of_a_label(self):
        table = '时间 | 事项\n---|---\n08:00–09:00 | 阅读\n09:00–09:10 | 休息\n09:10–10:00 | 写作，别忘了交稿'
        self.assertEqual(answer_view(table, '安排学习任务'), {})
        amounts = '项目 | 时间\n---|---\n阅读 | 45分钟\n口语 | 30分钟\n写作 | 20分钟'
        self.assertEqual(answer_chart(amounts, '对比三项用时')['kind'], 'bars')

    def test_compare_the_exact_options_only_for_a_decision(self):
        options = [dict(name='甲', tradeoffs='更快，费用更高。', conditions='报价仍待核实。'),
                   dict(name='乙', tradeoffs='更便宜，但要等。')]
        advice = '偏好速度时选甲，否则选乙。'
        for request, choice, expanded in (
            ('帮我选一个。', 'comparison', True), ('比较一下。', None, False),
            ('给个对照表。', None, True), ('What are the trade-offs?', None, False)
        ):
            self.assertEqual(answer_view(advice, request, choice, options=options),
                             {'option_comparison': {'expanded': expanded}})
        for request, choice in (('比较一下', 'none'), ('告诉我', None), ('比较，别给图表', 'comparison'),
                                ('比较方案', 'timeline'), ('只要文字', None), ('比较一下', ['comparison'])):
            self.assertEqual(answer_view(advice, request, choice, options=options), {})
        self.assertEqual(answer_view(advice, '对比', 'comparison', options=options, latest='不要图表'), {})
        for invalid in (None, {}, options[1:], options * 3, options + [None], options + [{}],
                        [options[0], dict(options[1], name='甲')], [options[0], dict(options[1], name='A' * 51)],
                        [options[0], dict(options[1], conditions='[链接](例子)')],
                        [options[0], dict(options[1], tradeoffs=options[0]['tradeoffs'])],
                        [options[0], dict(options[1], tradeoffs='可信\n另一段')]):
            self.assertEqual(answer_view(advice, '比较一下', 'comparison', options=invalid), {})
        self.assertEqual(answer_view(EXAMPLES['fees']['reply'], EXAMPLES['fees']['request'], options=options)
                         ['answer_chart']['kind'], 'bars')

    def test_check_only_directly_comparable_input_without_overwriting_or_rescaling(self):
        original = '基础版：99元/月，标准版：169元/月，进阶版：229元/月'
        sample = EXAMPLES['fees']
        for task in ('比较这些月费。', '画条形图：', '比较三份报价。\n', '比较这3份报价。\n'):
            view = answer_view(sample['reply'], task + original, 'bars')
            self.assertNotIn('answer_chart', view)
            self.assertRegex(view['number_warning'], r'标准版.*169 元/月.*159 元/月')
        table = '|方案|报价（元/月）|\n|---|---|\n|标准版|169|\n|进阶版|229|\n|基础版|99|'
        self.assertIn('number_warning', answer_view(sample['reply'], table, 'bars'))
        for value in (original.replace('169', '159.00'), original.replace('标准版', '升级版'),
                      original.replace('元/月', '美元'), '算出优惠后的价格。' + original, '都增加十元。' + original,
                      'Compare after tax.\n' + original, '原来是' + original, '未核实。' + original):
            self.assertIn('answer_chart', answer_view(sample['reply'], value, 'bars'))
        self.assertIn('answer_chart', answer_view(sample['reply'], original, 'bars', latest='改为159元/月'))
        trend = EXAMPLES['trend']
        self.assertIn('number_warning', answer_view(trend['reply'], '请画折线图。' + trend['reply'].replace('141人','142人'), 'trend'))

    def test_followup_uses_only_the_last_authorized_numeric_source(self):
        source = '基础版：99元/月，标准版：169元/月，进阶版：229元/月'
        reply = EXAMPLES['fees']['reply']
        chart = answer_chart(reply, '画图', 'bars')
        history = [{'role':'user','content':'@Kimi ' + source}, {'role':'assistant','content':'Kimi：' + reply},
                   {'role':'user','content':'请把上面的数据画成柱状图。'}]
        def check():
            return redraw_warning(chart, redraw_reference(history))
        self.assertRegex(check(), '你上一条消息.*169 元/月.*159 元/月')
        for change in ('画个图看看', '原数据别改，帮我画一张折线图', '画成图我看看', '折线图吧',
                       '能不能把刚刚的结果可视化一下', '这个表格我想改成条形图', '用条形图试试',
                       '换成横向柱状图', '这个能画成柱状图吗'):
            history[-1]['content'] = change
            self.assertRegex(check(), '你上一条消息.*169 元/月.*159 元/月')
        self.assertFalse(answer_view(reply, '直接列成表就行', 'bars'))
        for previous in (source.replace('169','159.00'), source.replace('元/月','元/年'),
                         '算出优惠后的价格。' + source, source.replace('标准版','增强版')):
            history[0]['content'] = previous
            self.assertEqual(check(), '', previous)
        history[0]['content'] = '列出月费。'
        history[1]['content'] = 'Kimi：' + source
        self.assertRegex(check(), '上一条回答.*169 元/月.*159 元/月')
        for context in ([], history[-1:], history[-2:], [history[0], history[0], history[-1]]):
            self.assertIsNone(redraw_reference(context))
        for latest in ('假设全部打八折再画柱状图', '请把上面的数据画成图，然后换算成美元。',
                       '换个话题，给我画一张图。','翻译“请画图”', '表里的数已经改了，标准版改为159元/月'):
            history[-1]['content'] = latest
            self.assertIsNone(redraw_reference(history), latest)

    def test_new_display_preference_beats_a_model_visual_even_in_followups(self):
        reply = EXAMPLES['trend']['reply']
        for latest in ('还是文字说吧', '这次只要文字就行', '表格不要了，就用文字', '用表格展示一下',
                       '文字就行，不用做文件', '图表就不用了，原文给我看看', '帮我换成表格看看',
                       '把这些做成表格', 'Can you put that in a table?', '给我个表格就行'):
            self.assertEqual(answer_view(reply, latest, 'trend'), {}, latest)
        for latest in ('请画图，不要用文字', '把上面的数据画成图。', '用表格里的数字做折线图'):
            self.assertIn('answer_chart', answer_view(reply, latest, 'trend'), latest)

    def test_explicit_table_does_not_become_a_chart_or_override_another_request(self):
        from .decision_team_engine import _prepare_request
        from .answer_charts import table_output_requested
        table = '|月份|成交额（万元）|\n|:---|---:|\n|1月|40.5|\n|2月|43.0|\n|3月|52|'
        for request in ('@Kimi 用表格比较四处自习地点，列出骑行时间和费用。', '用表格的形式列出费用',
                        '只给我一张对照表', '把这些整理成表格', '用 Markdown 表格列出月度数据', 'Put this in a table'):
            packet = {'conversation': [dict(role='user', content=request)], 'member': 'Kimi'}
            reply, _, _ = _prepare_request('quick_p2', '答疑', None, packet, '')
            prompt = reply.options['system_instruction']
            self.assertIn('Markdown 表格', prompt, request)
            self.assertNotIn('visual', prompt, request)
            self.assertEqual(answer_view(table, request, 'trend'), {}, request)
        for request in ('如何用表格比较两份文件', '请不要用表格', '“请用表格比较”是什么意思',
                        '帮我翻译：用表格做笔记', '用表格里的数字做折线图', '用表格中的数字求和',
                        '用表格的第二行作答', '用表格比较后再画趋势图', '给我表格，最后只输出 JSON',
                        'Do not put these in a table', '用表格比较，只给文字', '直接写一封感谢信'):
            self.assertFalse(table_output_requested(request), request)
        self.assertIn('answer_chart', answer_view(table, '用表格比较', 'trend', latest='画成折线图'))

    def test_chart_instructions_reach_the_writer_without_changing_simple_or_strict_replies(self):
        from .decision_team_engine import _prepare_request
        from .decision_prompts import synthesis_prompt
        for request in ('你好！', '谢谢', '@Kimi hello', '请用一句话解释失重', '只要文字，比较这三家',
                        '帮我翻译：比较表格', '写一封感谢信', '写一条群通知', 'Write a poem', '只输出 JSON'):
            packet = {'conversation': [dict(role='user', content=request)], 'member': 'Kimi'}
            reply, _, _ = _prepare_request('quick_p1', '答疑', None, packet, '')
            self.assertNotIn('visual', reply.options['system_instruction'], request)
        for key in ('schedule', 'fees', 'trend'):
            packet = {'conversation': [dict(role='user', content=EXAMPLES[key]['request'])], 'member': 'Kimi'}
            reply, enriched, _ = _prepare_request('quick_p1', '答疑', None, packet, '')
            self.assertIn(EXAMPLES[key]['visual'], reply.options['system_instruction'])
            self.assertNotIn('comparison', reply.options['system_instruction'])
            if key == 'schedule':
                self.assertEqual(enriched['schedule_check']['task_minutes'], 210)
        self.assertNotIn('visual', synthesis_prompt({}, allow_view=False))
        self.assertIn('comparison', synthesis_prompt({}))
        self.assertNotIn('visual', synthesis_prompt({}, tradeoff_only=True))

    def test_explain_overlaps_and_duration_conflicts_without_charting_or_silently_fixing_them(self):
        text = '14:00–14:30 阅读，14:25–14:40 休息，14:40–15:30 口语。'
        for goal, kind in (('安排今天的任务',None),('安排下午时间','timeline')):
            view = answer_view(text, goal, kind)
            self.assertNotIn('answer_chart', view)
            self.assertIn('14:00–14:30 与 14:25–14:40 重叠了 5 分钟', view['schedule_warning'])
        for goal in ('这几个班可以并行','周一、周二的安排','不同日期','允许重叠','给我两个备选方案'):
            self.assertEqual(answer_view(text,goal,'timeline'),{})
        self.assertEqual(answer_view(text,'只要文字','timeline'),{})
        self.assertEqual(answer_view(text,'报价比较'),{})
        self.assertEqual(answer_view(text,'排个日程','none'),{})
        for bad in ('14:00–14:30 阅读，14:30–14:40 休息（20分钟），14:40–15:30 口语。',
                    '|时段|事项|\n|---|---|\n|14:00–14:30|阅读|\n|14:30–14:40|休息 (20 min)|\n|14:40–15:30|口语|'):
            view = answer_view(bad,'帮我排日程','timeline')
            self.assertNotIn('answer_chart',view)
            self.assertIn('14:30–14:40 是 10 分钟，标注为 20 分钟',view['schedule_warning'])
        self.assertEqual(answer_view(text.replace('14:25','14:31'),'安排时间','timeline'),{})
