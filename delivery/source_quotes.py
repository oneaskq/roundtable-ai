"""Shared literal checks for fresh and reused quotations. No semantic inference."""

import re
from typing import NamedTuple


_NEGATION = re.compile(
    r'(?:不(?:再|能|予|可|会|是|支持|允许|提供|保证|接受|包括|承诺|一定|得|含|包含)?|未(?:确认|提供|承诺)?|'
    r'没有|禁止|并非|并未|无法|无权|拒绝|'
    r'\b(?:no|not|never|not yet|(?:does|do|did|is|are|was|were|will)n[’\x27]t|cannot|can[’\x27]t|without)\b|'
    r'\bnon[-‑])\s*$', re.I)
_AMOUNT_LIMIT = re.compile(
    r'(?:不超过|不少于|不高于|不低于|低于|高于|小于|大于|至少|最多|至多|超过|不到|不足|约为|'
    r'[<>≤≥≈]=?|\b(?:less than|more than|at most|at least|up to|under|over))\s*$', re.I)
_NUMBER_SEPARATOR = re.compile(r'[.,．:：/／]\d|，\d{3}(?!\d)')


class QuoteSpan(NamedTuple):
    start: int
    end: int
    lost_qualifier: bool


def _cuts_number(text, boundary):
    """Reject cut digits, signed values, times, decimal fractions and rates."""
    if not 0 < boundary < len(text):
        return False
    left, right = text[boundary - 1], text[boundary]
    if right.isdigit():
        if left.isdigit() or left in '-−－':
            return True
        if boundary > 1 and text[boundary - 2].isdigit() and _NUMBER_SEPARATOR.match(text, boundary - 1):
            return True
    if left.isdigit() and (right in '%％‰' or _NUMBER_SEPARATOR.match(text, boundary)):
        return True
    return False


def locate_quote(text, quote):
    """Find a complete match. A shortened denial can be shown only with a warning."""
    if not isinstance(text, str) or not isinstance(quote, str) or not quote.strip():
        return None
    possible = None
    position = 0
    while (start := text.find(quote, position)) != -1:
        end = start + len(quote)
        position = start + 1
        if _cuts_number(text, start) or _cuts_number(text, end):
            continue
        prefix = text[max(0, start-32):start]
        if _NEGATION.search(prefix) or quote.lstrip()[0].isdigit() and _AMOUNT_LIMIT.search(prefix):
            possible = possible or QuoteSpan(start, end, True)
            continue
        return QuoteSpan(start, end, False)
    return possible


def usable_quote(text, quote):
    match = locate_quote(text, quote)
    return match is not None and not match.lost_qualifier
