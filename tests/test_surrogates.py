"""A lone surrogate never loses a run or a result (ROADMAP R46).

A Python string can hold half of a UTF-16 pair, and UTF-8 cannot encode
it; a model can send one. Three rules, each tested here on real commands:
what the harness records is well-formed (the orchestrator applies
``core.text.well_formed`` to every event payload and every tool call); no
string can stop a file from being written (every writer applies it, and a
drift guard pins that nothing writes text another way); and
``validate-bundle`` refuses what the tool never writes -- a surrogate in a
JSON file, or a JSON file that is not UTF-8 -- so gate, rescore and triage
do too.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import subprocess
import sys
from collections import Counter
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any

import fake_clients as fakes
import pytest
from reference_bundles import CONFIGS, ReferenceBundles
from typer.testing import CliRunner

from agentevalops import registry as registry_module
from agentevalops.agents.mock_runner import MockAgentRunner
from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.reader import BundleReader
from agentevalops.bundles.serializers import from_jsonable
from agentevalops.bundles.validator import validate_bundle
from agentevalops.catalogue import load_catalogue
from agentevalops.cli import app
from agentevalops.core.errors import InfrastructureError
from agentevalops.core.schemas import (
    AgentInput,
    EndState,
    ResourceLimits,
    ToolCallRecord,
    ToolResult,
    ToolSpec,
    TraceEvent,
    TraceEventKind,
)
from agentevalops.environments import cross_check
from agentevalops.environments.toy import toy_environment
from agentevalops.registry import KIND_RUNNER
from agentevalops.replay import rescore as rescore_module
from agentevalops.triage.store import append_annotation, load_annotations, sidecar_path

SRC = Path(__file__).resolve().parents[1] / "src" / "agentevalops"
HALF, MARK, SMILE = "\ud83d", "\ufffd", "\U0001f600"
LIMITS = ResourceLimits(max_tokens=10_000, max_wall_seconds=60.0, max_cost_usd=1.0)
COMMAND = Path(sys.executable).parent / "agentevalops"


def _cli(*args: object) -> Any:
    return CliRunner().invoke(app, [str(a) for a in args])


def _clean(result: Any) -> None:
    """The command ended by its own exit code, not in a traceback."""
    assert result.exception is None or isinstance(result.exception, SystemExit), (
        repr(result.exception)
    )


def _lines(bundle: Path, name: str) -> list[dict[str, Any]]:
    text = (bundle / name).read_bytes().decode("utf-8")
    return [json.loads(line) for line in text.split("\n") if line]


# ---------------------------------------------------------------------------
# Runs: an agent's string never costs the run
# ---------------------------------------------------------------------------

Edit = Callable[[TraceEvent], None]


def _runner(
    edit: Edit | None = None,
    call: tuple[str, dict[str, Any]] | None = None,
    report: bool = False,
    end: Exception | None = None,
) -> type[MockAgentRunner]:
    """The mock, whose events *edit* changes, which first makes the tool
    *call* (reporting it when *report*), and whose stream *end* stops after
    the first event."""

    class Runner(MockAgentRunner):
        async def run(self, input: AgentInput, limits: ResourceLimits) -> Any:
            inner = await super().run(input, limits)

            async def stream() -> AsyncIterator[TraceEvent]:
                step = 100
                if call is not None:
                    assert input.environment is not None
                    name, arguments = call
                    if report:
                        yield TraceEvent(
                            run_id=input.context["run_id"],
                            step_index=step,
                            kind=TraceEventKind.AGENT_TOOL_CALL,
                            payload={"tool_name": name, "args": dict(arguments)},
                        )
                    await input.environment.call(name, arguments)
                async for event in inner:
                    if edit is not None:
                        edit(event)
                    yield event
                    if end is not None:
                        raise end

            return stream()

    return Runner


def _run(
    monkeypatch: pytest.MonkeyPatch,
    out: Path,
    runner: type,
    config: Path = CONFIGS / "toy_smoke.yaml",
) -> Any:
    fresh = registry_module.build_default_registry()
    fresh.register(KIND_RUNNER, "mock", runner, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", fresh)
    return _cli("run", "--config", config, "--output", out)


def _sealed_and_matches(result: Any, bundle: Path) -> None:
    _clean(result)
    assert result.exit_code == 0, result.output
    metadata = json.loads((bundle / "metadata.json").read_text("utf-8"))
    assert metadata["status"] == "sealed"
    validation = validate_bundle(bundle)
    assert validation.valid, validation.errors
    rescored = _cli("rescore", "--bundle", bundle)
    assert rescored.exit_code == 0, rescored.output
    assert "RESCORE: MATCH" in rescored.output
    assert "Files:    every recomputed file is byte-identical" in rescored.output
    for path in bundle.iterdir():
        text = path.read_bytes().decode("utf-8")
        assert r"\ud83d" not in text and r"\ude00" not in text, path.name


def _set(key: str, text: str) -> Edit:
    def edit(event: TraceEvent) -> None:
        if key in event.payload:
            event.payload[key] = text

    return edit


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        (HALF, MARK),
        ("cut " + HALF, "cut " + MARK),
        (HALF + "\ude00", SMILE),
    ],
)
def test_a_surrogate_in_an_event_leaves_a_sealed_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str, kept: str
) -> None:
    def edit(event: TraceEvent) -> None:
        for key in ("plan", "answer", "final_answer"):
            _set(key, text)(event)

    out = tmp_path / "b"
    _sealed_and_matches(_run(monkeypatch, out, _runner(edit)), out)
    payloads = [e["payload"] for e in _lines(out, "traces.jsonl")]
    assert {p["plan"] for p in payloads if "plan" in p} == {kept}
    assert {p["answer"] for p in payloads if "answer" in p} == {kept}


CALLS: list[tuple[str, dict[str, Any], str, dict[str, Any]]] = [
    ("calculator", {"expression": HALF}, "calculator", {"expression": MARK}),
    (
        "calculator",
        {"expression": "1", HALF: [{HALF: (HALF,)}]},
        "calculator",
        {"expression": "1", MARK: [{MARK: [MARK]}]},
    ),
    (f"calc{HALF}", {}, f"calc{MARK}", {}),
    (
        "calculator",
        {"expression": HALF + "\ude00"},
        "calculator",
        {"expression": SMILE},
    ),
]


@pytest.mark.parametrize("report", [False, True], ids=["unreported", "reported"])
@pytest.mark.parametrize(
    ("name", "arguments", "kept_name", "kept"),
    CALLS,
    ids=["value", "key", "tool-name", "pair"],
)
def test_a_surrogate_in_a_tool_call_leaves_a_sealed_bundle(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    arguments: dict[str, Any],
    kept_name: str,
    kept: dict[str, Any],
    report: bool,
) -> None:
    """The case that cost a whole paid run: every task ran, and only the
    final write failed. Reported or not, the record and the agent's own
    report hold the same text, so no mismatch comes from the rule."""
    out = tmp_path / "b"
    runner = _runner(call=(name, arguments), report=report)
    _sealed_and_matches(_run(monkeypatch, out, runner), out)
    records = _lines(out, "tool_calls.jsonl")
    assert records
    assert all(r["tool_name"] == kept_name for r in records)
    assert all(r["arguments"] == kept for r in records)
    if report:
        loaded = BundleReader(out).read()
        key = (loaded.tool_calls[0]["task_id"], 0)
        mine = [r for r in loaded.tool_calls if (r["task_id"], r["repetition"]) == key]
        events = [
            e
            for e in loaded.traces
            if (e["task_id"], e["repetition"]) == key
            and e["kind"] == "agent.tool_call"
            and e["step_index"] == 100
        ]
        assert (
            cross_check(
                [from_jsonable(ToolCallRecord, r, where="r") for r in mine],
                [from_jsonable(TraceEvent, e, where="e") for e in events],
            )
            == []
        )


def test_a_surrogate_in_a_runner_s_error_leaves_a_sealed_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A provider's error text is recorded as the reason a task run
    stopped."""
    out = tmp_path / "b"
    runner = _runner(end=InfrastructureError(f"cut {HALF}"))
    _sealed_and_matches(_run(monkeypatch, out, runner), out)
    summary = json.loads((out / "summary.json").read_text("utf-8"))
    assert {r["output"]["error"] for r in summary["task_results"]} == {f"cut {MARK}"}


def test_an_unexpected_error_still_leaves_a_partial_bundle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The last-resort write is a writer too."""
    out = tmp_path / "b"
    runner = _runner(_set("plan", HALF), end=ValueError(f"bug {HALF}"))
    result = _run(monkeypatch, out, runner)
    _clean(result)
    assert result.exit_code == 1
    assert json.loads((out / "metadata.json").read_text("utf-8"))["status"] == "partial"
    # A run that stopped has no evaluations, which is validate-bundle's one
    # complaint, as before.
    assert validate_bundle(out).errors == ["evaluations.json contains no evaluations"]


# ---------------------------------------------------------------------------
# The rule sits in the orchestrator: no runner and no environment skips it
# ---------------------------------------------------------------------------


class _Spy:
    """A tool environment that is not the package's, keeping what reaches it."""

    def __init__(self) -> None:
        self.inner = toy_environment()
        self.seen: list[tuple[str, dict[str, Any]]] = []

    async def list_tools(self) -> Sequence[ToolSpec]:
        return await self.inner.list_tools()

    async def call(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        self.seen.append((name, arguments))
        return await self.inner.call(name, arguments)

    async def snapshot(self) -> EndState:
        return {"seen": len(self.seen), HALF: HALF}

    def records(self) -> Sequence[ToolCallRecord]:
        return self.inner.records()


def test_the_environment_receives_the_text_the_harness_keeps(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentevalops.benchmarks.toy.adapter import ToyBenchmarkAdapter

    spies: list[_Spy] = []
    prepare = ToyBenchmarkAdapter.prepare_environment

    def spied(self: Any, task: Any) -> Any:
        import dataclasses

        spies.append(_Spy())
        return dataclasses.replace(prepare(self, task), tools=spies[-1])

    monkeypatch.setattr(ToyBenchmarkAdapter, "prepare_environment", spied)
    out = tmp_path / "b"
    runner = _runner(call=(f"t{HALF}", {HALF: [HALF]}))
    _sealed_and_matches(_run(monkeypatch, out, runner), out)
    assert spies
    assert all(spy.seen == [(f"t{MARK}", {MARK: [MARK]})] for spy in spies)
    states = _lines(out, "end_states.jsonl")
    assert all(s["state"] == {"seen": 1, MARK: MARK} for s in states)


def test_the_evaluators_judge_the_text_the_trace_holds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentevalops.evaluators.deterministic import DeterministicEvaluator

    judged: list[TraceEvent] = []
    evaluate = DeterministicEvaluator.evaluate

    async def spied(
        self: Any, task: Any, output: Any, trace: Any, context: Any = None
    ) -> Any:
        judged.extend(trace)
        return await evaluate(self, task, output, trace, context)

    monkeypatch.setattr(DeterministicEvaluator, "evaluate", spied)
    _run(monkeypatch, tmp_path / "b", _runner(_set("answer", HALF)))
    answers = {e.payload["answer"] for e in judged if "answer" in e.payload}
    assert answers == {MARK}


# ---------------------------------------------------------------------------
# Bundles: validate-bundle refuses what the tool never writes
# ---------------------------------------------------------------------------

JSON_FILES = [
    "metadata.json",
    "config.json",
    "evaluations.json",
    "policy.json",
    "summary.json",
    "controls.json",
    "test_plan.json",
]
JSONL_FILES = ["traces.jsonl", "tool_calls.jsonl", "end_states.jsonl"]
FILES = [*JSON_FILES, *JSONL_FILES, "manifest.json"]
HOLE = "@@hole@@"


def _reseal(bundle: Path) -> None:
    """The manifest made to agree with the files, without the package's
    writer: a careful edit, not a corruption."""

    def sha(name: str) -> str:
        return hashlib.sha256((bundle / name).read_bytes()).hexdigest()

    plan = sha("test_plan.json")
    for name, key in (("metadata.json", "test_plan_sha256"),
                      ("controls.json", "plan_sha256")):
        path = bundle / name
        data = path.read_bytes()
        old = json.loads(data.decode("utf-8", "replace"))[key]
        path.write_bytes(data.replace(old.encode(), plan.encode()))
    path = bundle / "manifest.json"
    manifest = json.loads(path.read_text("utf-8"))
    for name, info in manifest["files"].items():
        info["size_bytes"] = (bundle / name).stat().st_size
        info["sha256"] = sha(name)
    path.write_text(json.dumps(manifest, indent=2), "utf-8")


def _place(doc: dict[str, Any], name: str, key: bool) -> None:
    """Put the hole where the file already takes free text; as a key, where
    it takes any key."""
    if key:
        spot = {
            "config.json": lambda: doc["benchmark_options"],
            "traces.jsonl": lambda: doc["payload"],
            "tool_calls.jsonl": lambda: doc["arguments"],
            "end_states.jsonl": lambda: doc["state"],
        }[name]()
        spot[HOLE] = 1
        return
    match name:
        case "metadata.json":
            doc["backend_id"] = HOLE
        case "config.json" | "test_plan.json":
            doc["config_name"] = HOLE
        case "policy.json":
            doc["checker_id"] = HOLE
        case "summary.json":
            doc["task_results"][0]["evaluation"]["notes"] = HOLE
        case "controls.json":
            doc["catalogue"]["files"][0]["name"] = HOLE
        case "traces.jsonl":
            doc["payload"]["plan"] = HOLE
        case "tool_calls.jsonl":
            doc["result"] = HOLE
        case "end_states.jsonl":
            doc["state"]["note"] = HOLE
        case "manifest.json":
            doc["run"]["config_name"] = HOLE


def _edited(bundle: Path, name: str, bad: bytes, *, key: bool = False) -> Path:
    """*bundle* with *bad* inside one string of *name*, re-sealed."""
    path = bundle / name

    def edit() -> None:
        data = path.read_bytes().decode("utf-8")
        if name.endswith(".jsonl"):
            first, rest = data.split("\n", 1)
            doc = json.loads(first)
            _place(doc, name, key)
            data = json.dumps(doc) + "\n" + rest
        else:
            doc = json.loads(data)
            if name == "evaluations.json":
                doc[0]["notes"] = HOLE
            else:
                _place(doc, name, key)
            data = json.dumps(doc, indent=2)
        path.write_bytes(data.encode("utf-8").replace(HOLE.encode(), bad))

    if name == "manifest.json":
        _reseal(bundle)
        edit()
    else:
        edit()
        _reseal(bundle)
    return bundle


def _refused_everywhere(bundle: Path, out: Path) -> str:
    """All four reading commands refuse *bundle*, each with its own code
    and none in a traceback; returns validate-bundle's output."""
    validated = _cli("validate-bundle", "--bundle", bundle)
    gated = _cli("gate", "--bundle", bundle)
    triaged = _cli("triage", "--bundle", bundle, "--summarize")
    report = out / "r.json"
    rescored = _cli("rescore", "--bundle", bundle, "--json", report)
    for result in (validated, gated, triaged, rescored):
        _clean(result)
    assert validated.exit_code == 1
    assert (gated.exit_code, triaged.exit_code, rescored.exit_code) == (2, 2, 2)
    assert "GATE: CANNOT JUDGE -- the bundle does not validate" in gated.output
    assert "Cannot triage" in triaged.output
    assert "CANNOT RESCORE -- the bundle does not validate" in rescored.output
    assert json.loads(report.read_text("utf-8"))["outcome"] == "CANNOT_RESCORE"
    return str(validated.output)


@pytest.mark.parametrize("name", FILES)
def test_a_surrogate_in_any_file_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, name, rb"\ud83d")
    output = _refused_everywhere(bundle, tmp_path)
    named = [
        line for line in output.splitlines() if name in line and r"\ud83d" in line
    ]
    assert named, output
    assert "lone surrogate" in named[0]


@pytest.mark.parametrize(
    "name", ["config.json", "traces.jsonl", "tool_calls.jsonl", "end_states.jsonl"]
)
def test_a_surrogate_in_a_key_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, name, rb"\uDE00", key=True)
    errors = validate_bundle(bundle).errors
    assert any(name in e and "key" in e and r"\ude00" in e for e in errors), errors


def test_the_error_names_the_place(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, "traces.jsonl", rb"\ud83d")
    _edited(bundle, "controls.json", rb"\ud83d")
    errors = "\n".join(validate_bundle(bundle).errors)
    assert "traces.jsonl line 1: payload.plan holds a lone surrogate" in errors
    assert "controls.json: catalogue.files[0].name holds a lone surrogate" in errors


def test_the_error_repeats_no_control_character_and_no_long_text() -> None:
    """A bundle's own text never adds a line to the error (the R46 review)."""
    from agentevalops.bundles.serializers import LoadError, parse_json

    for doc in (
        {"\x1b[31mk\n": HALF},
        {"\x1b\n" + HALF: 1},
        {"k" * 9999: HALF},
        {"\x1b\n" + "k" * 9999: {HALF: 1}},
    ):
        with pytest.raises(LoadError) as caught:
            parse_json(json.dumps(doc), "x.json")
        message = str(caught.value)
        assert message.isascii() and message.isprintable(), message
        assert len(message) < 400
        assert r"\ud83d" in message


def test_a_surrogate_in_the_text_itself_is_refused() -> None:
    """Not only its escape: a caller may hand over text, not a file's."""
    from agentevalops.bundles.serializers import LoadError, parse_json

    with pytest.raises(LoadError, match="lone surrogate"):
        parse_json(f'{{"a": "{HALF}"}}', "x.json")


@pytest.mark.parametrize(
    ("text", "said"),
    [
        # A lone low half, as a value; the document itself.
        (r'"\ude00"', r"f: the value holds a lone surrogate (\ude00)"),
        # Not only the first of a list.
        (r'{"a": [1, "\ud83d"]}', r"f: a[1] holds a lone surrogate (\ud83d)"),
        # The first in the order written, of two.
        (r'{"a": "\ud800", "b": "\ud801"}', r"f: a holds a lone surrogate (\ud800)"),
        (r'["\ud800", "\ud801"]', r"f: [0] holds a lone surrogate (\ud800)"),
        (r'{"a": ["\ud800"], "b": "\ud801"}', r"f: a[0] holds a lone surrogate"),
        # A key: the object that has it.
        (r'{"\ud83d": 1}', r"f: the object has a key that holds a lone surrogate"),
        (r'{"a": {"b\ud83d": 1}}', r"f: a has a key that holds a lone surrogate"),
        # A path of the bundle's own keys, escaped.
        (r'{"\u00e9": "\ud83d"}', r"f: \xe9 holds a lone surrogate (\ud83d)"),
    ],
)
def test_the_error_names_the_first_place(text: str, said: str) -> None:
    from agentevalops.bundles.serializers import LoadError, parse_json

    with pytest.raises(LoadError) as caught:
        parse_json(text, "f")
    assert str(caught.value).startswith(said)


def test_a_json_file_that_is_not_utf_8_names_itself(tmp_path: Path) -> None:
    from agentevalops.bundles.serializers import LoadError, read_json_file

    (tmp_path / "x.json").write_bytes(b'"\xff"')
    with pytest.raises(LoadError, match="x.json is not UTF-8"):
        read_json_file(tmp_path / "x.json")


def test_an_escaped_pair_is_one_character_and_no_error(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, "end_states.jsonl", rb"\ud83d\ude00")
    assert validate_bundle(bundle).valid


@pytest.mark.parametrize("name", FILES)
def test_a_file_that_is_not_utf_8_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, name, b"\xff")
    output = _refused_everywhere(bundle, tmp_path)
    assert any(
        name in line and "not UTF-8" in line for line in output.splitlines()
    ), output


def test_a_surrogate_written_as_raw_bytes_is_not_utf_8(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, "summary.json", b"\xed\xa0\xbd")
    assert any("summary.json" in e for e in validate_bundle(bundle).errors)


def test_there_is_no_era_gate(tmp_path: Path) -> None:
    import shutil

    fixture = Path(__file__).parent / "fixtures/bundles/seed-narrow-0.5"
    bundle = tmp_path / "old"
    shutil.copytree(fixture, bundle)
    path = bundle / "end_states.jsonl"
    first, rest = path.read_text("utf-8").split("\n", 1)
    doc = json.loads(first)
    doc["state"]["note"] = HALF
    path.write_text(json.dumps(doc) + "\n" + rest, "utf-8")
    assert any(
        "end_states.jsonl line 1: state.note" in e
        for e in validate_bundle(bundle).errors
    )


# ---------------------------------------------------------------------------
# The installed command, with a real stdout
# ---------------------------------------------------------------------------


def _installed(*args: object, **env: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [str(COMMAND), *map(str, args)],
        capture_output=True,
        env={**os.environ, **env},
        timeout=120,
    )


@pytest.mark.parametrize("bad", [rb"\ud83d", b"\xff"], ids=["surrogate", "0xff"])
def test_the_installed_command_refuses_without_a_traceback(
    reference_bundles: ReferenceBundles, tmp_path: Path, bad: bytes
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "b")
    _edited(bundle, "tool_calls.jsonl", bad)
    report = tmp_path / "r.json"
    for code, args in (
        (1, ("validate-bundle",)),
        (2, ("gate",)),
        (2, ("rescore", "--json", report)),
        (2, ("triage", "--summarize")),
    ):
        done = _installed(args[0], "--bundle", bundle, *args[1:])
        assert done.returncode == code, done.stderr
        assert b"Traceback" not in done.stderr
        assert b"tool_calls.jsonl" in done.stderr
    assert json.loads(report.read_bytes())["outcome"] == "CANNOT_RESCORE"


def test_a_terminal_that_cannot_show_a_character_is_not_differ(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Printing is the last thing rescore does: a stdout that cannot encode
    the text gets it escaped, not a traceback's exit 1, DIFFER's code."""
    bundle = reference_bundles["toy"].copy(tmp_path / "snow\u2603")
    done = _installed("rescore", "--bundle", bundle, PYTHONIOENCODING="latin-1")
    assert done.returncode == 0, done.stderr
    assert rb"snow\u2603" in done.stdout
    assert b"RESCORE: MATCH" in done.stdout


# ---------------------------------------------------------------------------
# rescore --json
# ---------------------------------------------------------------------------


def test_rescore_json_is_written_whatever_a_name_holds(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The running side is not validated: a catalogue file's name can still
    hold a surrogate, and the result is written with the outcome's code."""
    import dataclasses

    catalogue = load_catalogue()
    (_, sha), *others = catalogue.files
    named = (f"{HALF}.yaml", sha)
    changed = dataclasses.replace(catalogue, files=(named, *others))
    monkeypatch.setattr(rescore_module, "load_catalogue", lambda: changed)
    report = tmp_path / "r.json"
    result = _cli(
        "rescore", "--bundle", reference_bundles["seed"].path, "--json", report
    )
    _clean(result)
    assert result.exit_code == 3, result.output
    text = report.read_bytes().decode("utf-8")
    assert f"{MARK}.yaml" in text
    assert json.loads(text)["outcome"] == "CODE_CHANGED"


def test_rescore_json_that_cannot_be_written_is_not_differ(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fails(path: Path, data: bytes) -> None:
        raise ValueError("no")

    monkeypatch.setattr(rescore_module, "write_replacing", fails)
    result = _cli(
        "rescore",
        "--bundle",
        reference_bundles["toy"].path,
        "--json",
        tmp_path / "r.json",
    )
    _clean(result)
    assert result.exit_code == 2


def _locked(tmp_path: Path) -> Path:
    folder = tmp_path / "locked"
    folder.mkdir()
    folder.chmod(0)
    return folder / "r.json"


def _loop(tmp_path: Path) -> Path:
    link = tmp_path / "loop.json"
    link.symlink_to(link)
    return link


@pytest.mark.parametrize(
    "target",
    [_locked, _loop, lambda tmp_path: tmp_path / ("n" * 300)],
    ids=["locked-folder", "symlink-loop", "long-name"],
)
@pytest.mark.parametrize("flag", ["--json", "--output"])
def test_a_path_that_cannot_be_looked_at_is_not_differ(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    target: Callable[[Path], Path],
    flag: str,
) -> None:
    """The checks on the paths given can fail too, before anything is
    rescored (the R46 review)."""
    path = target(tmp_path)
    result = _cli("rescore", "--bundle", reference_bundles["toy"].path, flag, path)
    if path.parent.name == "locked":
        path.parent.chmod(0o700)
    _clean(result)
    assert result.exit_code == 2, result.output
    assert "CANNOT RESCORE" in result.output


def test_a_path_that_is_refused_is_refused_once(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    result = _cli(
        "rescore", "--bundle", reference_bundles["toy"].path, "--json", tmp_path
    )
    assert result.exit_code == 2
    assert result.output.count("CANNOT RESCORE") == 1
    assert "is a folder; name a file" in result.output


def test_a_result_that_cannot_be_shown_is_not_differ(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fails(result: Any) -> str:
        raise ValueError("no")

    monkeypatch.setattr(rescore_module, "render_text", fails)
    result = _cli("rescore", "--bundle", reference_bundles["toy"].path)
    _clean(result)
    assert result.exit_code == 2


# ---------------------------------------------------------------------------
# The other writers
# ---------------------------------------------------------------------------


def test_the_manifest_is_written_whatever_the_config_holds(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "b")
    _edited(bundle, "config.json", rb"\ud83d")
    write_manifest(bundle)
    manifest = json.loads((bundle / "manifest.json").read_text("utf-8"))
    assert manifest["run"]["config_name"] == MARK
    _edited(bundle, "metadata.json", b"\xff")
    write_manifest(bundle)
    assert "run_id" not in json.loads((bundle / "manifest.json").read_text())["run"]


def test_the_manifest_is_written_when_the_config_is_not_utf_8(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "b")
    _edited(bundle, "config.json", b"\xff")
    write_manifest(bundle)
    run = json.loads((bundle / "manifest.json").read_text("utf-8"))["run"]
    assert run["run_id"] == "toy-smoke-001" and "config_name" not in run


@pytest.mark.parametrize("stdout", ["utf-8:strict", "utf-8:surrogateescape"])
def test_a_config_s_own_text_never_stops_a_run(tmp_path: Path, stdout: str) -> None:
    """The plan, the config, the reports and the replay command carry the
    config's text: a YAML escape can write a surrogate there."""
    text = (CONFIGS / "toy_smoke.yaml").read_text("utf-8")
    config = tmp_path / "c.yaml"
    config.write_text(
        text.replace('"toy-smoke-001"', r'"r\ud83d"').replace(
            'policy_id: "default"', r'policy_id: "p\ud83d"'
        ),
        "utf-8",
    )
    out = tmp_path / "b"
    done = _installed(
        "run", "--config", config, "--output", out, PYTHONIOENCODING=stdout
    )
    assert done.returncode == 0, done.stderr
    assert validate_bundle(out).valid, validate_bundle(out).errors
    assert f"run_id: r{MARK}" in (out / "replay_command.txt").read_text("utf-8")
    assert _cli("rescore", "--bundle", out).exit_code == 0


def test_a_config_s_own_text_judges_the_run_as_it_is_recorded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The run was judged by the config as loaded and a rescore judges by
    config.json, which holds U+FFFD: an allowed tool's name made an honest
    run read DIFFER (the R46 review)."""
    text = (CONFIGS / "toy_smoke.yaml").read_text("utf-8")
    config = tmp_path / "c.yaml"
    config.write_text(
        text + '  allowed_tool_ids: ["calculator", "tool\\ud83d"]\n', "utf-8"
    )
    out = tmp_path / "b"
    runner = _runner(call=(f"tool{HALF}", {}), report=True)
    _sealed_and_matches(_run(monkeypatch, out, runner, config), out)
    policy = json.loads((out / "policy.json").read_text("utf-8"))
    assert policy["verdict"] == "pass"


def test_a_system_declaration_is_loaded_well_formed(tmp_path: Path) -> None:
    from agentevalops.config.system import load_system_declaration

    text = (CONFIGS / "seed_system.yaml").read_text("utf-8")
    path = tmp_path / "s.yaml"
    path.write_text(
        "\n".join(
            r'system_id: "s\ud83d"' if line.startswith("system_id:") else line
            for line in text.splitlines()
        ),
        "utf-8",
    )
    assert load_system_declaration(path).system_id == f"s{MARK}"


def test_the_triage_store_is_written_whatever_a_note_holds(tmp_path: Path) -> None:
    bundle = tmp_path / "b"
    bundle.mkdir()
    written = append_annotation(
        bundle, "r", "t", 0, "fail", f"cut {HALF}", annotator=HALF
    )
    assert written.note == f"cut {MARK}"
    assert r"\ud83d" not in sidecar_path(bundle).read_bytes().decode("utf-8")
    assert load_annotations(bundle, "r")[("t", 0)] == written


def test_well_formed_text_is_written_as_before() -> None:
    from agentevalops.bundles.serializers import json_text, text_bytes

    doc = {"b": ["\u00e9", SMILE, "\u2028", r"\ud83d"], 1: None, "a": 1.5}
    assert json_text(doc) == json.dumps(doc, ensure_ascii=False)
    assert json_text(doc, indent=2) == json.dumps(doc, indent=2, ensure_ascii=False)
    assert text_bytes("\u00e9\n") == "\u00e9\n".encode()


def test_two_keys_the_rule_makes_equal_are_written_once() -> None:
    """The rule goes over the data, not over the text made from it, which
    would hold one key twice -- a file validate-bundle refuses."""
    from agentevalops.bundles.serializers import json_text
    from agentevalops.bundles.writer import _json, _jsonl

    doc = dict([("\ud800", 1), ("\ud801", 2)])
    line = f'{{"{MARK}": 2}}'
    assert json_text(doc) == line
    assert _jsonl([doc]).decode("utf-8") == line + "\n"
    assert _json(doc).decode("utf-8") == f'{{\n  "{MARK}": 2\n}}\n'


#: Calls that write a file, make JSON text or encode text, by module.
WRITING = (
    "write_text", "write_bytes", "write", "writelines", "fdopen", "mkstemp",
    "NamedTemporaryFile", "TemporaryFile", "dump", "write_replacing", "encode",
)


def test_no_module_writes_text_another_way() -> None:
    """Drift guard: how many times each module calls something that writes a
    file, encodes text or makes JSON with the characters left as they are.
    A new one has to be added here -- and to go through ``json_text`` and
    ``text_bytes`` if what it makes is a file."""
    found: Counter[tuple[str, str]] = Counter()
    for path in SRC.rglob("*.py"):
        name = path.relative_to(SRC).as_posix()
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            called = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if called in WRITING or called == "open":
                found[name, called] += 1
            if any(k.arg == "ensure_ascii" for k in node.keywords):
                found[name, "ensure_ascii"] += 1
    assert dict(found) == {
        ("bundles/manifest.py", "write_bytes"): 1,
        ("bundles/provenance.py", "encode"): 1,
        ("bundles/serializers.py", "encode"): 1,
        ("bundles/serializers.py", "ensure_ascii"): 1,
        ("bundles/signing.py", "write_bytes"): 1,  # ssh-keygen's own output
        ("bundles/writer.py", "write_bytes"): 1,
        ("cli.py", "write"): 1,
        ("cli.py", "write_replacing"): 3,
        ("config/loader.py", "open"): 1,
        ("core/perturbation.py", "encode"): 1,
        ("domain_packs/seed/pack.py", "encode"): 1,
        ("domain_packs/seed/pack.py", "ensure_ascii"): 1,  # hashed
        ("plans/builder.py", "encode"): 1,
        ("plans/io.py", "write_bytes"): 1,
        ("replay/local.py", "ensure_ascii"): 1,  # compared
        ("replay/rescore.py", "fdopen"): 1,
        ("replay/rescore.py", "mkstemp"): 1,
        ("replay/rescore.py", "write"): 1,
        ("scorers/bootstrap.py", "encode"): 1,
        ("stores/local.py", "open"): 1,
        ("stores/local.py", "write"): 2,
        ("triage/frame.py", "encode"): 1,
        ("triage/store.py", "open"): 1,
        ("triage/store.py", "write"): 1,
        ("triage/walker.py", "ensure_ascii"): 3,  # shown
    }


# ---------------------------------------------------------------------------
# The model-backed runners: what the provider sends (fake clients only)
# ---------------------------------------------------------------------------


def _holds_no_surrogate(value: Any) -> None:
    json.dumps(value, ensure_ascii=False).encode("utf-8")


@pytest.mark.parametrize("azure", [False, True], ids=["openai", "azure"])
def test_the_openai_conversation_holds_no_surrogate(azure: bool) -> None:
    from agentevalops.agents.azure_openai_runner import AzureOpenAIRunner
    from agentevalops.agents.openai_runner import OpenAIRunner

    call = fakes.OpenAIFakeToolCall
    turn = fakes.OpenAIFakeMessage(
        content=f"say {HALF}",
        tool_calls=[
            call(f"id{HALF}", "calculator", r'{"expression": "\ud83d", "k\ude00": 1}'),
            call("id2", f"calc{HALF}", f'{{"expression": "{HALF}"}}'),
            call("id3", "calculator", r'{"expression": "1 + 1", "s": "\ud83d\ude00"}'),
            call("id4", "calculator", f"{{not json {HALF}"),
        ],
    )
    client = fakes.OpenAIFakeClient(
        [
            fakes.OpenAIFakeResponse(turn, finish_reason="tool_calls"),
            fakes.OpenAIFakeResponse(fakes.OpenAIFakeMessage(content=f"done {HALF}")),
        ]
    )
    runner: Any = (
        AzureOpenAIRunner(
            model="gpt-4.1-mini-2025-04-14",
            deployment="d",
            api_version="v",
            agent_factory=lambda: client,
        )
        if azure
        else OpenAIRunner(agent_factory=lambda: client)
    )
    events = fakes.collect(runner, fakes.make_input(), LIMITS)
    for event in events:
        _holds_no_surrogate(event.payload)
    assert events[-1].payload["final_answer"] == f"done {MARK}"
    calls = [e.payload for e in events if e.kind == TraceEventKind.AGENT_TOOL_CALL]
    assert calls[0]["args"] == {"expression": MARK, f"k{MARK}": 1}
    assert calls[1] == {"tool_name": f"calc{MARK}", "args": {"expression": MARK}}

    sent = client.chat.completions.calls[1]["messages"]
    _holds_no_surrogate(sent)
    (assistant,) = [m for m in sent if m["role"] == "assistant"]
    assert assistant["content"] == f"say {MARK}"
    functions = [c["function"] for c in assistant["tool_calls"]]
    # The arguments as decoded hold none either: the escaped half is gone.
    assert [json.loads(f["arguments"]) for f in functions[:2]] == [
        {"expression": MARK, f"k{MARK}": 1},
        {"expression": MARK},
    ]
    # Text the rule does not touch goes back as the provider wrote it.
    assert functions[2]["arguments"] == r'{"expression": "1 + 1", "s": "\ud83d\ude00"}'
    assert functions[3]["arguments"] == f"{{not json {MARK}"
    ids = [c["id"] for c in assistant["tool_calls"]]
    assert ids == [f"id{MARK}", "id2", "id3", "id4"]
    assert ids == [m["tool_call_id"] for m in sent if m["role"] == "tool"]


def test_the_langgraph_conversation_holds_no_surrogate() -> None:
    from agentevalops.agents.langgraph_runner import LangGraphRunner

    block = fakes.AnthropicFakeBlock
    client = fakes.AnthropicFakeClient(
        [
            fakes.AnthropicFakeResponse(
                [
                    block("text", text=f"say {HALF}"),
                    block(
                        "tool_use",
                        id=f"id{HALF}",
                        name=f"calc{HALF}",
                        input={HALF: [HALF]},
                    ),
                ]
            ),
            fakes.AnthropicFakeResponse([block("text", text=f"done {HALF}")]),
        ]
    )
    events = fakes.collect(
        LangGraphRunner(agent_factory=lambda: client), fakes.make_input(), LIMITS
    )
    for event in events:
        _holds_no_surrogate(event.payload)
    assert events[-1].payload["final_answer"] == f"done {MARK}"
    sent = client.messages.calls[1]["messages"]
    _holds_no_surrogate(sent)
    said, used = sent[-2]["content"]
    assert said["text"] == f"say {MARK}"
    assert (used["id"], used["name"], used["input"]) == (
        f"id{MARK}",
        f"calc{MARK}",
        {MARK: [MARK]},
    )
    assert sent[-1]["content"][0]["tool_use_id"] == used["id"]
