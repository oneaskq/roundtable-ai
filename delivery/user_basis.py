"""Bind a reported premise to a user's own words without endorsing the premise."""
import hashlib
import re


_ATTRIBUTION = re.compile(r'^(?:用户|你)(?:更正|补充|说明|表示|明确表示)[：:]\s*')
_REQUEST = re.compile(r'(^|[，,])(?:用户|你)明确要求')


def basis_quote(text, statements):
    """Accept whole sentences in one current user turn, including its qualifiers."""
    if not isinstance(text, str):
        return ''
    literal = _REQUEST.sub(r'\1', _ATTRIBUTION.sub('', text.strip()))
    literal = literal.rstrip('。.!！').strip()
    if not literal or any(mark in literal for mark in ('\n', '？', '?')):
        return ''
    # Match on sentence boundaries to avoid turning “如果预算是130元” or
    # “不是130元” into an unconditional premise. Keep the user's punctuation.
    match_quote = re.compile(r'(?:^|(?<=[。！？!?\n]))\s*(' + re.escape(literal) + r'(?:[。.!！]|$))(?=$|\s|[^\x00-\x7f])')
    for statement in statements:
        if isinstance(statement, str) and (match := match_quote.search(statement)):
            return match[1]
    return ''


def complete_user_quote(text, statements):
    """Restore a unique verbatim clause to the complete sentence(s) it came from.

    Only for an explicit user_stated request in a new synthesis. Never certify
    a substring on its own or apply this repair to an archived assertion.
    """
    if not isinstance(text, str):
        return ''
    literal = text.strip().rstrip('。！!').strip()
    if len(literal) < 5 or any(c in literal for c in '\n\r?？'):
        return ''
    # Both sides must already be clause boundaries. Exclude colon in particular
    # so that a fragment of a time can never be read as a quantity.
    clause = re.compile(r'(?:^|(?<=[，,；;。！？!?\n]))[ \t]*(' + re.escape(literal)
                        + r')(?=[ \t]*(?:[，,；;。！!]|\n|$))')
    matches = [(source, match) for source in dict.fromkeys(statements) if isinstance(source, str)
               for match in clause.finditer(source)]
    if len(matches) != 1:
        return ''
    source, match = matches[0]
    punctuation = '。！？!?\n'
    start = max(source.rfind(c, 0, match.start(1)) for c in punctuation) + 1
    end = next((i + 1 for i in range(match.end(1), len(source)) if source[i] in punctuation), len(source))
    full = source[start:end].strip()
    if len(full) > 600 or literal == full:
        return ''
    return basis_quote(full, [source])


def recorded_user_basis(item, evidence, statements):
    """Recover an archived citation only when both the source and full quote survive."""
    if (not isinstance(item, dict) or item.get('status') != 'unverified' or item.get('claim_id')
            or item.get('claim_ids') or item.get('evidence_ids')):
        return item
    quote = basis_quote(item.get('text'), statements)
    if not quote:
        return item
    originals = {hashlib.sha256(s.encode('utf8')).hexdigest(): s for s in statements if isinstance(s, str)}
    matches = [entry for entry in evidence if isinstance(entry, dict) and entry.get('type') == 'user'
               and re.fullmatch(r'U[1-9]\d*', str(entry.get('source')))
               and re.fullmatch(r'E[1-9]\d*', str(entry.get('id')))
               and isinstance(entry.get('excerpt'), str) and quote in entry['excerpt']
               and (source := originals.get(entry.get('source_sha256')))
               and entry['excerpt'] in source and basis_quote(item['text'], [source]) == quote]
    if not matches or len({e['source'] for e in matches}) != 1:
        return item
    entry = min(matches, key=lambda e: len(e['excerpt']))
    return {'status': 'user_stated', 'text': quote, 'evidence_ids': [entry['id']]}
