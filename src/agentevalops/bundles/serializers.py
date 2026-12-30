"""JSON serialization helpers for AgentEvalOps dataclasses.

``to_jsonable(obj)`` recursively converts an object graph to a structure
that ``json.dump`` can serialize without custom encoder; ``from_jsonable(cls,
data)`` is its inverse for the dataclasses a bundle holds (docs/adr/0008 R1,
R29 (b1)), driven by each dataclass's own fields and type hints, so a field
added to a schema is loaded as soon as it is written, and a key the
dataclass does not know is an error rather than silently dropped. The named
loaders below cover what ``rescore`` reads back. Standard library only; no
Pydantic or attrs.

One reading (ROADMAP R43): ``parse_json`` is the only parser for a bundle's
records, and these loaders the only way to type them -- a drift guard
(``tests/test_one_reading.py``) pins that no module outside ``bundles/``
parses a record file itself. A key repeated within one JSON object is an
error, not the last copy silently kept, and a bool is not a number: two
readers can no longer read one bundle two ways.

No string stops a file from being written (ROADMAP R46): ``json_text`` and
``text_bytes`` are the only way the package turns text into a file's
bytes, and both replace a lone surrogate, which UTF-8 cannot encode
(``core.text.well_formed``). A record that still holds one, or a file that
is not UTF-8, was not written by this package: ``parse_json`` and
``read_text`` refuse it.
"""

from __future__ import annotations

import dataclasses
import functools
import json
import re
import types
import typing
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, TypeVar

from agentevalops.bundles.constants import REFS_DECIDE_FROM
from agentevalops.core.schemas import (
    AgentOutput,
    EndStateRecord,
    EvaluationResult,
    PassRateInterval,
    Ref,
    ResultBundleMetadata,
    RunConfig,
    ToolCallRecord,
    TraceEvent,
)
from agentevalops.core.text import well_formed

T = TypeVar("T")


def to_jsonable(obj: Any) -> Any:
    """Recursively convert *obj* to a JSON-serializable value.

    Conversion rules (checked in order):

    - ``None``, ``bool``, ``int``, ``float``, ``str`` → returned as-is
    - ``Enum``          → ``.value``
    - ``datetime``      → ``.isoformat()``
    - ``Path``          → ``str(obj)``
    - ``list``/``tuple``→ list with elements recursively converted
    - ``dict``          → dict with str keys, values recursively converted
    - dataclass instance→ ``{field: to_jsonable(value), …}``, leaving out a
      field marked ``OMIT_WHEN_NONE`` while it is None (R35)
    - anything else     → ``str(obj)``
    """
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, datetime):
        return obj.isoformat()
    if isinstance(obj, Path):
        return str(obj)
    if isinstance(obj, (list, tuple)):
        return [to_jsonable(item) for item in obj]
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {
            f.name: to_jsonable(getattr(obj, f.name))
            for f in dataclasses.fields(obj)
            if not (f.metadata.get("omit_when_none") and getattr(obj, f.name) is None)
        }
    return str(obj)


class LoadError(ValueError):
    """A bundle's JSON does not fit the dataclass it is loaded into."""


def json_text(data: Any, *, indent: int | None = None, sort_keys: bool = False) -> str:
    """*data* as the JSON text of a file, no surrogate in it, raw or
    escaped (R46). The rule goes over the data, not the text: two keys it
    makes equal are one key, never the same key twice. Data without a
    surrogate gives exactly ``json.dumps(..., ensure_ascii=False)``."""
    return json.dumps(
        well_formed(data), indent=indent, sort_keys=sort_keys, ensure_ascii=False
    )


def text_bytes(text: str) -> bytes:
    """*text* as the UTF-8 bytes of a file (R46)."""
    return well_formed(text).encode("utf-8")


#: Where a lone surrogate can come from in JSON text: its escape, or itself.
_ESCAPED_HALF = re.compile(r"\\u[dD][89a-fA-F]")
_HALF = re.compile(r"[\ud800-\udfff]")

#: The longest piece of a bundle's own text an error message repeats.
_SHOWN = 200


def _shown(text: str) -> str:
    """*text* for an error message: ASCII, every other character and every
    control character escaped, and cut to a readable length."""
    text = ascii(text)[1:-1]
    return text if len(text) <= _SHOWN else text[: _SHOWN - 3] + "..."


def _may_hold_surrogate(text: str) -> bool:
    """A quick look at JSON text before its document is walked; an escaped
    pair is a maybe."""
    if "\\u" in text and _ESCAPED_HALF.search(text) is not None:
        return True
    return not text.isascii() and _HALF.search(text) is not None


def _lone_surrogate(document: Any) -> str | None:
    """Where *document*, as parsed, first holds a surrogate -- the path to
    the value, or to the object with the key -- with the character shown
    escaped; None when it holds none."""
    pending: list[tuple[str, Any]] = [("", document)]
    while pending:
        path, value = pending.pop()
        if isinstance(value, str):
            if (found := _HALF.search(value)) is not None:
                where = _shown(path) or "the value"
                return f"{where} holds a lone surrogate ({_shown(found.group())})"
        elif isinstance(value, dict):
            for key in value:
                if (found := _HALF.search(key)) is not None:
                    where = _shown(path) or "the object"
                    return (
                        f"{where} has a key that holds a lone surrogate "
                        f"({_shown(found.group())})"
                    )
            pending += [
                (f"{path}.{key}" if path else key, item)
                for key, item in reversed(value.items())
            ]
        elif isinstance(value, list):
            pending += [
                (f"{path}[{n}]", value[n]) for n in reversed(range(len(value)))
            ]
    return None


def parse_json(text: str | bytes, where: str) -> Any:
    """*text* parsed as JSON -- the one parser for a bundle's records (R43).
    A key repeated within one object is a ``LoadError`` naming it: Python's
    parser keeps the last copy, another reader may keep the first, and a
    bundle must read one way. So is a lone surrogate in any key or value,
    naming its place (R46): no file this package writes holds one, and no
    file could hold what is read. Malformed JSON raises
    ``json.JSONDecodeError`` as before."""
    if isinstance(text, bytes):
        text = text.decode("utf-8")

    def unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        seen: dict[str, Any] = {}
        for key, value in pairs:
            if key in seen:
                raise LoadError(f"{where}: key {key!r} appears twice in one object")
            seen[key] = value
        return seen

    document = json.loads(text, object_pairs_hook=unique)
    if _may_hold_surrogate(text):
        found = _lone_surrogate(document)
        if found is not None:
            raise LoadError(f"{where}: {found}, which UTF-8 cannot encode")
    return document


def _not_utf_8(path: Path, exc: UnicodeDecodeError) -> LoadError:
    return LoadError(f"{path.name} is not UTF-8: {exc.reason} at byte {exc.start}")


def read_text(path: Path) -> str:
    """The text of a bundle's file at *path*; a file that is not UTF-8 is a
    ``LoadError`` naming it (R46)."""
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise _not_utf_8(path, exc) from None


def record_lines(path: Path) -> list[tuple[int, str]]:
    """The records of the JSONL file at *path*, each with its line number --
    the one place such a file is split (R48). ``"\\n"`` separates records and
    nothing else does: JSON allows no raw line feed inside a string, so a
    record's own text cannot split it, while U+0085, U+2028 and U+2029 may
    stand in a string as they are, and ``str.splitlines`` would split there.
    A line that is empty, or holds only JSON's own whitespace, is no record;
    the ``"\\r"`` of a ``"\\r\\n"`` is such whitespace. The file is read as
    bytes: ``read_text`` would turn a lone ``"\\r"`` into a separator."""
    try:
        lines = path.read_bytes().decode("utf-8").split("\n")
    except UnicodeDecodeError as exc:
        raise _not_utf_8(path, exc) from None
    return [(n, line) for n, line in enumerate(lines, start=1) if line.strip(" \t\r")]


def read_json_file(path: Path) -> Any:
    """The JSON file at *path*, through ``parse_json``."""
    return parse_json(read_text(path), path.name)


@functools.cache
def _hints(cls: Any) -> dict[str, Any]:
    return typing.get_type_hints(cls)


def _load(tp: Any, value: Any, where: str) -> Any:
    """*value*, as JSON gives it, converted to the type *tp* -- the inverse of
    ``to_jsonable`` for every type a bundle's dataclasses use."""
    if tp is Any:
        return value
    supertype = getattr(tp, "__supertype__", None)  # a NewType: TaskId, RunId
    if supertype is not None:
        return _load(supertype, value, where)
    origin = typing.get_origin(tp)
    args = typing.get_args(tp)
    if origin in (typing.Union, types.UnionType):
        if value is None and type(None) in args:
            return None
        options = [a for a in args if a is not type(None)]
        if len(options) != 1:
            raise LoadError(f"{where}: cannot choose among {options}")
        return _load(options[0], value, where)
    if origin is typing.Literal:
        if value not in args:
            raise LoadError(f"{where}: {value!r} is not one of {list(args)}")
        return value
    if origin in (list, tuple, dict):
        if origin is dict:
            if not isinstance(value, dict):
                raise LoadError(f"{where}: expected an object, got {value!r}")
            return {k: _load(args[1], v, f"{where}.{k}") for k, v in value.items()}
        if not isinstance(value, list):
            raise LoadError(f"{where}: expected an array, got {value!r}")
        if origin is list:
            return [_load(args[0], v, f"{where}[{n}]") for n, v in enumerate(value)]
        if len(args) == 2 and args[1] is Ellipsis:
            return tuple(
                _load(args[0], v, f"{where}[{n}]") for n, v in enumerate(value)
            )
        return tuple(
            _load(a, v, f"{where}[{n}]") for n, (a, v) in enumerate(zip(args, value))
        )
    if isinstance(tp, type) and issubclass(tp, Enum):
        return tp(value)
    if tp is datetime:
        return datetime.fromisoformat(value)
    if tp is Path:
        return Path(value)
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        return from_jsonable(tp, value, where=where)
    if tp is float and isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    # R43: JSON's true and false are not numbers, though Python's bool is an
    # int -- a ref index of true would otherwise compare equal to 1.
    if tp is int and isinstance(value, bool):
        raise LoadError(f"{where}: expected int, got {value!r}")
    if isinstance(tp, type) and not isinstance(value, tp):
        raise LoadError(f"{where}: expected {tp.__name__}, got {value!r}")
    return value


def from_jsonable(cls: type[T], data: Any, *, where: str = "") -> T:
    """The dataclass *cls* rebuilt from *data*, as ``to_jsonable`` wrote it.
    A key *cls* has no field for is an error; a field *data* lacks takes its
    default (an older bundle), and one without a default is an error."""
    where = where or cls.__name__
    if not isinstance(data, dict):
        raise LoadError(f"{where}: expected an object, got {data!r}")
    fields = {f.name: f for f in dataclasses.fields(cls)}  # type: ignore[arg-type]
    unknown = sorted(set(data) - set(fields))
    if unknown:
        raise LoadError(f"{where}: no field for {unknown}")
    hints = _hints(typing.cast(Any, cls))
    kwargs = {
        name: _load(hints[name], data[name], f"{where}.{name}")
        for name in fields
        if name in data
    }
    try:
        return cls(**kwargs)
    except (TypeError, ValueError) as exc:
        raise LoadError(f"{where}: {exc}") from None


def load_tool_call(data: Any) -> ToolCallRecord:
    """One line of ``tool_calls.jsonl``."""
    return from_jsonable(ToolCallRecord, data)


def load_end_state(data: Any) -> EndStateRecord:
    """One line of ``end_states.jsonl``."""
    return from_jsonable(EndStateRecord, data)


def load_trace_event(data: Any) -> TraceEvent:
    """One line of ``traces.jsonl``."""
    return from_jsonable(TraceEvent, data)


def load_agent_output(data: Any) -> AgentOutput:
    """A task run's ``output`` in ``summary.json``."""
    return from_jsonable(AgentOutput, data)


def load_run_config(data: Any) -> RunConfig:
    """``config.json``'s ``run_config``."""
    return from_jsonable(RunConfig, data)


def load_pass_rate_interval(data: Any) -> PassRateInterval:
    """A pass^k rate's bootstrap interval (ROADMAP R36)."""
    return from_jsonable(PassRateInterval, data)


#: The keys the writer adds to each ``evaluations.json`` entry, beside the
#: ``EvaluationResult``'s own fields (``BundleWriter._write_evaluations``).
EVALUATION_RUN_KEYS: tuple[str, ...] = ("task_id", "repetition")


def load_evaluation(data: Any) -> tuple[str, int, EvaluationResult]:
    """One ``evaluations.json`` entry: its task run and its result."""
    if not isinstance(data, dict):
        raise LoadError(f"evaluations.json: expected an object, got {data!r}")
    result = {k: v for k, v in data.items() if k not in EVALUATION_RUN_KEYS}
    return (
        str(data.get("task_id")),
        _load(int, data.get("repetition", 0), "evaluations.json.repetition"),
        from_jsonable(EvaluationResult, result, where="evaluations.json"),
    )


#: A control verdict's counts (``plans.coverage``): whole numbers, never bools.
CONTROL_VERDICT_COUNTS: tuple[str, ...] = ("k", "passed", "failed", "not_evaluated")


def load_control_verdict(data: Any, where: str) -> None:
    """Type-check one verdict of a ``controls.json`` control (R43): its
    counts are integers, its refs load as ``Ref``, and its end-state
    pointers carry integer repetitions and indexes. Raises ``LoadError``."""
    if not isinstance(data, dict):
        raise LoadError(f"{where}: expected an object, got {data!r}")
    for name in CONTROL_VERDICT_COUNTS:
        if name in data:
            _load(int, data[name], f"{where}.{name}")
    for n, ref in enumerate(data.get("refs") or ()):
        from_jsonable(Ref, ref, where=f"{where}.refs[{n}]")
    for n, pointer in enumerate(data.get("end_states") or ()):
        if not isinstance(pointer, dict):
            raise LoadError(f"{where}.end_states[{n}]: expected an object")
        for name in ("repetition", "index"):
            _load(int, pointer.get(name), f"{where}.end_states[{n}].{name}")


def load_metadata(data: Any) -> ResultBundleMetadata:
    """``metadata.json``. Its ``refs_version``, when recorded, is a JSON
    integer from ``REFS_DECIDE_FROM`` (R43): the one rule both
    ``validate-bundle`` and ``rescore`` ask, so they cannot disagree on a
    marker of "1", 1.0, true, 0 or -1."""
    metadata = from_jsonable(ResultBundleMetadata, data, where="metadata.json")
    marker = metadata.refs_version
    if marker is not None and marker < REFS_DECIDE_FROM:
        raise LoadError(
            f"metadata.json.refs_version: a whole number from {REFS_DECIDE_FROM}, "
            f"got {marker!r}"
        )
    return metadata
