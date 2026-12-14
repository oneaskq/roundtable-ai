from django.test import SimpleTestCase

from .answer_charts import answer_view
from .schedule_checks import schedule_check
from .test_answer_charts import EXAMPLES


class ScheduleChecksTests(SimpleTestCase):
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
