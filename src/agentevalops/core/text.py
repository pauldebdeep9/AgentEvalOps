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

__all__ = ["REPLACEMENT", "printable", "well_formed"]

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
    A container held in many places, or by itself, as a YAML alias can make
    one, is gone through once and stays shared (R48).
    """
    return cast(T, _repaired(value, {}) if _holds_one(value) else value)


def printable(text: str) -> str:
    """*text* with every non-printable character escaped: a bundle's own
    strings never reach a terminal as control sequences or as lines of
    their own."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def _character(match: re.Match[str]) -> str:
    found = match.group()
    if len(found) == 1:
        return REPLACEMENT
    high, low = ord(found[0]) - 0xD800, ord(found[1]) - 0xDC00
    return chr(0x10000 + (high << 10) + low)


def _holds_one(value: Any) -> bool:
    """Whether any string in *value* holds a surrogate."""
    waiting, seen = [value], set()
    while waiting:
        item = waiting.pop()
        if isinstance(item, str):
            if _PAIR_OR_HALF.search(item) is not None:
                return True
        elif isinstance(item, (dict, list, tuple)) and id(item) not in seen:
            seen.add(id(item))
            waiting.extend(item)
            if isinstance(item, dict):
                waiting.extend(item.values())
    return False


def _repaired(value: Any, done: dict[int, Any]) -> Any:
    # Plain loops, one frame per level: never a shallower limit on nesting
    # than ``to_jsonable`` already has. *done* holds each container's copy
    # by the container's id; a dict's or a list's is there before it is
    # filled, so one that holds itself ends. A tuple can hold itself only
    # through one of those.
    if isinstance(value, str):
        return _PAIR_OR_HALF.sub(_character, value)
    if id(value) in done:
        return done[id(value)]
    if isinstance(value, dict):
        entries: dict[Any, Any] = {}
        done[id(value)] = entries
        for key, item in value.items():
            entries[_repaired(key, done)] = _repaired(item, done)
        return entries
    if isinstance(value, list):
        items: list[Any] = []
        done[id(value)] = items
        for item in value:
            items.append(_repaired(item, done))
        return items
    if isinstance(value, tuple):
        copy = tuple([_repaired(item, done) for item in value])
        done[id(value)] = copy
        return copy
    return value
