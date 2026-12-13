"""Make a local, shuffled evaluation packet. Never calls a model or reads live accounts."""
import argparse
import json
from pathlib import Path
import re
from secrets import SystemRandom
from statistics import median
from tempfile import mkdtemp

from . import decision_trials as trials
from .roundtable_acceptance import TrialError, save_new


def answer(result):
    """Compare what the last answer says, not the length of the accompanying report."""
    if not result['valid']:
        return None
    turn = result['turns'][-1]
    decision = turn['decision']
    advice = decision.get('summary', {}).get('recommendation') or decision.get('concise_reply') or turn['final']
    draft = decision.get('sendable_text')
    if draft and draft not in advice:
        advice = advice.rstrip() + '\n' + draft
    return re.sub(r'^(?:DeepSeek|Kimi)[：:]\s*', '', advice.strip(), flags=re.M)


def collect(row, series, arm):
    spec = trials.protocol(row, arm, series)
    folder = trials.OUTPUT / series / (row['id'] + '-' + arm)
    recorded = json.loads((folder / 'protocol.json').read_text('utf-8'))
    result = json.loads((folder / 'result.json').read_text('utf-8'))
    if any(recorded.get(k) != v for k, v in spec.items()) or result.get('digest') != spec['digest']:
        raise TrialError('题目、评分要求或组别不一致，不能对比。')
    return {'series': series, 'arm': arm, 'text': answer(result), 'calls': result['calls'], 'seconds': result['seconds']}


def comparison(rows, baseline, candidate=None):
    """The two unchanged direct-member controls are measured only once."""
    if candidate == baseline:
        raise TrialError('对照组和改动组须来自不同批次。')
    questions, key = [], {}
    shuffle = SystemRandom().shuffle
    for row in rows:
        replies = [collect(row, baseline, arm) for arm in trials.ARMS]
        if candidate:
            replies.append(collect(row, candidate, 'team'))
        shuffle(replies)
        key[row['id']] = {}
        answers = {}
        for i, reply in enumerate(replies):
            label = chr(ord('A') + i)
            answers[label] = {'text': reply.pop('text'), 'scores': [None] * len(row['rubric'])}
            key[row['id']][label] = reply
        questions.append({**row, 'answers': answers})
    return questions, key


def scorecard(rows, baseline, candidate, questions, key):
    """Validate the marked packet against the frozen runs, including failures."""
    groups = [(baseline, arm) for arm in trials.ARMS]
    if candidate:
        groups.append((candidate, 'team'))
    totals = {g: dict(points=0, full=0, completed=0, calls=0, times=[]) for g in groups}
    if (not rows or len(totals) != len(groups) or len(rows) != len(questions)
            or set(key) != {row['id'] for row in rows}):
        raise TrialError('批次或评分题目不完整。')
    for row, marked in zip(rows, questions):
        answers = marked.get('answers', {})
        labels = key[row['id']]
        if (marked != {**row, 'answers': answers} or len(answers) != len(groups) or set(answers) != set(labels)):
            raise TrialError('题目、评分规则或回答数量已改变。')
        remaining = set(groups)
        for label, entry in answers.items():
            record = labels[label]
            group = (record['series'], record['arm'])
            if group not in remaining:
                raise TrialError('评分组别重复或不匹配。')
            remaining.remove(group)
            reply = collect(row, *group)
            text = reply.pop('text')
            if record != reply or entry['text'] != text:
                raise TrialError('回答或原始记录不匹配。')
            scores = entry['scores']
            if (not isinstance(scores, list) or len(scores) != len(row['rubric'])
                    or any(type(s) is not int or s not in (0, 1) for s in scores)
                    or text is None and any(scores)):
                raise TrialError(f'{row["id"]} {label} 每项应填 0 或 1，未完成的回答须全为 0。')
            stats = totals[group]
            stats['points'] += sum(scores)
            stats['full'] += all(scores)
            stats['completed'] += text is not None
            stats['calls'] += record['calls']
            stats['times'].append(record['seconds'])
    for stats in totals.values():
        stats['median_seconds'] = round(median(stats.pop('times')), 2)
    return totals


def report_html(questions, key, results):
    """Project only scored answers. Never embed request records or model markup."""
    groups = list(results)
    labels = {'deepseek': '单问 DeepSeek', 'kimi': '单问 Kimi'}
    summary = []
    for index, (series, arm) in enumerate(groups):
        name = labels.get(arm, '对照圆桌' if index == 2 else '新版圆桌')
        summary.append(dict(name=name, series=series, **results[series, arm]))
    entries = []
    for row in questions:
        by_group = {}
        for letter, answer_data in row['answers'].items():
            record = key[row['id']][letter]
            by_group[record['series'], record['arm']] = {
                'text': answer_data['text'], 'scores': answer_data['scores'], 'calls': record['calls'],
            }
        entries.append({**row, 'answers': [by_group[g] for g in groups]})
    payload = json.dumps({'groups': summary, 'cases': entries}, ensure_ascii=False, allow_nan=False)
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    return template.replace('<!--SCORED_CASES-->', payload.replace('<', r'\u003c'))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline')
    parser.add_argument('--candidate')
    parser.add_argument('--bank', choices=('base', 'holdout'), default='base')
    parser.add_argument('--case', action='append')
    parser.add_argument('--score', type=Path, help='已逐项填写 questions.json 的本地目录。只读。')
    parser.add_argument('--html', action='store_true', help='在评分目录生成独立的 comparison.html，不覆盖已有文件。')
    args = parser.parse_args(argv)
    if args.html and not args.score:
        parser.error('--html 需要已核对的 --score 目录。')
    bank = trials.cases(args.bank)
    if any(key not in bank for key in args.case or ()):
        parser.error('指定题目不在当前题库。')
    chosen = list(dict.fromkeys(args.case or bank))
    rows = [bank[k] for k in chosen]
    if args.score:
        questions = json.loads((args.score / 'questions.json').read_text('utf-8-sig'))
        key = json.loads((args.score / 'key.json').read_text('utf-8-sig'))
        results = scorecard(rows, args.baseline, args.candidate, questions, key)
        if args.html:
            report = report_html(questions, key, results)
            with (args.score / 'comparison.html').open('x', encoding='utf-8') as stream:
                stream.write(report)
        for (series, arm), stats in results.items():
            print(f'{series}/{arm}  完成 {stats["completed"]}/{len(rows)}  满分题 {stats["full"]}'
                  f'  合计 {stats["points"]}/{sum(len(row["rubric"]) for row in rows)}'
                  f'  调用 {stats["calls"]}  耗时中位数 {stats["median_seconds"]} 秒')
        return
    questions, key = comparison(rows, args.baseline, args.candidate)
    folder = Path(mkdtemp(prefix='blind-', dir=trials.OUTPUT))
    save_new(folder / 'questions.json', questions)
    save_new(folder / 'key.json', key)
    print(f'{folder}  先对 questions.json 逐项打 0 或 1 分，空答案全部记 0，再用 --score 目录汇总。')


if __name__ == '__main__':
    main()
