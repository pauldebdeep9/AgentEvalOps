"""Minimal evidence inputs for tests that call ``BundleWriter.write()``
directly (docs/adr/0007 decision 7, as amended 2026-11-02).

The writer requires its evidence argument: a default would quietly mark
every control "not in pack". Tests that are not about coverage pass these
minimal inputs instead -- the shipped catalogue, and a descriptor for each
of the summary's task ids with no control ids. Which tasks were selected
is the plan's to say: with no plan the writer registers the undeclared
plan, and with a declared one its selection.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from agentevalops.bundles.constants import (
    MANIFEST_FILENAME,
    required_files_for_version,
)
from agentevalops.catalogue import load_catalogue
from agentevalops.core.schemas import (
    EndStateRecord,
    RunSummary,
    TraceEvent,
    TraceEventKind,
)
from agentevalops.plans import EvidenceInputs

CATALOGUE = load_catalogue()


def minimal_evidence(summary: RunSummary | None = None) -> EvidenceInputs:
    """The shipped catalogue and a bare descriptor per task the summary
    ran; none for a summary with no tasks."""
    task_ids = (
        dict.fromkeys(str(r.task_id) for r in summary.task_results)
        if summary is not None
        else {}
    )
    return EvidenceInputs(
        catalogue=CATALOGUE,
        scenarios={
            task_id: {
                "category": None,
                "outcome_group": None,
                "variant": {},
                "control_ids": [],
            }
            for task_id in task_ids
        },
    )


def reregister(bundle: Path) -> str:
    """Register *bundle*'s present ``config.json`` in its plan, and the plan
    wherever the bundle records its hash (R47): for a test that edits the
    config of a newly written bundle and is not about that. Returns the
    plan's new hash. The manifest is the caller's to seal again."""
    plan_path = bundle / "test_plan.json"
    before = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    plan = json.loads(plan_path.read_text("utf-8"))
    config = (bundle / "config.json").read_bytes()
    plan["config_sha256"] = hashlib.sha256(config).hexdigest()
    plan_path.write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    after = hashlib.sha256(plan_path.read_bytes()).hexdigest()
    for name in ("metadata.json", "controls.json", "replay_command.txt"):
        path = bundle / name
        text = path.read_text("utf-8")
        assert before in text, name
        path.write_text(text.replace(before, after), encoding="utf-8")
    return after


def as_an_older_writer(bundle: Path, version: str) -> None:
    """Take from a newly written *bundle* the files format *version* did not
    have, and the plan's registration with every line that names it (R50: a
    registered plan of version "3" is only in a 0.6 bundle). Fields added to
    the files that stay are kept: validation reads them as extras. The
    manifest's entries follow; the format it declares is the caller's."""
    manifest_path = bundle / MANIFEST_FILENAME
    manifest = json.loads(manifest_path.read_text("utf-8"))
    meta = json.loads((bundle / "metadata.json").read_text("utf-8"))
    registered = meta.pop("test_plan_sha256")
    (bundle / "metadata.json").write_text(json.dumps(meta, indent=2), "utf-8")
    command = bundle / "replay_command.txt"
    if command.exists():
        lines = command.read_text("utf-8").split("\n")
        command.write_text("\n".join(x for x in lines if registered not in x), "utf-8")
    keep = {*required_files_for_version(version), MANIFEST_FILENAME}
    for path in list(bundle.iterdir()):
        if path.name not in keep:
            path.unlink()
            manifest["files"].pop(path.name, None)
    for name in ("metadata.json", "replay_command.txt"):
        if name in manifest["files"] and (bundle / name).exists():
            data = (bundle / name).read_bytes()
            manifest["files"][name] = {
                "size_bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
    manifest_path.write_text(json.dumps(manifest, indent=2), "utf-8")


def end_states_for(summary: RunSummary) -> list[EndStateRecord]:
    """An empty end state per task run, as the orchestrator takes one before
    any evaluator runs (docs/adr/0006 D7): validate-bundle refuses an
    evaluated run without it (docs/adr/0008 R6)."""
    return [
        EndStateRecord(r.task_id, r.repetition, {}) for r in summary.task_results
    ]


def with_score_events(
    summary: RunSummary, events: list[TraceEvent]
) -> list[TraceEvent]:
    """A hand-built trace as the orchestrator would leave it from format 0.6
    (docs/adr/0007 D3): one ``evaluator.score`` event per evaluation result
    of each task run, after that run's own events, counted in its
    ``event_count`` and in the summary's ``trace_event_count``."""
    out = list(events)
    for result in summary.task_results:
        evaluations = result.evaluations or [result.evaluation]
        own = [
            e.step_index
            for e in out
            if e.task_id in (None, result.task_id) and e.repetition == result.repetition
        ]
        step = max(own, default=-1) + 1
        for offset, evaluation in enumerate(evaluations):
            out.append(
                TraceEvent(
                    run_id=summary.run_id,
                    step_index=step + offset,
                    kind=TraceEventKind.EVALUATOR_SCORE,
                    payload={
                        "evaluator_id": evaluation.evaluator_id,
                        "evaluator_kind": evaluation.evaluator_kind,
                        "applicable": evaluation.applicable,
                        "evaluated": evaluation.evaluated,
                        "passed": evaluation.passed,
                        "score": evaluation.score,
                        "not_evaluated_cause": evaluation.not_evaluated_cause,
                        "refs": list(evaluation.refs),
                    },
                    task_id=result.task_id,
                    repetition=result.repetition,
                )
            )
        result.event_count += len(evaluations)
    summary.trace_event_count = len(out)
    return out


def runner_fields(
    runner_id: str | None = "mock", mock_trajectory: str | None = None
) -> dict[str, str | None]:
    """The writer's two required runner fields (R28 follow-up, 2026-11-02),
    for a test that is not about them: a hand-built bundle stands in for
    a mock run that played no script."""
    return {"runner_id": runner_id, "mock_trajectory": mock_trajectory}


def categories_of(bundle: Path) -> dict[str, str]:
    """Each scenario's category as the bundle's controls.json records it."""
    controls = json.loads((bundle / "controls.json").read_text("utf-8"))
    return {
        task: entry["category"]
        for task, entry in controls["scenarios"].items()
        if isinstance(entry.get("category"), str)
    }


def follow_rows(
    summary: dict[str, Any],
    categories: dict[str, str] | None = None,
    *,
    verdicts: bool = True,
) -> None:
    """Remake *summary*'s copies of its task runs' verdicts, in place, with
    the orchestrator's own rules: each run's verdict from its evaluators'
    results (``verdict``; kept as recorded when *verdicts* is False), then
    the counts, causes and pass^k (``tally``, ``aggregate``), and with
    *categories* the roll-ups by category, each keeping its recorded
    interval. What a careful forger must do since R43 holds the copies to
    the rows."""
    from dataclasses import replace

    from agentevalops.bundles.serializers import from_jsonable, to_jsonable
    from agentevalops.core.schemas import RunSummary
    from agentevalops.orchestration.verdicts import aggregate, tally, verdict

    typed = from_jsonable(RunSummary, summary)
    if verdicts:
        for doc, run in zip(summary["task_results"], typed.task_results, strict=True):
            if run.evaluations:
                doc["evaluation"] = to_jsonable(verdict(run.evaluations))
        typed = from_jsonable(RunSummary, summary)
    remade = replace(
        typed,
        task_results=[],
        passed_tasks=0,
        failed_tasks=0,
        not_evaluated_tasks=0,
        not_evaluated_by_cause={},
        pass_k=[],
        pass_k_by_category=[],
    )
    for run in typed.task_results:
        tally(remade, run)
    aggregate(remade, categories or {}, typed.trace_event_count, 0, None)
    for name in (
        "passed_tasks",
        "failed_tasks",
        "not_evaluated_tasks",
        "not_evaluated_by_cause",
        "pass_k",
    ):
        summary[name] = to_jsonable(getattr(remade, name))
    if categories is not None:
        intervals = {r.category: r.interval for r in typed.pass_k_by_category}
        summary["pass_k_by_category"] = to_jsonable(
            [
                replace(r, interval=intervals.get(r.category))
                for r in remade.pass_k_by_category
            ]
        )
