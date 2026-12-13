"""Versioned decision discussions with isolated inputs and traceable evidence.

The caller owns authorization, persistence, cancellation and billing. Model
outputs are untrusted. The evidence layer only records exact source excerpts
and explicitly evaluated calculations as supporting material.
"""
import json
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextvars import copy_context

from django.utils import timezone

from . import decision_prompts as prompts
from .action_claims import (
    spoken_texts,
    unperformed_claim_in,
    unperformed_claim_in_output,
)
from .connections import ProviderConnection
from .decision_checks import (
    choice_scope,
    condition_quotes,
    link_updates,
    member_brief,
    needs_recheck,
    normalize_reassessment,
    ordinary_agreements,
    record_premise,
    record_recheck,
    record_shared_check,
    response_evidence,
    review_update_request,
)
from .decision_counts import confirmed_overlap, wants_distinct_count
# Keep existing imports for offline checks and saved-run readers.
from .decision_evidence import (
    _analysis_result,
    _calculate as _calculate,
    _calculation as _calculation,
    _decision_conversation,
    _evidence as _evidence,
    _final_opinion,
    _finding as _finding,
    _items,
    _linked_findings,
    _model_sources,
    _responses,
    _sources,
    _text,
)
from .decision_integrity import DecisionCheck, single_order_quote
from .decision_questions import requests_short_paragraph
from .decision_report import (
    render_result,
    report_references as report_references,
)
from .decision_review import (
    additional_review_candidates,
    deadline_source_texts,
    guard_metric_wording,
    guard_public_deadlines,
)
from .decision_roles import analysis_input, assign_responsibilities, assignment_prompt
from .decision_synthesis import (
    _summarize_claim_reviews as _summarize_claim_reviews,
    assess_claims,
    record_summary,
    synthesis_request,
)
from .draft_wording import guard_decision_wording
from .json_parsing import DuplicateField, loads_decision, normalize_analysis_proposals, normalize_review_envelope
from .provider import ProviderError, generate_reply
from .public_research import (
    declines_public_search,
    lookup_public_sources,
    research_note,
    suggested_query,
)
from .team_config import MAX_OUTPUT_TOKENS
from .team_engine import (
    MAX_PACKET_CHARS,
    _compact_discussion,
    _json,
    _public_context,
    _public_output,
    _require_supported_review_claims,
)

VERSION = 'decision-v1'
MAX_DISCUSSION_SECONDS = 600
UNPERFORMED_ACTION_ERROR = '模型声称执行了本轮不可用的搜索、测试或部署；该步骤未标记完成。'
# The clarifier's draft restates the user's situation, often in the user's own
# voice ("我已上线一个小程序"). Those fields are not the member speaking.
DRAFT_SITUATION_FIELDS = ('goal', 'metrics', 'constraints', 'preferences', 'assumptions', 'unknowns')
BRIEF_FIELDS = (*DRAFT_SITUATION_FIELDS, 'answers')
_DISCUSSION_SIGNALS = re.compile(
    r'团队|协作|多个?(?:AI|模型)|多位(?:AI|成员)|对比|比较|方案|决策|评估|风险|预算|计划|'
    r'设计|研究|查证|核验|代码|编程|合同|法律|医疗|诊断|投资|贷款|税务|'
    r'\b(?:compare|research|legal|medical|invest|code|team|plan|risk)\b', re.IGNORECASE)


def _strip_fence(raw):
    raw = raw.strip()
    if raw.startswith('```') and raw.endswith('```'):
        return raw.split('\n', 1)[-1].rsplit('```', 1)[0].strip()
    return raw


def _parse(output, name):
    raw = _strip_fence(_public_output(output))
    try:
        value = loads_decision(raw)
    except DuplicateField:
        raise ProviderError(f'{name}的结构化回复中有重复字段，无法确定该采用哪一项，本轮未标记完成。') from None
    except (ValueError, TypeError, RecursionError):
        raise ProviderError(f'{name}的回复不完整或格式有误，本轮未标记完成。') from None
    if not isinstance(value, dict):
        raise ProviderError(f'{name}格式无效，本轮未标记完成。')
    return value


def _require_supported_review_claims_in(value, skip=()):
    for text in spoken_texts(value, skip):
        _require_supported_review_claims(text)


def reject_unperformed_action_claims(output, skip=()):
    """Reject a member's claim of an unavailable search, test or deployment.

    A JSON output is checked field by field, so quoted user words survive
    decoding as quotes; ``skip`` names fields that describe the user's situation.
    """
    raw = _strip_fence(output) if isinstance(output, str) else ''
    parsed = None
    if raw.startswith(('{', '[')):
        try:
            parsed = json.loads(raw)
        except (ValueError, RecursionError):
            parsed = None
    if isinstance(parsed, (dict, list)):
        _require_supported_review_claims_in(parsed, skip)
    else:
        _require_supported_review_claims(output)
    if unperformed_claim_in_output(output, skip):
        raise ProviderError(UNPERFORMED_ACTION_ERROR)


def _member_output(output, name, skip=()):
    """Parse a member's JSON output, then check only what the member says."""
    value = _parse(output, name)
    _require_supported_review_claims_in(value, skip)
    if unperformed_claim_in(value, skip):
        raise ProviderError(UNPERFORMED_ACTION_ERROR)
    return value


def participants(connections, count=None, *, single=False):
    if count is not None and (type(count) is not int or count not in (2, 3)):
        raise ProviderError('讨论成员数量无效，请选择两位或默认数量。')
    result, seen = [], set()
    for role in ('proposer', 'challenger', 'reviewer', 'synthesizer', 'verifier'):
        connection = connections.get(role)
        if not isinstance(connection, ProviderConnection) or not connection.configured:
            raise ProviderError('团队成员连接不完整，请先完成团队配置。')
        if connection.fingerprint not in seen:
            seen.add(connection.fingerprint)
            result.append({'id': f'p{len(result) + 1}', 'role': role,
                           'provider': connection.provider, 'model': connection.model,
                           'label': connection.provider_label})
        if len(result) == (count or 3):
            break
    if single and len(result) != 1:
        raise ProviderError('单独回复只能由一个已确认的模型处理。')
    if not single and len(result) < 2:
        raise ProviderError('独立讨论至少需要两个不同的模型连接，请先配置团队。')
    if count is not None and len(result) < count:
        raise ProviderError('可用的不同模型少于所选人数，请调整数量或团队配置。')
    return result


def make_state(connections, sources, count=None, *, single=False):
    return {'version': VERSION, 'phase': 'drafting', 'group_chat': True, 'participants': participants(connections, count, single=single),
            'sources': sources, 'brief_draft': {}, 'brief': {}, 'analyses': [],
            'reviews': [], 'responses': [], 'final_opinions': [], 'evidence': [], 'extra_round': None,
            'clarify_peer_enabled': True, 'stop_reason': '', 'unresolved': []}


def planned_steps(state):
    parts = state['participants']
    steps = [] if state.get('answer_review') else [('clarifier', '整理问题与补问', 'synthesizer')]
    for prefix, label in (('analysis', '独立分析'), ('review', '交叉核验'), ('response', '回应质疑')):
        steps.extend((f'{prefix}_{p["id"]}', f'{label} · {p["label"]}', p['role']) for p in parts)
    # The actual participants for the optional pair can change. The caller
    # updates their displayed provider immediately before their requests.
    steps.extend([('extra_review', '追加核验', parts[0]['role']),
                  ('extra_response', '追加回应', parts[0]['role']),
                  ('synthesizer', '整理讨论结果', 'synthesizer')])
    return steps


def guard_public_wording(value, packet, *, deadline_sources=None):
    scope_changed = guard_metric_wording(value, packet)
    time_changed = deadline_sources is not None and guard_public_deadlines(value, deadline_sources)
    return guard_decision_wording(value, packet) or scope_changed or time_changed


def _round_user_statements(goal, public, state, original_size):
    from .report_followups import split_report_quote
    goal_text = split_report_quote(goal)[2]
    # Search only the original context for this task, even if an interjection
    # later repeats it. If no anchor is present, the new interjections still
    # belong to this run but earlier conversation history cannot vouch for it.
    start_at = next((i + 1 for i in range(original_size - 1, -1, -1)
                     if public[i]['role'] == 'user' and public[i]['content'] == goal_text), original_size)
    # Don't repeat the original request after the answer to a clarification.
    words = [goal_text]
    words.extend(msg['content'] for msg in public[start_at:original_size] if msg.get('role') == 'user')
    words.append(state['brief'].get('answers', ''))
    words.extend(msg['content'] for msg in public[original_size:] if msg.get('role') == 'user')
    return words


def round_deadline_sources(goal, public, state, original_size):
    words = _round_user_statements(goal, public, state, original_size)
    return deadline_source_texts(words, state.get('sources'), state.get('evidence'))


def _count_inputs(packet, instruction, *, direct=False, check=None):
    # Reviewers work independently. Only the writer gets a computed cross-check.
    words = check.statements if check is not None else [
        row['content'] for row in packet.get('conversation', []) if row.get('role') == 'user']
    if not wants_distinct_count(words):
        return packet, instruction, None
    overlap = check.overlap if check is not None else None
    if direct:
        overlap = confirmed_overlap(words)
    if overlap:
        packet = {**packet, 'roster_check': overlap.explanation()}
    return packet, instruction + prompts.DISTINCT_COUNTS, overlap


def _call(stage, label, connection, packet, instruction, before_step, after_step, *, skip=(), include_memories=True,
          deadline_sources=None, decision_check=None):
    direct = stage == 'clarifier' or stage.startswith('quick_')
    packet, instruction, overlap = _count_inputs(packet, instruction, direct=direct, check=decision_check)
    if packet.get('scope', {}).get('single_order_quote'):
        instruction = prompts.ONE_ORDER + '\n' + instruction
    if stage == 'synthesizer' and decision_check is not None and decision_check.fixed_end:
        instruction += prompts.FIXED_END
    if 'answer_for_review' in packet:
        instruction += prompts.ANSWER_REVIEW
    # Deliver an outgoing message in a direct reply or in the checked final
    # synthesis. A reviewer is checking a claim and has a separate JSON shape.
    if stage in ('clarifier', 'synthesizer') or stage.startswith(('quick_', 'mention_')):
        instruction += '\n' + prompts.SENDABLE_INSTRUCTION
        latest = next((row['content'] for row in reversed(packet.get('conversation', [])) if row.get('role') == 'user'), '')
        if requests_short_paragraph(latest):
            instruction += prompts.SHORT_PARAGRAPH
    encoded = _json(packet)
    if stage.startswith('review_') and len(encoded) > MAX_PACKET_CHARS:
        # At the limit keep the original sources, peer claims and user messages.
        # Their optional cross-references must not displace the primary material.
        compact = dict(packet)
        for field in ('evidence', 'own_basis'):
            compact.pop(field, None)
            encoded = _json(compact)
            if len(encoded) <= MAX_PACKET_CHARS:
                break
    if len(encoded) > MAX_PACKET_CHARS:
        raise ProviderError('本轮讨论资料超过上下文上限，请拆分任务后继续。')
    before_step(stage, label, connection)
    fast_reasoning = stage in ('clarifier', 'clarifier_peer') or stage.startswith(
        ('analysis_', 'review_', 'response_', 'quick_', 'mention_'))
    call_kwargs = {'connection': connection, 'max_output_tokens': MAX_OUTPUT_TOKENS,
                   'system_instruction': prompts.COMMON + '\n' + instruction, 'fast_reasoning': fast_reasoning,
                   'decision_json': True}
    if stage.startswith('review_') and (schema := prompts.peer_schema(packet)):
        call_kwargs['decision_schema'] = schema
    if not include_memories:
        call_kwargs['include_memories'] = False
    output = _public_output(generate_reply([{'role': 'user', 'content': encoded}], **call_kwargs))
    # A model may still ignore the prompt. Do not publish its unsupported claim
    # that an unavailable external operation or human review was performed.
    if stage.startswith('review_'):
        output = normalize_review_envelope(_strip_fence(output))
    elif stage.startswith('analysis_'):
        output = normalize_analysis_proposals(_strip_fence(output))
    if 'recheck_own_claims' in packet and stage.startswith(('review_', 'response_', 'reassess_')):
        output = normalize_reassessment(_strip_fence(output), packet)
    value = _member_output(output, label, skip)
    changed = guard_public_wording(value, packet, deadline_sources=deadline_sources)
    if decision_check is not None:
        changed = decision_check.prepare_summary(value) or changed
    if direct:
        from .quick_answers import final_quick_text
        key = 'quick_reply' if stage == 'clarifier' else 'reply'
        revised = final_quick_text(value.get(key))
        if overlap:
            warning = overlap.warning(revised) if isinstance(revised, str) and len(revised) <= 2000 else ''
            if warning or overlap.warning(value.get('sendable_text')):
                value.pop('sendable_text', None)
                changed = True
            revised = warning or revised
        if revised != value.get(key):
            value['original_reply'] = value[key]
            value[key] = revised
            changed = True
    if changed:
        output = _json(value)
    after_step(stage, output)
    return value


def _parallel_analyses(parts, connections, packet, instruction, before_step, check_deadline, remaining_time, on_result=None, *, before_batch=None):
    """Authorize and commit on the caller thread; workers only call the provider."""
    requests = []
    for part in parts:
        member_packet, member_instruction = analysis_input(part, packet, instruction)
        member_packet, member_instruction, _ = _count_inputs(member_packet, member_instruction)
        if member_packet.get('scope', {}).get('single_order_quote'):
            member_instruction = prompts.ONE_ORDER + '\n' + member_instruction
        if 'answer_for_review' in member_packet:
            member_instruction += prompts.ANSWER_REVIEW
        encoded = _json(member_packet)
        if len(encoded) > MAX_PACKET_CHARS:
            raise ProviderError('本轮讨论资料超过上下文上限，请拆分任务后继续。')
        requests.append((part, encoded, member_instruction))
    executor = ThreadPoolExecutor(max_workers=min(3, len(parts)), thread_name_prefix='roundtable-analysis')
    pending = []
    try:
        if before_batch is not None:
            check_deadline()
            before_batch([(f'analysis_{part["id"]}', '独立分析 · ' + part['label'], connections[part['role']])
                          for part, _encoded, _instruction in requests])
        for part, encoded, member_instruction in requests:
            check_deadline()
            # Do not dispatch additional paid requests once an earlier request
            # has already failed; in-flight requests are never replayed.
            for _stage, _label, previous in pending:
                if previous.done() and previous.exception() is not None:
                    raise previous.exception()
            stage, label = f'analysis_{part["id"]}', '独立分析 · ' + part['label']
            connection = connections[part['role']]
            # This claim increments the budget and checks cancellation before
            # any corresponding request can be sent.
            if before_batch is None:
                before_step(stage, label, connection)
            future = executor.submit(copy_context().run, generate_reply, [{'role': 'user', 'content': encoded}],
                connection=connection, max_output_tokens=MAX_OUTPUT_TOKENS,
                system_instruction=prompts.COMMON + '\n' + member_instruction, fast_reasoning=True, decision_json=True)
            pending.append((stage, label, future))
        unfinished = {entry[2] for entry in pending}
        outputs = {}
        while unfinished:
            done, unfinished = wait(unfinished, timeout=max(0, remaining_time()), return_when=FIRST_COMPLETED)
            if not done:
                raise ProviderError('本轮讨论达到10分钟时间上限；尚未完成的核验保留在记录中。')
            for _stage, _label, future in pending:
                if future in done and future.exception() is not None:
                    raise future.exception()
            for stage, label, future in pending:
                if future not in done:
                    continue
                check_deadline()
                output = _public_output(future.result())
                if on_result:
                    on_result(stage, label, output)
                outputs[stage] = output
        return [outputs[stage] for stage, _label, _future in pending]
    finally:
        # Requests already sent may still finish and incur charges. They never
        # write state and are not replayed after a failure or cancellation.
        executor.shutdown(wait=False, cancel_futures=True)


def _with_report(packet, state):
    packet = member_brief(packet, state)
    if state.get('answer_review'):
        target = state.get('_answer_for_review')
        if not target:
            raise ProviderError('未找到已确认的待审查原文，请重新选择。')
        return {**packet, 'answer_for_review': target}
    report = state.get('followup_report')
    return {**packet, 'followup_report': report} if report else packet


def prepare_brief(context, connections, state, before_step, after_step):
    from .report_followups import (
        is_report_explanation,
        preceding_public_reply,
        prior_question,
    )
    public = _decision_conversation(context)
    latest = public[-1]['content'].strip()
    declined_lookup = state.get('round_sources_only') or declines_public_search(latest)
    prompt = prompts.CLARIFIER
    if state.get('discussion_mode') in ('roundtable', 'deep'):
        prompt += ('\n用户已选择多人讨论。保持 mode 为 discussion，按用户原话整理问题。'
                   '信息足够时直接开始，只有缺少会实质改变建议的条件才补问。')
    if declined_lookup:
        prompt += '\n本轮仅使用对话和选定资料，缺少依据时说明缺口，不提出公开检索建议。'
    else:
        prompt += prompts.PUBLIC_SEARCH
    prompt += assignment_prompt()
    packet = {'conversation': public, 'sources': state.get('sources', []),
              'member_ids': [member['id'] for member in state['participants']]}
    if previous := prior_question(context):
        state['_resolves_reference'] = True
        packet['preceding_question_or_offer'] = previous
        prompt += '\n用户的简短答复承接 preceding_question_or_offer。按已确认的提议继续，别重问上一轮已经讨论过的问题。'
    elif not state.get('followup_report') and (previous := preceding_public_reply(context)):
        state['_resolves_reference'] = True
        packet['preceding_public_reply'] = previous
        prompt += '\npreceding_public_reply 是上一条公开答复，仅用来理解“第二个”“刚才那条”等指代或承接请求。' \
                  '若进入讨论，只在问题说明中写清用户指的对象，勿转述旧结论当作事实、约束或已核实的依据。'
    value = _call('clarifier', '整理问题与补问', connections['synthesizer'],
                  _with_report(packet, state), prompt, before_step, after_step,
                  skip=DRAFT_SITUATION_FIELDS)
    mode = value.get('mode', 'discussion')
    if mode not in ('quick', 'discussion'):
        raise ProviderError('问题类型判断格式无效，本轮未标记完成。')
    report = state.get('followup_report') or {}
    if report:
        quick_allowed = (bool(report.get('message_id')) and report.get('same_selected_sources') is True
                         and (not report.get('user_selected_text') or report.get('selection_in_report') is True)
                         and is_report_explanation(latest))
    else:
        quick_allowed = not state.get('sources') and not _DISCUSSION_SIGNALS.search(latest)
    proposed_query = '' if declined_lookup else suggested_query(value)
    asks_for_lookup = not declined_lookup and re.search(
        r'联网|上网查|查一下|查一查|帮我查|查证|查找|帮我搜|搜一下|搜索|检索|最新|实时|\b(?:search|look up|latest)\b', latest, re.IGNORECASE)
    if (mode == 'quick' and not state.get('discussion_mode') and quick_allowed and not proposed_query and not asks_for_lookup
            and not state.get('quick_disabled') and len(latest) <= 200):
        return {'mode': 'quick', 'reply': _text(value.get('quick_reply', ''), '直接回复', 2000, required=True)}
    # A supplied source or an explicit complex task cannot silently bypass the
    # user-confirmed discussion. If the model called it quick, preserve the
    # user's wording as a draft instead of inventing missing requirements.
    # Some clarifiers use [] for no unknowns, as in the analysis schema. Only
    # this empty representation is interchangeable with the brief's empty text.
    if value.get('unknowns') == []:
        value['unknowns'] = ''
    # Some providers enumerate criteria and constraints as ordered bullets.
    # Keep every line within the existing text limit, never coerce arbitrary
    # JSON, and never infer that a missing constraint has been confirmed.
    for key in ('metrics', 'constraints'):
        items = value.get(key)
        if isinstance(items, list) and items:
            value[key] = '\n'.join(_text(line, key, 2000, required=True) for line in _items(items, key))
    if mode == 'quick' and not value.get('goal'):
        value['goal'] = latest[:2000]
        if not state.get('discussion_mode') and value.get('unknowns', '') == '':
            value['unknowns'] = '需由用户确认目标和相关条件。'
    draft = {key: _text(value.get(key, ''), key, 2000, required=key == 'goal')
             for key in DRAFT_SITUATION_FIELDS}
    draft['mode'] = 'discussion'
    assign_responsibilities(state['participants'], latest, value.get('assignments'))
    if proposed_query:
        draft['public_search_query'] = proposed_query
    elif asks_for_lookup:
        # Never derive fallback search terms from the conversation or its attachments.
        draft['public_search_requested'] = True
    draft['questions'] = [_text(q, '补问', 500, required=True)
                          for q in _items(value.get('questions', []), '补问', 5)[:1]]
    if draft['questions'] and not draft['unknowns']:
        draft['unknowns'] = '\n'.join(draft['questions'])
    return draft


def peer_clarification(context, connections, state, draft, peer, before_step, after_step):
    public = _decision_conversation(context)
    value = _call('clarifier_peer', '补充提问', connections[peer['role']],
                  _with_report({'conversation': public, 'sources': state.get('sources', []),
                                'existing_questions': draft['questions']}, state), prompts.PEER, before_step, after_step)
    question = _text(value.get('question', ''), '补充问题', 500)
    def normalized(text):
        return re.sub(r'[\W_]+', '', text, flags=re.UNICODE).casefold()
    if question and normalized(question) in {normalized(q) for q in draft['questions']}:
        return ''
    return question


def quick_member_reply(context, prior, connection, role, label, before_step, after_step, *, followup_report=None, sources=None, direct_member=None):
    prompt = prompts.QUICK

    def validated_after(stage, output):
        value = _parse(output, label)
        _text(value.get('reply', ''), '群聊回复', 2000, required=True)
        after_step(stage, output)

    packet = {'conversation': _decision_conversation(context) if followup_report and not direct_member else _public_context(context),
              'discussion': prior}
    if followup_report:
        packet['followup_report'] = followup_report
        packet['sources'] = sources or []
        prompt += ' 用户追问旧报告时，注明本次资料中的具体出处；找不到时说明。'
    if direct_member:
        prompt += f' 用户单独向你（{direct_member}）提问。结合此前真实对话直接、简短回答，不代替其他成员发言。'
    value = _call(role, label, connection, packet,
                  prompt, before_step, validated_after)
    return _text(value.get('reply', ''), '群聊回复', 2000, required=True)


def confirm_brief(value, draft):
    if not isinstance(value, dict) or set(value) != set(BRIEF_FIELDS):
        raise ProviderError('问题说明不完整，请核对后重新确认。')
    result = {key: _text(value[key], '问题说明', 2000, required=key == 'goal') for key in BRIEF_FIELDS}
    # Questions remain visible even when the user elects to continue without an
    # answer; a free-form answer is not interpreted as proof that every issue
    # has been settled.
    result['questions'] = list(draft.get('questions', []))
    if result['questions'] and not result['answers'] and not result['unknowns']:
        result['unknowns'] = '\n'.join(result['questions'])
    result['confirmed_at'] = timezone.now().isoformat()
    return result


class _Discussion:
    """Mutable context for one authorized run. Only the state dict is persisted."""

    def __init__(self, context, connections, state, before_step, after_step, persist, *,
                 before_discussion, restart, checkpoint, reuse_response, round_goal):
        self.started = time.monotonic()
        self.connections = connections
        self.state = state
        self.before_step = before_step
        self.after_step = after_step
        self.before_discussion = before_discussion
        self.persist = persist
        self.checkpoint = checkpoint
        self.reuse_response = reuse_response

        self.original = _decision_conversation(context)
        self.goal = round_goal or self.original[-1]['content']
        self.restart = restart or {}
        self.done = set(self.restart.get('completed', ()))
        self.public = list(self.restart.get('public', self.original))
        self.pending = list(self.restart.get('pending', ()))
        self.has_updates = self.public != self.original
        self.discussion = list(self.restart.get('discussion', ()))
        self.updates = link_updates(state, self.original, self.public, self.discussion)
        self.members = {part['id']: part for part in state['participants']}
        self.claims = {}
        self.sources = {}
        self.analysis_instruction = prompts.ANALYSIS
        if state.get('discussion_mode') == 'deep':
            self.analysis_instruction += prompts.DEEP_ANALYSIS

    def _enter(self, phase):
        self.state['phase'] = phase
        self.persist(self.state)

    def _check_deadline(self):
        if time.monotonic() - self.started >= MAX_DISCUSSION_SECONDS:
            raise ProviderError('本轮讨论达到10分钟时间上限；尚未完成的核验保留在记录中。')

    def _deadlines(self):
        size = min(len(self.original), len(self.public))
        return round_deadline_sources(self.goal, self.public, self.state, size)

    def _scope(self):
        statements = _round_user_statements(self.goal, self.public, self.state, min(len(self.original), len(self.public)))
        order = single_order_quote(statements)
        conditions = condition_quotes(statements)
        if self.state.get('brief_user_confirmed', True):
            statements.append(self.state['brief'].get('constraints', ''))
        scope = choice_scope(statements, sources_only=self.state.get('round_sources_only'))
        if conditions:
            scope['condition_quotes'] = conditions
        if order:
            scope['single_order_quote'] = order
        return scope

    def _ask(self, stage, label, source, packet, instruction, new_messages=()):
        self._check_deadline()
        if stage == self.restart.get('stage'):
            if self.restart.get('late_update'):
                instruction += ('\n这是收到新补充后重新形成的建议。沿用仍成立的核验信息，'
                                '说明新补充如何改变或不改变判断。只引用已记录的复评，不得替成员作出新表态。')
            else:
                instruction = prompts.RESUMING + instruction
            if packet.get('response_targets'):
                instruction += ('\n若用 new_evidence 解释改变判断，务必在对应那条回应的 new_evidence 数组中'
                                '放入可核对的引文或有效依据编号。')
        if 'scope' not in packet:
            packet = {**packet, 'scope': self._scope()}
        if self.has_updates:
            instruction += ('\n按时间核对用户插话，包括其他成员已经答复的内容。用用户最新明确的目标和约束复核'
                            '本阶段涉及的前提、评判标准和结论。指出受影响的判断及其理由，后续不再沿用已纠正的前提。'
                            '区分用户陈述、引用他人发言和仍待核实的事实。质疑本身不能作为改口的依据。')
        if new_messages:
            packet = {**packet, 'new_user_messages': new_messages}
            instruction += ('\n用户刚插话。先在独立字符串字段 user_reply 里用一两句直接回答 new_user_messages 中的新问题，'
                            '或说明这条补充怎样改变你的建议。如果用户引用了具体发言，先回应那句话。'
                            '若仍缺关键信息可只问一个具体问题。然后照常完成本阶段；不必为了回应用户硬找质疑。')
        if stage.startswith(('review_', 'response_', 'reassess_')) or stage in ('extra_review', 'extra_response'):
            instruction += prompts.peer_shape(stage, packet, reply=bool(new_messages))
        if self.checkpoint:
            self.checkpoint(stage, self.public, self.discussion, self.pending,
                            packet.get('findings', []) if stage == 'extra_response' else [])
        value = self.reuse_response(stage, self.state, self.sources, self.claims) if self.reuse_response else None
        if value is None:
            check = None
            if stage == 'synthesizer':
                size = min(len(self.original), len(self.public))
                check = DecisionCheck(_round_user_statements(self.goal, self.public, self.state, size), packet)
            value = _call(stage, label, self.connections[source], _with_report(packet, self.state),
                          instruction, self.before_step, self.after_step, deadline_sources=self._deadlines(),
                          decision_check=check)
        reply = value.pop('user_reply', None)
        if new_messages and isinstance(reply, str) and 0 < len(reply.strip()) <= 2000:
            reply = reply.strip()
            self.state.setdefault('user_replies', {})[stage] = {
                'text': reply, 'interjection_ids': [
                    msg['interjection_id'] for msg in new_messages if msg.get('interjection_id')]}
            self.discussion.append({'member': self.connections[source].provider_label,
                                    'role': '回应用户', 'content': reply})
            self.pending.clear()
        self._check_deadline()
        return value

    def _collect_updates(self, stage):
        """Only take new inputs between stages, after the independent analyses."""
        if not self.before_discussion:
            return []
        self._check_deadline()
        start = len(self.discussion)
        prior = len(self.public)
        self.before_discussion(stage, self.public, self.discussion)
        self.sources = _sources(self.public, self.state)
        self._check_deadline()
        turns = [msg for msg in self.discussion[start:] if msg.get('member') == '用户']
        if turns or len(self.public) != prior:
            self.has_updates = True
            self.updates = link_updates(self.state, self.original, self.public, self.discussion)
            if self.updates:
                # Keep references even if the first model call after a note fails.
                self.persist(self.state)
        self.pending.extend(msg for msg in turns if not msg.get('target_provider') or msg.get('reply_deferred'))
        return self.pending.copy()

    def _parallel_results(self, parts, packet, before_batch):
        validated = {}
        invalid = {}
        parts_by_stage = {f'analysis_{part["id"]}': part for part in parts}

        def accept_parallel(stage, label, output):
            try:
                output = normalize_analysis_proposals(_strip_fence(output))
                value = _member_output(output, label)
                if guard_public_wording(value, packet, deadline_sources=self._deadlines()):
                    output = _json(value)
                # Evidence IDs are assigned later, in participant order.
                _analysis_result(parts_by_stage[stage], value, {'evidence': []}, self.sources)
            except ProviderError as error:
                # The other calls are already in flight. Keep valid siblings,
                # but never publish this output or start reviews on a subset.
                invalid[stage] = error
                return
            self.after_step(stage, output)  # Rechecks cancellation before publication.
            validated[stage] = value

        _parallel_analyses(
            parts, self.connections, packet, (prompts.RESUMING if self.restart else '') + self.analysis_instruction,
            self.before_step, self._check_deadline, lambda: MAX_DISCUSSION_SECONDS - (time.monotonic() - self.started),
            accept_parallel, before_batch=before_batch)
        if invalid:
            stage = next(stage for stage in parts_by_stage if stage in invalid)
            if self.checkpoint:
                self.checkpoint(stage, self.public, [], [], [])
            raise invalid[stage]
        return validated

    def analyse(self, parallel, before_batch):
        state = self.state
        if any(not part.get('assignment') for part in state['participants']):
            # Rounds already awaiting confirmation at upgrade have no assignments.
            assign_responsibilities(state['participants'], state['brief'].get('goal', '') + '\n' + self.original[-1]['content'])
        if state.get('round_sources_only'):
            state.pop('public_search_query', None)
        elif state.get('public_search_query') and not state.get('public_research'):
            self._enter('research')
            info, discovered = lookup_public_sources(state['public_search_query'], state.get('public_search_provider'))
            state['public_research'] = info
            state['sources'] = [*state.get('sources', []), *discovered]
        self.sources = _sources(self.public, state)
        self._enter('analysis')
        if self.restart and not self.restart['stage'].startswith('analysis_'):
            self.claims = {claim['id']: claim for analysis in state['analyses'] for claim in analysis['claims']}
            return
        packet = _with_report({'conversation': self.original, 'brief': state['brief'], 'scope': self._scope(),
                               'sources': _model_sources(self.sources)}, state)
        if state.get('round_sources_only') or state.get('public_research'):
            packet['research_scope'] = research_note(state.get('public_research'))
        # Completed siblings may be later in the roster than the failed
        # member. Rebuild their evidence in the original order, without making
        # it visible to any unfinished independent analysis.
        validated = {}
        pending = []
        for part in state['participants']:
            stage = f'analysis_{part["id"]}'
            if stage not in self.done:
                pending.append(part)
                continue
            saved = self.restart.get('analysis_outputs', {}).get(stage)
            value = _member_output(saved, '已保存的独立分析')
            _analysis_result(part, value, {'evidence': []}, self.sources)
            validated[stage] = value
        if parallel and pending:
            validated.update(self._parallel_results(pending, packet, before_batch))
        if self.restart:
            state['evidence'] = []
            state['analyses'] = []
        analyses = []
        for part in state['participants']:
            stage = f'analysis_{part["id"]}'
            if stage in validated:
                value = validated[stage]
            else:
                member_packet, instruction = analysis_input(part, packet, self.analysis_instruction)
                value = self._ask(stage, '独立分析 · ' + part['label'], part['role'], member_packet, instruction)
            analysis = _analysis_result(part, value, state, self.sources)
            self.claims.update({claim['id']: claim for claim in analysis['claims']})
            analyses.append(analysis)
            state['analyses'] = analyses.copy()
            self.persist(state)
        self.discussion = [{'member': part['label'], 'role': '独立分析', 'content': analysis['recommendation']}
                           for part, analysis in zip(state['participants'], analyses)]

    def review(self):
        self._enter('review')
        state = self.state
        findings = list(state['reviews']) if self.restart else []
        for index, (part, own) in enumerate(zip(state['participants'], state['analyses'])):
            stage = f'review_{part["id"]}'
            if stage in self.done:
                continue
            new_messages = self._collect_updates(stage)
            others = [a for a in state['analyses'] if a['participant'] != part['id']]
            eligible = {c['id']: c for a in others for c in a['claims']}
            cited_ids = {ref for claim in eligible.values() for ref in claim['evidence_ids']}
            cited_evidence = [{key: item[key] for key in ('id', 'source', 'type', 'excerpt', 'scope')}
                              for item in state['evidence'] if item['id'] in cited_ids]
            packet = {
                'conversation': self.public, 'brief': state['brief'], 'other_analyses': others,
                'own_basis': {'stance_reason': own['stance_reason'], 'unknowns': own['unknowns'],
                              'claims': [claim['text'] for claim in own['claims']]},
                'review_targets': {key: self.members[c['author']]['label'] for key, c in eligible.items()},
                'evidence': cited_evidence,
                # Review independent claims before seeing another reviewer's verdict.
                # Keep user turns, cited material and replies to explicit mentions.
                'discussion': _compact_discussion(
                    [turn for turn in self.discussion
                     if turn.get('role') != '回应用户' or turn.get('target_provider')],
                    [a['recommendation'] for a in others], drop_roles=('交叉核验',)),
                'sources': _model_sources(self.sources),
            }
            instruction = prompts.REVIEW + prompts.PREMISE + '\n' + prompts.REVIEW_LENSES[index]
            if state.get('discussion_mode') == 'deep':
                packet['own_claims_for_audit'] = {claim['id']: claim['text'] for claim in own['claims']}
                instruction += prompts.SHARED_CHECK
            packet, instruction = review_update_request(packet, instruction, own, self.updates)
            value = self._ask(stage, '交叉核验 · ' + part['label'], part['role'], packet, instruction, new_messages)
            linked = _linked_findings(value, part, eligible, state, self.sources, len(findings), stage)
            record_premise(state, value, part['id'], eligible)
            record_shared_check(state, value, own, eligible)
            record_recheck(state, value, own, self.updates)
            state.setdefault('_review_through', {})[part['id']] = state.get('last_update')
            findings.extend(linked)
            state['reviews'] = findings.copy()
            self.discussion.extend({'member': part['label'], 'role': '交叉核验', 'to': self.members[f['author']]['label'],
                                    'claim_id': f['claim_id'], 'finding_id': f['id'], 'content': f['reason']} for f in linked)
            self.persist(state)

    def _ask_author(self, stage, label, author, findings, targets, own=None):
        new_messages = self._collect_updates(stage)
        packet = {'conversation': self.public, 'brief': self.state['brief']}
        if own:
            packet['own_analysis'] = own
        packet.update({
            'findings': findings, 'response_targets': targets,
            **response_evidence(findings, self.claims, self.state['evidence']),
            'sources': _model_sources(self.sources),
            'discussion': _compact_discussion(self.discussion, [own['recommendation']] if own else (),
                                              covered_finding_ids=[f['id'] for f in findings]),
        })
        instruction = prompts.RESPONSE if findings else prompts.RECHECK_ONLY
        recheck = own and self.updates and needs_recheck(self.state, author['id'])
        if recheck:
            packet, instruction = review_update_request(packet, instruction, own, self.updates)
        value = self._ask(stage, label, author['role'], packet, instruction, new_messages)
        answers = _responses(value, author['id'], findings, self.state, self.sources, claims=self.claims)
        if recheck:
            record_recheck(self.state, value, own, self.updates)
        if answers:
            opinion = _final_opinion(value, author['id'])
            if own:
                self.state['final_opinions'].append(opinion)
            else:
                self.state['final_opinions'] = [
                    opinion if old['participant'] == author['id'] else old for old in self.state['final_opinions']]
        return answers

    def _response_plan(self, has_pending_interjections):
        state = self.state
        by_author = {}
        for finding in state['reviews']:
            by_author.setdefault(finding['author'], []).append(finding)
        # Preserve any schedule already fixed at a response checkpoint. A
        # review retry, in contrast, still has all its reply slots available.
        planning = not self.restart or self.restart['stage'].startswith(('analysis_', 'review_'))
        pending = planning and has_pending_interjections and has_pending_interjections()
        if pending:
            self._collect_updates('before_responses')
        if planning and self.updates:
            # A late note may arrive after a member's review even if nobody
            # challenged them. Use only their still-reserved response slot.
            state['_recheck_targets'] = [
                member for member, through in state.get('_review_through', {}).items()
                if member not in by_author and (through != self.updates[-1]
                    or state.get('discussion_mode') and needs_recheck(state, member))]
        for member in state.get('_recheck_targets', []):
            by_author.setdefault(member, [])
        # A supported, non-material check already includes an explanation and
        # evidence. Don't buy an echo or infer a final opinion from silence.
        if planning and not state.get('unlinked_review_counts') and not pending:
            for member, items in by_author.items():
                covered = not self.has_updates or (
                    self.updates and state.get('discussion_mode') and state.get('_update_sources') == self.updates
                    and state.get('_review_through', {}).get(member) == self.updates[-1]
                    and not needs_recheck(state, member))
                if covered and ordinary_agreements(items) and member not in state.get('skipped_agreements', []):
                    state.setdefault('skipped_agreements', []).append(member)
        # A checkpoint can follow a skipped step, which has no completed call
        # to reuse. Respect the original schedule rather than calling it now.
        for member in state.get('skipped_agreements', []):
            by_author.pop(member, None)
        return by_author

    def respond(self, skip_step, has_pending_interjections):
        state = self.state
        responses = list(state['responses']) if self.restart else []
        by_author = self._response_plan(has_pending_interjections)
        # Persist the schedule before the very first response can fail.
        self._enter('response')
        if skip_step:
            for member in self.members:
                if member not in by_author:
                    skip_step(f'response_{member}')
        for analysis in state['analyses']:
            member = analysis['participant']
            stage = f'response_{member}'
            if stage in self.done or member not in by_author:
                continue
            part = self.members[member]
            findings = by_author[member]
            targets = {f['id']: self.members[f['reviewer']]['label'] for f in findings}
            label = '回应质疑' if findings else '复评补充'
            answers = self._ask_author(stage, label + ' · ' + part['label'], part, findings, targets, analysis)
            responses.extend(answers)
            state['responses'] = responses.copy()
            self.discussion.extend({'member': part['label'], 'role': '回应质疑', 'to': targets[a['finding_id']],
                                    'finding_id': a['finding_id'], 'content': a['reason']} for a in answers)
            self.persist(state)

    def _extra_candidates(self, has_pending_interjections):
        state = self.state
        responses = state['responses']
        flagged = [r for r in responses if r['important_new_evidence']]
        if self.restart.get('stage') in ('extra_review', 'extra_response'):
            # Older checkpoints scheduled the first flagged answer, even if its
            # citation would now be recognized as a repeated statement.
            scheduled = state.get('_extra_review_candidates')
            return [r for r in flagged if scheduled is None or r['finding_id'] in scheduled]
        candidates = additional_review_candidates(responses, state['reviews'], state['evidence'])
        if flagged and not candidates and (self.pending or (has_pending_interjections and has_pending_interjections())):
            return flagged  # Give peers a chance to consider a late user update.
        return candidates

    def _extra_findings(self, reviewer, author, item, claim):
        new_messages = self._collect_updates('extra_review')
        state = self.state
        packet = {
            'conversation': self.public, 'brief': state['brief'], 'claim': claim,
            'review_targets': {claim['id']: author['label']}, 'response': item,
            'evidence': state['evidence'], 'sources': _model_sources(self.sources),
            'discussion': _compact_discussion(self.discussion, [item['reason']]),
        }
        value = self._ask('extra_review', '追加核验', reviewer['role'], packet, prompts.REVIEW, new_messages)
        # The new evidence in the author's response must belong to this same claim.
        target = {**claim, 'evidence_ids': claim['evidence_ids'] + item['new_evidence_ids']}
        extra = _linked_findings(value, reviewer, {claim['id']: target}, state, self.sources,
                                 len(state['reviews']), 'extra_review')
        self.persist(state)
        return extra

    def review_extra(self, prepare_optional, skip_optional, skip_step, allow_extra_round, has_pending_interjections):
        restart_at = self.restart.get('stage')
        if restart_at == 'synthesizer' or (restart_at or '').startswith('reassess_'):
            return  # Already handled when the checkpoint was saved.
        state = self.state
        candidates = self._extra_candidates(has_pending_interjections)
        resuming = restart_at in ('extra_review', 'extra_response')
        if not candidates or (not resuming and allow_extra_round is not None and not allow_extra_round()):
            if skip_optional:
                skip_optional()
            _skip_extra_review(state, candidates)
            return
        item = candidates[0]
        target = next(f for f in state['reviews'] if f['id'] == item['finding_id'])
        author = self.members[item['author']]
        reviewer = self.members.get(target['reviewer'])
        if not reviewer or reviewer['id'] == author['id']:
            reviewer = next(part for part in state['participants'] if part['id'] != author['id'])
        state['_extra_review_candidates'] = [r['finding_id'] for r in candidates]
        self._enter('extra_review')
        if restart_at == 'extra_response':
            extra = self.restart['extra_findings']
        else:
            if prepare_optional:
                prepare_optional('extra_review', reviewer)
                prepare_optional('extra_response', author)
            extra = self._extra_findings(reviewer, author, item, self.claims[target['claim_id']])
        extra_responses = []
        if extra:
            targets = {f['id']: reviewer['label'] for f in extra}
            extra_responses = self._ask_author('extra_response', '追加回应', author, extra, targets)
        elif skip_step:
            skip_step('extra_response')
        state['extra_round'] = {'trigger': item, 'reviews': extra, 'responses': extra_responses}
        state.pop('_extra_review_candidates', None)
        if any(r['important_new_evidence'] for r in extra_responses) or len(candidates) > 1:
            state['unresolved'].append('已达到最多一轮追加讨论；其余重要新依据需在下一步核查。')
        if extra_responses:
            state['stop_reason'] = '已完成一轮追加核验与回应，达到追加轮次上限。'
        elif extra:
            state['stop_reason'] = '追加核验仅有普通正向核对，未收到逐项回应，达到追加轮次上限。'
        elif state.get('unlinked_review_counts', {}).get('extra_review'):
            state['stop_reason'] = '追加核验未能对应本轮指定的主张，相关问题仍待核实。'
        else:
            state['stop_reason'] = '已完成追加核验，未提出需回应的新质疑，达到追加轮次上限。'

    def _reassess_missing(self, prepare):
        """One independent pass per missing author and batch, within the approved ceiling."""
        if not prepare or not self.updates or self.state.get('discussion_mode') not in ('roundtable', 'deep'):
            return
        pending = iter(self.state['analyses'])
        while own := next(pending, None):
            participant = own['participant']
            through = self.updates[-1]
            stage = f'reassess_{participant}_{through}'
            if stage in self.done or not needs_recheck(self.state, participant):
                continue
            part = self.members[participant]
            if not prepare(stage, part):
                continue
            packet = {'conversation': self.public, 'brief': self.state['brief'],
                      'own_analysis': own, 'sources': _model_sources(self.sources)}
            packet, instruction = review_update_request(packet, prompts.RECHECK_ONLY, own, self.updates)
            value = self._ask(stage, '复评补充 · ' + part['label'], part['role'], packet, instruction)
            record_recheck(self.state, value, own, self.updates)
            self.persist(self.state)
            self.done.add(stage)
            # A correction can arrive while the author is rechecking. Do not
            # spend the reserved final call on an input already known to be old.
            self._collect_updates('synthesizer')
            if self.updates[-1] != through:
                pending = iter(self.state['analyses'])

    def synthesize(self, prepare_reassessment):
        state = self.state
        reviewed = assess_claims(state, self.claims)
        self._enter('synthesis')
        self._collect_updates('synthesizer')
        self._reassess_missing(prepare_reassessment)
        request = synthesis_request(state, reviewed, self.original, self.public, self.discussion, self.sources, self.has_updates)
        value = self._ask('synthesizer', '整理讨论结果', 'synthesizer', request.packet, request.instruction, self.pending.copy())
        size = min(len(self.original), len(self.public))
        user_statements = _round_user_statements(self.goal, self.public, state, size)
        record_summary(state, reviewed, request, value, source_map=self.sources, user_statements=user_statements,
                       pending_count=len(self.pending), user_updated=self.public != self.original)
        state.pop('sources', None)  # Keep traceable excerpts, not another copy of the selected files.
        # Keep only the per-member source numbers needed to confirm that a
        # review's draft was written after the last request for wording.
        if not state.get('_update_notes'):
            state.pop('_review_through', None)
        state.pop('_recheck_targets', None)
        self._enter('completed')
        return render_result(state)


def _skip_extra_review(state, candidates):
    if candidates:
        state['stop_reason'] = '剩余额度已留给最终建议，重要新依据仍待追加核验。'
        state['unresolved'].append(state['stop_reason'])
    elif state.get('skipped_agreements') and not state['responses']:
        state['stop_reason'] = '已记录有依据的正向核对，无需重复回应。'
    elif state['responses']:
        state['stop_reason'] = '已完成一轮交叉核验和必要回应，没有需要追加核验的重要新依据。'
    elif state.get('unlinked_review_counts'):
        state['stop_reason'] = '交叉核验未能对应可回应的成员主张，相关问题仍待核实。'
    else:
        state['stop_reason'] = '已完成一轮交叉核验，未提出需要回应的质疑。'


def run_decision(context, connections, state, before_step, after_step, persist, *,
                 before_discussion=None, prepare_optional=None, skip_optional=None, skip_step=None,
                 parallel_analysis=False, allow_extra_round=None, has_pending_interjections=None, before_batch=None,
                 restart=None, checkpoint=None, reuse_response=None, round_goal=None, prepare_reassessment=None):
    if state.get('version') != VERSION or state.get('phase') != 'confirmed':
        raise ProviderError('问题说明尚未确认，本轮不能开始独立分析。')
    discussion = _Discussion(
        context, connections, state, before_step, after_step, persist,
        before_discussion=before_discussion, restart=restart, checkpoint=checkpoint,
        reuse_response=reuse_response, round_goal=round_goal)
    discussion.analyse(parallel_analysis, before_batch)
    discussion.review()
    discussion.respond(skip_step, has_pending_interjections)
    discussion.review_extra(prepare_optional, skip_optional, skip_step, allow_extra_round, has_pending_interjections)
    return discussion.synthesize(prepare_reassessment)
