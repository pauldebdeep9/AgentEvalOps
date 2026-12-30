"""R48: a line separator in a record, and a closed pipe, never cost a run its
result.

A JSONL file's records are separated by ``"\\n"`` and by nothing else, for
every reader (``bundles/serializers.py``'s ``record_lines``); and ``run``
writes the bundle before it prints anything about the outcome. The last part
covers what the review of R46's later additions found.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from reference_bundles import CONFIGS, ReferenceBundles
from test_surrogates import (
    COMMAND,
    HALF,
    MARK,
    SMILE,
    SRC,
    _clean,
    _cli,
    _lines,
    _reseal,
    _run,
    _runner,
    _sealed_and_matches,
)

from agentevalops.bundles.reader import BundleReader
from agentevalops.bundles.serializers import LoadError, record_lines
from agentevalops.bundles.validator import validate_bundle
from agentevalops.bundles.writer import BundleWriter
from agentevalops.core.errors import BundleError
from agentevalops.core.schemas import TraceEvent
from agentevalops.orchestration.local import LocalOrchestrator
from agentevalops.triage.store import (
    TriageError,
    append_annotation,
    load_annotations,
    sidecar_path,
)

TOY = CONFIGS / "toy_smoke.yaml"
JSONL = ("traces.jsonl", "tool_calls.jsonl", "end_states.jsonl")
#: Line breaks to ``str.splitlines`` that JSON leaves as they are in a string.
THREE = ["\u0085", "\u2028", "\u2029"]
each_of_three = pytest.mark.parametrize(
    "char", THREE, ids=[f"U+{ord(c):04X}" for c in THREE]
)


def _event_text(text: str) -> Callable[[TraceEvent], None]:
    def edit(event: TraceEvent) -> None:
        for key in ("plan", "answer", "final_answer"):
            if key in event.payload:
                event.payload[key] = text

    return edit


# ---------------------------------------------------------------------------
# Decision 1: "\n" separates records, and nothing else does
# ---------------------------------------------------------------------------


@each_of_three
def test_a_separator_in_an_event_leaves_a_sealed_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, char: str
) -> None:
    out, text = tmp_path / "b", f"{char}a{char}b{char}"
    _sealed_and_matches(
        _run(monkeypatch, out, _runner(_event_text(text))), out
    )
    payloads = [e["payload"] for e in BundleReader(out).read().traces]
    assert {p["plan"] for p in payloads if "plan" in p} == {text}
    assert {p["answer"] for p in payloads if "answer" in p} == {text}


@each_of_three
@pytest.mark.parametrize(
    "call",
    [
        lambda c: ("calculator", {"expression": f"1{c}1"}),
        lambda c: ("calculator", {"expression": "1", f"k{c}": 1}),
        lambda c: (f"t{c}", {}),
    ],
    ids=["value", "key", "tool-name"],
)
def test_a_separator_in_a_tool_call_leaves_a_sealed_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, char: str, call: Any
) -> None:
    out, (name, arguments) = tmp_path / "b", call(char)
    runner = _runner(call=(name, arguments), report=True)
    _sealed_and_matches(_run(monkeypatch, out, runner), out)
    records = BundleReader(out).read().tool_calls
    assert records
    assert all(r["tool_name"] == name for r in records)
    assert all(r["arguments"] == arguments for r in records)


@each_of_three
def test_a_separator_in_a_tool_s_result_leaves_a_sealed_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, char: str
) -> None:
    from agentevalops.environments import toy

    monkeypatch.setattr(toy, "run_calculator", lambda expression: f"4{char}2")
    out = tmp_path / "b"
    runner = _runner(call=("calculator", {"expression": "1"}))
    _sealed_and_matches(_run(monkeypatch, out, runner), out)
    records = BundleReader(out).read().tool_calls
    assert records
    assert all(r["result"] == f"4{char}2" for r in records)


@each_of_three
def test_a_triage_note_holding_a_separator_reads_back(
    tmp_path: Path, char: str
) -> None:
    bundle = tmp_path / "b"
    note = f"{char}one{char}two{char}"
    written = append_annotation(bundle, "r", "t", 0, "fail", note, annotator=note)
    append_annotation(bundle, "r", "t", 1, "pass", "")
    loaded = load_annotations(bundle, "r")
    assert list(loaded) == [("t", 0), ("t", 1)]
    assert loaded["t", 0] == written
    assert (written.note, written.annotator) == (note, note)


def _rejoined(bundle: Path, name: str, separator: bytes, end: bytes) -> int:
    """*name*'s records joined by *separator* instead, with the manifest's
    hash made to agree; how many there are."""
    path = bundle / name
    records = path.read_bytes().split(b"\n")[:-1]
    path.write_bytes(separator.join(records) + end)
    _reseal(bundle)
    return len(records)


@pytest.mark.parametrize("name", JSONL)
@pytest.mark.parametrize("end", [b"\n", b""], ids=["final-lf", "no-final-lf"])
@pytest.mark.parametrize(
    "separator",
    [c.encode() for c in ("\u2028", "\f", "\r", "\u0085", "\u2029", "\v", "\x1e")],
    ids=["U+2028", "FF", "CR", "U+0085", "U+2029", "VT", "RS"],
)
def test_records_separated_by_anything_else_are_one_bad_line(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    separator: bytes,
    end: bytes,
    name: str,
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    assert _rejoined(bundle, name, separator, end) > 1
    errors = validate_bundle(bundle).errors
    assert any(e.startswith(f"{name} line 1: invalid JSON") for e in errors), errors
    assert not any(f"{name} line 2" in e for e in errors), errors
    with pytest.raises(BundleError, match=f"line 1 of '{name}'"):
        BundleReader(bundle).read()
    assert _cli("gate", "--bundle", bundle).exit_code == 2
    assert _cli("rescore", "--bundle", bundle).exit_code == 2


@pytest.mark.parametrize("name", JSONL)
@pytest.mark.parametrize("char", ["\u2028", "\u0085", "\f", "\u00a0", "\ufeff"])
def test_a_line_of_other_white_space_is_not_an_empty_line(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str, char: str
) -> None:
    """Nor may one stand at a record's edge: JSON's own white space is the
    space, the tab, the carriage return and the line feed."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    path, data = bundle / name, (bundle / name).read_bytes()
    count = data.count(b"\n")
    for changed, line in (
        (data + char.encode() + b"\n", count + 1),
        (char.encode() + data, 1),
        (data[:-1] + char.encode() + b"\n", count),
    ):
        path.write_bytes(changed)
        _reseal(bundle)
        errors = validate_bundle(bundle).errors
        assert any(
            e.startswith(f"{name} line {line}: invalid JSON") for e in errors
        ), errors
        with pytest.raises(BundleError, match=f"line {line} of '{name}'"):
            BundleReader(bundle).read()


def test_the_reader_names_the_line_of_a_repeated_key(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    path = bundle / "tool_calls.jsonl"
    first, rest = path.read_bytes().split(b"\n", 1)
    path.write_bytes(first + b'\n{"a": 1, "a": 2}\n' + rest)
    with pytest.raises(BundleError, match="tool_calls.jsonl line 2: key 'a' appears"):
        BundleReader(bundle).read()


@pytest.mark.parametrize("separator", ["\u2028", "\f", "\r"])
def test_a_sidecar_separated_by_anything_else_is_one_bad_line(
    tmp_path: Path, separator: str
) -> None:
    bundle = tmp_path / "b"
    append_annotation(bundle, "r", "t", 0, "fail", "one")
    append_annotation(bundle, "r", "t", 1, "pass", "two")
    path = sidecar_path(bundle)
    lines = path.read_bytes().split(b"\n")[:-1]
    path.write_bytes(separator.encode().join(lines) + b"\n")
    with pytest.raises(TriageError, match="line 1: not JSON"):
        load_annotations(bundle, "r")


def test_a_sidecar_that_is_not_utf_8_is_refused(tmp_path: Path) -> None:
    bundle = tmp_path / "b"
    sidecar_path(bundle).write_bytes(b'{"note": "\xff"}\n')
    with pytest.raises(TriageError, match="not UTF-8"):
        load_annotations(bundle, "r")


def test_crlf_still_reads(reference_bundles: ReferenceBundles, tmp_path: Path) -> None:
    source = reference_bundles["known-bad"].path
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    for name in JSONL:
        _rejoined(bundle, name, b"\r\n", b"\r\n")
    validation = validate_bundle(bundle)
    assert validation.valid, validation.errors
    before, after = BundleReader(source).read(), BundleReader(bundle).read()
    assert after.traces == before.traces
    assert after.tool_calls == before.tool_calls
    assert after.end_states == before.end_states

    append_annotation(bundle, "r", "t", 0, "fail", "one")
    append_annotation(bundle, "r", "t", 1, "pass", "two")
    path = sidecar_path(bundle)
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert [a.note for a in load_annotations(bundle, "r").values()] == ["one", "two"]


def test_record_lines_numbers_every_line_and_returns_the_records(
    tmp_path: Path,
) -> None:
    path = tmp_path / "x.jsonl"
    path.write_bytes("1\n\n \t\r\n2\r\n3\u20284\n5\r6\n\f\n7".encode())
    assert record_lines(path) == [
        (1, "1"), (4, "2\r"), (5, "3\u20284"), (6, "5\r6"), (7, "\f"), (8, "7"),
    ]
    for ended in (b"1\n2\n", b"1\n2"):
        path.write_bytes(ended)
        assert record_lines(path) == [(1, "1"), (2, "2")]
    path.write_bytes(b"")
    assert record_lines(path) == []
    path.write_bytes(b"1\n\xe2\x28\n")
    with pytest.raises(LoadError, match=r"x\.jsonl is not UTF-8: .* at byte 2$"):
        record_lines(path)


#: The characters a run was swept with (R48): every C0 control, DEL, every C1
#: control, format and bidi marks, noncharacters, astral characters, quotes,
#: backslashes, CRLF, the three, a lone surrogate, a split pair, a long text.
SWEEP = "".join(
    [
        *map(chr, range(0x20)),
        "\x7f",
        *map(chr, range(0x80, 0xA0)),
        "\u00ad\u061c\u200b\u200c\u200d\u200e\u200f\u2060\ufeff",
        "\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069",
        "\ufdd0\ufdef\ufffe\uffff\U0001fffe\U0010ffff",
        "\U0001f600\U00020000\U000e0001",
        "\"'`\\\\n\\u2028\\",
        "\r\n",
        *THREE,
        HALF,
        "|",
        HALF + "\ude00",
        "x" * 20_000,
    ]
)
KEPT = SWEEP.replace(HALF + "\ude00", SMILE).replace(HALF, MARK)


def test_a_run_that_carries_every_class_of_character_seals_and_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The closing test: one run, every place an agent's text goes."""
    from agentevalops.environments import toy

    monkeypatch.setattr(toy, "run_calculator", lambda expression: SWEEP)
    known = _runner(
        _event_text(SWEEP),
        call=("calculator", {"expression": SWEEP, SWEEP: [{SWEEP: SWEEP}]}),
        report=True,
    )
    unknown = _runner(call=(SWEEP, {}), report=True)

    class Both(known):  # type: ignore[misc, valid-type]
        async def run(self, input: Any, limits: Any) -> Any:
            async for _ in await unknown().run(input, limits):
                pass
            return await super().run(input, limits)

    out = tmp_path / "b"
    _sealed_and_matches(_run(monkeypatch, out, Both), out)
    loaded = BundleReader(out).read()
    payloads = [e["payload"] for e in loaded.traces]
    assert {p["answer"] for p in payloads if "answer" in p} == {KEPT}
    assert {r["tool_name"] for r in loaded.tool_calls} == {"calculator", KEPT}
    for record in loaded.tool_calls:
        if record["tool_name"] == "calculator":
            assert record["arguments"] == {"expression": KEPT, KEPT: [{KEPT: KEPT}]}
            assert record["result"] == KEPT
    assert loaded.traces == _lines(out, "traces.jsonl")


def test_no_module_splits_a_file_into_lines_another_way() -> None:
    """Drift guard: every way of splitting text into lines, by module. A
    JSONL file is split in ``record_lines`` and nowhere else; what else
    stands here says what it splits instead."""
    found: Counter[tuple[str, str]] = Counter()
    for path in SRC.rglob("*.py"):
        name = path.relative_to(SRC).as_posix()
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr in (
                "splitlines", "readline", "readlines"
            ):
                found[name, node.attr] += 1
            if isinstance(node, ast.Call):
                called = getattr(node.func, "attr", getattr(node.func, "id", ""))
                if called == "record_lines":
                    found[name, called] += 1
                if called in ("split", "rsplit") and any(
                    isinstance(a, ast.Constant) and a.value in ("\n", b"\n")
                    for a in node.args
                ):
                    found[name, "split"] += 1
    assert dict(found) == {
        ("bundles/serializers.py", "split"): 1,  # record_lines itself
        ("bundles/reader.py", "record_lines"): 1,
        ("bundles/validator.py", "record_lines"): 3,
        ("triage/store.py", "record_lines"): 1,
        # replay_command.txt, which holds no agent text:
        ("bundles/writer.py", "splitlines"): 1,
        # the report's and the evidence report's lines, for a diff:
        ("replay/rescore.py", "split"): 2,
    }


# ---------------------------------------------------------------------------
# Decision 2: the bundle is written before the outcome is printed
# ---------------------------------------------------------------------------

#: Loaded by the installed command's own interpreter: the mock waits until
#: the test has closed the pipe, then, with R48_FAIL set, stops the run.
HOOK = '''
import asyncio, os
from agentevalops.agents.mock_runner import MockAgentRunner

ran = MockAgentRunner.run
stop = {"error": ValueError("stopped"), "interrupt": KeyboardInterrupt()}

async def run(self, input, limits):
    while not os.path.exists(os.environ["R48_CLOSED"]):
        await asyncio.sleep(0.01)
    inner = await ran(self, input, limits)

    async def stream():
        async for event in inner:
            yield event
            if os.environ["R48_FAIL"]:
                raise stop[os.environ["R48_FAIL"]]

    return stream()

MockAgentRunner.run = run
'''


def _closed_after(lines: int, tmp_path: Path, out: Path, fail: str) -> int:
    """The installed command's exit code, its reader gone after *lines*."""
    hook, closed = tmp_path / "hook", tmp_path / "closed"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(HOOK, "utf-8")
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            p for p in (str(hook), os.environ.get("PYTHONPATH", "")) if p
        ),
        "R48_CLOSED": str(closed),
        "R48_FAIL": fail,
    }
    read, write = os.pipe()
    reader = os.fdopen(read, "rb")
    if not lines:
        reader.close()
    process = subprocess.Popen(
        [str(COMMAND), "run", "--config", str(TOY), "--output", str(out)],
        stdout=write,
        stderr=write,
        env=env,
    )
    os.close(write)
    try:
        for _ in range(lines):
            assert reader.readline().startswith(b"Test plan registered")
        reader.close()
        closed.touch()
        return process.wait(timeout=60)
    finally:
        reader.close()
        process.kill()
        process.wait()


@pytest.mark.parametrize("lines", [1, 0], ids=["one-line", "no-line"])
@pytest.mark.parametrize(
    ("fail", "status"),
    [("", "sealed"), ("error", "partial"), ("interrupt", "interrupted")],
    ids=["sealed", "partial", "interrupted"],
)
def test_a_reader_that_closes_early_does_not_cost_the_bundle(
    tmp_path: Path, fail: str, status: str, lines: int
) -> None:
    """``agentevalops run ... 2>&1 | head -1``, and ``| true``."""
    out = tmp_path / "b"
    assert _closed_after(lines, tmp_path, out, fail) == 1
    metadata = json.loads((out / "metadata.json").read_text("utf-8"))
    assert metadata["status"] == status
    errors = validate_bundle(out).errors
    if fail:  # a stopped run's one complaint, as before
        assert errors == ["evaluations.json contains no evaluations"]
    else:
        assert errors == []
        rescored = _cli("rescore", "--bundle", out)
        assert rescored.exit_code == 0, rescored.output


OUTCOMES: list[tuple[BaseException | None, str]] = [
    (None, "Run ID  :"),
    (ValueError("stopped"), "Unexpected error: stopped"),
    (KeyboardInterrupt(), "Run interrupted."),
]


def _outcome(
    monkeypatch: pytest.MonkeyPatch, stopped: BaseException | None
) -> None:
    if stopped is None:
        return
    ran = LocalOrchestrator.run

    async def run(self: LocalOrchestrator) -> Any:
        await ran(self)
        raise stopped

    monkeypatch.setattr(LocalOrchestrator, "run", run)


@pytest.mark.parametrize(
    ("stopped", "said"), OUTCOMES, ids=["sealed", "partial", "interrupted"]
)
def test_the_bundle_is_on_disk_when_the_outcome_is_printed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stopped: BaseException | None,
    said: str,
) -> None:
    import typer

    out = tmp_path / "b"
    echo, printed = typer.echo, []

    def spied(message: Any = None, **kwargs: Any) -> None:
        printed.append((str(message), (out / "manifest.json").exists()))
        echo(message, **kwargs)

    monkeypatch.setattr(typer, "echo", spied)
    _outcome(monkeypatch, stopped)
    _clean(_cli("run", "--config", TOY, "--output", out))
    assert printed[0][0].startswith("Test plan registered")
    assert not printed[0][1]
    assert all(written for _, written in printed[1:])
    assert printed[1][0].strip().startswith(said)
    assert printed[-1][0].startswith("Bundle written to:")


@pytest.mark.parametrize("closed", [False, True], ids=["open", "closed"])
@pytest.mark.parametrize(
    ("stopped", "said"), OUTCOMES, ids=["sealed", "partial", "interrupted"]
)
def test_a_write_that_fails_comes_after_the_outcome(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stopped: BaseException | None,
    said: str,
    closed: bool,
) -> None:
    """The outcome is printed, then the failure ends the command. With the
    pipe closed too, the failure is the write's, not the pipe's, which click
    would end on without a word."""
    import typer

    failure = OSError(28, "No space left on device")

    def full(self: BundleWriter, **kwargs: Any) -> None:
        raise failure

    monkeypatch.setattr(BundleWriter, "write", full)
    _outcome(monkeypatch, stopped)
    if closed:

        def gone(message: Any = None, **kwargs: Any) -> None:
            raise BrokenPipeError(32, "Broken pipe")

        monkeypatch.setattr(typer, "echo", gone)
    result = _cli("run", "--config", TOY, "--output", tmp_path / "b")
    assert result.exit_code == 1
    assert result.exception is failure
    assert (said in result.output) is not closed
    assert "Bundle written to:" not in result.output


def test_what_run_prints_is_as_it_was(tmp_path: Path) -> None:
    out = tmp_path / "b"
    lines = _cli("run", "--config", TOY, "--output", out).output.split("\n")
    assert lines[0].startswith("Test plan registered:")
    assert lines[-2:] == [f"Bundle written to: {out.resolve()}", ""]
    without = _cli("run", "--config", TOY).output.split("\n")
    # Between the two lines about files, the same summary.
    assert [x.split(":")[0] for x in lines[1:-2]] == [
        x.split(":")[0] for x in without[:-1]
    ]


@pytest.mark.parametrize(
    ("stopped", "said", "status"),
    [
        (ValueError(f"cut {HALF}"), f"Unexpected error: cut {MARK}", "partial"),
        (KeyboardInterrupt(), "Run interrupted.", "interrupted"),
    ],
    ids=["partial", "interrupted"],
)
def test_a_stopped_run_says_so_on_stderr_and_names_its_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    stopped: BaseException,
    said: str,
    status: str,
) -> None:
    import typer

    echo, printed = typer.echo, []

    def spied(message: Any = None, **kwargs: Any) -> None:
        printed.append((str(message), kwargs.get("err", False)))
        echo(message, **kwargs)

    monkeypatch.setattr(typer, "echo", spied)
    _outcome(monkeypatch, stopped)
    out = tmp_path / "b"
    _cli("run", "--config", TOY, "--output", out)
    assert printed[1:] == [
        (said, True),
        (f"Bundle written to: {out.resolve()} (status: {status})", False),
    ]


def test_an_interrupt_during_the_write_comes_after_the_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(self: BundleWriter, **kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(BundleWriter, "write", interrupted)
    result = _cli("run", "--config", TOY, "--output", tmp_path / "b")
    assert result.exit_code != 0
    assert "Run ID  :" in result.output
    assert "Bundle written to:" not in result.output


@pytest.mark.parametrize(
    "failure",
    [OSError(5, "Input/output error"), ValueError("I/O operation on closed file")],
    ids=["os-error", "closed-file"],
)
def test_a_plan_line_that_cannot_be_printed_does_not_stop_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: Exception
) -> None:
    """Nor is a failure to print the outcome hidden: it ends the command."""
    import typer

    def gone(message: Any = None, **kwargs: Any) -> None:
        printed.append(str(message))
        raise failure

    printed: list[str] = []
    out = tmp_path / "b"
    monkeypatch.setattr(typer, "echo", gone)
    result = _cli("run", "--config", TOY, "--output", out)
    monkeypatch.undo()
    assert result.exception is failure
    assert len(printed) == 2  # the plan line, and the outcome's first
    assert validate_bundle(out).valid


# ---------------------------------------------------------------------------
# From the review of R46's later additions
# ---------------------------------------------------------------------------


def _config(tmp_path: Path, name: str, *, replace: str = "", by: str = "") -> Path:
    path = tmp_path / name
    text = TOY.read_text("utf-8")
    assert not replace or replace in text
    path.write_text(text.replace(replace, by) if replace else text + by, "utf-8")
    return path


@pytest.mark.parametrize("text", ["", ', "\\ud83d"'], ids=["plain", "surrogate"])
def test_a_config_that_holds_itself_still_runs(tmp_path: Path, text: str) -> None:
    """R46's rule at load went round a YAML alias for ever."""
    config = _config(tmp_path, "c.yaml", by=f"\nnotes: &a [*a{text}]\n")
    out = tmp_path / "b"
    _sealed_and_matches(_cli("run", "--config", config, "--output", out), out)


def test_a_declaration_that_holds_itself_is_refused(tmp_path: Path) -> None:
    from agentevalops.config.system import load_system_declaration
    from agentevalops.core.errors import ConfigurationError

    path = tmp_path / "s.yaml"
    path.write_text("system_id: x\nnotes: &a [*a]\n", "utf-8")
    with pytest.raises(ConfigurationError, match="notes"):
        load_system_declaration(path)


def test_an_empty_run_id_is_refused_before_a_task_runs(tmp_path: Path) -> None:
    """Every task ran, the bundle sealed, and validate-bundle refused it."""
    (line,) = [
        x for x in TOY.read_text("utf-8").split("\n") if x.startswith("run_id:")
    ]
    out = tmp_path / "b"
    config = _config(tmp_path, "c.yaml", replace=line, by='run_id: ""')
    result = _cli("run", "--config", config, "--output", out)
    _clean(result)
    assert result.exit_code == 1
    assert "Configuration error: run_id must not be empty" in result.output
    assert not out.exists()

    config = _config(tmp_path, "d.yaml", replace=line, by='run_id: " "')
    _sealed_and_matches(_cli("run", "--config", config, "--output", out), out)


@pytest.mark.parametrize("command", ["rescore", "validate-bundle"])
def test_a_command_with_stdout_closed_ends_with_its_own_code(
    reference_bundles: ReferenceBundles, command: str
) -> None:
    """``>&-``: Python then has no ``sys.stdout`` at all."""
    done = subprocess.run(
        ["/bin/sh", "-c", '"$@" >&-', "sh", str(COMMAND), command,
         "--bundle", str(reference_bundles["toy"].path)],
        stderr=subprocess.PIPE,
        timeout=120,
    )
    assert (done.returncode, done.stderr) == (0, b"")


def test_a_reason_rescore_prints_is_well_formed(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentevalops.replay import rescore as module

    def broken(bundle: Path) -> Any:
        raise module.RescoreError(f"cut {HALF}")

    monkeypatch.setattr(module, "rescore", broken)
    done = _cli("rescore", "--bundle", reference_bundles["toy"].path)
    assert done.exit_code == 2
    assert f"CANNOT RESCORE -- cut {MARK}" in done.output


def test_json_inside_output_by_another_case_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    folder = tmp_path / "empty"
    folder.mkdir()
    other = tmp_path / "EMPTY"
    if not other.exists():
        pytest.skip("a case-sensitive disk")
    done = _cli(
        "rescore", "--bundle", reference_bundles["toy"].path,
        "--output", folder, "--json", other / "x.json",
    )
    assert done.exit_code == 2
    assert "is inside --output" in done.output
    assert list(folder.iterdir()) == []
