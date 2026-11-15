"""One bundle, one reading (ROADMAP R43, slice 1).

The R42 review found bundles that every check accepted and readers read
differently: a control id twice in ``controls.json`` (rescore and the
evidence report kept the last copy, a reader of the JSON may take the
first), a ref's index written as JSON ``true`` (Python's ``True == 1``
compared it equal; a typed reader finds no integer), and a ``refs_version``
that ``validate-bundle`` passed and ``rescore`` refused. The root cause is
a parser differential, so the fix is one reading:

- every bundle record is parsed by one strict parser and loaded by the
  typed loaders in ``bundles/serializers.py`` -- a drift guard pins that no
  module outside ``bundles/`` parses a record file itself;
- a duplicate key is a validation error, naming the file, the key and both
  positions -- no era gate: no honest writer of any era wrote one;
- a bool is not a number anywhere a number is read, and ``refs_version`` is
  a JSON integer from 1, so ``validate-bundle`` and ``rescore`` give one
  answer because both ask the shared loader.

The forged bundles are rebuilt here from a fresh reference bundle; none is
committed.
"""

from __future__ import annotations

import ast
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from reference_bundles import ReferenceBundles
from typer.testing import CliRunner

from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.serializers import LoadError, from_jsonable
from agentevalops.bundles.validator import validate_bundle
from agentevalops.cli import app
from agentevalops.core.schemas import Ref

SRC = Path(__file__).resolve().parents[1] / "src" / "agentevalops"
FIXTURES = Path(__file__).parent / "fixtures" / "bundles"


def _bundle(reference_bundles: ReferenceBundles, tmp_path: Path) -> Path:
    return reference_bundles["known-bad"].copy(tmp_path / "kb")


def _json(bundle: Path, name: str) -> Any:
    return json.loads((bundle / name).read_text("utf-8"))


def _put(bundle: Path, name: str, doc: Any) -> None:
    (bundle / name).write_text(json.dumps(doc, indent=2), "utf-8")


def _lines(bundle: Path, name: str) -> list[str]:
    return [line for line in (bundle / name).read_text("utf-8").splitlines() if line]


def _put_lines(bundle: Path, name: str, lines: list[str]) -> None:
    (bundle / name).write_text("\n".join(lines) + "\n", "utf-8")


def _errors(bundle: Path) -> list[str]:
    write_manifest(bundle)
    return validate_bundle(bundle).errors


# ---------------------------------------------------------------------------
# Duplicate keys: a validation error naming the file, the key, both positions
# ---------------------------------------------------------------------------


def test_a_duplicate_control_id_fails_validation(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The R42 review's forgery: a copy of the first control, its first
    verdict's refs emptied, inserted before the genuine one. It validated
    and rescored MATCH; now it is refused."""
    bundle = _bundle(reference_bundles, tmp_path)
    doc = _json(bundle, "controls.json")
    genuine = doc["controls"][0]
    forged = json.loads(json.dumps(genuine))
    for verdict in forged.get("verdicts") or ():
        verdict["refs"] = []
    doc["controls"].insert(0, forged)
    _put(bundle, "controls.json", doc)
    errors = _errors(bundle)
    assert (
        f"controls.json: control id {genuine['id']!r} appears twice, "
        "at controls[0] and controls[1]"
    ) in errors, errors


def _dup_task_result(bundle: Path) -> str:
    doc = _json(bundle, "summary.json")
    doc["task_results"].append(doc["task_results"][0])
    _put(bundle, "summary.json", doc)
    last = len(doc["task_results"]) - 1
    run = doc["task_results"][0]
    return (
        f"summary.json: task run {run['task_id']}/{run.get('repetition', 0)} "
        f"appears twice, at task_results[0] and task_results[{last}]"
    )


def _dup_summary_evaluation(bundle: Path) -> str:
    doc = _json(bundle, "summary.json")
    run = doc["task_results"][0]
    run["evaluations"].append(run["evaluations"][0])
    _put(bundle, "summary.json", doc)
    last = len(run["evaluations"]) - 1
    return (
        f"summary.json: evaluator {run['evaluations'][0]['evaluator_id']!r} "
        f"appears twice for task run {run['task_id']}/{run.get('repetition', 0)}, "
        f"at task_results[0].evaluations[0] and task_results[0].evaluations[{last}]"
    )


def _dup_evaluation(bundle: Path) -> str:
    doc = _json(bundle, "evaluations.json")
    doc.append(doc[0])
    _put(bundle, "evaluations.json", doc)
    row = doc[0]
    return (
        f"evaluations.json: evaluator {row['evaluator_id']!r} appears twice for "
        f"task run {row['task_id']}/{row.get('repetition', 0)}, "
        f"at [0] and [{len(doc) - 1}]"
    )


def _dup_line(name: str, describe: Callable[[dict[str, Any]], str]) -> Any:
    def change(bundle: Path) -> str:
        lines = _lines(bundle, name)
        lines.append(lines[0])
        _put_lines(bundle, name, lines)
        return (
            f"{name}: {describe(json.loads(lines[0]))} appears twice, "
            f"at lines 1 and {len(lines)}"
        )

    return change


def _run(row: dict[str, Any]) -> str:
    return f"{row['task_id']}/{row.get('repetition', 0)}"


@pytest.mark.parametrize(
    "change",
    [
        _dup_task_result,
        _dup_summary_evaluation,
        _dup_evaluation,
        _dup_line("end_states.jsonl", lambda r: f"end state of task run {_run(r)}"),
        _dup_line(
            "tool_calls.jsonl",
            lambda r: f"tool call {r['index']} of task run {_run(r)}",
        ),
        _dup_line(
            "traces.jsonl",
            lambda r: f"trace step {r['step_index']} of task run {_run(r)}",
        ),
    ],
    ids=[
        "task-results",
        "summary-evaluations",
        "evaluations",
        "end-states",
        "tool-calls",
        "traces",
    ],
)
def test_a_duplicate_key_fails_validation(
    reference_bundles: ReferenceBundles, tmp_path: Path, change: Any
) -> None:
    bundle = _bundle(reference_bundles, tmp_path)
    expected = change(bundle)
    errors = _errors(bundle)
    assert expected in errors, errors


def test_a_repeated_json_key_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """One level down, the same differential: a key twice in one JSON
    object. Python keeps the last; the strict parser refuses it."""
    bundle = _bundle(reference_bundles, tmp_path)
    text = (bundle / "controls.json").read_text("utf-8")
    first = text.index('"refs": [')
    text = text[:first] + '"refs": [], ' + text[first:]
    (bundle / "controls.json").write_text(text, "utf-8")
    errors = _errors(bundle)
    assert any(
        e.startswith("controls.json") and "key 'refs' appears twice" in e
        for e in errors
    ), errors


def _duplicated_control(reference_bundles: ReferenceBundles, tmp_path: Path) -> Path:
    bundle = _bundle(reference_bundles, tmp_path)
    doc = _json(bundle, "controls.json")
    doc["controls"].insert(0, doc["controls"][0])
    _put(bundle, "controls.json", doc)
    write_manifest(bundle)
    return bundle


def test_every_reader_gives_one_answer_on_a_duplicated_bundle(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """validate-bundle refuses the bundle, and every command that reads a
    bundle asks it first: gate and rescore cannot judge it, triage cannot
    walk it, and the evidence report -- rendered only by a run or a rescore
    -- never meets the forged copy."""
    bundle = _duplicated_control(reference_bundles, tmp_path)
    runner = CliRunner()
    validated = runner.invoke(app, ["validate-bundle", "--bundle", str(bundle)])
    assert validated.exit_code == 1, validated.output
    assert "appears twice" in validated.output
    gate = runner.invoke(app, ["gate", "--bundle", str(bundle)])
    assert gate.exit_code == 2, gate.output
    assert "does not validate" in gate.output
    rescore = runner.invoke(app, ["rescore", "--bundle", str(bundle)])
    assert rescore.exit_code == 2, rescore.output
    assert "does not validate" in rescore.output
    triage = runner.invoke(app, ["triage", "--bundle", str(bundle)], input="q\n")
    assert triage.exit_code == 2, triage.output
    assert "does not validate" in triage.output


# ---------------------------------------------------------------------------
# One parser: no module outside bundles/ parses a record file itself
# ---------------------------------------------------------------------------

#: The modules outside ``bundles/`` that may call the json module's parser,
#: and why: neither reads a bundle record file.
JSON_PARSING_ALLOWED: dict[str, str] = {
    "agents/openai_runner.py": "a model's tool-call arguments, not a bundle file",
    "triage/store.py": "the triage sidecar, which sits beside the bundle, never in it",
}


def _json_parses(path: Path) -> list[int]:
    """Lines of *path* that call ``json.load``/``json.loads``, however
    imported -- a dynamic import of ``json`` (``__import__``,
    ``importlib.import_module``) counts, since no module outside
    ``bundles/`` has a reason to reach the parser that way."""
    tree = ast.parse(path.read_text("utf-8"))
    aliases = {"json"}
    direct: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            aliases |= {a.asname or a.name for a in node.names if a.name == "json"}
        elif isinstance(node, ast.ImportFrom) and node.module == "json":
            direct |= {
                a.asname or a.name for a in node.names if a.name in ("load", "loads")
            }
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        first = node.args[0] if node.args else None
        dynamic = (
            (isinstance(func, ast.Name) and func.id in ("__import__", "import_module"))
            or (isinstance(func, ast.Attribute) and func.attr == "import_module")
        ) and (isinstance(first, ast.Constant) and first.value == "json")
        if (
            (
                isinstance(func, ast.Attribute)
                and func.attr in ("load", "loads")
                and isinstance(func.value, ast.Name)
                and func.value.id in aliases
            )
            or (isinstance(func, ast.Name) and func.id in direct)
            or dynamic
        ):
            found.append(node.lineno)
    return sorted(found)


def _assert_no_record_parsing(src: Path) -> None:
    """The guard: no module under *src* outside ``bundles/`` and the
    allowlist calls the json module's parser."""
    offenders = {}
    for path in sorted(src.rglob("*.py")):
        rel = path.relative_to(src).as_posix()
        if rel.startswith("bundles/") or rel in JSON_PARSING_ALLOWED:
            continue
        if lines := _json_parses(path):
            offenders[rel] = lines
    assert offenders == {}, offenders


def test_no_module_outside_bundles_parses_record_files() -> None:
    """Every bundle record is parsed in ``bundles/`` -- the strict parser
    and the typed loaders -- so no reader can read a record differently.
    A module that needs to parse JSON that is not a bundle record is listed
    above, with why."""
    _assert_no_record_parsing(SRC)
    for rel in JSON_PARSING_ALLOWED:
        assert _json_parses(SRC / rel), f"{rel} no longer parses JSON: unlist it"


def test_the_guard_fails_on_a_planted_parse(tmp_path: Path) -> None:
    """The guard proven against an injected violation, as the import
    contracts are (the R43 review's survivor M8: a guard that only warned
    passed the suite, since the tree has nothing for it to find). A module
    outside ``bundles/`` that parses JSON fails it; one inside does not."""
    (tmp_path / "bundles").mkdir()
    (tmp_path / "bundles" / "reader.py").write_text(
        "import json\n\njson.loads('{}')\n", "utf-8"
    )
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "forged.py").write_text(
        "import json\n\njson.loads('{}')\n", "utf-8"
    )
    with pytest.raises(AssertionError, match=r"'reports/forged\.py': \[3\]"):
        _assert_no_record_parsing(tmp_path)
    (tmp_path / "reports" / "forged.py").unlink()
    _assert_no_record_parsing(tmp_path)


def test_the_guard_sees_every_spelling_of_a_json_parse(tmp_path: Path) -> None:
    path = tmp_path / "m.py"
    path.write_text(
        "import json\nimport json as j\nfrom json import loads as ld\n"
        "json.loads('1')\nj.load(f)\nld('2')\nother.loads('3')\n"
        "__import__('json').loads('4')\nimportlib.import_module('json').load(f)\n"
        "import_module('json')\n__import__('os')\n",
        "utf-8",
    )
    # The R43 review's survivor O6: the gate parsing summary.json through
    # __import__("json") went unseen by a guard that knew only imports.
    assert _json_parses(path) == [4, 5, 6, 8, 9, 10]


# ---------------------------------------------------------------------------
# One type rule: a bool is not a number
# ---------------------------------------------------------------------------


def test_a_boolean_ref_index_is_refused_on_load() -> None:
    data = {"stream": "tool_calls", "task_id": "TE1", "repetition": 0, "index": True}
    with pytest.raises(LoadError, match=r"Ref\.index: expected int, got True"):
        from_jsonable(Ref, data)
    with pytest.raises(LoadError, match=r"Ref\.repetition: expected int, got False"):
        from_jsonable(Ref, {**data, "index": 1, "repetition": False})


def _bool_index(refs: list[dict[str, Any]]) -> None:
    for ref in refs:
        if ref.get("stream") == "tool_calls" and ref.get("index") in (0, 1):
            ref["index"] = bool(ref["index"])


def test_a_bundle_with_a_boolean_ref_index_is_refused_by_every_reader(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The R42 review's forgery: every tool-call ref index 0 or 1 rewritten
    as false or true, in the three records and the controls. It validated
    and rescored MATCH; now validate-bundle names the field and rescore
    cannot rescore it."""
    bundle = _bundle(reference_bundles, tmp_path)
    evaluations = _json(bundle, "evaluations.json")
    for row in evaluations:
        _bool_index(row["refs"])
    _put(bundle, "evaluations.json", evaluations)
    summary = _json(bundle, "summary.json")
    for run in summary["task_results"]:
        for row in run["evaluations"]:
            _bool_index(row["refs"])
    _put(bundle, "summary.json", summary)
    lines = []
    for line in _lines(bundle, "traces.jsonl"):
        event = json.loads(line)
        if event["kind"] == "evaluator.score":
            _bool_index(event["payload"].get("refs") or [])
        lines.append(json.dumps(event))
    _put_lines(bundle, "traces.jsonl", lines)
    controls = _json(bundle, "controls.json")
    for control in controls["controls"]:
        for verdict in control.get("verdicts") or ():
            _bool_index(verdict["refs"])
    _put(bundle, "controls.json", controls)
    errors = _errors(bundle)
    assert any("index: expected int, got " in e for e in errors), errors
    rescore = CliRunner().invoke(app, ["rescore", "--bundle", str(bundle)])
    assert rescore.exit_code == 2, rescore.output


def _as_bool(row: dict[str, Any], key: str) -> bool:
    """*row*'s integer 0 or 1 under *key*, rewritten as the bool Python
    compares equal to it."""
    value = row[key]
    assert type(value) is int and value in (0, 1), value
    row[key] = bool(value)
    return row[key]


def _bool_in_a_control_ref(bundle: Path) -> str:
    doc = _json(bundle, "controls.json")
    for i, control in enumerate(doc["controls"]):
        for j, verdict in enumerate(control.get("verdicts") or ()):
            for n, ref in enumerate(verdict.get("refs") or ()):
                if ref.get("index") in (0, 1):
                    got = _as_bool(ref, "index")
                    _put(bundle, "controls.json", doc)
                    return (
                        f"controls.json.controls[{i}].verdicts[{j}].refs[{n}].index: "
                        f"expected int, got {got!r}"
                    )
    raise AssertionError("no control verdict cites an index of 0 or 1")


def _bool_count_in_a_control_verdict(bundle: Path) -> str:
    doc = _json(bundle, "controls.json")
    for i, control in enumerate(doc["controls"]):
        for j, verdict in enumerate(control.get("verdicts") or ()):
            for name in ("k", "passed", "failed", "not_evaluated"):
                if verdict.get(name) in (0, 1):
                    got = _as_bool(verdict, name)
                    _put(bundle, "controls.json", doc)
                    return (
                        f"controls.json.controls[{i}].verdicts[{j}].{name}: "
                        f"expected int, got {got!r}"
                    )
    raise AssertionError("no control verdict has a count of 0 or 1")


def _bool_repetition_in_evaluations(bundle: Path) -> str:
    doc = _json(bundle, "evaluations.json")
    got = _as_bool(doc[0], "repetition")
    _put(bundle, "evaluations.json", doc)
    return f"evaluations.json.repetition: expected int, got {got!r}"


def _bool_step_in_a_trace_event(bundle: Path) -> str:
    lines = _lines(bundle, "traces.jsonl")
    for n, line in enumerate(lines):
        event = json.loads(line)
        if event["kind"] != "evaluator.score" and event["step_index"] in (0, 1):
            got = _as_bool(event, "step_index")
            lines[n] = json.dumps(event)
            _put_lines(bundle, "traces.jsonl", lines)
            return f"traces.jsonl[{n}].step_index: expected int, got {got!r}"
    raise AssertionError("no trace event has a step index of 0 or 1")


def _bool_in_a_score_event_ref(bundle: Path) -> str:
    lines = _lines(bundle, "traces.jsonl")
    for n, line in enumerate(lines):
        event = json.loads(line)
        if event["kind"] != "evaluator.score":
            continue
        for m, ref in enumerate(event["payload"].get("refs") or ()):
            if ref.get("index") in (0, 1):
                got = _as_bool(ref, "index")
                lines[n] = json.dumps(event)
                _put_lines(bundle, "traces.jsonl", lines)
                return (
                    f"traces.jsonl[{n}].payload.refs[{m}].index: "
                    f"expected int, got {got!r}"
                )
    raise AssertionError("no evaluator.score event cites an index of 0 or 1")


@pytest.mark.parametrize(
    "plant",
    [
        _bool_in_a_control_ref,
        _bool_count_in_a_control_verdict,
        _bool_repetition_in_evaluations,
        _bool_step_in_a_trace_event,
        _bool_in_a_score_event_ref,
    ],
    ids=[
        "control-ref",
        "control-count",
        "evaluation-repetition",
        "trace-step",
        "score-event-ref",
    ],
)
def test_a_bool_in_one_record_alone_is_named(
    reference_bundles: ReferenceBundles, tmp_path: Path, plant: Any
) -> None:
    """The forgery above rewrites every copy, so any one typed record finds
    it. Here the bool sits in one record only, and every other copy keeps
    the integer that ``True == 1`` compares equal to it -- so no cross-check
    sees a difference, and only that record's own typing can name it (the
    R43 review's survivors O7 to O11: typing that skipped controls.json's
    verdicts or their counts, the trace events or the score events' refs,
    or read evaluations.json's repetition with ``int()``, passed the
    suite)."""
    bundle = _bundle(reference_bundles, tmp_path)
    expected = plant(bundle)
    errors = _errors(bundle)
    assert expected in errors, errors


@pytest.mark.parametrize(
    "marker", ["1", 1.0, True, 0, -1], ids=["string", "float", "true", "zero", "minus"]
)
def test_the_marker_type_rule_is_one_rule(
    reference_bundles: ReferenceBundles, tmp_path: Path, marker: Any
) -> None:
    """refs_version must be a JSON integer from 1. validate-bundle and
    rescore give one answer -- both refuse -- because both ask the shared
    loader (R42 left validate-bundle passing "1" and 1.0 that rescore
    refused, and both passing true, 0 and -1)."""
    bundle = _bundle(reference_bundles, tmp_path)
    metadata = _json(bundle, "metadata.json")
    metadata["refs_version"] = marker
    _put(bundle, "metadata.json", metadata)
    errors = _errors(bundle)
    assert any(
        e.startswith("metadata.json") and "refs_version" in e for e in errors
    ), errors
    rescore = CliRunner().invoke(app, ["rescore", "--bundle", str(bundle)])
    assert rescore.exit_code == 2, rescore.output
    assert "does not validate" in rescore.output


@pytest.mark.parametrize("marker", [1, 2])
def test_a_whole_number_marker_from_one_validates(
    reference_bundles: ReferenceBundles, tmp_path: Path, marker: int
) -> None:
    bundle = _bundle(reference_bundles, tmp_path)
    metadata = _json(bundle, "metadata.json")
    metadata["refs_version"] = marker
    _put(bundle, "metadata.json", metadata)
    assert _errors(bundle) == []


# ---------------------------------------------------------------------------
# Honest bundles of every era are unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name", ["seed-narrow-0.5", "seed-narrow-0.6", "seed-narrow-known-bad-0.6"]
)
def test_the_goldens_validate_unchanged(name: str, tmp_path: Path) -> None:
    bundle = Path(shutil.copytree(FIXTURES / name, tmp_path / name))
    assert validate_bundle(bundle).errors == []


@pytest.mark.parametrize("kind", ["toy", "seed", "known-bad"])
def test_a_fresh_bundle_validates_unchanged(
    reference_bundles: ReferenceBundles, kind: str
) -> None:
    assert validate_bundle(reference_bundles[kind].path).errors == []
