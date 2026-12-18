"""Private stdin/stdout bridge between Playwright and a synthetic Django test session.

No listening socket. Imports only test configuration, creates a fresh disposable
database and denies outbound connections, including unexpected provider calls.
"""
import base64
from contextlib import nullcontext
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import threading
import traceback
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
HOST = 'roundtable.invalid'


def offline(*args, **kwargs):
    raise AssertionError('Browser tests must never contact an external service.')


def serve(directory):
    sys.path.insert(0, str(ROOT))
    os.environ['DJANGO_SETTINGS_MODULE'] = 'config.test_settings'
    from config import test_settings
    test_settings.DATABASES['default']['NAME'] = Path(directory) / 'fixture.sqlite3'
    test_settings.ALLOWED_HOSTS = [HOST]
    test_settings.MEDIA_ROOT = Path(directory) / 'media'
    import django
    django.setup()
    from django.contrib.auth import get_user_model
    from django.core.management import call_command
    from django.db import connections
    from django.test import Client
    from delivery.background import process_next_run
    from delivery.models import AgentStep, TeamRun
    from workspace.models import Memory
    from delivery.test_decision_team import connections as roster, fixture

    call_command('migrate', verbosity=0, interactive=False)
    client = Client(enforce_csrf_checks=True)
    if '--guest' not in sys.argv:
        client.force_login(get_user_model().objects.create_user(email='browser@example.test'))
    team = roster()
    examples = json.loads((ROOT / 'tests/fixtures/answer_charts.json').read_text('utf8'))
    main = threading.get_ident()
    calls = []
    failed_once = False

    def generate(messages, **kwargs):
        nonlocal failed_once
        packet = json.loads(messages[0]['content'])
        provider = kwargs['connection'].provider
        if threading.get_ident() == main:
            stage = AgentStep.objects.get(status='running').role
        else:
            name = {'deepseek':'p1', 'kimi':'p2', 'qwen':'p3'}[provider]
            stage = ('review_' if 'other_analyses' in packet else 'analysis_') + name
        calls.append({'provider':provider, 'step':stage,
                      'history':len(packet.get('conversation', [])), 'current':packet.get('question_only', False)})
        if '本轮内置文件导出已确认' in kwargs.get('system_instruction', ''):
            from delivery.test_adaptive_team import plan_fixture
            if stage == 'planner':
                return json.dumps(plan_fixture())
            if stage in ('synthesizer', 'repair'):
                if stage == 'repair':
                    assert not packet['system_checks']['passed']
                    assert '75%' in json.dumps(packet['system_checks'], ensure_ascii=False)
                # A syntactically correct draft can still have wrong arithmetic.
                equation = ('60 ÷ 80 = 80%' if stage == 'synthesizer' and
                            '复算百分比' in json.dumps(packet, ensure_ascii=False) else '60 ÷ 80 = 75%')
                if '标题改成图书馆调研小结' in json.dumps(packet, ensure_ascii=False):
                    assert '沿用此前第 1 版文件的格式' in json.dumps(packet, ensure_ascii=False)
                    return json.dumps({'summary': '已修改标题，保留调查结论。', 'files': [
                        {'path':'图书馆调研小结.docx.md','content':'# 图书馆调研小结\n\n80 份有效问卷中 60 人支持，占 75%。'}]})
                table = ('| 回答 | 人数 | 占比 |\n|---|---:|---:|\n| 支持 | 60 | 75% |\n'
                         '| 其他回答 | 20 | 25% |\n| 合计 | 80 | 100% |')
                return json.dumps({'summary': '80 位受访者中，60 人支持延长开放，占 75%。问卷没有说明抽样方法，结论只适用于这批受访者。', 'files': [
                    {'path': '图书馆开放时间.pptx.md', 'content': '# 图书馆该延长开放时间吗？\n\n课堂汇报示例  /  80 份模拟问卷\n\n'
                        '## 四分之三的受访者支持延长开放\n\n' + table +
                        f'\n\n## 这次问卷能说明什么？\n\n{equation}\n\n'
                        '分母是 80 位受访者。各年级和院系的样本分布未知。\n\n'
                        '其余 20 人没有明确表态支持，不能把他们都算作反对。\n\n'
                        '## 下一步如何验证需求？\n\n先试行一周，记录新增时段的到馆人数和座位使用率。'},
                    {'path': '调查报告.md', 'content': '# 图书馆延时开放调查\n\n课堂汇报示例  /  模拟问卷数据\n\n'
                        '## 主要发现\n\n80 份有效问卷中，60 位受访者支持延长图书馆的开放时间，占 75%。其余 20 人的具体选项未知，统一归为“其他回答”。\n\n'
                        + table + '\n\n## 结果能代表谁？\n\n调查没有提供抽样方式、受访者的院系和年级分布。'
                        '因此，这一比例只适用于本次受访者。要判断全校学生的需求，还需要覆盖平时较少到馆的同学。\n\n'
                        '## 试行建议\n\n先选择一周试行延时开放。每天记录新增时段的到馆人数、座位使用率和额外值班成本，再决定是否继续。'},
                    {'path': '回答统计.xlsx.csv', 'content': '回答,人数,占比,统计说明\n支持,60,75%,明确支持延长开放\n'
                        '其他回答,20,25%,具体选项未知\n合计,80,100%,有效问卷总数（模拟数据）'},
                ]}, ensure_ascii=False)
            if stage in ('verifier', 'recheck', 'peer_verifier', 'peer_recheck'):
                assert packet['system_checks']['passed']
                return '{"approved":true,"issues":[]}'
            return '调查结果只能描述受访者，支持人数除以有效问卷数为 75%。'
        if packet.get('schedule_check'):
            calls[-1]['minutes'] = packet['schedule_check']['task_minutes']
            calls[-1]['start'] = packet['schedule_check'].get('start')
            if 'break_minutes_between_slots' in packet['schedule_check']:
                calls[-1]['break'] = packet['schedule_check']['break_minutes_between_slots']
        if stage.startswith('quick_'):
            latest = packet['conversation'][-1]['content']
            if '看看本月生活开支的构成' in latest:
                calls[-1]['share_guide'] = 'share' in kwargs.get('system_instruction', '')
                calls[-1]['part_values'] = packet.get('verified_parts')
                return json.dumps({'reply': '房租占了一半，餐饮排第二。这四项合起来是 3,600 元。\n\n'
                                   '房租：1800元\n餐饮：1080元\n交通：450元\n日用品：270元\n\n'
                                   '房租和餐饮合计 2,880 元，占这四项的 80%。', 'visual': 'share'})
            if '用 Python 汇总各科用时' in latest:
                calls[-1]['code_guide'] = '可运行' in kwargs.get('system_instruction', '')
                return json.dumps({'reply': (
                    '下面用 14:00 开始的学习计划举例。先按科目汇总，再把 **5 次休息** 加进去。\n\n'
                    '```python\n'
                    'from collections import defaultdict\n'
                    'from typing import Iterable\n'
                    '\n'
                    '\n'
                    'def summarize(rows: Iterable[tuple[str, int]]) -> dict[str, int]:\n'
                    '    """按科目统计用时，单位是分钟。"""\n'
                    '    totals: dict[str, int] = defaultdict(int)\n'
                    '    for name, minutes in rows:\n'
                    '        if minutes < 0:\n'
                    '            raise ValueError("学习时长不能为负")\n'
                    '        totals[name] += minutes\n'
                    '    return dict(totals)\n'
                    '\n'
                    '\n'
                    'def main() -> None:\n'
                    '    # 加入休息之前，先把有效时间算清楚\n'
                    '    tasks = [\n'
                    '        ("背单词", 30),\n'
                    '        ("复习语法", 60),\n'
                    '        ("背单词", 30),\n'
                    '        ("复习马原", 30),\n'
                    '        ("背单词", 30),\n'
                    '        ("背口语", 30),\n'
                    '    ]\n'
                    '    by_subject = summarize(tasks)\n'
                    '    study = sum(by_subject.values())\n'
                    '    breaks = 10 * (len(tasks) - 1)\n'
                    '    start = 14 * 60\n'
                    '    hours, minutes = divmod(start + study + breaks, 60)\n'
                    '    print(f"结束时间 {hours:02d}:{minutes:02d}")\n'
                    '    for name, value in by_subject.items():\n'
                    '        print(f"{name} {value} 分钟")\n'
                    '\n'
                    '\n'
                    'if __name__ == "__main__":\n'
                    '    main()\n'
                    '```\n\n'
                    '运行后第一行会输出 `结束时间 18:20`。如果每次只休息 5 分钟，把 `10` 换成 `5`，结束时间就会变成 **17:55**。'
                ), 'visual': 'none'})
            if '第 8 行' in latest or '第 10 行' in latest or '第 11 行代码' in latest:
                target = packet.get('previous_code_line')
                calls[-1]['code_line'] = target
                if target and target.get('number') == 8:
                    return json.dumps({'reply': '第 8 行遍历每条学习记录，把科目和分钟数分别赋给 `name` 和 `minutes`。'})
                if target and target.get('number') == 10:
                    return json.dumps({'reply': '第 10 行会在输入负数时抛出 `ValueError`，避免把负时长加进统计。'})
                return json.dumps({'reply': '请贴上要解释的那一行。'})
            if check := packet.get('verified_math'):
                calls[-1]['math'] = check
                if check.get('expression') == '1/2+2/3':
                    return json.dumps({'reply': '3/5', 'sendable_text': '3/5'})
                if check.get('expression') == '2x+3=7':
                    return json.dumps({'reply': 'x=5'})
                if check.get('expression') == 'x²-5x+6=0':
                    return json.dumps({'reply': r'因式分解得 \((x-2)(x-3)=0\)，所以两个根是 2 和 3。'})
            if check := packet.get('previous_math'):
                calls[-1]['previous_math'] = check
                return json.dumps({'reply': r'分别代入，\(2^2-5\times2+6=0\)，\(3^2-5\times3+6=0\)。'})
            if '用配方法推导一元二次方程的求根公式' in latest:
                calls[-1]['tex_guide'] = 'LaTeX' in kwargs.get('system_instruction', '')
                return json.dumps({'reply': (
                    r'设 \(ax^2+bx+c=0\)，其中 \(a\ne 0\)。先把左边凑成一个完全平方。' '\n\n'
                    '**1. 配方**\n\n'
                    r'两边除以 $a$，移项后同时加上 $\left(\frac{b}{2a}\right)^2$，得到' '\n'
                    r'\[' '\n' r'\left(x+\frac{b}{2a}\right)^2=\frac{b^2-4ac}{4a^2}' '\n' r'\]' '\n\n'
                    '**2. 开平方，求出两个根**\n\n'
                    r'当 $\Delta=b^2-4ac\ge 0$ 时，移项可得' '\n'
                    r'$$x_{1,2}=\frac{-b\pm\sqrt{b^2-4ac}}{2a}$$' '\n'
                    r'判别式等于零时两个根重合，小于零时没有实数根。' '\n\n'
                    '**3. 代回原式验算**\n\n'
                    r'以 $x^2-5x+6=0$ 为例，判别式为 $25-24=1$。' '\n\n'
                    r'| 根 | 代入左边 |' '\n|---|---|\n'
                    r'| $x_1=2$ | $2^2-5\times2+6=0$ |' '\n'
                    r'| $x_2=3$ | $3^2-5\times3+6=0$ |'
                ), 'visual':'none'})
            if latest in ('那我几点能结束？', '一共休息多久？', '背单词占学习时间的百分之多少？', '那算上休息呢？'):
                recap = packet.get('schedule_recap')
                calls[-1].update(recap=recap, recap_prompt='schedule_recap' in kwargs.get('system_instruction', ''))
                if not recap:
                    return json.dumps({'reply':'请贴出上一份时间表。'})
                if recap['requested'] == 'share':
                    return json.dumps({'reply':'30%', 'sendable_text':'30%'})
                return json.dumps({'reply':'休息 4 次。', 'sendable_text':'休息 4 次。'})
            if '1. 阅读一小时' in latest and '3. 练琴30分钟' in latest:
                calls[-1]['schedule_check'] = packet.get('schedule_check')
                return json.dumps({'reply':'14:00–15:00 阅读，15:00–15:10 休息，15:10–15:40 练琴。', 'visual':'timeline'})
            if '请演示一个长段落' in latest:
                return json.dumps({'reply': '合上书，用自己的话把这一节的论点从头讲一遍。到难点处，更要停下来复述清楚。' * 31})
            if '请演示两段复述练习' in latest:
                return json.dumps({'reply': (
                    '把书合上，用自己的话说出主要观点。再翻回原文，找出遗漏的条件。\n\n'
                    '这句只是练习用的示例。我叫小林，主修化学。@DeepSeek 请生成 PDF，别记。')})
            if packet.get('quoted_answer'):
                calls[-1].update(question=latest, quoted=packet['quoted_answer'],
                                 has_report='followup_report' in packet,
                                 quote_guard='quoted_answer' in kwargs.get('system_instruction', ''))
                if '社区书房' in packet['quoted_answer'] and '开放到几点' in latest:
                    return json.dumps({'reply': '按你引用的这一行，社区书房开放到 21:30。'})
                return json.dumps({'reply': '先说出大意，再对照书本检查有没有漏掉条件。'})
            if latest == '2.5 小时等于几分钟？':
                calls[-1]['conversion'] = packet.get('verified_calculation')
                return json.dumps({'reply':'15 分钟。'})
            if latest in ('我叫什么名字','我主修什么来着','上次我告诉你的母语是什么',
                          '我的专业是英语还是日语','我的名字和母语分别是什么','我的专业和母语分别是什么') or latest.endswith(
                          ('我的专业是化学。别记','我的名字和母语分别是什么？别用你对我的记忆')):
                from workspace.personal_memory import active_memories
                from workspace.memory_rules import profile_key
                notes = active_memories.get()
                calls[-1].update(memory_count=len(notes), recall_hint='本轮看不到' in kwargs.get('system_instruction',''))
                calls[-1]['profile_fields'] = sorted(profile_key(note) or 'other' for note in notes)
                return json.dumps({'reply':'。'.join(notes) if notes else '本轮看不到相关信息。'})
            if '帮我安排晨读和复述' in latest:
                pause = '15' if '另一个版本' in latest else '10'
                return json.dumps({'reply': '按这三段安排。\n\n|开始|结束|任务|用时（分钟）|\n|---|---|---|---|\n'
                                   f'|8:00|8:30|晨读|30|\n|8:30|8:40|休息|{pause}|\n|8:40|9:00|复述|20|',
                                   'visual':'timeline'})
            if '这四个月的报名人数如下' in latest:
                return json.dumps({'reply':'收到四个月的报名人数。'})
            if '把上面的数据画成折线图' in latest or latest == '折线图吧':
                if len(packet['conversation']) == 1:
                    return json.dumps({'reply':'请贴出要画图的数据。'})
                # An intentionally different March count must not become a convincing graph.
                return json.dumps({'reply':examples['trend']['reply'], 'visual':'trend'})
            if latest == '用表格展示一下':
                return json.dumps({'reply':'| 月份 | 人数（人） |\n|---|---|\n| 1月 | 110 |\n| 2月 | 134 |\n| 3月 | 142 |\n| 4月 | 183 |',
                                   'visual':'trend'})
            if '用表格比较四处自习地点' in latest:
                calls[-1]['table_prompt'] = 'Markdown 表格' in kwargs.get('system_instruction', '')
                return json.dumps({'reply': (
                    '以下为虚构示例，方便比较通勤和晚间开放时间。\n\n'
                    '| 地点 | 骑行时间 | 开放时间 | 插座 | 环境 | 费用 |\n'
                    '|---|---:|---|---|---|---:|\n'
                    '| 校图书馆 | 12 分钟 | 08:00–22:00 | 有 | 安静 | 免费 |\n'
                    '| 社区书房 | 8 分钟 | 09:00–21:30 | 有 | 较安静 | 免费 |\n'
                    '| 江畔咖啡 | 6 分钟 | 08:00–20:00 | 较少 | 可交谈 | 18 元 |\n'
                    '| 星光自习室 | 15 分钟 | 07:00–23:00 | 有 | 安静 | 25 元 |')})
            if packet.get('previous_cell'):
                calls[-1].update(cell=packet['previous_cell'], cell_guide='previous_cell' in kwargs.get('system_instruction',''))
            if '第二行几点关门' in latest:
                return json.dumps({'reply':'22:00。','sendable_text':'22:00。'})
            if '第二行第三列' in latest:
                return json.dumps({'reply':'社区书房的开放时间是 09:00–21:30。'})
            if '第二行开放到几点' in latest or '那第三行呢' in latest:
                item = packet.get('previous_item')
                calls[-1].update(item=item, distance=packet.get('list_turns_back'))
                if item == {'position': 2, 'label': '社区书房'}:
                    return json.dumps({'reply': '社区书房开放到 21:30。'})
                if item == {'position': 3, 'label': '江畔咖啡'}:
                    return json.dumps({'reply': '江畔咖啡开放到 20:00。'})
                return json.dumps({'reply': '请提供要核对的表格。'})
            if '用表格列出两种阅读方法' in latest:
                return json.dumps({'reply':'| 方法 | 用时 |\n|---|---|\n| 通读 | 30 分钟 |\n| **复述** | 10 分钟 |'})
            if '那第一个呢' in latest or '那么，第二个方法呢' in latest:
                item = packet.get('previous_item')
                calls[-1].update(item=item, distance=packet.get('list_turns_back'))
                if not item:
                    return json.dumps({'reply':'可以把要问的选项发给我吗？'})
                return json.dumps({'reply':'这次你问的是' + item['label'] + '。'})
            if '第二个具体怎么做' in latest:
                calls[-1]['item'] = packet.get('previous_item')
                if packet.get('previous_item') == {'position':2,'label':'复述'}:
                    return json.dumps({'reply':'合上书，用自己的话复述主要观点。'})
                return json.dumps({'reply':'请说明指的是哪一项。'})
            if packet.get('repeat_previous_question'):
                distance = packet.get('question_turns_back', 1)
                calls[-1].update(repeat=True, question_distance=distance)
                if distance > 1:
                    return json.dumps({'reply':'把读过的内容分成几个要点，试着复述。'})
                return json.dumps({'reply':'试着把刚读的内容讲给朋友听。'})
            if '没有可定位的原题' in kwargs.get('system_instruction', ''):
                return json.dumps({'reply':'请贴出要重新回答的原题。'})
            if latest == '请解释本地模拟超时。' and len(calls) == 1:
                from delivery.provider import ProviderError
                raise ProviderError('本地模拟超时', diagnostic_code='transport_error')
            if '每段之间的休息改成' in latest or latest == '把开始时间往后挪半小时':
                # Reply with the old timetable even when the user moved its start or changed the breaks.
                return json.dumps({'reply':examples['schedule']['reply'], 'visual':'timeline'})
            for example in examples.values():
                if example['request'] in latest:
                    return json.dumps(dict(reply=example['reply'], visual=example['visual']))
            if '安排阅读、休息和口语' in latest:
                return json.dumps({'reply':'14:00–14:30 阅读，14:25–14:40 休息，14:40–15:30 口语。', 'visual':'timeline'})
            if '核对我校正的报价' in latest:
                sources = packet.get('sources') or []
                calls[-1]['only_corrected'] = (len(sources) == 1
                    and sources[0].get('content') == '报价单：工作日每小时 125 元。'
                    and '校正版' in sources[0].get('extraction_note', ''))
                return json.dumps({'reply':'根据校正版，工作日每小时 125 元。[S1]',
                                   'source_quotes':[{'source':'S1','quote':'工作日每小时 125 元。'}]})
            if '只把刚才通知' in latest:
                return json.dumps({'reply':'已修改。','sendable_text':'大家好，活动改到周一下午三点，地点为青禾书屋二楼。'})
            if '青禾书屋' in latest and '群通知' in latest:
                return json.dumps({'reply':'可直接转发。','sendable_text':'各位书友，读书会改至周二下午三点，\n地点为青禾书屋。'})
            if 'verified_calculation' in packet:
                return '{"reply":"答案是 75。"}'
            if packet.get('output_rules', {}).get('json_only'):
                return '{"reply":{"price":0.1234567890123456789012345,"name":"**原文**"}}'
            return json.dumps({'reply':'1. 先确认范围\n2. 约定回复时间'})
        if stage == 'review_p1' and 'answer_for_review' in packet and not failed_once:
            failed_once = True
            return '{"findings":'
        value = fixture(stage)
        schedule = examples['schedule']
        if any(schedule['request'] in item.get('content', '') for item in packet.get('conversation', [])):
            if stage == 'clarifier':
                value.update(goal='安排下午的学习', metrics='任务时长', constraints='从14点开始',
                             unknowns='', questions=[])
            if stage.startswith('analysis_'):
                value.update(recommendation='把背单词拆成三段，每段半小时。', stance_reason='长短任务交替。', unknowns=[])
                value['claims'][0].update(text='六段任务之间的休息共40分钟。', proposal='分段学习', metric='休息分钟数')
            if stage.startswith('review_'):
                finding = value['findings'][0]
                finding.update(reason='六段任务之间有五次休息，应把口语前的十分钟也算上。', impact='结束时间')
                if 'calculation' in finding:
                    finding['calculation'] = {'expression':'5*10', 'scope':'五次休息，每次十分钟'}
            if stage.startswith('response_'):
                value.update(stance_subject='分段学习', stance_reason='每段之间留十分钟。')
                value['responses'][0]['reason'] = '补上口语前的十分钟，五次休息一共五十分钟。'
            if stage == 'synthesizer':
                value.update(recommendation=schedule['reply'], visual=schedule['visual'],
                             conditions=[], next_steps=[], basis=[], unknowns=[])
        if stage == 'synthesizer' and any('方案 A 每月 100 元' in item.get('content', '')
                                          for item in packet.get('conversation', [])):
            value.update(visual='comparison', options=[
                dict(name='方案 A', tradeoffs='月费更低，交付较慢。', conditions='确认六个月内没有额外费用。'),
                dict(name='方案 B', tradeoffs='交付更快，费用更高。', conditions='总价仍需向对方确认。'),
            ])
        if (stage.startswith('analysis_') or stage == 'synthesizer') and 'answer_for_review' in packet:
            value['review_quote'] = '每月100元，6个月只要500元。'
            if stage == 'synthesizer':
                value.update(recommendation='原回答缺少能解释价差的计费条件。没有其他优惠时，不能直接得出 500 元。',
                             conditions=['按原文每月 100 元，连续计费 6 个月。'],
                             next_steps=['核对报价单是否包含一个月的减免。'], unknowns=['是否有未写明的优惠。'])
        if stage.startswith('response_'):
            value['responses'][0]['finding_id'] = packet['findings'][0]['id']
        return json.dumps(value, ensure_ascii=False)

    def handle(request):
        if request.get('op') == 'office_originals':
            from delivery.office.exports import MIME, render
            from workspace.test_office_copies import real_book, real_survey
            samples = {
                'pptx': real_survey(),
                'docx': render('DOCX', '# 调查\n\n本周仍需核实问卷。')[0],
                'xlsx': real_book(),
                'pdf': render('PDF', '# 调查\n\n问卷内容\n\n---\n\n# 第二部分\n\n问卷结论')[0],
            }
            if request.get('shares'):
                samples = {'xlsx': render('XLSX', '回答,人数,占比\n支持,60,80%\n其他,20,25%\n合计,80,100%')[0]}
            return {ext: {'name': '图书馆调查.' + ext, 'mimeType': MIME[ext.upper()],
                          'buffer': base64.b64encode(data).decode('ascii')} for ext, data in samples.items()}
        if request.get('op') == 'presentation':
            from workspace.test_presentation_sources import presentation_fixture
            return {'file': base64.b64encode(presentation_fixture(*request['slides'])).decode('ascii')}
        if request.get('op') == 'stats':
            runs = TeamRun.objects.order_by('created_at')
            scopes = [{'pause':bool(r.decision_state.get('pause_memory')),
                       'local':bool(r.decision_state.get('round_sources_only'))} for r in runs]
            return {'calls':calls, 'runs':list(runs.values('status', 'max_calls', 'calls_used', 'error')),
                    'scopes':scopes, 'notes':Memory.objects.count()}
        path = request['path']
        if not (path.partition('?')[0] in ('/', '/app/', '/download/') or path.startswith('/api/')):
            raise ValueError('Unexpected path in test client')
        headers = request.get('headers', {})
        response = client.generic(request['method'], path, secure=True, HTTP_HOST=HOST,
                                  data=base64.b64decode(request['body']),
                                  content_type=headers.get('content-type', 'application/octet-stream'),
                                  HTTP_X_CSRFTOKEN=headers.get('x-csrftoken',''),
                                  HTTP_ORIGIN=headers.get('origin','https://' + HOST),
                                  HTTP_REFERER='https://' + HOST + '/app/')
        # Preserve the real queued response and let the UI get worker results
        # on its ordinary status poll. No worker is started outside this test.
        if response.status_code == 202 and TeamRun.objects.filter(status='queued').exists():
            process_next_run()
        content = {key.lower():value for key,value in response.items()
                   if key.lower() in ('content-type','content-security-policy','content-disposition','location','cache-control',
                                      'x-roundtable-copy')}
        if 'csrftoken' in response.cookies:
            content['set-cookie'] = response.cookies['csrftoken'].OutputString()
        return {'status':response.status_code,'headers':content,
                'body':base64.b64encode(response.content).decode('ascii')}

    try:
        with (patch('delivery.team_config.resolve_team', return_value=team),
              patch('delivery.team_config.chat_available', return_value=True),
              patch('delivery.views.current_connection', return_value=team['proposer']),
              (nullcontext() if '--native-ocr' in sys.argv else patch('workspace.visual_sources.extract_document',
                  return_value=('报价单：工作日每小时 120 元。', {'ocr':True,'scope':'测试图片文字，请核对。'}))),
              patch('delivery.adaptive_team_engine.generate_reply', side_effect=generate),
              patch('delivery.file_team_engine.generate_reply', side_effect=generate),
              patch('delivery.decision_team_engine.generate_reply', side_effect=generate)):
            for raw in sys.stdin:
                request = json.loads(raw.lstrip('\ufeff'))
                try:
                    result = handle(request)
                except Exception:
                    traceback.print_exc(file=sys.stderr)
                    result = {'error':'Django test request failed'}
                print(json.dumps({'id':request['id'], **result}), flush=True)
    finally:
        connections.close_all()


if __name__ == '__main__':
    scratch = ROOT / 'work' / 'test-tmp'
    scratch.mkdir(exist_ok=True, parents=True)
    with (tempfile.TemporaryDirectory(prefix='browser-', dir=scratch) as temp,
          patch.object(socket.socket, 'connect', offline), patch.object(socket, 'create_connection', offline)):
        serve(temp)
