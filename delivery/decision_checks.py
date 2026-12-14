"""Keep peer checks and the effect of user corrections attributable to their authors.

These are conditional judgments, never new evidence or votes. The model cannot
supply an author, resurrect another round's claim, or assert that a peer agreed.
"""
import re

from . import decision_prompts as prompts
from .decision_arithmetic import arithmetic_warning
from .decision_constraints import asserted_clauses, room_requirement
from .decision_questions import unquoted_request
from .json_parsing import normalize_reassessment_group


# These are hints to verify against the original wording, not an exhaustive
# parser. In particular, "only use this information" is not an option limit.
_CHOICE_LIMIT = re.compile(
    r'(?:只|仅)(?:能|可|允许|需|要)?(?:在[^，。；]{1,20}(?:中|里|之间))?(?:选|比较|对比|考虑|讨论)'
    r'(?!总价|价格|费用|成本|时间|速度|效率|质量|差价|距离|预算)'
    r'|(?:必须|只能|务必|只许)(?:[^，。；]{0,18})?(?:[二三两]选一|选其一|选一个)'
    r'|(?:不考虑|排除|不接受)(?:其他|其它|额外|第三)(?:种|个)?(?:选项|方案|选择|办法|路径)'
    r'|\b(?:only (?:compare|consider|choose)|must choose between|no other options)\b', re.I)
_REPORTED_OR_NEGATED = re.compile(
    r'不要只|不用只|不必只|没有要求|不限制|并非|不是|不想只|是否|能否|别人说|有人说|他说|她说|不只|不要求|不一定'
    r'|(?:do not|don.t|not) only\b', re.I)
_CONDITION = re.compile(
    r'不得|不能|不许|不可(?:以)?|不允许|禁止|必须|只能|仅限|不接受|不提供|'
    r'不再|撤销|撤回|作废|取消限制|更正|放宽|改为|改成|现在允许|现在可以|'
    r'(?:还没|尚未|没有|没人|已经|已)(?:有|人)?(?:答应|同意|批准|允许)')


def _condition_sources(statements):
    """Keep the position of the qualifying clause, not its last raw substring match."""
    sources = {}
    for index, turn in enumerate(statements):
        own = re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', unquoted_request(turn))
        room = room_requirement(own)
        for clause in asserted_clauses(own):
            text = clause.group().strip()
            # Preserve the position of a release such as "不需要同场" even
            # when the phrase contains no generic correction keyword.
            explicit = room and room[1] == text
            if (not 2 <= len(text) <= 100 or text not in turn
                    or (not explicit and (not _CONDITION.search(text) or _REPORTED_OR_NEGATED.search(text)))):
                continue
            sources.pop(text, None)
            sources[text] = (index, clause)
            if len(sources) > 6:
                del sources[next(iter(sources))]
    return sources


def condition_quotes(statements):
    """Surface possible limits and subsequent changes in order, never as commands."""
    return list(_condition_sources(statements))


def choice_scope(statements, *, sources_only):
    """Only quote current user clauses, never a paraphrase from the brief."""
    limits = []
    for statement in dict.fromkeys(text for text in statements if isinstance(text, str)):
        for part in re.split(r'[，,。；;！!\n]', unquoted_request(statement)):
            # A hint must itself be a contiguous user quote.
            if (0 < len(part) <= 120 and _CHOICE_LIMIT.search(part)
                    and part.strip() in statement and not _REPORTED_OR_NEGATED.search(part)
                    and not re.search(r'[?？]', part)):
                if part.strip() not in limits:
                    limits.append(part.strip())
    return {'only_provided_sources': bool(sources_only), 'possible_option_limits': limits[-3:]}


def member_brief(packet, state):
    """Don't let one clarifier turn a non-exclusive list into a binding choice."""
    if 'brief' not in packet or state.get('brief_user_confirmed') is not False:
        return packet
    draft = packet['brief']
    # The original user wording is in conversation. Retain questions so a short
    # answer can be understood. The draft itself remains available in the log.
    brief = {k: draft[k] for k in ('questions', 'answers') if draft.get(k)}
    if state.get('_previous_item'):
        brief['previous_item'] = state['_previous_item']
    elif state.get('_resolves_reference') and (goal := draft.get('goal') or draft.get('unconfirmed_reference')):
        brief['unconfirmed_reference'] = goal
    return {**packet, 'brief': brief, 'brief_user_confirmed': False}


def update_sources(original, public):
    """U numbers have the same meaning as in decision_evidence._sources."""
    if len(public) <= len(original) or public[:len(original)] != original:
        return []
    offset = sum(row['role'] == 'user' for row in original)
    count = sum(row['role'] == 'user' for row in public[len(original):])
    return [f'U{n}' for n in range(offset + 1, offset + count + 1)]


def link_updates(state, original, public, discussion):
    """Use the same ordered inputs for fresh rounds and restored checkpoints."""
    sources = update_sources(original, public)
    if not sources:
        return []
    if state.get('discussion_mode') and sources[-1] != state.get('last_update') and state.get('final_opinions'):
        # These answers remain in the transcript, but nobody has yet taken
        # a position on the new conditions. Don't count them as current votes.
        previous = state.setdefault('previous_opinions', {})
        previous.update({opinion['participant']: opinion for opinion in state['final_opinions']})
        state['final_opinions'] = []
    state['last_update'] = sources[-1]
    state['_update_sources'] = sources
    rows = [row for row in public[len(original):] if row['role'] == 'user']
    turns = [item for item in discussion if item.get('member') == '用户']
    # A pending note can already be part of the initial question. It is not
    # another correction. Only the subsequent turns belong to these sources.
    turns = turns[-len(rows):]
    if len(turns) == len(rows):
        links = {}
        for source, row, turn in zip(sources, rows, turns):
            text = turn.get('content')
            target = f'，指定 {turn["target_provider"]}' if turn.get('target_provider') else ''
            if not text or row.get('content') not in (text, f'【协作过程中的用户发言{target}】\n{text}'):
                break
            if note_id := turn.get('interjection_id'):
                links[source] = note_id
        else:
            # Never guess by matching similar (even identical) earlier notes.
            if links and len(set(links.values())) == len(links):
                state['_update_notes'] = links
    return sources


def _line(value, limit):
    if not isinstance(value, str):
        return ''
    value = value.strip()
    if not value or len(value) > limit or '\n' in value or '\r' in value:
        return ''
    return value


def record_premise(state, value, reviewer, eligible):
    item = value.get('premise_check')
    if not isinstance(item, dict):
        return
    claim = eligible.get(_line(item.get('claim_id'), 12).upper())
    premise = _line(item.get('premise'), 180)
    effect = _line(item.get('effect'), 240)
    if not claim or claim['author'] == reviewer or not premise or not effect or premise == effect:
        return
    state.setdefault('premise_checks', {})[reviewer] = {
        'claim_id': claim['id'], 'author': claim['author'], 'premise': premise, 'effect': effect,
        'through': state.get('last_update'),
    }


def record_shared_check(state, value, own, eligible):
    """Link a hypothesis to two real claims. It is never a new source or vote."""
    item = value.get('shared_check')
    if state.get('discussion_mode') != 'deep' or not isinstance(item, dict):
        return
    own_id = _line(item.get('own_claim_id'), 12).upper()
    peer = eligible.get(_line(item.get('peer_claim_id'), 12).upper())
    reviewer = own['participant']
    if (not peer or peer['author'] == reviewer
            or own_id not in {claim['id'] for claim in own['claims'] if claim['author'] == reviewer}):
        return
    fields = {key: _line(item.get(key), 240) for key in ('premise', 'alternative', 'test', 'effect')}
    if not all(fields.values()) or len(set(fields.values())) != len(fields):
        return
    state.setdefault('shared_checks', {})[reviewer] = {
        'own_claim_id': own_id, 'peer_claim_id': peer['id'], **fields, 'through': state.get('last_update'),
    }


def current_shared_checks(state):
    return {member: check for member, check in state.get('shared_checks', {}).items()
            if check.get('through') == state.get('last_update')}


def review_update_request(packet, instruction, own, updates):
    if not updates:
        return packet, instruction
    own_claims = {claim['id']: claim['text'] for claim in own['claims']}
    return {**packet, 'updates_after_analysis': updates, 'recheck_own_claims': own_claims}, instruction + prompts.RECHECK


def current_rechecks(state):
    latest = state.get('last_update')
    # Older archived replies recorded only the turn they saw. Never fill in
    # an explicitly different source or a missing effect in a new batch.
    fallback = latest if '_update_sources' not in state else None
    return {member: check for member, check in state.get('reassessments', {}).items()
            if check['through'] == latest
            and (check.get('source', fallback) == latest or latest in check.get('effects', {}))}


def checked_reason(row):
    reason = row['reason']
    if warning := row.get('calculation_warning'):
        return f'{reason}　程序复核提醒　{warning}'
    return reason


def update_coverage(state):
    """A turn was visible to a member and a turn has a recorded effect are separate facts."""
    checks = {member: check for member, check in state.get('reassessments', {}).items()
              if check['through'] == state.get('last_update')}
    result = []
    for index, source in enumerate(state.get('_update_sources', []), 1):
        effects = {}
        for member, check in checks.items():
            if source == check['source']:
                effects[member] = '　'.join(checked_reason(row) for row in rechecked_claims(check))
            elif source in check.get('effects', {}):
                effects[member] = check['effects'][source]
        result.append({'source': source, 'number': index, 'effects': effects})
    return result


def needs_recheck(state, member):
    """New discussions ask for an effect on each note, including earlier notes in a batch."""
    if not state.get('last_update'):
        return False
    if not state.get('discussion_mode'):
        return member not in current_rechecks(state)
    return any(member not in row['effects'] for row in update_coverage(state))


def _rechecked_claim(item, claim_ids, updates):
    if not isinstance(item, dict):
        return None
    claim_id = _line(item.get('claim_id'), 12).upper()
    source = _line(item.get('source'), 12).upper()
    kind, decision = item.get('kind'), item.get('decision')
    reason = _line(item.get('reason'), 360)
    if (source not in updates or not reason or claim_id not in claim_ids
            or kind not in ('fact', 'priority', 'challenge', 'request', 'reasoning')
            or decision not in ('revise', 'retain', 'open')
            or decision == 'revise' and kind in ('challenge', 'request')):
        return None
    return {'claim_id': claim_id, 'source': source, 'kind': kind, 'decision': decision, 'reason': reason}


def _check_group(items, claim_ids, updates):
    """One member, one update, a distinct decision for each identified claim."""
    if len(updates) != 1 or not 2 <= len(items) <= 3:
        return None
    claims = []
    for item in items:
        claim = _rechecked_claim(item, claim_ids, updates)
        if not claim or set(item) != set(claim):
            return None
        del claim['source']
        claims.append(claim)
    if len({c['claim_id'] for c in claims}) != len(items):
        return None
    return {'source': updates[0], 'by_claim': claims}


def normalize_reassessment(raw, packet):
    updates = packet.get('updates_after_analysis', [])
    claim_ids = packet.get('recheck_own_claims', {})
    if len(updates) != 1 or len(claim_ids) < 2:
        return raw
    return normalize_reassessment_group(raw, accept=lambda items: _check_group(items, claim_ids, updates))


def rechecked_claims(check):
    """Single-claim checkpoints and archived discussions keep their original shape."""
    return check.get('by_claim') or (check,)


def revised_claims(checks):
    """An original claim is distinct from its replacement, even if a peer once supported it."""
    return {row['claim_id']: row['decision'] for check in checks.values() for row in rechecked_claims(check)
            if row.get('claim_id') and row.get('decision') in ('revise', 'open')}


def record_recheck(state, value, own, updates):
    """Attribute each decision to its own claim without counting an author twice."""
    item = value.get('reassessment')
    if not updates:
        return
    claim_ids = {claim['id'] for claim in own['claims']}
    if isinstance(item, list):
        check = _check_group(item, claim_ids, updates)
    else:
        check = _rechecked_claim(item, claim_ids, updates)
    if not check:
        return
    # Never accept model-supplied warnings. Keep the member's words intact
    # and attach our own recalculation only after validating the whole group.
    for row in rechecked_claims(check):
        if warning := arithmetic_warning(row['reason']):
            row['calculation_warning'] = warning
    source = check['source']
    effects = item.get('effects') if isinstance(item, dict) else None
    checked = {}
    if isinstance(effects, dict):
        for key in updates:
            if key != source and (effect := _line(effects.get(key), 240)):
                checked[key] = effect
    previous = state.get('reassessments', {}).get(own['participant'], {})
    if previous.get('through') == updates[-1] and state.get('discussion_mode'):
        # A retry may omit a different note. Never combine two potentially
        # inconsistent decisions, or lose an effect which was already recorded.
        if not {previous['source'], *previous.get('effects', {})} <= {source, *checked}:
            return
    state.setdefault('reassessments', {})[own['participant']] = {
        **check, 'through': updates[-1], 'update_number': updates.index(source) + 1,
        **({'effects': checked} if checked else {}),
    }


def response_evidence(findings, claims, evidence):
    """Send the same scope per finding that the response validator will accept."""
    allowed = {}
    for item in findings:
        ids = item['evidence_ids'] + claims[item['claim_id']]['evidence_ids']
        allowed[item['id']] = list(dict.fromkeys(ids))
    linked = {ref for refs in allowed.values() for ref in refs}
    fields = ('id', 'source', 'type', 'excerpt', 'scope', 'expression', 'status', 'result')
    rows = [{k: entry[k] for k in fields if k in entry} for entry in evidence if entry['id'] in linked]
    return {'evidence': rows, 'allowed_evidence_ids': allowed}


def answer_required(finding):
    return finding.get('verdict') != 'supported' or finding.get('important') is not False


def ordinary_agreements(findings):
    return bool(findings) and all(not answer_required(f) and f.get('evidence_ids') for f in findings)


def current_premises(state):
    return {member: check for member, check in state.get('premise_checks', {}).items()
            if check.get('through') == state.get('last_update')}


def repeated_review_targets(state):
    """Locate overlap in attention, without treating it as agreement or error."""
    authors = {claim['id']: analysis['participant'] for analysis in state.get('analyses', [])
               for claim in analysis.get('claims', []) if claim.get('id') and analysis.get('participant')}
    members = {part['id'] for part in state.get('participants', [])}
    through = state.get('_review_through', {})
    last = state.get('last_update')
    reviewers = {}
    for row in state.get('reviews', []):
        key, reviewer, author = row.get('claim_id'), row.get('reviewer'), row.get('author')
        if (reviewer not in members or author not in members or author == reviewer or authors.get(key) != author
                or through.get(reviewer) != last):
            continue
        reviewers.setdefault(key, set()).add(reviewer)
    return [key for key in authors if len(reviewers.get(key, ())) > 1]


def scope_reminder(pair, statements):
    """Return just the user's own rule. The writer's action labels are not evidence."""
    if not isinstance(pair, dict):
        return ''
    statements = [text for text in statements if isinstance(text, str)]
    rule = pair.get('rule_quote')
    if (not isinstance(rule, str) or not 2 <= len(rule) <= 64
            or not re.search(r'不得|不能|不许|不可|不允许|禁止|必须|只能|仅限', rule)
            or re.search(r'[^\w，、：:. -]|不再|撤销|撤回|作废|更正|放宽|取消', rule)):
        return ''
    source = _condition_sources(statements).get(rule)
    if not source:
        return ''
    # A reminder beside unresolved questions must not revive a withdrawn
    # condition. Skip it when the affected requirement is ambiguous.
    current, clause = source
    later = [clause.string[clause.end():], *(unquoted_request(t) for t in statements[current + 1:])]
    if room_requirement(rule) and any(room_requirement(t) for t in later):
        return ''
    if any(re.search(r'作废|撤回|撤销|更正|取消|放宽|不再|现在允许|现在可以|改为|改成|说错|弄错|纠正', t) for t in later):
        return ''
    return rule


def add_synthesis_checks(packet, state):
    if targets := repeated_review_targets(state):
        packet['repeated_review_targets'] = targets
    if shared := current_shared_checks(state):
        packet['shared_checks'] = shared
    checks = current_premises(state)
    if checks:
        packet['premise_checks'] = checks
    if state.get('last_update'):
        packet['last_update'] = state['last_update']
        packet['reassessments'] = current_rechecks(state)
        packet['updates_without_recorded_effect'] = [
            row['source'] for row in update_coverage(state) if not row['effects']]
