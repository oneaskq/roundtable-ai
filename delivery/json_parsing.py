"""JSON field checks shared by model replies and generated files."""
import json
import re


class DuplicateField(ValueError):
    """Keep untrusted field names and values out of public error messages."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateField('duplicate field')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError('non-finite JSON number')


def loads_unique(raw):
    """Reject duplicate keys at every level, retaining the decoder's number handling."""
    return json.loads(raw, object_pairs_hook=_unique_object)


def loads_decision(raw):
    """Tolerate repeated "":"" padding only inside the two optional check objects.

    No last-write-wins parsing, even for identical claims. Identity checks
    prevent a similar object nested in evidence from receiving this exception.
    """
    padded = []

    def read_object(pairs):
        blanks = [value for name, value in pairs if name == '']
        if len(blanks) < 2 or any(value != '' for value in blanks):
            return _unique_object(pairs)
        item = _unique_object((name, value) for name, value in pairs if name)
        padded.append(item)
        return item

    result = json.loads(raw, object_pairs_hook=read_object, parse_constant=_reject_constant)
    if padded:
        allowed = (result.get('reassessment'), result.get('premise_check')) if isinstance(result, dict) else ()
        if any(not any(item is value for value in allowed) for item in padded):
            raise DuplicateField('duplicate field')
    return result


def normalize_analysis_proposals(raw):
    """Collapse a provider's adjacent echo of one string in an analysis claim.

    Apply only at the analysis boundary. Neither a claim nor its evidence,
    identifiers or other fields may be duplicated. The saved step, later
    recovery and every downstream reader still use strict, unique keys.
    """
    if not isinstance(raw, str) or raw.count('"proposal"') < 2:
        return raw
    echoed = []

    def read(pairs):
        positions = [i for i, (name, _) in enumerate(pairs) if name == 'proposal']
        if len(positions) != 2 or positions[1] != positions[0] + 1:
            return _unique_object(pairs)
        first, second = positions
        proposed = pairs[first][1]
        if not isinstance(proposed, str) or not proposed.strip() or proposed != pairs[second][1]:
            raise DuplicateField('ambiguous proposal')
        result = _unique_object(pairs[:second] + pairs[second + 1:])
        echoed.append(result)
        return result

    try:
        value = json.loads(raw, object_pairs_hook=read, parse_constant=_reject_constant)
        claims = value.get('claims') if isinstance(value, dict) else None
        if not echoed or not isinstance(claims, list):
            return raw
        direct_claims = {id(item) for item in claims if isinstance(item, dict)
                         and isinstance(item.get('text'), str) and item['text'].strip()}
        if any(id(item) not in direct_claims for item in echoed):
            return raw
        return json.dumps(value, allow_nan=False, ensure_ascii=False)
    except (ValueError, TypeError, RecursionError):
        # The usual parser supplies the error without exposing raw output.
        return raw


def normalize_reassessment_group(raw, *, accept):
    """Separate complete, adjacent rows only in the requested top-level check.

    A provider occasionally runs the five fields together without row
    delimiters. Never prefer one value to another. All other objects still
    require unique fields, and the caller must verify the entire group.
    Allow one redundant closing brace only directly after this final field.
    """
    if not isinstance(raw, str) or raw.count('"claim_id"') < 2 or '"reassessment"' not in raw:
        return raw
    fields = ('claim_id', 'source', 'kind', 'decision', 'reason')
    groups = []

    def read(pairs):
        keys = tuple(name for name, _ in pairs)
        if keys not in (fields * 2, fields * 3):
            return _unique_object(pairs)
        rows = [dict(pairs[i:i + len(fields)]) for i in range(0, len(pairs), len(fields))]
        groups.append(rows)
        return rows

    try:
        decoder = json.JSONDecoder(object_pairs_hook=read, parse_constant=_reject_constant)
        value, end = decoder.raw_decode(raw)
        tail = raw[end:].strip()
        if (len(groups) != 1 or not isinstance(value, dict) or value.get('reassessment') is not groups[0]
                or (tail and (tail != '}' or next(reversed(value)) != 'reassessment'))
                or not accept(groups[0])):
            return raw
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError, RecursionError):
        return raw


_UNCLOSED_CATEGORIES = re.compile(
    r'"categories"\s*:\s*\[\s*"(?:fact|reasoning|preference|information)"'
    r'(?:\s*,\s*"(?:fact|reasoning|preference|information)"){0,3}\s*(?P<comma>,)\s*"verdict"\s*$')


def _review_bracket(raw, pos):
    """Only fix a bracket at the decoder's exact error, in a known direct field."""
    if raw[pos:pos + 1] == ':' and (match := _UNCLOSED_CATEGORIES.search(raw, 0, pos)):
        comma = match.start('comma')
        # Closing just this prefix proves the path is findings[i].categories,
        # not a lookalike key inside another field or a quoted excerpt.
        head = loads_strict(raw[:comma] + ']}]}')
        if not isinstance(head, dict) or next(reversed(head), None) != 'findings':
            return raw
        rows = head['findings']
        if not isinstance(rows, list) or not rows or not isinstance(rows[-1], dict):
            return raw
        if next(reversed(rows[-1]), None) != 'categories' or not rows[-1].get('claim_id'):
            return raw
        candidate = raw[:comma] + ']' + raw[comma:]
    elif re.match(r'\]\s*,\s*"reassessment"\s*:\s*\{', raw[pos:]):
        # A complete shared check is an object, never an array.
        head = loads_strict(raw[:pos] + '}')
        if (not isinstance(head, dict) or next(reversed(head), None) != 'shared_check'
                or not isinstance(head['shared_check'], dict) or not head['shared_check'].get('own_claim_id')
                or not head['shared_check'].get('peer_claim_id')):
            return raw
        candidate = raw[:pos] + raw[pos + 1:]
    else:
        return raw
    value = loads_strict(candidate)
    if not isinstance(value, dict) or not isinstance(value.get('findings'), list) or not isinstance(value.get('reassessment'), dict):
        return raw
    if not value['reassessment'].get('reason') or not value['reassessment'].get('claim_id'):
        return raw
    return candidate


def normalize_review_envelope(raw):
    """Accept only narrowly identified array delimiter mistakes.

    Some providers close the findings list twice, leaving one object open
    before the first bracket. Only move that closing brace and bracket when
    the single finding and its sibling are complete. Never guess missing text,
    drop duplicate fields, repair truncated output or rewrite quoted values.
    """
    if not raw.rstrip().endswith('}') or '"premise_check"' not in raw:
        return raw
    try:
        loads_strict(raw)
    except json.JSONDecodeError as exc:
        pos = exc.pos
    except (ValueError, TypeError, RecursionError):
        return raw
    else:
        return raw
    if not re.match(r'\]\s*,\s*"premise_check"\s*:', raw[pos:]) or not raw[:pos].rstrip().endswith('}'):
        try:
            return _review_bracket(raw, pos)
        except (ValueError, TypeError, RecursionError):
            return raw
    tail = re.search(r'\]\s*\}\s*$', raw)
    if not tail or tail.start() <= pos:
        return raw
    candidate = raw[:pos] + '}' + raw[pos:tail.start()]
    try:
        parsed = loads_strict(candidate)
    except (ValueError, TypeError, RecursionError):
        return raw
    if not isinstance(parsed, dict) or set(parsed) != {'findings', 'premise_check'}:
        return raw
    findings = parsed['findings']
    if not (isinstance(findings, list) and len(findings) == 1 and isinstance(findings[0], dict)
            and isinstance(parsed['premise_check'], dict)
            and findings[0].get('claim_id') and findings[0]['claim_id'] == parsed['premise_check'].get('claim_id')):
        return raw
    return candidate


def loads_strict(raw):
    """Additionally reject the nonstandard NaN and Infinity literals."""
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)


_DIRECT_FENCE = re.compile(r'\x60{3}(?:json)?[ \t\r\n]*(\{.*\})[ \t\r\n]*\x60{3}', re.I | re.S)
_UNSUPPORTED_CONTROL = re.compile(r'[\x00-\x08\x0b\x0c\x0e-\x1f]')


def normalize_direct_envelope(raw):
    """Recover only a complete one-member envelope, without guessing any text.

    A literal tab or line break inside a string, and one final outer comma,
    are reversible. Keep duplicate-key checks in the recovery decoder too.
    Never infer a field name, an omitted closing quote or missing braces.
    """
    candidate = raw.strip()
    if fence := _DIRECT_FENCE.fullmatch(candidate):
        candidate = fence[1]
    if not candidate.startswith('{') or not candidate.endswith('}'):
        return raw
    try:
        loads_strict(candidate)
    except json.JSONDecodeError:
        pass
    except (ValueError, RecursionError):
        return raw
    else:
        # Do not re-encode valid replies. Exact numeric spellings matter for
        # a nested object the user asked to receive as literal JSON.
        return candidate
    if _UNSUPPORTED_CONTROL.search(candidate):
        return raw
    prefix = candidate[:-1].rstrip(' \t\r\n')
    if prefix.endswith(','):
        candidate = prefix[:-1] + '}'
    try:
        # Only CR, LF and tab can reach this decoder as raw controls.
        value = json.loads(candidate, strict=False, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
        if (not isinstance(value, dict) or not isinstance(value.get('reply'), str)
                or value.keys() - {'reply', 'sendable_text', 'source_quotes', 'visual'}):
            return raw
        return json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (ValueError, RecursionError):
        return raw
