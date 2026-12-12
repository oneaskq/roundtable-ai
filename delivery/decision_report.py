"""Render decision reports and map their display lines to recorded evidence."""

from .decision_questions import unique_open_questions
from .provider import ProviderError
from .public_research import research_note
from .review_groups import finding_groups

LEGACY_REVIEW_TITLE = '重要分歧与核验'
STATUS_LABELS = {'supported': '依据支持', 'refuted': '依据反驳',
                 'unverified': '暂无法核实', 'user_decision': '待用户确定'}
CATEGORY_LABELS = {'fact': '事实', 'reasoning': '推理', 'preference': '偏好', 'information': '信息不足'}
BASIS_LABELS = {'supported': '资料支持（模型判断）', 'refuted': '资料反驳（模型判断）',
                'unverified': '暂无法核实', 'inference': '模型推断', 'user_stated': '用户提供（未经外部核实）'}


def _basis_line(item):
    line = f'[{BASIS_LABELS[item["status"]]}] {item["text"]}'
    if sides := item.get('evidence_by_verdict'):
        line += f'（支持依据 {"、".join(sides["supported"])}，反驳依据 {"、".join(sides["refuted"])}）'
    return line


def _finding_line(finding, participants, claims):
    author = participants.get(finding['author'], finding['author'])
    reviewer = participants.get(finding['reviewer'], finding['reviewer'])
    categories = '、'.join(CATEGORY_LABELS[x] for x in finding['categories'])
    claim = claims.get(finding['claim_id'], finding['claim_id'])
    return (f'[{STATUS_LABELS[finding["verdict"]]}] {author}的主张：{claim}；{reviewer}提出：'
            f'{finding["reason"]}（{categories}；影响：{finding["impact"]}）')


def _citation_suffix(refs):
    return '（依据 ' + '、'.join(refs) + '）' if refs else ''


def _grouped_finding_line(group, participants, claims):
    finding = group[0][0]
    if len(group) == 1:
        return _finding_line(finding, participants, claims)
    pairs = '、'.join(f'{participants.get(f["reviewer"], f["reviewer"])}核验{participants.get(f["author"], f["author"])}'
                     for f, _ in group)
    categories = '、'.join(CATEGORY_LABELS[x] for x in finding['categories'])
    return (f'[{STATUS_LABELS[finding["verdict"]]}] {claims[finding["claim_id"]]}；{finding["reason"]}'
            f'（{categories}；影响：{finding["impact"]}；{pairs}）')


def report_references(state):
    """Associate display lines with this run's saved evidence, including pre-citation finding lines."""
    refs = []
    participants = {p['id']: p['label'] for p in state.get('participants', [])
                    if isinstance(p, dict) and isinstance(p.get('id'), str) and isinstance(p.get('label'), str)}
    claims = {c['id']: c['text'] for a in state.get('analyses', []) if isinstance(a, dict)
              for c in a.get('claims', []) if isinstance(c, dict) and isinstance(c.get('id'), str)
              and isinstance(c.get('text'), str)}
    reviews = state.get('reviews', []) + (state.get('extra_round') or {}).get('reviews', [])
    refuting_ids = {ref for review in reviews if isinstance(review, dict) and review.get('verdict') == 'refuted'
                    for ref in review.get('evidence_ids', [])}
    for item in (state.get('summary') or {}).get('basis', []):
        if (isinstance(item, dict) and item.get('status') in BASIS_LABELS and isinstance(item.get('text'), str)
                and item.get('evidence_ids')):
            row = {'section': '主要依据', 'line': _basis_line(item), 'ids': item['evidence_ids']}
            if item.get('evidence_by_verdict'):
                row['basis_kind'] = 'conflict'
            elif item['status'] == 'user_stated' and refuting_ids.intersection(item['evidence_ids']):
                row['basis_kind'] = 'correction'
            refs.append(row)
    finding_sources = {}
    for finding in reviews:
        # Archived decisions may lack fields used by the current report layout.
        # Their recorded text remains readable without attaching a guessed citation.
        try:
            line = _finding_line(finding, participants, claims)
        except (KeyError, TypeError):
            continue
        finding_sources.setdefault(line, set()).add(tuple(finding.get('evidence_ids', [])))
    for group in finding_groups(state):
        if len(group) > 1:
            line = _grouped_finding_line(group, participants, claims)
            finding_sources.setdefault(line, set()).add(tuple(group[0][0]['evidence_ids']))
    for line, candidates in finding_sources.items():
        for ids in sorted(candidates):
            if ids:
                refs.append({'section': state.get('review_section_title', LEGACY_REVIEW_TITLE), 'line': line, 'ids': list(ids),
                             'legacy_match': len(candidates) == 1})
    return refs


def render_result(state):
    summary = state['summary']
    lines = ['## 当前建议与条件', summary['recommendation']]
    if summary['conditions']:
        lines += ['\n成立条件：'] + ['- ' + x for x in summary['conditions']]
    if summary['next_steps']:
        lines += ['\n## 下一步'] + ['- ' + x for x in dict.fromkeys(summary['next_steps'])]
    basis_lines = ['- ' + _basis_line(item) + _citation_suffix(item['evidence_ids']) for item in summary['basis']]
    lines += ['\n## 主要依据', research_note(state.get('public_research'))] + (
        list(dict.fromkeys(basis_lines)) or ['- 暂无可确认的依据摘要。'])
    for item in (state.get('public_research') or {}).get('sources', []):
        title = ' '.join(item['name'].split())[:80].replace('[', '［').replace(']', '］')
        url = item['url'].replace('(', '%28').replace(')', '%29')
        lines.append(f'- 已读取 [{title}]({url}) · {item["retrieved_at"][:10]} UTC')
    if (state.get('public_research') or {}).get('provider') == '维基百科' and state['public_research']['sources']:
        lines.append('百科摘录来源于相应条目作者，按 [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) 提供。')
    if summary.get('options'):
        lines += ['\n## 方案比较', '以下比较由模型整理，需结合主要依据和未决事项判断。']
        for option in summary['options']:
            line = f'- {option["name"]}：{option["tradeoffs"]}'
            if option['conditions']:
                line += f'；适用条件或未知项：{option["conditions"]}'
            lines.append(line)
    lines += ['\n## ' + state.get('review_section_title', LEGACY_REVIEW_TITLE)]
    important = [group for group in finding_groups(state) if group[0][0]['important']
                 or group[0][0]['verdict'] in ('refuted', 'unverified', 'user_decision')]
    if important:
        participants_by_id = {part['id']: part['label'] for part in state['participants']}
        claims = {claim['id']: claim['text'] for analysis in state['analyses'] for claim in analysis['claims']}
        for group in important:
            finding, response = group[0]
            lines.append('- ' + _grouped_finding_line(group, participants_by_id, claims) + _citation_suffix(finding['evidence_ids']))
            if response:
                decision = {'accept': '接受', 'reject': '不接受', 'undetermined': '待确定'}.get(response.get('decision'), '')
                lines.append('  回应：' + (decision + '。' if decision else '') + response['reason'])
    else:
        lines.append('- 交叉审查未记录重要质疑；独立建议仍可能不同，结论也未必经过外部核实。')
    if state['unresolved']:
        lines += ['\n未决事项：'] + ['- ' + x for x in unique_open_questions(state['unresolved'])]
    if state.get('initial_brief_notes'):
        lines += ['\n## 插话前的问题说明', '以下是补充前的记录，其中仍可能有未解决的问题，请对照最新条件和本轮未决事项。']
        lines.extend('- ' + note for note in state['initial_brief_notes'])
    lines += ['\n## 成员意见分布']
    if state.get('user_updates_during_discussion'):
        lines.append('讨论中收到补充，部分意见可能基于补充前的条件。')
    labels = {'support': '支持', 'oppose': '反对', 'conditional': '有条件支持'}
    by_opinion = {}
    for part in state['participants']:
        opinion = next((item for item in state['final_opinions'] if item['participant'] == part['id']), None)
        if opinion:
            subject = f'（{opinion["subject"]}）' if opinion['subject'] else '（未指定具体方案）'
            description = f'：{labels[opinion["stance"]]}{subject}；{opinion["reason"]}'
        else:
            initial = next((item for item in state.get('analyses', []) if item['participant'] == part['id']), None)
            if not initial:
                continue
            description = f'（独立分析时的初始建议，未作回应后表态）：{initial["recommendation"]}；理由：{initial["stance_reason"]}'
        by_opinion.setdefault(description, []).append(part['label'])
    lines.extend('- ' + '、'.join(names) + description for description, names in by_opinion.items())
    result = '\n'.join(lines)
    if len(result) > 30000:
        raise ProviderError('讨论结果超过保存上限；完整阶段记录已保留，请拆分问题后继续。')
    return result
