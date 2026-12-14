"""Exact, one-occurrence edits to the immediately preceding public draft."""
import re

from .decision_integrity import DecisionCheck
from .decision_review import deadline_source_texts, draft_deadlines_supported
from .draft_wording import sendable_draft, wants_sendable_text
from .member_address import addressed_body


_FRAGMENT = r'(?:“[^“”\n]{1,70}”|「[^「」\n]{1,70}」|"[^"\n]{1,70}"|[\w· -]{1,50})'
_EDIT = re.compile(
    r'(?:请|麻烦|帮我|请你){0,3}(?P<only>只|仅)?(?:把|将)\s*'
    r'(?:刚才|刚刚|上面|上次|上一[条份版段封]|之前)(?:的|那条|那份|这条|这份)?'
    r'(?:通知|公告|消息|邮件|短信|拟稿|邀请函|草稿|文案)(?:里|中|内)?的?\s*'
    r'(?P<old>' + _FRAGMENT + r')\s*(?:改成|改为|替换成|替换为|换成)\s*(?P<new>' + _FRAGMENT + r')'
    r'(?P<keep>[，,。；;]\s*(?:(?:其余|其他|其它)(?:文字|文字和标点|内容|部分|地方|标点和文字|字符)?'
    r'(?:都|一律|保持|一个字也)?(?:不动|不变|不改|别动|别改)|保留(?:其余|其他|其它)(?:文字|内容|部分|标点和文字|文字和标点)))?[。.!！]?')
_MARKER = '\n\n【拟稿】\n'
_COMPOUND = re.compile(r'然后|另外|顺便|以及|同时|并且|再把|还要|再加|并|替换[成为]|改[成为]|换成|[，,。？！\n]')
_ACK = re.compile(r'(?:好的?|可以|已[经为]|已按|已修改|已替换|已更新|已改|已换|已将|以下|修改后|改好了|这是|只改|仅改|根据).{0,80}')
EDIT_NOTE = '【系统逐字替换】模型的拟稿与指定修改不一致。已按上一版只替换你指定的那一处。'


def _phrase(text):
    text = text.strip()
    if text.startswith(('“', '「', '"')):
        return text[1:-1]
    return '' if _COMPOUND.search(text) else text


def exact_edit(conversation):
    """Return only the edits. The original is already in the visible history."""
    if (len(conversation) < 3 or conversation[-2]['role'] != 'assistant' or conversation[-1]['role'] != 'user'
            or len(conversation[-1]['content']) > 240):
        return None
    request = addressed_body(conversation[-1]['content']).strip()
    match = _EDIT.fullmatch(request)
    if not match or not (match['only'] or match['keep']):
        return None
    old, new = _phrase(match['old']), _phrase(match['new'])
    if not old or not new or old == new or not wants_sendable_text(conversation):
        return None
    previous = conversation[-2]['content']
    # Do not guess between different drafts, re-render a full report,
    # resurrect a prior warning, or take text from a different conversation.
    if (previous.count(_MARKER) != 1 or '## 当前建议与条件' in previous
            or any(tag in previous for tag in ('【依据补充前的信息】', '【复算提示】', '【引文提示】'))):
        return None
    original = previous.partition(_MARKER)[2]
    if (not original or len(original) > 1200 or old not in original or original.find(old) != original.rfind(old)
            or '【' in original
            or old in new and new in original):
        return None
    expected = original.replace(old, new, 1)
    if len(expected) > 1200 or not expected.strip():
        return None
    # A previous member's draft is never permission to make a new promise.
    if sendable_draft({'sendable_text':expected}, [request], []) != expected:
        return None
    if (DecisionCheck([request], {}).draft_issue(expected, '')
            or not draft_deadlines_supported(expected, deadline_source_texts([request]))):
        return None
    return {'old':old, 'new':new}


def exact_alternative(value, packet):
    """Only replace a demonstrably drifting draft. Preserve refusals and caveats."""
    edit = packet['exact_edit']
    original = packet['conversation'][-2]['content'].partition(_MARKER)[2]
    expected = original.replace(edit['old'], edit['new'], 1)
    candidate = value.get('sendable_text')
    body = value.get('reply')
    if (not isinstance(candidate, str) or candidate == expected or not isinstance(body, str)
            or not body.strip() or len(body) > 1200 or edit['new'] not in candidate):
        return None
    if body != candidate and (not _ACK.fullmatch(body) or re.search(r'但|不过|注意|风险|核实|无法|不能|建议|请|确认|提醒|警告|可能|问题|有误|需要|不确定|需核对', body)):
        return None
    return {'reply': EDIT_NOTE, 'sendable_text':expected}


def verified_change(value, packet):
    """Offsets count Unicode code points in the public text, never model hints."""
    edit = packet.get('exact_edit')
    draft = value.get('sendable_text')
    if not edit or not isinstance(draft, str):
        return None
    original = packet['conversation'][-2]['content'].partition(_MARKER)[2]
    if draft != original.replace(edit['old'], edit['new'], 1):
        return None
    return {'start':original.index(edit['old']), 'before':edit['old'], 'after':edit['new']}
