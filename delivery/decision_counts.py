"""Reconcile two explicit confirmation lists. Never infer membership from model replies."""
import re
from dataclasses import dataclass

from .decision_questions import unquoted_request


_DEDUP = re.compile(r'不重复|去重|除重|不同的?人(?:数|有多少)|算几个人|重合人数|重复人数')
_PEOPLE = re.compile(r'人数|名单|几位|几名|几个人|几人|多少人|不同的人|报名|参与者|参加者|[0-9]人')
_GROUP = r'(?:(?:星期|周|礼拜)[一二三四五六日天]|上午|下午|晚上|[A-Z甲乙丙丁][组班队场])'
_COUNT = r'(?:[0-9]{1,6}|[一二两三四五六七八九十])'
_NUMBERS = {c: i for i, c in enumerate('零一二三四五六七八九十')} | {'两': 2}
_SEPARATOR = r'[，,。；;、\n]+'
_CONFIRMED = re.compile(
    rf'(?:目前|现在|已有|共有|有){{0,2}}(?P<n>{_COUNT})[人名位]确认了?(?:(?P<visits>{_COUNT})个)?'
    rf'(?P<group>{_GROUP})(?:都能来|都能到|都能参加)?'
    rf'|(?P<label>{_GROUP})(?:已|有|已有)?确认(?:了|的有)?(?P<size>{_COUNT})[人名位]')
_BOTH = re.compile(
    rf'(?:其中)?(?:的|有)?({_COUNT})[人名位]两(?:个?[组班队场]|边|份名单)(?:都能来|都能到|都能参加|都确认了?|都有)'
    rf'|(?:其中)?(?:交集|重合|重叠|重复)(?:人数)?(?:有|为|是)?({_COUNT})[人名位]')
# All three facts are needed. They were *only* on one list, they confirmed
# the other, and their original confirmation was retained (not a transfer).
_CHANGE = re.compile(
    rf'(?:刚刚?|现在|又|有|新增|最新){{0,4}}(?P<amount>{_COUNT})[人名位]'
    rf'(?:之前|原来|原先|此前|原本)(?:只|仅)确认了?(?P<original>{_GROUP})'
    rf'(?:的(?:人|学员|成员))?(?:回复|表示)?[，,]?(?:他们)?(?:现在|刚刚?)?(?P<extra>{_GROUP})也确认了?'
    rf'(?:能(?:来齐|来|参加|到齐|到)(?:(?P<visits>{_COUNT})次)?了?)?[，,]'
    r'(?P=original)的?确认(?:照旧|保留|不变|仍然有效|仍有效)')
_UNCERTAIN = re.compile(
    r'假如|假设|如果|比如|例如|举例|据说|听说|有人说|转述|传闻|示例|可能|预计|大约|至少|最多|未核实|不确定|'
    r'并非|不是|作废|撤回|取消|退出|改为|改成|转到|调到|更正|纠正|又有变化|第三[个组班场队]|人次|只算|排除|剔除')
_MORE_CHANGES = re.compile(
    rf'[0-9]|新增|改动|还有|另有|又有|不再|另算|变动|放弃|减少|改口|增加|少了|多了|变了|变为|{_COUNT}[人位名]')
_DISTINCT = re.compile(
    r'(?:不重复|去重)(?:后|的|实际|总|合计|计|共|一共|人数|人头|为|有|是|仍|达|剩|[:：]){0,6}'
    r'(?:[0-9]{1,6}[+＋][0-9]{1,6}[-−－][0-9]{1,6}[=＝])?([0-9]{1,7})[人名位]')
_SHARED = re.compile(
    r'(?:交集|重合|重叠|两(?:个?[组班队场]|边)都确认)(?:人数|的|为|有|是|共|[:：]){0,4}([0-9]{1,7})[人名位]')
_EXPLANATION = re.compile(
    r'之前|此前|原(?:有|先|来|本)|旧(?:口径|数字|名单|值)|当时|假设|如果|反例|会误|误算|并非|不是|不应|'
    r'不能|错误|不对|少于|多于|低于|高于|不超过|人次')


def _number(token):
    return int(token) if token.isascii() else _NUMBERS[token]


def wants_distinct_count(words):
    if not words or not isinstance(words[-1], str) or not _DEDUP.search(words[-1]):
        return False
    last = unquoted_request(words[-1])
    return bool(_DEDUP.search(last) and _PEOPLE.search(last))


@dataclass(frozen=True)
class Overlap:
    first: str
    second: str
    a: int
    b: int
    previous: int
    added: int

    @property
    def both(self):
        return self.previous + self.added

    @property
    def distinct(self):
        return self.a + self.b - self.both

    def explanation(self):
        return (f'这{self.added}人已在原名单中。{self.first}确认{self.a}人，{self.second}确认{self.b}人，'
                f'两边都确认的从{self.previous}人增至{self.both}人。'
                f'去重后仍是{self.distinct}人（{self.a}＋{self.b}－{self.both}）。')

    def warning(self, text):
        """Reject a conflicting current total, not an earlier figure or an attributed quote."""
        plain = re.sub(r"‘[^’]*’|\x60[^\x60]*\x60|'[^'\n]*'", ' ', unquoted_request(text))
        plain = re.sub(r'[ \t*]', '', plain)
        for clause in re.findall(r'[^。；;！!？?\n]+[？?]?', plain):
            if _EXPLANATION.search(clause) or re.search(r'[?？]', clause):
                continue
            if (any(int(n) != self.distinct for n in _DISTINCT.findall(clause))
                    or any(int(n) != self.both for n in _SHARED.findall(clause))):
                return '人数复核发现答复与确认记录不符。' + self.explanation()
        return ''

    def checked_basis(self, item):
        """Do not turn a historical quote or a disputed peer claim into a new calculation."""
        if (isinstance(item, dict) and item.get('status') in ('inference', 'unverified')
                and not any(item.get(k) for k in ('claim_id', 'claim_ids', 'evidence_by_verdict'))
                and (warning := self.warning(item.get('text')))):
            return {'text': warning, 'status': 'unverified', 'evidence_ids': []}
        return item


def confirmed_overlap(words):
    """Accept a complete snapshot and a single, explicit change in the latest request."""
    if not wants_distinct_count(words):
        return None
    # The records may be adjacent user turns, or two lines in a single request.
    words = [line.strip() for line in words if isinstance(line, str) and line.strip()]
    lines = [re.sub(r'[ \t]', '', re.sub(r'^【协作过程中的用户发言[^】]*】\s*', '', line)) for line in words[-2:]]
    if not lines or len(lines[-1]) > 2000:
        return None
    current = lines[-1]
    change = _CHANGE.search(current)
    if not change or (change.start() and current[change.start() - 1] not in '，,。；;\n'):
        return None
    tail = current[change.end():]
    if not re.match(r'[。；;\n]', tail) or _MORE_CHANGES.search(tail):
        return None
    snapshot = current[:change.start()].strip()
    if not snapshot and len(lines) == 2:
        snapshot = lines[0]
    text = snapshot + '\n' + current[change.start():]
    if (not snapshot or len(snapshot) > 1000 or text != unquoted_request(text)
            or _UNCERTAIN.search(text) or re.search(r"['‘’\x60]", text) or re.search(r'[?？]', snapshot)):
        return None
    parts = re.split(_SEPARATOR, snapshot.strip('。；;\n'))
    records = [(i, m) for i, part in enumerate(parts) if (m := _CONFIRMED.fullmatch(part))]
    if len(records) != 2 or records[1][0] != records[0][0] + 1:
        return None
    index = records[1][0] + 1
    if index >= len(parts) or not (shared := _BOTH.fullmatch(parts[index])):
        return None
    # Decline extra counts, further updates and ambiguous membership.
    other = ''.join(parts[:index - 2] + parts[index + 1:])
    if _MORE_CHANGES.search(other) or re.search(r'重合|确认|更改', other):
        return None
    counts = {m['group'] or m['label']: _number(m['n'] or m['size']) for _, m in records}
    both, amount = _number(shared[1] or shared[2]), _number(change['amount'])
    original, extra = change['original'], change['extra']
    if (len(counts) != 2 or {original, extra} != counts.keys() or both > min(counts.values())
            or not 0 < amount <= counts[original] - both):
        return None
    target = next(m for _, m in records if (m['group'] or m['label']) == extra)
    if target['visits'] or change['visits']:
        if _number(target['visits'] or '0') != _number(change['visits'] or '0'):
            return None
    counts[extra] += amount
    first, second = counts
    return Overlap(first, second, counts[first], counts[second], both, amount)
