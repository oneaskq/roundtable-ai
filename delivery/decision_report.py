"""Render decision reports and map their display lines to recorded evidence."""

import re

from .decision_checks import (
    checked_reason, current_premises, current_rechecks, current_shared_checks, rechecked_claims, update_coverage,
)
from .decision_questions import question_key, unique_open_questions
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


def _finding_label(finding):
    # Only new findings carry this marker. Saved reports need their original
    # label to continue matching the exact line to its evidence.
    if finding['verdict'] == 'unverified' and finding.get('metric_limit_explained'):
        return '指标关系未证实'
    return STATUS_LABELS[finding['verdict']]


def _finding_line(finding, participants, claims):
    author = participants.get(finding['author'], finding['author'])
    reviewer = participants.get(finding['reviewer'], finding['reviewer'])
    categories = '、'.join(CATEGORY_LABELS[x] for x in finding['categories'])
    claim = claims.get(finding['claim_id'], finding['claim_id'])
    return (f'[{_finding_label(finding)}] {author}的主张：{claim}；{reviewer}提出：'
            f'{finding["reason"]}（{categories}；影响：{finding["impact"]}）')


def _citation_suffix(refs):
    return '（依据 ' + '、'.join(refs) + '）' if refs else ''


_CHECK_REFERENCE = re.compile(
    r'“[^”]*”|「[^」]*」|"[^"]*"|‘[^’]*’|『[^』]*』'
    r'|(?<![a-zA-Z0-9_])(?P<member>p[1-3])(?=\s*(?:都|也|共同|的(?:主张|建议|判断|分析)|认为|提出|指出|默认|假设))'
    r'|(?P<given>(?:根据|依据|结合)\s*)(?P<cited>U\d+)(?=\s*[,，])'
    r'|(?<![a-zA-Z0-9_])(?P<update>U\d+)(?=\s*(?:又|已|说明|明确|更正|纠正|补充|确认|要求))', re.I)


def _check_wording(text, people, updates):
    """Resolve references in commentary only. Preserve quotes and product codes."""
    def readable(match):
        if member := match['member']:
            return people.get(member.lower(), member)
        if cited := match['cited']:
            return match['given'] + updates.get(cited.upper(), cited)
        if update := match['update']:
            return updates.get(update.upper(), update)
        return match[0]
    return _CHECK_REFERENCE.sub(readable, text)


_CHANGE_LABELS = {'revise': '修正原主张', 'retain': '维持原主张', 'open': '原主张待定'}


def attach_reassessments(state, notes):
    """Only attach an effect via the saved note ID, never by guessing from its text."""
    links = state.get('_update_notes', {})
    if not links or not notes:
        return
    people = {p['id']: p['label'] for p in state['participants']}
    rows = update_coverage(state)
    updates = {row['source']: f'第{row["number"]}条补充' for row in rows}
    for row in rows:
        source = row['source']
        note = notes.get(links.get(source))
        if not note:
            continue
        changes, missing = [], []
        for member, name in people.items():
            if effect := row['effects'].get(member):
                check = state['reassessments'][member]
                if source != check['source']:
                    label = '影响'
                elif 'by_claim' in check:
                    label = '逐项复评'
                    effect = '　'.join(f"{_CHANGE_LABELS[c['decision']]} · {checked_reason(c)}" for c in check['by_claim'])
                else:
                    label = _CHANGE_LABELS[check['decision']]
                changes.append({'by': name, 'reason': _check_wording(effect, people, updates), 'label': label})
            else:
                missing.append(name)
        note['reassessment'] = {'changes': changes, 'missing': missing}


def discussion_checks(state, notes=None):
    """One projection for the report and the chat preview. Don't relabel older decisions."""
    if not state.get('last_update') and not state.get('premise_checks') and not state.get('shared_checks'):
        return {}
    people = {p['id']: p['label'] for p in state['participants']}
    claims = {c['id']: c for a in state['analyses'] for c in a['claims']}
    premises, changes, missing = [], [], []
    checks = current_premises(state)
    shared = current_shared_checks(state)
    hypotheses = []
    revisions = current_rechecks(state)
    updates = {item['source']: f'第{item["update_number"]}条补充' for item in revisions.values()}
    rows = update_coverage(state)
    updates.update({row['source']: f'第{row["number"]}条补充' for row in rows})
    for member, name in people.items():
        if check := shared.get(member):
            own, other = claims[check['own_claim_id']], claims[check['peer_claim_id']]
            hypotheses.append({'by': name, 'about': people[other['author']],
                               'own_claim': own['text'], 'peer_claim': other['text'],
                               **{key: _check_wording(check[key], people, updates)
                                  for key in ('premise', 'alternative', 'test', 'effect')}})
        if check := checks.get(member):
            claim = claims[check['claim_id']]
            premises.append({'by': name, 'about': people[claim['author']], 'claim': claim['text'],
                             'premise': _check_wording(check['premise'], people, updates),
                             'effect': _check_wording(check['effect'], people, updates)})
        if revision := revisions.get(member):
            note_id = state.get('_update_notes', {}).get(revision['source'])
            for item in rechecked_claims(revision):
                changes.append({'by': name, 'claim': claims[item['claim_id']]['text'],
                                'decision': item['decision'], 'label': _CHANGE_LABELS[item['decision']],
                                'number': revision['update_number'],
                                'reason': _check_wording(checked_reason(item), people, updates)})
                if 'by_claim' in revision:
                    changes[-1]['member_id'] = member
                if note_id and notes and note_id in notes:
                    changes[-1]['note'] = notes[note_id]
        elif state.get('last_update'):
            missing.append(name)
    result = {'premises': premises, 'changes': changes, 'missing': missing}
    if hypotheses:
        result['shared'] = hypotheses
    if len(rows) > 1:
        result['coverage'] = []
        for row in rows:
            source = row['source']
            extra = [{'by': people[member], 'effect': _check_wording(effect, people, updates)}
                     for member, effect in row['effects'].items()
                     if member in people and revisions.get(member, {}).get('source') != source]
            item = {'number': row['number'], 'effects': extra,
                    'missing': [name for member, name in people.items() if member not in row['effects']]}
            note_id = state.get('_update_notes', {}).get(source)
            if note_id and notes and note_id in notes:
                item['note'] = notes[note_id]
            result['coverage'].append(item)
    return result


def _check_sections(state):
    trace = discussion_checks(state)
    lines = []
    if trace.get('changes') or trace.get('missing'):
        lines.append('\n## 补充后的复评')
        for item in trace['changes']:
            lines.append(f'- {item["by"]} · {item["label"]}（独立分析后的第{item["number"]}条补充）'
                         f'：{item["reason"]}')
        for row in trace.get('coverage', []):
            for extra in row['effects']:
                lines.append(f'- 第{row["number"]}条补充 · {extra["by"]}：{extra["effect"]}')
            if row['missing']:
                lines.append(f'- 第{row["number"]}条补充 · {"、".join(row["missing"])}未单独记录影响。')
        if trace['missing'] and not trace.get('coverage'):
            lines.append('- ' + '、'.join(trace['missing']) + '未单独记录针对最新补充的复评。')
    if trace.get('shared'):
        lines.append('\n## 可能共同忽略的前提')
        for item in trace['shared']:
            lines.extend([f'- {item["by"]} 对照自己与 {item["about"]} 的判断，提出待验证的前提：{item["premise"]}',
                          f'  两项判断：“{item["own_claim"]}”与“{item["peer_claim"]}”',
                          f'  另一种可能：{item["alternative"]}',
                          f'  验证方法：{item["test"]} {item["effect"]}'])
    if trace.get('premises'):
        lines.append('\n## 影响判断的前提')
        for item in trace['premises']:
            lines.append(f'- {item["by"]} 核对 {item["about"]} 的判断：{item["premise"]} {item["effect"]}')
    return lines


def _grouped_finding_line(group, participants, claims):
    finding = group[0][0]
    if len(group) == 1:
        return _finding_line(finding, participants, claims)
    pairs = '、'.join(f'{participants.get(f["reviewer"], f["reviewer"])}核验{participants.get(f["author"], f["author"])}'
                     for f, _ in group)
    categories = '、'.join(CATEGORY_LABELS[x] for x in finding['categories'])
    return (f'[{_finding_label(finding)}] {claims[finding["claim_id"]]}；{finding["reason"]}'
            f'（{categories}；影响：{finding["impact"]}；{pairs}）')


def _accepted_change(state, group, people):
    """Show a member's recorded correction, never infer one from a vote.

    The review, its author, the response and the evidence must form a complete
    chain. A later user note can supersede a mathematically correct old total.
    """
    if (state.get('discussion_mode') not in ('roundtable', 'deep') or state.get('last_update')
            or state.get('user_updates_during_discussion') or state.get('phase') != 'completed'):
        return None
    finding, answer = group[0]
    if not (finding.get('important') and finding.get('verdict') == 'refuted' and answer):
        return None
    claims = [claim for analysis in state.get('analyses', []) if isinstance(analysis, dict)
              for claim in analysis.get('claims', []) if isinstance(claim, dict)]
    authors, reviewers = [], []
    for review, response in group:
        author, reviewer = review.get('author'), review.get('reviewer')
        matches = [claim for claim in claims if claim.get('id') == review.get('claim_id')]
        if (not response or len(matches) != 1 or author not in people or reviewer not in people or author == reviewer
                or matches[0].get('author') != author or matches[0].get('verification_status') != 'refuted'
                or review.get('id') not in matches[0].get('verification_ids', [])
                or response.get('author') != author or response.get('finding_id') != review.get('id')
                or response.get('decision') != 'accept' or response.get('changed') is not True
                or response.get('change_basis') not in ('corrected_reasoning', 'new_evidence')
                or not all(isinstance(item, str) and item.strip()
                           for item in (response.get('reason'), review.get('reason'), matches[0].get('text')))):
            return None
        authors.append(people[author])
        reviewers.append(people[reviewer])
    refs = finding.get('evidence_ids')
    if not refs or not isinstance(refs, list):
        return None
    for key in refs:
        rows = [row for row in state.get('evidence', []) if isinstance(row, dict) and row.get('id') == key]
        if len(rows) != 1 or not rows[0].get('scope'):
            return None
        entry = rows[0]
        if entry.get('type') == 'calculation':
            from .decision_arithmetic import calculate
            try:
                if (entry.get('status') != 'executed'
                        or calculate(entry.get('expression'), exact=True) != entry.get('result')):
                    return None
            except ProviderError:
                return None
        elif not all(entry.get(field) for field in ('source_sha256', 'excerpt', 'source', 'name')):
            return None
    return {'authors':list(dict.fromkeys(authors)), 'reviewers':list(dict.fromkeys(reviewers)),
            'original':matches[0]['text'], 'objection':finding['reason'], 'response':answer['reason']}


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
    changes = {}
    for group in finding_groups(state):
        try:
            line = _grouped_finding_line(group, participants, claims)
        except (KeyError, TypeError):
            continue
        ids = tuple(group[0][0].get('evidence_ids', []))
        if len(group) > 1:
            finding_sources.setdefault(line, set()).add(ids)
        if ids:
            changes.setdefault((line, ids), []).append(_accepted_change(state, group, participants))
    for line, candidates in finding_sources.items():
        for ids in sorted(candidates):
            if ids:
                row = {'section': state.get('review_section_title', LEGACY_REVIEW_TITLE), 'line': line, 'ids': list(ids),
                       'legacy_match': len(candidates) == 1}
                matches = changes.get((line, ids), [])
                if len(matches) == 1 and matches[0]:
                    row['accepted_change'] = matches[0]
                refs.append(row)
    return refs


def option_line(option):
    line = f'- {option["name"]}：{option["tradeoffs"]}'
    if option.get('conditions'):
        line = line.rstrip('。；') + f'；适用条件或未知项：{option["conditions"]}'
    return line


def render_result(state):
    summary = state['summary']
    lines = ['## 当前建议与条件', summary['recommendation']]
    if summary.get('priority_quote'):
        lines += ['\n你补充的偏好：' + summary['priority_quote']]
    if state.get('answer_review') and state.get('review_arithmetic'):
        lines += ['\n## 原回答复算'] + ['- ' + check['line'] for check in state['review_arithmetic']]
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
        lines.extend(option_line(option) for option in summary['options'])
    lines.extend(_check_sections(state))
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
                prefix = decision + '。' if decision else ''
                lines.append('  回应：' + prefix + response['reason'].removeprefix(prefix))
    else:
        lines.append('- 交叉审查未记录重要质疑；独立建议仍可能不同，结论也未必经过外部核实。')
    if state['unresolved']:
        lines.append('\n未决事项：')
        if quote := summary.get('scope_quote'):
            lines.append(f'你曾提到「{quote}」。核对下面的推断时，先看这句话限制的是谁、哪一步。'
                         '把限制延伸到其他人或后续做法，需要另外的依据。')
        notes = summary.get('scope_notes', {})
        for question in unique_open_questions(state['unresolved']):
            lines.append('- ' + question)
            for note in notes.get(question_key(question), []):
                lines.append('  模型推演（请核对前提是否适用）　' + note)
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
            if warning := opinion.get('calculation_warning'):
                description += ' 【算式核对】' + warning
        elif previous := state.get('previous_opinions', {}).get(part['id']):
            description = f'（补充前的意见，不代表当前判断）：{previous["reason"]}'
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
