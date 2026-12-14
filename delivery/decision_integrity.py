"""Deterministic vetoes for narrow contradictions. No voting or invented evidence."""
import re

from .decision_arithmetic import arithmetic_warning, recorded_wait
from .decision_checks import current_rechecks, revised_claims
from .decision_constraints import asserted_clauses, qualify_response_choice, room_requirement
from .decision_counts import confirmed_overlap
from .decision_questions import grounded_tradeoff, unquoted_request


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
_CHANGE = r'(?:更正为|更正成|改成|改为|改到|调到|放宽到|降到|提高到|调整为|调整到|变为|变成|增至|减至|降至|改回)'
_HEADCOUNT_CHANGE = rf'(?:(?:从|由)\s*\d{{1,5}}\s*个?[人位]?\s*)?{_CHANGE}'
_CAPACITY = re.compile(
    rf'({_VENUE})(?:的)?(?:最多|上限|限|仅|只有|只能|可|能|容量|为|坐|容纳|接待|[:： ]){{1,6}}'
    rf'(?:{_HEADCOUNT_CHANGE})?\s*(\d{{1,5}})\s*(?:个?人|位|个?座位)(?!左右|以上|以下|起|至|到|或)')
_ATTENDANCE = re.compile(
    rf'(?:我们(?:现在|目前)?(?:一共|共有|总共|共|有)?|(?<!容纳)(?<!限定)人数(?:{_HEADCOUNT_CHANGE}|为|是|共|[:：])|'
    r'实到|到场|共计|总共|一共|(?<![甲乙丙丁ABCD厅馆])(?<!场地)现在|实际(?:是|有)?)\s*(\d{1,5})\s*个?[人位](?!左右|以上|以下|起|至|到|或)'
    r'|(?<![\d.])(\d{1,5})\s*个?[人位](?:都|要|必须|务必|需|得|一起|同时){0,4}(?:同场|到场|参加|在一起|一起坐)')
_INTENT = re.compile(rf'(?:建议|选择|选|定|订|首选|锁定|预订|倾向|推荐)(?:选择|用|预订|方案|场地)?\s*({_VENUE})(?![a-zA-Z])')
_BUDGET = re.compile(
    rf'预算(?:上限|最多|不得超过|不超过|为|是|[:： ]){{0,3}}(?:(?:(?:从|由)\s*\d{{1,8}}\s*元?\s*)?{_CHANGE})?'
    r'\s*(\d{1,8})\s*元(?!左右|以上|以下|起|至|到|或)')
_PER_UNIT = re.compile(r'人均|单人|每(?:个)?[人位组场笔次日天月年桌]|每天|每日|单场|单次')
_COUNT_CLAIM = re.compile(r'(?<![\d.])(\d{1,5})\s*个?[人位](?:正好|刚好|恰好|都能|就能|可以|足以|坐满|坐得下)')


def _budgets(text):
    return {int(amount) for part in re.split('[，,]', text) if not _PER_UNIT.search(part)
            for amount in _BUDGET.findall(part)}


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

# A restriction for one supplier or guest must never disqualify other venues.
_SLOT_RULE = re.compile(
    r'(?P<subject>两(?:间|家|个)?(?:场地|场馆|房间|会议室|直播间|档期|档)|甲乙(?:两档|两家|两间)?|所有(?:场地|档期))?'
    r'(?:都|均|一律)(?:明确|确认)?(?:不能|不可(?:以)?|不得|不允许|不提供|禁止|不支持)'
    r'(?P<entry>提前(?:进场|入场|使用)(?:或|和|、))?(?:延时|加时|延长(?:使用时间|档期|时段))$')
_VENUE_WORD = re.compile(r'场地|场馆|会场|会议室|直播间|房间|档期|[甲乙丙丁AB](?:档|房)')
_EXTENSION = re.compile(
    r'延时|加时|续用|(?:延长|延后|多给|多用|延至|延到|继续使用至)(?:到|至)?'
    r'(?=退场|离场|使用|档期|时段|场地|[甲乙丙丁AB]|至少|约?\d|[一二三四五六七八九十]|[：:])')
_REOPEN = re.compile(r'能否|是否|可否|可行|商量|问|联系|同意|允许|争取|协调|谈|确认|需|费用|加价|多给|向场地')
_OTHER_SLOT = re.compile(r'另找|另订|另选|换到|换个|改选|另换|新(?:的)?场地|已排除|不提供|无法')
_NEXT_ALTERNATIVE = re.compile(r'[，,]或(?=另找|另换|另订|换到|询问|问|联系|第[一二三四五六七八九十\d]+位|缩短|调整)')


def _fixed_end_time(words):
    fixed_at = None
    for index, turn in enumerate(words):
        for clause in re.split('[，,。！!；;\n]', re.sub(r'[ \t]+', '', turn)):
            rule = _SLOT_RULE.fullmatch(clause)
            if rule and (rule['entry'] or _VENUE_WORD.search(turn) or '档' in clause):
                fixed_at = index
            elif fixed_at is not None and (
                    _EXTENSION.search(clause) or re.search(r'允许延长|同意延长|取消限制|放宽限制|之前的限制|全部作废|推倒重来', clause)
                    or fixed_at == index - 1 and re.search(r'(?:刚才|上一条).{0,5}(?:撤回|作废|不算)', clause)):
                # A later exception, new scenario or explicit request to ask
                # about overtime needs fresh interpretation by the members.
                fixed_at = None
    return fixed_at is not None


def _asks_for_more_time(text):
    for clause in re.split('[，,。；;！？!?]', re.sub(r'\s+', '', unquoted_request(text))):
        if not _VENUE_WORD.search(clause) or not _REOPEN.search(clause):
            continue
        for match in _EXTENSION.finditer(clause):
            before = clause[:match.start()]
            if (not _KEEP.search(before) and not _OTHER_SLOT.search(before)
                    and not re.match(r'(?:不可行|不允许|已排除|不适用)', clause[match.end():])):
                return True
    return False


def _available_slot_terms(text):
    """Keep complete alternatives, never change a deadline or invent consent."""
    if not _asks_for_more_time(text):
        return text
    kept = []
    removing = False
    for part in re.split(r'(?<=[。；;！!？?])', text):
        continuation = removing and re.match(r'^\s*[甲乙丙丁AB](?:档|房)?(?:要|需|得)?(?:延长|延后|加时|续用)', part)
        if not continuation and not _asks_for_more_time(part):
            if removing:
                part = re.sub(r'^\s*或者?', '可以先商量', part)
            kept.append(part)
            removing = False
            continue
        removing = part.endswith(('；', ';'))
        # An independent alternative can share a sentence with the suggestion.
        # Don't promote anything inside parentheses or quotations to advice.
        alternative = _NEXT_ALTERNATIVE.search(part)
        if alternative:
            prefix = part[:alternative.start()]
            tail = part[alternative.end():]
            if (all(prefix.count(a) == prefix.count(b) for a, b in ('（）', '()', '“”', '「」', '‘’'))
                    and not _asks_for_more_time(tail)):
                condition = re.match(r'^(?:如果|若)[^，,。；;]{1,32}[，,]', prefix)
                kept.append((condition[0] if condition and not _EXTENSION.search(condition[0]) else '') + tail)
                removing = False
        elif re.search(r'能否(?:延时|加时)或另(?:给|找|换)', part):
            kept.append(re.sub(r'能否(?:延时|加时)或另', '能否另', part))
            removing = False
    return ''.join(kept).strip().rstrip('；;')


_PREPARATION = r'(?:前期|前置|前序|前面|准备|换场|开场前)'
_CUT_PREPARATION = re.compile(
    rf'(?:压缩|缩短){_PREPARATION}|{_PREPARATION}[^。；，,]{{0,18}}(?:压缩|缩短)')


def _earlier_only(text):
    """Don't veto a change to arrival itself or a cut for a different goal."""
    if not isinstance(text, str) or not 0 < len(text) <= 1000:
        return False
    clause = unquoted_request(text)
    return bool(_CUT_PREPARATION.search(clause) and not _KEEP.search(clause)
                and not re.search(r'提前到|提前抵达|到场|推迟|节省费用|成本|预算|省钱|无效|没用|不会|反而|增加等待', clause))


def _check_idle_time(value, statements):
    """A shorter setup cannot close a gap after a fixed, later start."""
    advice = value['recommendation']
    if '等' not in advice or not (notice := recorded_wait(advice, statements)) or notice in advice:
        return False
    retained = {}
    for key in ('next_steps', 'unknowns', 'options'):
        rows = value.get(key)
        if isinstance(rows, list) and len(rows) <= (8 if key == 'options' else 12):
            kept = [item for item in rows if not _earlier_only(
                item.get('name') if key == 'options' and isinstance(item, dict) else item)]
            if len(kept) != len(rows):
                retained[key] = kept
    # Drop only an independent alternative. Keep the numerical timeline and
    # annotate it if the proposed change is part of a larger sentence.
    revised = advice
    if advice == unquoted_request(advice) and not re.search(r'[「」“”‘’]', advice):
        revised = re.sub(r'[，,]或者?([^；;。!?！？\n()（）]{2,100})(?=[；;。]|$)',
                         lambda m: '' if _earlier_only(m[1]) else m[0], advice)
    if revised == advice and not retained and not any(_earlier_only(c) for c in re.split('[。；;]', advice)):
        return False
    if len(revised) + len(notice) + 2 > 3000:
        return False
    value.update(retained, recommendation=revised + '\n\n' + notice)
    return True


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


_HOLD_BOOKING = re.compile(
    r'(?:先|需要?|务必)(?:向.{1,12}?)?(?:确认|核实|核对|问清|询问)|'
    r'(?:暂缓|暂不|别|不要|不建议|不宜|不能)(?:直接|急着|立即|马上)?(?:预[定订]|下单|订[房票座])|'
    r'(?:确认|核实).{0,20}?(?:后|再|才).{0,8}(?:预[订定]|下单|决定)|'
    r'(?:如果|假如|若|只有|只要).{1,60}(?:再|才|考虑|可以|就)(?:考虑|决定|选择|选|订|预[订定]|下单)')
_BOOK_NOW = re.compile(
    r'(?:^|[，,：:\s])(?:(?:我[们方]?|本人)(?:就|现在|直接)?(?:确定|确认|决定)|'
    r'(?:请|麻烦)(?:帮|为|给)(?:我[们方]?|本人)|确认|确定|请直接|请)'
    r'(?:直接|马上|现在|要)?(?:预[订定]|下单|订(?:下|好|[甲乙丙丁ABCD房票座]))')


def _premature_booking(advice, draft):
    if not _HOLD_BOOKING.search(advice):
        return False
    for sentence in re.findall(r'[^。！？!?；;\n]+[。！？!?；;]?', draft):
        if (_BOOK_NOW.search(sentence) and not _CONDITIONAL.search(sentence)
                and not re.search(r'请问|假如|只要|确认后|满足.{0,12}后|待.{1,18}后|再决定', sentence)):
            return True
    return False


class DecisionCheck:
    """Use user statements in order, with no model brief, memory or voting."""

    def __init__(self, statements, state):
        self.statements = [re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', item)
                           for item in statements if isinstance(item, str) and item.strip()]
        self.words = [unquoted_request(item) for item in self.statements]
        self.priority_answered = bool(self.statements and state.get('scope', {}).get('priority_quote')
                                      and state['scope']['priority_quote'] == self.statements[-1])
        self.overlap = confirmed_overlap(self.statements)
        self.counts, self.budgets, self.capacities = [], [], {}
        self.same_room = False
        self.one_order = bool(single_order_quote(self.words))
        self.fixed_end = _fixed_end_time(self.words)
        for turn in self.words:
            rule = room_requirement(turn)
            if rule:
                self.same_room = rule[0]
            for clause in asserted_clauses(turn):
                part = clause[0].strip()
                # "不能分场" is an unconditional constraint, not a hedge
                # on the number of attendees in the very same clause.
                explicit = rule and part == rule[1]
                if not explicit and (_CONDITIONAL.search(part) or '或是' in part):
                    continue
                counts = _numbers(_ATTENDANCE, part)
                if explicit and (count := re.search(r'(\d{1,5})\s*个?[人位]', part)):
                    counts.add(int(count[1]))
                if len(counts) == 1:
                    self.counts.append(counts.pop())
                if len(budget := _budgets(part)) == 1:
                    self.budgets.append(budget.pop())
                for venue, seats in _CAPACITY.findall(part):
                    self.capacities[venue[0]] = int(seats)
        conflicts = {key for group in state.get('conflicting_claim_groups', []) for key in group}
        for basis in (state.get('summary') or {}).get('basis', []):
            if isinstance(basis, dict) and basis.get('evidence_by_verdict'):
                conflicts.update(basis.get('claim_ids', []))
        self.has_conflict = bool(conflicts)
        disputed = {f.get('claim_id') for f in state.get('reviews', []) if f.get('unproven_metric_link')}
        self.revised = revised_claims(current_rechecks(state)) if state.get('last_update') else {}
        self.blocked = {}
        self.current = set()
        for analysis in state.get('analyses', []):
            for claim in analysis.get('claims', []):
                key = claim.get('id')
                if key in conflicts or key in disputed or key in self.revised or claim.get('verification_status') == 'refuted':
                    self.blocked[key] = claim
                elif claim.get('verification_status') == 'supported':
                    self.current.add(claim_key(claim.get('text', '')))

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
            if (set(self.budgets) - {budget}) & _budgets(sentence):
                return f'预算已更新为{budget}元。原建议仍使用早先的预算，需要重新核对费用。'
        return ''

    def issue(self, text, *, depends_on=()):
        if not isinstance(text, str):
            return ''
        if warning := arithmetic_warning(text):
            return warning + '请按实际条件重新核算后再采用建议。'
        if self.overlap and (warning := self.overlap.warning(text)):
            return warning
        if issue := survey_limit(text, self.words):
            return issue
        relied = {key.strip().upper() for key in depends_on if isinstance(key, str)}
        for sentence in _SENTENCES.findall(unquoted_request(text)):
            if _CONDITIONAL.search(sentence):
                continue
            if issue := self._conditions(sentence):
                return issue
            for key, claim in self.blocked.items():
                original = claim_key(claim.get('text', ''))
                repeated = len(original) >= 4 and original in claim_key(sentence)
                if original.endswith('免费取消') and original[:-4] in _option(sentence):
                    repeated |= '免费取消' in claim_key(sentence)
                if key in self.revised:
                    # An explicit dependency is tied to its ID, but identical
                    # wording might still have separate, current support.
                    if key not in relied and (not repeated or original in self.current):
                        continue
                    if re.search(r'不再成立|已撤回|已修正|已作废|不再适用|原说法有误|已失效', sentence):
                        continue
                    verdict = '已修正' if self.revised[key] == 'revise' else '暂未确认'
                    action = ('请先核对最新的取消条件和费用，再决定是否预订。' if original.endswith('免费取消')
                              else '请先对照最新补充核实这一前提，再决定是否采用建议。')
                    return f'这条建议仍依赖成员在你补充后{verdict}的原判断。' + action
                if repeated or key in relied:
                    return ('这条建议依赖一项有反驳依据或缺少证据的主张。'
                            '请先核对报告里的原文和适用条件，再决定是否采用这项建议。')
        return ''

    def draft_issue(self, draft, advice=''):
        if self.issue(draft) or arithmetic_warning(advice):
            return True
        if self.fixed_end and _asks_for_more_time(draft):
            return True
        if not isinstance(advice, str):
            return False
        if _premature_booking(advice, draft):
            return True
        if _CONDITIONAL.search(advice):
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
        if any(self.issue(part) for part in (name, trade, terms)):
            return None
        if self.fixed_end and any(_asks_for_more_time(part) for part in (name, trade, terms)):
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
        # Preserve conflicts and additional conditions in the normal answer.
        # Questions remain in the full report, separate from the two facts.
        if (not self.has_conflict and value.get('priority_pairs')
                and not any(value.get(k) for k in ('conditions', 'next_steps', 'sendable_text', 'options'))
                and isinstance(advice, str) and 0 < len(advice) <= 3000
                and (paired := grounded_tradeoff(value['priority_pairs'], self.statements)) and paired != advice):
            advice = value['recommendation'] = paired
            changed = True
        if self.fixed_end and isinstance(advice, str) and 0 < len(advice) <= 3000:
            usable = _available_slot_terms(advice)
            if usable != advice:
                advice = value['recommendation'] = usable or '你已说明现有档期不能延时。请按原定退场时间核对可行性。'
                changed = True
            if _check_idle_time(value, self.words):
                advice = value['recommendation']
                changed = True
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
                    if self.priority_answered and field in ('conditions', 'next_steps', 'unknowns'):
                        from .decision_questions import without_answered_priority
                        item = without_answered_priority(item)
                        if not item:
                            continue
                    if self.fixed_end:
                        item = _available_slot_terms(item)
                        if not item:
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
        response_choice = ''
        if not issue:
            revised, response_choice = qualify_response_choice(advice, self.words)
            if response_choice:
                value['recommendation'] = advice = revised
                changed = True
        if issue:
            value['recommendation'] = issue
            value.pop('relies_on', None)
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
                    if (response_choice and field == 'conditions' and response_choice in line
                            and re.fullmatch(r'[^，,。？！；;\n]{1,80}(?:得到|收到|取得|拿到)[^，,。？！；;\n]{0,35}明确(?:答复|回复)[。]?', line)
                            and not re.search(r'能满足|符合|肯定|有利|同意', line)):
                        line = rows[i] = line.rstrip('。') + f'，且答复表明{response_choice}符合要求。'
                        changed = True
                    if warning := arithmetic_warning(line):
                        rows[i] = warning + '已暂停采用这项比较。'
                        changed = True
                    elif self.issue(line) or ('可原样发送' in line and (issue or self.draft_issue(line, advice))):
                        rows[i] = '原文与本轮的条件或核验记录不符，已暂停采用，请先核对。'
                        changed = True
        return changed
