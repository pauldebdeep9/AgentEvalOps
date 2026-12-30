"""``core.text.well_formed``: the one rule for a lone surrogate (ROADMAP
R46, decision 1)."""

from __future__ import annotations

import json
from collections import OrderedDict, namedtuple
from typing import Any

import pytest

from agentevalops.core.text import printable, well_formed

HIGH, LOW, LAST_HIGH, LAST_LOW = "\ud800", "\udc00", "\udbff", "\udfff"
MARK = "\ufffd"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (HIGH, MARK),
        (LOW, MARK),
        (LAST_HIGH, MARK),
        (LAST_LOW, MARK),
        ("a\ud83db", f"a{MARK}b"),
        ("\ud83d" + "\ude00", "\U0001f600"),
        (HIGH + LOW, "\U00010000"),
        (LAST_HIGH + LAST_LOW, "\U0010ffff"),
        # Low before high is no pair; neither is a pair with text between.
        ("\ude00" + "\ud83d", MARK * 2),
        (LOW + LOW, MARK * 2),
        ("\ud83d-\ude00", f"{MARK}-{MARK}"),
        # The second of two highs pairs with the low that follows it.
        ("\ud83d" + "\ud83d" + "\ude00", f"{MARK}\U0001f600"),
        ("\ud83d" + "\ude00" + "\ude00", f"\U0001f600{MARK}"),
    ],
)
def test_a_string(text: str, expected: str) -> None:
    assert well_formed(text) == expected
    assert well_formed(expected) == expected


@pytest.mark.parametrize(
    "text",
    ["", "plain", "\ud7ff\ue000", "\U0001f600", MARK, "\x00\x1b\u2028", r"\ud83d"],
)
def test_text_already_well_formed_is_returned_as_it_is(text: str) -> None:
    assert well_formed(text) is text


def test_keys_and_values_all_the_way_down() -> None:
    value = {"a\ud83d": [("\ude00", {"b": "\ud83d" + "\ude00"}), 1, None, True, 2.5]}
    out = well_formed(value)
    assert out == {f"a{MARK}": [(MARK, {"b": "\U0001f600"}), 1, None, True, 2.5]}
    assert isinstance(out[f"a{MARK}"][0], tuple)
    assert well_formed(out) == out
    json.dumps(out, ensure_ascii=False).encode("utf-8")


def test_the_value_given_is_not_changed() -> None:
    value: dict[str, Any] = {"\ud83d": ["\ud83d"]}
    well_formed(value)
    assert value == {"\ud83d": ["\ud83d"]}


def test_of_two_keys_that_become_equal_the_later_wins() -> None:
    assert well_formed(dict([("\ud800", 1), ("\ud801", 2)])) == {MARK: 2}
    assert well_formed({MARK: 1, "\ud801": 2}) == {MARK: 2}
    assert well_formed({"\ud801": 2, MARK: 1}) == {MARK: 1}


def test_a_container_already_well_formed_is_the_same_object() -> None:
    """So a payload no rule touches is the runner's own object, as before."""
    value = {"a": [1, ("b",)], 3: None}
    assert well_formed(value) is value


def test_other_values_pass_through() -> None:
    marker = object()
    for value in (None, 1, 1.5, True, b"\xed\xa0\xbd", marker):
        assert well_formed(value) is value
    assert well_formed({1: "\ud83d", ("\ud83d",): 2}) == {1: MARK, (MARK,): 2}


def test_a_container_that_holds_itself_ends() -> None:
    """A YAML alias can make one (R48): it used to end in a RecursionError."""
    plain: list[Any] = ["a"]
    plain.append(plain)
    assert well_formed(plain) is plain

    inner: dict[str, Any] = {"\ud83d": "\ud83d"}
    value: list[Any] = [inner, (inner,)]
    inner["all"] = value
    inner["pair"] = (value, 1)
    out = well_formed(value)
    assert out is not value
    assert out[0][MARK] == MARK
    assert out[0]["all"] is out
    assert out[0]["pair"] == (out, 1)
    assert out[1][0] is out[0]
    assert "\ud83d" in inner


@pytest.mark.parametrize("text", ["a", "\ud83d"])
@pytest.mark.parametrize("kind", [list, tuple, dict])
def test_a_shared_container_is_gone_through_once(kind: Any, text: str) -> None:
    """Forty levels of two references each: 2**40 visits, or forty."""
    value: Any = text
    for _ in range(40):
        value = {"a": value, "b": value} if kind is dict else kind([value, value])
    out = well_formed(value)
    keys = ("a", "b") if kind is dict else (0, 1)
    for _ in range(40):
        assert out[keys[0]] is out[keys[1]]
        assert isinstance(out, kind)
        out = out[keys[0]]
    assert out == well_formed(text)


def test_a_subclass_of_a_container_or_a_string_is_gone_through() -> None:
    """R47 review: each kind is asked with isinstance, not by exact type."""

    class Text(str):
        pass

    class Items(list):  # type: ignore[type-arg]
        pass

    Pair = namedtuple("Pair", "left right")
    assert well_formed(OrderedDict(a="\ud83d")) == {"a": "\ufffd"}
    assert well_formed(Items(["\ud83d"])) == ["\ufffd"]
    assert well_formed(Pair("\ud83d", 1)) == ("\ufffd", 1)
    assert well_formed(Text("\ud83d")) == "\ufffd"


def test_printable_leaves_nothing_a_terminal_acts_on() -> None:
    """Every code point: a control character, a line or paragraph separator,
    a direction mark or half a pair is escaped, and all else is kept."""
    every = [chr(n) for n in range(0x110000)]
    shown = printable("".join(every))
    assert shown.isprintable()
    assert printable("\x1b\x9b\u202e\n\ud83d") == "\\x1b\\x9b\\u202e\\n\\ud83d"
    kept = "".join(c for c in every if c.isprintable())
    assert printable(kept) == kept
