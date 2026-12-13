"""Deterministic vetoes for narrow contradictions. No voting or invented evidence."""
import re

from .decision_arithmetic import arithmetic_warning
from .decision_questions import unquoted_request


# Only collapse a closed set of equivalent predicates. The full prefix,
# including the party, time, exceptions and negation, remains part of the key.
_FREE_CANCEL = re.compile(r'(?:(?:允许|可以|可)?免费取消(?:订单)?|取消(?:订单)?(?:不收费|免费))$')


def claim_key(text):
    """Ignore terminal full stops, never questions, amounts, units or conditions."""
    text = ' '.join(text.split()).removesuffix('。').removesuffix('.').rstrip()
    return _FREE_CANCEL.sub('免费取消', text)


_CONDITIONAL = re.compile(
    r'如果|若|假设|前提下|除非|尚未|不能|不应|无法|并非|不代表|不足以|并不|不是|原先|此前|原本|之前|'
    r'是否|能否|不可|待核|需(?:要)?确认|先确认|尚不|未必|暂不|不要|别选|不选|不建议|[?？]')
_SENTENCES = re.compile(r'[^。！!；;\n]+')
_PERCENT = r'(?<![\d.])(?:100|\d{1,2})(?:\.\d+)?\s*[%％]'
_POPULATION = r'(?:全体|所有|全部)?(?:报名者|报名人(?:员|群)?|报名的?人|参加者|参与者|学员|顾客|客户|用户|员工|学生)'
_POPULATION_RATE = re.compile(
    rf'{_PERCENT}\s*的?{_POPULATION}|{_POPULATION}(?:中|中的|里|有|占|的|约|近|将|愿意|意愿|比例|达到|为|率|是|支持|满意|再来|复购|[:： ]){{1,12}}{_PERCENT}')
_SURVEY = re.compile(
    r'(?:回收|收到|收回|收集到|获得)(?:了|有效|共|仅|到|的|有效的)*\s*(\d{1,7})\s*份(?:有效)?(?:问卷|答卷|反馈)'
    r'|(\d{1,7})\s*(?:人|位)(?:填写|回答|提交|回复|回应|完成)了?(?:调查|问卷|访问|反馈)')
_TOTAL = re.compile(
    rf'(?:报名(?:的|共|人数|有|为|了)*|{_POPULATION}(?:有|共|总数|为)*)\s*(\d{{1,7}})\s*[人位]'
    rf'|(\d{{1,7}})\s*(?:名|位|人)?{_POPULATION}')


def _numbers(pattern, text):
    return {int(a or b) for a, b in pattern.findall(text)}


def survey_limit(text, sources):
    """Don't promote a response rate from an identified subset to a population fact."""
    if not isinstance(text, str) or not _POPULATION_RATE.search(text):
        return ''
    if not any(_POPULATION_RATE.search(sentence) and not _CONDITIONAL.search(sentence)
               and not re.search(r'答卷者|受访者|被访者|受访的|作答的|回收的|样本中|推测|估计|有代表性', sentence)
               for sentence in _SENTENCES.findall(unquoted_request(text))):
        return ''
    for source in sources:
        if not isinstance(source, str) or not _SURVEY.search(source):
            continue
        counts, totals = _numbers(_SURVEY, source), _numbers(_TOTAL, source)
        if len(counts) == len(totals) == 1:
            count, total = counts.pop(), totals.pop()
            if 0 < count < total:
                return (f'问卷只收到了{count}份反馈，涉及的总体有{total}人。'
                        '答卷中的比例不能直接当作全体的比例。先核实未回复者的情况和样本代表性。')
    return ''


_VENUE = r'[甲乙丙丁ABCD](?:场地|场馆|馆|厅|方案)?'
_CAPACITY = re.compile(rf'({_VENUE})(?:最多|上限|限|仅|只有|只能|可|能|容量|为|坐|容纳|接待|[:： ]){{1,6}}(\d{{1,5}})\s*(?:人|位|个?座位)')
_ATTENDANCE = re.compile(
    r'(?:我们(?:现在|一共|共有|有)?|人数(?:改为|改成|变成|为|是|共|[:：])|实到|到场|共计|总共|现在|实际(?:是|有)?)\s*(\d{1,5})\s*[人位]'
    r'|(?<![\d.])(\d{1,5})\s*[人位](?:都|要|必须|务必|需|得|一起|同时){0,4}(?:同场|到场|参加|在一起|一起坐)')
_SAME_ROOM = re.compile(r'(?:必须|务必|都要|一定要|需要|要求|需)(?:一起|全部|同时)?同场|不能分场')
_RELEASE = re.compile(r'可以分场|可分场|不(?:再)?(?:要求|用|必|需|需要)同场|无需同场')
_INTENT = re.compile(rf'(?:建议|选择|选|定|订|首选|锁定|预订|倾向|推荐)(?:选择|用|预订|方案|场地)?\s*({_VENUE})(?![a-zA-Z])')
_BUDGET = re.compile(r'预算(?:上限|改成|改为|调到|放宽到|降到|提高到|调整为|变为|为|是|[:： ]){0,3}(\d{1,8})\s*元')
_COUNT_CLAIM = re.compile(r'(?<![\d.])(\d{1,5})\s*[人位](?:正好|刚好|恰好|都能|就能|可以|足以|坐满|坐得下)')


# An unconditional checkout rule is distinct from the number of events or
# deliveries. Leave questions, supplier-specific terms and split scenarios
# the user actually raised to the members.
_ONE_ORDER = re.compile(
    r'(?:(?:两家|两边|双方|甲乙两家|这两家)?(?:都(?:是|必须|只能)?|均(?:为|须|是)?)|(?:这次|本次|我们)?(?:只能|必须|统一))'
    r'(?:一次(?:性)?下单|下(?:一|1)(?:张|笔|个)?(?:订单|单)|合并(?:成|为)一单)[。！!]?$')
_SEPARATE = re.compile(
    r'拆单|分单下单|分两单|分为两单|分(?:别|开|批|两次|多次)下单|各(?:自)?(?:下|订)(?:一|1)(?:次单?|单)|(?:分|拆)(?:成|作|为)?(?:两|2|多)(?:张|笔|个)?(?:订单|单)'
    r'|(?:两|2|多)(?:张|笔|个)?订单|(?:上午.{0,4}下午|上下午|分场次)(?:两单|各一单)')
_RECONFIRM = re.compile(
    r'(?:能否|可否|是否|前提是|需确认|需核实|可以不可以)[^。；？]{0,35}(?:一次下单|合并下单|一(?:张|笔|个)[^。；？]{0,10}(?:订单|单)|(?<![下每])一单)')
_KEEP = re.compile(r'无需|不用|不再|不应|不宜|不能|不允许|不建议|不必|不可|禁止|别再|不要|避免|排除|不符合|不适用|违反')


def single_order_quote(statements):
    """Return a literal current instruction. A draft brief cannot create this restriction."""
    fixed = ''
    for raw in statements:
        statement = re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', unquoted_request(raw))
        clauses = [part.strip() for part in re.split(r'[，,；;。\n]', statement)]
        if (_SEPARATE.search(statement)
                or (re.search(r'不确定|不清楚|没想好|没说清|听说|原来|过去|以前|假设|如果|能否|是否', statement)
                    and re.search(r'一次下单|下一单|一张订单', statement))
                or re.search(r'(?:改成|改为|变成|放宽|取消|不再|假设|如果|比较|考虑|允许|同意).{0,14}(?:下单|订单|拆分|分开|拆着|分批|这个限制|这条限制|下单限制)', statement)):
            fixed = ''
        elif confirmed := next((part for part in clauses if _ONE_ORDER.fullmatch(part)), ''):
            fixed = confirmed
        elif re.search(r'一次下单|一单|下单方式|订单数量', statement):
            fixed = ''
    return fixed


def _reopens_order(text):
    words = unquoted_request(text)
    return not _KEEP.search(words) and bool(_SEPARATE.search(words) or _RECONFIRM.search(words)
                                            or re.search(r'“一次下单”(?:能否|是否)', text))


def _active_terms(text):
    """Only remove independent suggestions that reopen the fixed order count."""
    if not isinstance(text, str) or not text.strip() or len(text) > 1000 or not _reopens_order(text):
        return text
    terms = re.split(r'(?<=[；;])', text)
    if any(part.count(left) != part.count(right) for part in terms for left, right in ('“”', '「」', '『』')):
        return text
    if any(part.count('"') % 2 for part in terms):
        return text
    kept = [part for part in terms if not _reopens_order(part)]
    return ''.join(kept).strip().rstrip('；;')


def _option(text):
    return {choice[0] for choice in _INTENT.findall(text)}


class DecisionCheck:
    """Use user statements in order, with no model brief, memory or voting."""

    def __init__(self, statements, state):
        self.words = [re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', unquoted_request(item))
                      for item in statements if item]
        self.counts, self.budgets, self.capacities = [], [], {}
        self.same_room = False
        self.one_order = bool(single_order_quote(self.words))
        for turn in self.words:
            for part in re.split('[，,。；;！!\n]', turn):
                if _RELEASE.search(part):
                    self.same_room = False
                if _CONDITIONAL.search(part) or re.search(r'假如|原来|听说|据说|大概|可能|预计|不是|以为|或是', part):
                    continue
                if _SAME_ROOM.search(part):
                    self.same_room = True
                if len(counts := _numbers(_ATTENDANCE, part)) == 1:
                    self.counts.append(counts.pop())
                if len(budget := _BUDGET.findall(part)) == 1:
                    self.budgets.append(int(budget[0]))
                for venue, seats in _CAPACITY.findall(part):
                    self.capacities[venue[0]] = int(seats)
        conflicts = {key for group in state.get('conflicting_claim_groups', []) for key in group}
        for basis in (state.get('summary') or {}).get('basis', []):
            if isinstance(basis, dict) and basis.get('evidence_by_verdict'):
                conflicts.update(basis.get('claim_ids', []))
        disputed = {f.get('claim_id') for f in state.get('reviews', []) if f.get('unproven_metric_link')}
        self.blocked = {}
        for analysis in state.get('analyses', []):
            for claim in analysis.get('claims', []):
                key = claim.get('id')
                if key in conflicts or key in disputed or claim.get('verification_status') == 'refuted':
                    self.blocked[key] = claim

    def _conditions(self, sentence):
        if self.counts:
            count = self.counts[-1]
            if self.same_room:
                for choice in sorted(_option(sentence)):
                    seats = self.capacities.get(choice)
                    if seats and seats < count:
                        return (f'按你给出的条件，{count}人必须同场，{choice}最多容纳{seats}人，少{count - seats}个座位。'
                                f'先排除{choice}，再从能容纳全部人员的场地中比较费用。')
            stated = _numbers(_ATTENDANCE, sentence) | {int(n) for n in _COUNT_CLAIM.findall(sentence)}
            if (set(self.counts) - {count}) & stated:
                return f'人数已更新为{count}人。原建议仍沿用之前的人数，先按最新人数重新核对可行性。'
        if self.budgets:
            budget = self.budgets[-1]
            if (set(self.budgets) - {budget}) & {int(n) for n in _BUDGET.findall(sentence)}:
                return f'预算已更新为{budget}元。原建议仍使用早先的预算，需要重新核对费用。'
        return ''

    def issue(self, text, *, depends_on=()):
        if not isinstance(text, str):
            return ''
        if warning := arithmetic_warning(text):
            return warning + '请按实际条件重新核算后再采用建议。'
        if issue := survey_limit(text, self.words):
            return issue
        for sentence in _SENTENCES.findall(unquoted_request(text)):
            if _CONDITIONAL.search(sentence):
                continue
            if issue := self._conditions(sentence):
                return issue
            for key, claim in self.blocked.items():
                original = claim_key(claim.get('text', ''))
                if len(original) < 4:
                    continue
                repeated = original in claim_key(sentence)
                if original.endswith('免费取消') and original[:-4] in _option(sentence):
                    repeated |= '免费取消' in claim_key(sentence)
                if repeated or key in depends_on:
                    return ('这条建议依赖一项有反驳依据或缺少证据的主张。'
                            '请先核对报告里的原文和适用条件，再决定是否采用这项建议。')
        return ''

    def draft_issue(self, draft, advice=''):
        if self.issue(draft) or arithmetic_warning(advice):
            return True
        if not isinstance(advice, str) or _CONDITIONAL.search(advice):
            return False
        # A follow-up question to another supplier is not a booking.
        if not re.search(r'预订|预定|下单|确定选|确认订', draft) or _CONDITIONAL.search(draft):
            return False
        chosen, booked = _option(advice), _option(draft)
        return len(chosen) == len(booked) == 1 and chosen != booked

    def _comparison(self, item):
        name, trade, terms = (item.get(key, '') for key in ('name', 'tradeoffs', 'conditions'))
        # Leave malformed records to the usual summary validator.
        if (not isinstance(name, str) or not name.strip() or len(name) > 300
                or not isinstance(trade, str) or not trade.strip() or len(trade) > 1000
                or not isinstance(terms, str) or len(terms) > 1000):
            return item
        if any(arithmetic_warning(part) for part in (name, trade, terms)):
            return None
        if not self.one_order:
            return item
        trade = _active_terms(trade)
        if _reopens_order(name) or not trade:
            return None
        return {**item, 'tradeoffs': trade, **({'conditions': _active_terms(terms)} if terms else {})}

    def prepare_summary(self, value):
        """Check new comparisons before saving. Preserve the original discussion."""
        changed = False
        advice = value.get('recommendation')
        if self.one_order and isinstance(advice, str) and 0 < len(advice) <= 3000:
            # Only drop a separate trailing hypothetical after an actual choice.
            lead, end, tail = advice.rstrip('。').rpartition('。')
            if end and _option(lead) and _reopens_order(tail):
                value['recommendation'] = lead + end
                changed = True
        for field in ('options', 'conditions', 'next_steps', 'unknowns'):
            items = value.get(field)
            if not isinstance(items, list) or len(items) > (8 if field == 'options' else 12):
                continue
            retained = []
            for item in items:
                if field == 'options' and isinstance(item, dict):
                    item = self._comparison(item)
                    if item is None:
                        continue
                elif field != 'options' and isinstance(item, str) and item.strip() and len(item) <= 1000:
                    if field == 'unknowns' and arithmetic_warning(item):
                        continue
                    if self.one_order:
                        item = _active_terms(item)
                        if not item:
                            continue
                retained.append(item)
            if retained != items:
                value[field] = retained
                changed = True
        return self.apply(value) or changed

    def apply(self, value):
        """Check before publication, including text reused by the copy button."""
        changed = False
        advice = value.get('recommendation', '')
        refs = value.get('relies_on')
        issue = self.issue(advice, depends_on=refs if isinstance(refs, list) else ())
        if issue:
            value['recommendation'] = issue
            changed = True
        draft = value.get('sendable_text')
        if isinstance(draft, str) and (issue or self.draft_issue(draft, advice)):
            del value['sendable_text']
            changed = True
        for field in ('conditions', 'next_steps'):
            if isinstance(rows := value.get(field), list):
                for i, line in enumerate(rows):
                    if not isinstance(line, str):
                        continue
                    if warning := arithmetic_warning(line):
                        rows[i] = warning + '已暂停采用这项比较。'
                        changed = True
                    elif self.issue(line) or ('可原样发送' in line and (issue or self.draft_issue(line, advice))):
                        rows[i] = '原文与本轮的条件或核验记录不符，已暂停采用，请先核对。'
                        changed = True
        return changed
