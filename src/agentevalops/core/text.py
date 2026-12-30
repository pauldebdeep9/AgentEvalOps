"""The one rule for a lone surrogate (ROADMAP R46, ADR-0006's amendment).

A Python string can hold half of a UTF-16 pair -- a *lone surrogate*,
U+D800 to U+DFFF -- and UTF-8 cannot encode it. A model can send one: an
escaped half in a tool call's JSON, or text cut at a token limit. The
harness replaces it where an agent's text comes in, and again wherever
text becomes the bytes of a file, so one character never costs a run.
"""

from __future__ import annotations

import re
from typing import Any, TypeVar, cast

__all__ = ["REPLACEMENT", "well_formed"]

T = TypeVar("T")

#: What stands in a record for a surrogate that was not half of a pair.
REPLACEMENT = "\ufffd"

_PAIR_OR_HALF = re.compile(r"[\ud800-\udbff][\udc00-\udfff]|[\ud800-\udfff]")


def well_formed(value: T) -> T:
    """*value* with no surrogate in any string it holds.

    In a string, a high surrogate followed at once by a low one becomes the
    character the pair encodes, and any other surrogate becomes U+FFFD;
    nothing else changes. In a dict, a list or a tuple the same, on keys
    and values, all the way down. If two keys become equal, the later one
    wins. Any other value passes through.

    Applying it twice changes nothing, and a value with no surrogate is
    returned as it is, the same object. The value given is never changed.
    """
    return cast(T, _repaired(value))


def _character(match: re.Match[str]) -> str:
    found = match.group()
    if len(found) == 1:
        return REPLACEMENT
    high, low = ord(found[0]) - 0xD800, ord(found[1]) - 0xDC00
    return chr(0x10000 + (high << 10) + low)


def _repaired(value: Any) -> Any:
    # Plain loops, one frame per level: never a shallower limit on nesting
    # than ``to_jsonable`` already has.
    if isinstance(value, str):
        if _PAIR_OR_HALF.search(value) is None:
            return value
        return _PAIR_OR_HALF.sub(_character, value)
    if isinstance(value, dict):
        entries: dict[Any, Any] = {}
        changed = False
        for key, item in value.items():
            new_key, new_item = _repaired(key), _repaired(item)
            changed = changed or new_key is not key or new_item is not item
            entries[new_key] = new_item
        return entries if changed else value
    if isinstance(value, (list, tuple)):
        items = []
        changed = False
        for item in value:
            new_item = _repaired(item)
            changed = changed or new_item is not item
            items.append(new_item)
        if not changed:
            return value
        return tuple(items) if isinstance(value, tuple) else items
    return value
