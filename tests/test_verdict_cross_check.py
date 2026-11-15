"""A task run's verdict is held to its records (ROADMAP R43, slice 2;
finding 9 of the R42 review).

``summary.json`` records each task run's verdict beside its evaluators'
results, and again in its counts and pass^k. Before R43 nothing held the
verdict to the results: flipped in ``summary.json`` alone and re-sealed, a
bundle validated and rescored ``MATCH``, and triage's disagreement table
read the flipped verdict. Now ``validate-bundle`` remakes each verdict from
the run's results with the orchestrator's own rule (``verdict``, imported,
never copied), and the counts and pass^k from the verdicts with its own
``tally`` and ``aggregate`` -- a not-evaluated run's cause included. From
format 0.5, when a task run first carried one result per evaluator
(ADR-0006 D13).
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from bundle_inputs import categories_of, follow_rows
from reference_bundles import ReferenceBundles
from typer.testing import CliRunner

from agentevalops.bundles.constants import MANIFEST_FILENAME
from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.validator import validate_bundle
from agentevalops.cli import app

LEGACY_0_5 = Path(__file__).parent / "fixtures" / "bundles" / "seed-narrow-0.5"


def _summary(bundle: Path) -> dict[str, Any]:
    return json.loads((bundle / "summary.json").read_text("utf-8"))


def _edit(bundle: Path, change: Callable[[dict[str, Any]], None]) -> list[str]:
    doc = _summary(bundle)
    change(doc)
    (bundle / "summary.json").write_text(json.dumps(doc, indent=2), "utf-8")
    write_manifest(bundle)
    return validate_bundle(bundle).errors


def _run(doc: dict[str, Any], task: str) -> dict[str, Any]:
    return next(r for r in doc["task_results"] if r["task_id"] == task)


def _flip(doc: dict[str, Any]) -> None:
    """The R42 conformance review's forgery: TE3's verdict passed, scored
    1.0, citing nothing -- its evaluators' results left as they were."""
    verdict = _run(doc, "TE3")["evaluation"]
    verdict.update(passed=True, score=1.0, refs=[], citations=[])


DOES_NOT_FOLLOW = (
    "summary.json: task run TE3/0's verdict does not follow from its "
    "evaluators' results"
)


def test_a_flipped_summary_verdict_fails_validation(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Fail-first: this forgery validated and rescored MATCH before R43."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "kb")
    errors = _edit(bundle, _flip)
    assert any(e.startswith(DOES_NOT_FOLLOW) for e in errors), errors
    runner = CliRunner()
    rescore = runner.invoke(app, ["rescore", "--bundle", str(bundle)])
    assert rescore.exit_code == 2, rescore.output
    # Triage's disagreement table reads this verdict: triage refuses too.
    triage = runner.invoke(app, ["triage", "--bundle", str(bundle)], input="q\n")
    assert triage.exit_code == 2, triage.output
    assert "does not validate" in triage.output


def test_the_rule_holds_from_format_0_5(tmp_path: Path) -> None:
    """The cross-check starts where a task run first carried one result per
    evaluator: format 0.5, not 0.6. A 0.5 bundle with TE1's verdict flipped
    to failed -- its three passing results left as they were -- is named
    too (the R43 review's survivor O4b: the rule started at 0.6 and the
    suite passed, since no 0.5 bundle was forged)."""
    bundle = Path(shutil.copytree(LEGACY_0_5, tmp_path / "legacy"))
    doc = _summary(bundle)
    _run(doc, "TE1")["evaluation"].update(passed=False, score=0.0)
    (bundle / "summary.json").write_text(json.dumps(doc, indent=2), "utf-8")
    # Re-sealed as 0.5: write_manifest would declare the current format.
    manifest = json.loads((bundle / MANIFEST_FILENAME).read_text("utf-8"))
    manifest["files"]["summary.json"] = {
        "size_bytes": (bundle / "summary.json").stat().st_size,
        "sha256": hashlib.sha256((bundle / "summary.json").read_bytes()).hexdigest(),
    }
    (bundle / MANIFEST_FILENAME).write_text(json.dumps(manifest), "utf-8")
    result = validate_bundle(bundle)
    assert result.bundle_format_version == "0.5"
    assert any(
        e.startswith(
            "summary.json: task run TE1/0's verdict does not follow from its "
            "evaluators' results"
        )
        for e in result.errors
    ), result.errors


def test_the_error_names_the_fields_that_differ(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "kb")
    errors = _edit(bundle, _flip)
    line = next(e for e in errors if e.startswith(DOES_NOT_FOLLOW))
    assert "passed recorded true, follows false" in line, line
    assert "score recorded 1.0, follows 0.0" in line, line


def test_a_flipped_verdict_with_its_counts_still_fails(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The counts, pass^k and the roll-ups flipped with the verdict,
    consistently: the verdict still does not follow from the results, which
    C1 holds to evaluations.json and the trace."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "kb")

    def flip_all(doc: dict[str, Any]) -> None:
        _flip(doc)
        # Every copy re-tallied from the flipped verdict, by the
        # orchestrator's own rules: only the verdict's own rows disagree.
        follow_rows(doc, categories_of(bundle), verdicts=False)

    errors = _edit(bundle, flip_all)
    assert any(e.startswith(DOES_NOT_FOLLOW) for e in errors), errors
    assert not any("does not follow from the task runs' verdicts" in e for e in errors)


def _passed_count(doc: dict[str, Any]) -> None:
    doc["passed_tasks"] += 1
    doc["failed_tasks"] -= 1


def _pass_k_entry(doc: dict[str, Any]) -> None:
    entry = next(p for p in doc["pass_k"] if p["task_id"] == "TE3")
    entry.update(passed=entry["passed"] + 1, failed=entry["failed"] - 1, pass_k=True)


@pytest.mark.parametrize(
    ("change", "named"),
    [
        (_passed_count, "passed_tasks recorded 1, follows 0"),
        (_pass_k_entry, "pass_k of TE3 recorded "),
    ],
    ids=["passed-count", "pass-k"],
)
def test_counts_that_do_not_follow_from_the_verdicts_fail_validation(
    reference_bundles: ReferenceBundles, tmp_path: Path, change: Any, named: str
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "kb")
    errors = _edit(bundle, change)
    assert any(
        e.startswith("summary.json: ") and named in e for e in errors
    ), errors


# ---------------------------------------------------------------------------
# A not-evaluated run: its cause, in every copy
# ---------------------------------------------------------------------------


def _not_evaluated(doc: dict[str, Any]) -> dict[str, Any]:
    return next(r for r in doc["task_results"] if not r["evaluation"]["evaluated"])


def test_a_forged_not_evaluated_cause_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The carried run's verdict names another cause than its evaluators'
    results do."""
    bundle = reference_bundles["carried-infra"].copy(tmp_path / "ci")
    run = _not_evaluated(_summary(bundle))
    assert run["evaluation"]["not_evaluated_cause"] == "infrastructure"

    def recause(doc: dict[str, Any]) -> None:
        _not_evaluated(doc)["evaluation"]["not_evaluated_cause"] = "configuration"

    errors = _edit(bundle, recause)
    head = (
        f"summary.json: task run {run['task_id']}/{run.get('repetition', 0)}'s "
        "verdict does not follow"
    )
    assert any(
        e.startswith(head) and "not_evaluated_cause recorded" in e for e in errors
    ), errors


def test_a_cause_forged_in_every_summary_copy_is_still_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The verdict, the by-cause count and the scenario's pass^k all say
    "configuration"; the evaluators' results still say "infrastructure"."""
    bundle = reference_bundles["carried-infra"].copy(tmp_path / "ci")

    def recause(doc: dict[str, Any]) -> None:
        run = _not_evaluated(doc)
        run["evaluation"]["not_evaluated_cause"] = "configuration"
        doc["not_evaluated_by_cause"] = {"configuration": 1}
        entry = next(p for p in doc["pass_k"] if p["task_id"] == run["task_id"])
        entry["not_evaluated_cause"] = "configuration"

    errors = _edit(bundle, recause)
    assert any("verdict does not follow" in e for e in errors), errors


def test_a_cause_count_that_does_not_follow_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["carried-infra"].copy(tmp_path / "ci")

    def recount(doc: dict[str, Any]) -> None:
        doc["not_evaluated_by_cause"] = {"configuration": 1}

    errors = _edit(bundle, recount)
    assert any(
        e.startswith("summary.json: not_evaluated_by_cause recorded ") for e in errors
    ), errors


@pytest.mark.parametrize(
    "kind", ["toy", "seed", "known-bad", "carried-infra", "carried-preflight"]
)
def test_every_honest_reference_bundle_still_validates(
    reference_bundles: ReferenceBundles, kind: str
) -> None:
    assert validate_bundle(reference_bundles[kind].path).errors == []


def test_forged_category_roll_ups_fail_validation_so_the_gate_cannot_pass(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The gate reads pass^k by category. Every roll-up of the known-bad
    bundle forged to all-passed, nothing else touched: before R43 it
    validated and the gate said PASS on a run that failed every scenario.
    The roll-ups are remade from the per-scenario pass^k and controls.json's
    categories with the orchestrator's own ``aggregate``."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "kb")

    def all_pass(doc: dict[str, Any]) -> None:
        for roll_up in doc["pass_k_by_category"]:
            roll_up.update(
                passed=roll_up["scenarios"], failed=0, pass_k_rate=1.0
            )

    errors = _edit(bundle, all_pass)
    assert any(
        e.startswith("summary.json: pass_k_by_category of task_execution recorded ")
        for e in errors
    ), errors
    gate = CliRunner().invoke(app, ["gate", "--bundle", str(bundle)])
    assert gate.exit_code == 2, gate.output
    assert "GATE: PASS" not in gate.output
