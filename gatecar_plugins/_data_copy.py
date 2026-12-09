"""Deep-copy packet containers without a recursive call for every scalar.

Keep the same memo/alias boundaries as copy.deepcopy, including custom plugin
objects. The common camera packet contains thousands of immutable integers.
"""
from copy import deepcopy as _standard_deepcopy


_ATOMIC = frozenset((type(None), bool, int, float, str, bytes))
_MISSING = object()


def deepcopy(value, memo=None):
    # Explicit memos may encode a plugin's custom sharing policy, including
    # immutable values. Preserve that policy through the standard copier.
    if memo is not None:
        return _standard_deepcopy(value, memo)
    return _copy_packet(value, {})


def _copy_packet(value, memo):
    kind = type(value)
    if kind in _ATOMIC:
        return value
    if kind is not list and kind is not dict:
        return _standard_deepcopy(value, memo)
    identifier = id(value)
    previous = memo.get(identifier, _MISSING)
    if previous is not _MISSING:
        return previous
    if kind is list:
        result = []
        memo[identifier] = result
        for item in value:
            result.append(item if type(item) in _ATOMIC else _copy_packet(item, memo))
    else:
        result = {}
        memo[identifier] = result
        for key, item in value.items():
            # Preserve the standard copier's value-before-key evaluation order.
            copied = item if type(item) in _ATOMIC else _copy_packet(item, memo)
            result[key if type(key) in _ATOMIC else _copy_packet(key, memo)] = copied
    # The standard copier also retains originals in the memo so custom copiers
    # cannot allow an original id to be reused while the graph is being copied.
    memo.setdefault(id(memo), []).append(value)
    return result
