"""JSON field checks shared by model replies and generated files."""
import json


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


def loads_strict(raw):
    """Additionally reject the nonstandard NaN and Infinity literals."""
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
