"""JSON field checks shared by model replies and generated files."""
import json


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError('duplicate field')
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError('non-finite JSON number')


def loads_unique(raw):
    """Reject duplicate keys at every level, retaining the decoder's number handling."""
    return json.loads(raw, object_pairs_hook=_unique_object)


def loads_strict(raw):
    """Additionally reject the nonstandard NaN and Infinity literals."""
    return json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
