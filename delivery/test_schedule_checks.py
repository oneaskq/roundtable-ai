import json
from pathlib import Path

from django.test import SimpleTestCase

from .answer_charts import answer_view
from .schedule_checks import checked_recap_reply, revised_schedule, schedule_check, schedule_recap
from .test_answer_charts import EXAMPLES


class ScheduleChecksTests(SimpleTestCase):
    def test_share_of_one_subject_is_calculated_from_the_requested_denominator(self):
        sample = EXAMPLES['schedule']
        checks = json.loads((Path(__file__).resolve().parents[1] / 'tests/fixtures/schedule_shares.json').read_text('utf8'))
        pair = [{'role':'user', 'content':sample['request']}, {'role':'assistant', 'content':sample['reply']}]
        for question, label, minutes, active, elapsed in checks['queries']:
            result = schedule_recap(pair + [{'role':'user', 'content':question}])
            expected = dict(label=label, minutes=minutes)
            if active:
                expected['tasks'] = active
            if elapsed:
                expected['elapsed'] = elapsed
            self.assertEqual(result and result.get('share'), expected, question)
        for question in checks['skip']:
            self.assertIsNone(schedule_recap(pair + [{'role':'user', 'content':question}]), question)

    def test_switching_share_basis_never_uses_the_models_numbers_or_an_unrelated_subject(self):
        sample = EXAMPLES['schedule']
        pair = [{'role':'user', 'content':sample['request']}, {'role':'assistant', 'content':sample['reply']}]
        question = {'role':'user', 'content':'背单词占学习时间多少？'}
        reply = {'role':'assistant', 'content':'这个占 30%'}
        next_turn = {'role':'user', 'content':'那算上休息呢？'}
        recap = schedule_recap(pair + [question, reply, next_turn])
        self.assertEqual(recap['share'], {'label':'背单词', 'minutes':90, 'elapsed':'34.6%'})
        reverse = [dict(question,content='@Kimi 背单词占全程多少？'), reply, dict(next_turn,content='不计入休息呢')]
        self.assertEqual(schedule_recap(pair + reverse)['share'], {'label':'背单词','minutes':90,'tasks':'42.9%'})
        for turns in ([question, reply], pair, pair + [dict(question,content='下午几点结束？'),reply],
                      pair + [question, dict(reply,content='改到 15:00 开始，占 30%')],
                      pair + [dict(question,quoted_answer='引用材料'),reply],
                      pair + [question, dict(reply,content='请给出之前的日程。')],
                      pair + [question,reply,next_turn,reply]):
            self.assertIsNone(schedule_recap(turns + [next_turn]))

    def test_share_only_checks_one_exact_unqualified_number_at_its_display_precision(self):
        sample = EXAMPLES['schedule']
        pair = [{'role':'user', 'content':sample['request']}, {'role':'assistant', 'content':sample['reply']}]
        recap = schedule_recap(pair + [{'role':'user', 'content':'背单词占学习时间多少？'}])
        for value in ('43%', '42.9％', '背单词占比是 42.9%。', '约 30%', '之前是 30%，现在是 43%。', '42.86%', '30 分钟'):
            self.assertEqual(checked_recap_reply(value,recap), value)
        for value in ('30%', '42%', '背单词占比为 42.8%。'):
            self.assertIn('90 分钟，占任务时间 210 分钟的 42.9%',checked_recap_reply(value,recap))
        both = schedule_recap(pair + [{'role':'user', 'content':'背单词占比多少？'}])
        self.assertEqual(checked_recap_reply('30%',both),'30%')

    def test_lookup_matches_the_visible_table_and_named_task_without_treating_it_as_work_done(self):
        sample = EXAMPLES['schedule']
        previous = [{'role':'user', 'content':'@Kimi ' + sample['request']}, {'role':'assistant', 'content':sample['reply']}]
        for field, questions in sample['lookups'].items():
            for question in questions:
                result = schedule_recap(previous + [{'role':'user', 'content':question}])
                if field == 'skip':
                    self.assertIsNone(result, question)
                    continue
                expected = dict(requested=field, start='14:00', end='18:20', task_minutes=210, break_count=5,
                                break_minutes=50, elapsed_minutes=260)
                if field == 'named_task':
                    expected['named_task'] = {'label':'背单词', 'minutes':90}
                self.assertEqual(result, expected, question)

    def test_lookup_refuses_unshared_old_conflicting_or_quoted_schedules(self):
        sample = EXAMPLES['schedule']
        first = {'role':'user', 'content':sample['request']}
        previous = {'role':'assistant', 'content':sample['reply']}
        last = {'role':'user', 'content':'那我几点能结束？'}
        change = {'role':'user', 'content':'每次休息改成5分钟。'}
        for context in ([], [previous], [first, first], [first, previous, change, previous],
                        [first, previous, dict(change,content='换个主题'), previous],
                        [dict(first,quoted_answer='旧的安排'), previous], [dict(first,content='我应该怎么安排？'),previous],
                        [first, dict(previous,content=sample['reply'].replace('18:20结束','18:30结束'))],
                        [first, dict(previous,content=sample['reply'].replace('复习语法','预习文章'))]):
            self.assertIsNone(schedule_recap(context + [last]))
        change['content'] = '每次休息改成10分钟。'
        self.assertEqual(schedule_recap([first, previous, change, previous, last])['end'], '18:20')

    def test_only_check_explicit_short_answers_in_the_matching_dimension(self):
        sample = EXAMPLES['schedule']
        for field, raw, expected in (
                ('end','17:30 结束。','18:20'), ('breaks','休息 4 次。','5 次'), ('breaks','共 40 分钟。','50 分钟'),
                ('task_minutes','任务共 260 分钟。','210 分钟'), ('elapsed_minutes','全程 210 分钟。','260 分钟'),
                ('named_task','背单词共 30 分钟。','90 分钟')):
            recap = schedule_recap([{'role':'user', 'content':sample['request']},
                                    {'role':'assistant', 'content':sample['reply']},
                                    {'role':'user', 'content':sample['lookups'][field][0]}])
            corrected = checked_recap_reply(raw, recap)
            self.assertIn(expected, corrected)
            self.assertIn('不符', corrected)
            for other in ('按上一份时间表，18:20 结束。','预计 17:00 结束。','17:00 之前能完成吗？',
                          '如果不休息，17:30 结束。','每次 10 分钟。','大约 60 分钟。','口语共 30 分钟。','“5 次”'):
                self.assertEqual(checked_recap_reply(other, recap),other)

    def test_numbered_and_bulleted_lists_keep_the_time_and_decimal_durations(self):
        expected = schedule_check('从下午两点开始，阅读一个半小时，写作半小时。')
        for text in (
            '下午两点开始：\n1. 阅读1.5小时\n2. 写作30分钟',
            '@Kimi 14:00 开始：\n- 阅读1小时30分钟\n- 写作半小时',
            '14：00 开始，\n（1）阅读一个半小时\n（2）写作30分钟',
            '从下午两点开始：\n1）阅读90分钟\n2）写作30分钟',
            '从14:00 开始，1.5小时阅读、30分钟写作',
            '今天从下午两点开始阅读一小时半，写作半个小时。',
            '今天下午两点开始阅读一小时半，写作半个小时。',
            '下午2点先阅读1.5小时，再写作半小时。',
            '现在是下午两点，\n• 阅读一个半小时\n• 写作半小时',
        ):
            self.assertEqual(schedule_check(text), expected, text)
        for text in ('两点开始，阅读半小时，写作半小时。', '14:00，阅读半小时，写作半小时。'):
            self.assertNotIn('start', schedule_check(text))
        for text in ('14:00 开始：\n1. 阅读约半小时\n2. 写作半小时', '阅读1.25小时左右，写作半小时'):
            self.assertIsNone(schedule_check(text))

    def test_only_an_exact_subset_can_identify_a_missing_task(self):
        request = '从下午两点开始，阅读一小时，写作半小时，练琴半小时。'
        plan = '14:00–15:00 阅读，15:00–15:10 休息，15:10–15:40 练琴。'
        view = answer_view(plan, request, 'timeline')
        self.assertIn('写作', view['schedule_warning'])
        self.assertIn('30 分钟', view['schedule_warning'])
        self.assertNotIn('answer_chart', view)
        for goal in (request + '只安排阅读和练琴。', request + '写作是可选的。'):
            self.assertNotIn('schedule_warning', answer_view(plan, goal, 'timeline'))
        self.assertIn('answer_chart', answer_view(plan.replace('练琴','练习和写作'), request, 'timeline'))
        self.assertNotIn('schedule_warning', answer_view(plan, request, 'none'))
        self.assertEqual(answer_view(plan, request + '不要画图。', 'timeline'), {})

    def test_relative_task_edits_are_bounded_by_the_actual_task_name_and_duration(self):
        request = '14:00 开始：\n1. 复习语法一小时\n2. 写作半小时。每段之间休息10分钟。'
        def changed(*edits):
            return revised_schedule([{'role': 'user', 'content': s} for s in (request, *edits)])
        plan = changed('复习语法少 15 分钟', '写作多半小时，其他不变', '每次休息改为5分钟。')
        self.assertEqual([t['minutes'] for t in plan['tasks']], [45, 60])
        self.assertEqual(plan['earliest_end_with_breaks'], '15:50')
        for edit in ('写作少30分钟', '写作多 16 小时', '语法少15分钟', '写作少15分钟可以吗？', '少30分钟'):
            self.assertIsNone(changed(edit))

    def test_minimum_end_and_colloquial_changes_use_only_explicit_user_constraints(self):
        text = '从下午两点开始，背单词一个半小时，复习语法一小时，复习马原半小时，背口语半小时。请把背单词拆成三段。'
        original = {'role':'user', 'content':text + '相邻两段之间休息10分钟。'}
        self.assertEqual(schedule_check(original['content'])['earliest_end_with_breaks'], '18:20')
        def adjust(*changes):
            return revised_schedule([original] + [dict(role='user',content=c) for c in changes])
        for change in ('休息改成五分钟', '每次休息改为5分钟，其他不变', '休息换成5分钟吧', '把休息时间缩短到5分钟',
                       '不用每次休息十分钟，五分钟就行'):
            self.assertEqual(adjust(change)['earliest_end_with_breaks'], '17:55', change)
        for change in ('那就从15:00开始吧', '开始时间改成下午三点', '能改到下午3点开始吗？'):
            self.assertEqual(adjust(change)['earliest_end_with_breaks'], '19:20', change)
        self.assertEqual(adjust('背单词缩短到一小时，别的照旧')['earliest_end_with_breaks'], '17:50')
        for change in ('把休息去掉吧', '中间不用休息'):
            plan = adjust('休息换成5分钟吧', change)
            self.assertEqual(plan['break_minutes_between_slots'], 0)
            self.assertNotIn('earliest_end_with_breaks', plan)
            self.assertEqual(plan['earliest_end_without_breaks'], '17:30')
            view = answer_view(EXAMPLES['schedule']['reply'], change, 'timeline', schedule=plan)
            self.assertIn('不休息', view['schedule_warning'])
            self.assertNotIn('answer_chart', view)
        self.assertIsNone(revised_schedule([dict(original,content=text),dict(role='user',content='休息改成五分钟')]))
        for unclear in ('休息时间一共五分钟', '你觉得可以不要休息吗？', '取消休息，或改成10分钟', '那就从三点开始吧',
                        '不用每次休息二十分钟，五分钟就行'):
            self.assertIsNone(adjust(unclear), unclear)

    def test_adjacent_user_edits_recompute_deadlines_without_using_assistant_times(self):
        earlier = '@Kimi 从下午两点开始，阅读一小时，练琴半小时。相邻两段之间休息 10 分钟。'
        turns = [{'role':'user', 'content':earlier},
                 {'role':'assistant', 'content':'把阅读改成三小时。'},
                 {'role':'user', 'content':'按上面的日程，把每段之间的休息改成 5 分钟。'}]
        plan = revised_schedule(turns)
        self.assertEqual(plan['task_minutes'], 90)
        self.assertEqual(plan['break_minutes_between_slots'], 5)
        self.assertEqual(plan['earliest_end_without_breaks'], '15:30')
        stale = '14:00–15:00 阅读，15:00–15:10 休息，15:10–15:40 练琴。'
        caution = answer_view(stale, turns[-1]['content'], 'timeline', schedule=plan)
        self.assertNotIn('answer_chart', caution)
        self.assertIn('休息 5 分钟', caution['schedule_warning'])
        self.assertIn('answer_chart', answer_view(stale.replace('15:10','15:05').replace('15:40','15:35'),
                                                turns[-1]['content'], 'timeline', schedule=plan))
        turns.extend([{'role':'user','content':'其他不变，改成下午三点开始。'},
                      {'role':'user','content':'把练琴改成45分钟，其他不变。'}])
        changed = revised_schedule(turns)
        self.assertEqual(changed['start'], '15:00')
        self.assertEqual(changed['task_minutes'], 105)
        self.assertEqual(changed['earliest_end_without_breaks'], '16:45')
        self.assertEqual(changed['break_minutes_between_slots'], 5)
        self.assertEqual(schedule_check('下午两点开始，阅读一小时，练琴半小时。')['start'],'14:00')

    def test_schedule_edits_stop_at_new_topics_or_ambiguous_or_infeasible_adjustments(self):
        plan = {'role':'user', 'content':'下午两点开始，阅读一小时，练琴半小时。'}
        change = {'role':'user', 'content':'每段之间休息改成 5 分钟。'}
        self.assertIsNone(revised_schedule([change]))
        self.assertIsNone(revised_schedule([dict(plan,role='assistant'), change]))
        self.assertIsNone(revised_schedule([plan, {'role':'user','content':'解释一下月食'}, change]))
        self.assertIsNone(revised_schedule([plan] + [change] * 4))
        for invalid in ('如果阅读改成45分钟呢？', '练琴改成大约20分钟', '改为两点开始。', '把跳舞改成60分钟',
                        '改成23:45开始', '每段之间休息改成90分钟', '“阅读改成30分钟”', '休息五分钟够吗？'):
            self.assertIsNone(revised_schedule([plan, dict(change,content=invalid)]), invalid)

    def test_relative_edits_use_the_authorized_start_and_one_named_task_only(self):
        original = '从下午两点开始，阅读一小时，口语半小时。相邻两段之间休息10分钟。'
        def adjust(*edits, request=original):
            turns = [{'role':'user','content':request}]
            for edit in edits:
                turns.extend([{'role':'assistant','content':'几点开始由你决定，我猜是晚上八点。'},
                              {'role':'user','content':edit}])
            return revised_schedule(turns)

        changed = adjust('把开始时间往后挪半小时', '其他安排不变，口语多加十分钟', '我改主意了，休息只要五分钟')
        self.assertEqual(changed['start'], '14:30')
        self.assertEqual(changed['task_minutes'], 100)
        self.assertEqual(changed['earliest_end_with_breaks'], '16:15')
        self.assertEqual(changed['tasks'][1]['minutes'], 40)
        self.assertEqual(adjust('开始时间提前一小时', '阅读减少15分钟')['earliest_end_with_breaks'], '14:25')
        self.assertEqual(adjust('15:30 开始，给个新版')['earliest_end_with_breaks'], '17:10')
        for edit in ('中间我不打算休息', '休息去掉，几点能结束？'):
            plan = adjust(edit)
            self.assertEqual(plan['break_minutes_between_slots'], 0)
            self.assertEqual(plan['earliest_end_without_breaks'], '15:30')
        for edit in ('先推迟一小时', '如果开始时间提前半小时呢', '开始时间推后十小时', '口语少用半小时',
                     '说话增加一分钟', '阅读增加大概20分钟', '阅读增加0.33小时', '口语多加十分钟，阅读少用十分钟',
                     '“开始时间往后挪半小时”', '请翻译：口语多加十分钟', '明天口语多加十分钟'):
            self.assertIsNone(adjust(edit), edit)
        self.assertIsNone(adjust('开始时间推后半小时',request='阅读一小时，口语半小时。'))
        self.assertIsNone(adjust('开始时间提前半小时',request='从00:15开始，阅读一小时，口语半小时。'))
        self.assertIsNone(adjust('开始时间往后挪半小时',request='从22:15开始，阅读一小时，口语半小时。'))

    def test_afternoon_in_natural_chinese(self):
        sample = EXAMPLES['schedule']
        plan = schedule_check(sample['request'])
        self.assertEqual(plan, {
            'start': '14:00', 'earliest_end_without_breaks': '17:30', 'task_minutes': 210,
            'tasks': [{'label': name, 'minutes': minutes} for name, minutes in (
                ('背单词', 90), ('复习语法', 60), ('复习马原', 30), ('背口语', 30))]})
        self.assertIn('answer_chart', answer_view(sample['reply'], sample['request']))

    def test_explicit_task_labels_accept_order_and_exact_units(self):
        for request, minutes, end in (
                ('从15:30开始，背单词90分钟，再写作30分钟，复习语法一小时。', 180, '18:30'),
                ('现在上午九点半，运动半个小时，读书一小时半。', 120, '11:30'),
                ('从晚上七点开始，准备资料四十五分钟，写作一小时十五分钟。', 120, '21:00'),
                ('安排好以下工作：背单词1.5小时、口语半小时', 120, None),
                ('请规划一下：读书30分钟，运动60分钟。', 90, None),
                ('从08:30开始，上课45分钟，练琴：0.75小时', 90, '10:00'),
                ('从两点开始，阅读一个半小时，半小时跑步', 120, None),
                ('从23:30开始，运动30分钟，冲澡十五分钟', 45, None)):
            with self.subTest(request=request):
                plan = schedule_check(request)
                self.assertIsNotNone(plan)
                self.assertEqual(plan['task_minutes'], minutes)
                self.assertEqual(plan.get('earliest_end_without_breaks'), end)

    def test_no_inferred_schedule_when_the_numbers_are_ambiguous(self):
        for text in ('我上周花了半小时，下周花一小时。', '写作半小时，游泳半小时，游泳半小时。',
                     '我只有半小时，背单词半小时，口语半小时', '游泳一小时，休息半小时。', '游泳一小时，慢跑半小时左右。',
                     '学习至少半小时，写作半小时。', '如果用半小时收拾东西，能否再用半小时洗衣服？', '阅读0.333小时，写作半小时。',
                     '翻译：阅读一小时，跑步半小时。', '不要阅读一小时，改为练琴半小时。', '“阅读一小时，跑步半小时。”是什么意思？',
                     '阅读半小时同时跑步半小时', '英语和法语各半小时，背单词一小时。', '昨天阅读一小时，今天跑步半小时。'):
            with self.subTest(text=text):
                self.assertIsNone(schedule_check(text))

    def test_show_the_user_an_exact_gap_without_silently_rewriting_a_schedule(self):
        request = '从下午两点开始，阅读一小时，练琴半小时。'
        plan = '14:00–14:30 阅读，14:30–14:40 休息，14:40–15:10 练琴。'
        view = answer_view(plan, request, 'timeline')
        self.assertNotIn('answer_chart', view)
        self.assertIn('阅读', view['schedule_warning'])
        self.assertIn('60 分钟', view['schedule_warning'])
        self.assertIn('30 分钟', view['schedule_warning'])
        # A later correction supersedes the old time. Renamed activities may
        # combine tasks and therefore cannot yield an exact mismatch claim.
        self.assertIn('answer_chart', answer_view(plan, request, 'timeline', latest='阅读改为半小时'))
        self.assertIn('answer_chart', answer_view(plan.replace('阅读','读书'), request, 'timeline'))
        early = '13:30–14:30 阅读，14:30–14:40 休息，14:40–15:10 练琴。'
        self.assertIn('早于你给出的 14:00', answer_view(early, request)['schedule_warning'])

    def test_separate_breaks_and_repeated_slots_from_the_study_example(self):
        goal = ('从下午两点开始，背单词一个半小时，复习语法一小时，复习马原半小时，背口语半小时。'
                '请把背单词拆成三段。\n相邻两段之间休息 10 分钟。请帮我排成时间表。')
        reply = EXAMPLES['schedule']['reply']
        plan = schedule_check(goal)
        self.assertEqual(plan['task_minutes'], 210)
        self.assertEqual(plan['earliest_end_without_breaks'], '17:30')
        self.assertEqual(plan['tasks'][0], {'label':'背单词', 'minutes':90, 'segments':3})
        self.assertEqual(plan['break_minutes_between_slots'], 10)
        self.assertIn('answer_chart', answer_view(reply, goal, 'timeline'))
        for alternate, wanted in (('十五','15'), ('5','5')):
            view = answer_view(reply, goal.replace('10', alternate), 'timeline')
            self.assertIn('休息 ' + wanted + ' 分钟', view['schedule_warning'])
            self.assertIn('14:30', view['schedule_warning'])
            self.assertNotIn('answer_chart', view)
        changed = answer_view(reply, goal.replace('三段', '两段'), 'timeline')
        self.assertIn('2 段', changed['schedule_warning'])
        for invalid in (goal.replace('10','5 到 15'), goal.replace('10','大约十'), goal.replace('10','90'),
                        goal + '每段之间休息二十分钟。', goal.replace('三段','二十段'), goal.replace('把背单词','把口语')):
            self.assertIsNone(schedule_check(invalid))
