"""CLI entry point for AgentEvalOps."""

from __future__ import annotations

import contextlib
import io
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Any, Literal, NoReturn

import typer

if TYPE_CHECKING:
    from agentevalops.bundles.validator import BundleValidationResult
    from agentevalops.config.loader import LoadedRunConfig
    from agentevalops.core.schemas import CategoryPassK, RunSummary, TraceEvent

from agentevalops import __version__

app = typer.Typer(
    name="agentevalops",
    help="AgentEvalOps — local-first agent evaluation platform.",
    no_args_is_help=True,
)

#: What printing raises when the stream cannot take the text: a pipe whose
#: reader has gone, a closed file, a character the terminal's encoding lacks.
_PRINT_FAILURES = (OSError, ValueError)


def _sha256_given(value: str | None) -> str | None:
    """A sha256 as an option takes it: 64 hex characters, in either case."""
    if value is None:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{64}", value) is None:
        raise typer.BadParameter("a sha256 is 64 hex characters")
    return value.lower()


#: R47: the plan checked from outside the bundle.
PlanSha256 = Annotated[
    str | None,
    typer.Option(
        "--plan-sha256",
        callback=_sha256_given,
        help="The whole sha256 `run` printed when it registered the plan: "
        "refuse a bundle whose test_plan.json is any other plan.",
    ),
]


def _echo(text: str, *, err: bool = False) -> None:
    """Print one line that may hold a bundle's own text or its path (R50),
    escaped, so none of it can add a line, hide one or drive the terminal."""
    from agentevalops.core.text import printable

    typer.echo(printable(text), err=err)


@app.command()
def version() -> None:
    """Print the package version."""
    typer.echo(f"agentevalops {__version__}")


@app.command()
def doctor() -> None:
    """Run a basic environment sanity check."""
    typer.echo(f"Python:        {sys.version}")
    typer.echo(f"agentevalops: {__version__}")
    typer.echo("Status:        OK")


@app.command()
def run(
    config: Path = typer.Option(
        Path("configs/toy_smoke.yaml"),
        "--config",
        "-c",
        help="Path to run config YAML.",
    ),
    output: Path | None = typer.Option(
        None,
        "--output",
        "-o",
        help="Write result bundle to this directory.",
    ),
) -> None:
    """Run an evaluation from a YAML config file."""
    import asyncio
    import copy

    from agentevalops.bundles.constants import (
        REQUIRED_BUNDLE_FILES,
        TEST_PLAN_FILENAME,
    )
    from agentevalops.config.loader import load_run_config
    from agentevalops.core.errors import ConfigurationError, InfrastructureError
    from agentevalops.core.schemas import RunPlan, RunSummary
    from agentevalops.core.text import well_formed
    from agentevalops.orchestration.local import LocalOrchestrator
    from agentevalops.registry import (
        build_benchmark,
        build_evaluators,
        build_policy_checker,
        discover_all,
    )
    from agentevalops.stores.local import LocalTraceStore
    from agentevalops.stores.memory import InMemoryTraceStore

    # docs/adr/0006 D24: plugins first, so a config can name a benchmark or
    # domain pack an installed package provides.
    discover_all()
    try:
        loaded = load_run_config(config)
    except ConfigurationError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=1)

    # R47: what config.json will hold, copied before anything can change it:
    # the plan registers the hash of its rendering, and the bundle's file is
    # rendered from the same copy on every exit path.
    recorded: dict[str, Any] = copy.deepcopy(
        {
            "run_config": loaded.run_config,
            "policy_spec": loaded.policy_spec,
            "config_name": str(config),
            "benchmark_id": loaded.benchmark_id,
            "benchmark_scenario": loaded.benchmark_scenario,
            "benchmark_options": loaded.benchmark_options,
            "runner_id": loaded.runner_id,
            "mock_trajectory": (
                loaded.mock_trajectory if loaded.runner_id == "mock" else None
            ),
            "evaluators": loaded.evaluators,
        }
    )

    # docs/adr/0006 D25: the benchmark validates its own options -- built by
    # the same function rescore rebuilds it with (registry.build_benchmark).
    try:
        benchmark = build_benchmark(loaded.benchmark_id, loaded.benchmark_options)
    except ConfigurationError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=1)
    # docs/adr/0005 D6 (R27): under a system declaration, the plan is built
    # first -- what the declaration selects, against which thresholds -- and
    # the benchmark runs only the selected scenarios. A declaration that
    # contradicts the pack, or selects nothing, stops the run here.
    from agentevalops.plans import (
        benchmark_descriptors,
        benchmark_pack,
        undeclared_plan,
    )

    plan: RunPlan | None = None
    # docs/adr/0007 D5 (decision 5 of 2026-11-02): every scenario of the
    # pack, selected or not, described before the benchmark is narrowed to
    # the plan's selection; a benchmark without a pack is described from
    # its own tasks.
    descriptors = benchmark_descriptors(benchmark)
    pack = benchmark_pack(benchmark)
    if loaded.system is not None:
        from agentevalops.plans import build_plan

        if (
            pack is None
            or not hasattr(benchmark, "scenarios")
            or not hasattr(benchmark, "narrowed")
        ):
            typer.echo(
                f"Configuration error: benchmark '{loaded.benchmark_id}' has no "
                "domain pack to plan against; a system declaration needs the "
                "agentic-baseline benchmark",
                err=True,
            )
            raise typer.Exit(code=1)
        requested = loaded.benchmark_options.get("scenarios")
        try:
            plan = build_plan(
                loaded.system,
                pack,
                benchmark.scenarios(),
                run_config=loaded.run_config,
                config_name=str(config),
                evaluators=loaded.evaluators,
                requested=None if requested is None else [str(s) for s in requested],
                system_path=str(loaded.raw.get("system", "")),
            )
        except ConfigurationError as exc:
            typer.echo(f"Configuration error: {exc}", err=True)
            raise typer.Exit(code=1)
        if not plan.selected:
            reasons = sorted({e.reason for e in plan.excluded})
            typer.echo(
                "Configuration error: the system declaration selects no scenario "
                f"of pack '{pack.pack_id}' ({len(plan.excluded)} excluded: "
                f"{', '.join(reasons)}); nothing to run",
                err=True,
            )
            raise typer.Exit(code=1)
        benchmark = benchmark.narrowed(plan.selected)
    else:
        # docs/adr/0007 D2: a run with no declaration registers a plan that
        # says so, selecting the tasks it will run, and recording the pack
        # they come from when the benchmark has one.
        plan = undeclared_plan(
            loaded.run_config,
            [str(t.task_id) for t in benchmark.list_tasks()],
            config_name=str(config),
            evaluators=loaded.evaluators,
            pack=pack,
        )
    # docs/adr/0006 D13: every evaluator the run configures, in order.
    evaluators = build_evaluators(loaded.evaluators)
    policy_checker = build_policy_checker()

    try:
        runner = _build_runner(loaded, benchmark)
    except ConfigurationError as exc:
        typer.echo(f"Configuration error: {exc}", err=True)
        raise typer.Exit(code=1)

    plan_sha256: str | None = None
    if output is not None:
        existing = [
            f
            for f in (*REQUIRED_BUNDLE_FILES, TEST_PLAN_FILENAME)
            if (output / f).exists()
        ]
        if existing:
            typer.echo(
                f"Output directory '{output}' already contains bundle "
                f"files: {', '.join(existing)}.",
                err=True,
            )
            raise typer.Exit(code=1)
        if plan is not None:
            # docs/adr/0005 D6: the plan is on disk and hashed before the
            # first task runs; a run that cannot register its plan does not
            # start. The hash goes to metadata.json with the bundle.
            from agentevalops.bundles.writer import render_config
            from agentevalops.plans import register_plan

            try:
                plan, plan_sha256 = register_plan(
                    output, plan, render_config(**recorded)
                )
            except OSError as exc:
                typer.echo(
                    f"Cannot write {TEST_PLAN_FILENAME} to '{output}': {exc}. "
                    "The run does not start without its registered plan "
                    "(docs/adr/0005 D6).",
                    err=True,
                )
                raise typer.Exit(code=1)
            # R48: a reader already gone does not stop the run; its bundle
            # is written before the outcome is printed.
            with contextlib.suppress(*_PRINT_FAILURES):
                if plan.declared:
                    typer.echo(
                        f"Test plan registered: {output / TEST_PLAN_FILENAME} "
                        f"(sha256 {plan_sha256}); {len(plan.selected)} of "
                        f"{len(plan.selected) + len(plan.excluded)} scenarios "
                        "selected"
                    )
                else:
                    typer.echo(
                        f"Test plan registered: {output / TEST_PLAN_FILENAME} "
                        f"(sha256 {plan_sha256}); no system declared, "
                        f"{len(plan.selected)} tasks"
                    )
        # Streams traces to <output>/traces.jsonl as they happen, so a hard
        # kill mid-run still leaves a readable (unsealed) partial trace even
        # if the best-effort write below can't run at all (e.g. SIGKILL).
        store: InMemoryTraceStore | LocalTraceStore = LocalTraceStore(output)
    else:
        store = InMemoryTraceStore()
        if plan.declared:
            typer.echo(
                f"No --output: the test plan is not written ({len(plan.selected)} "
                f"of {len(plan.selected) + len(plan.excluded)} scenarios selected)"
            )

    # ROADMAP R25, R26: the tasks' categories, outcome groups and variants,
    # from the benchmark's task metadata, for the CLI's summary and the
    # report's outcomes section; nothing new in summary.json.
    scenario_info = _task_info(benchmark)

    orchestrator = LocalOrchestrator(
        run_config=loaded.run_config,
        benchmark=benchmark,
        runner=runner,
        trace_store=store,
        evaluator=evaluators,
        policy_checker=policy_checker,
        policy_spec=loaded.policy_spec,
    )

    def _finish(
        summary: RunSummary,
        status: Literal["sealed", "interrupted", "partial"],
        all_events: list[TraceEvent],
        say: Callable[[], None],
    ) -> None:
        """Write the bundle, then *say* the outcome, then where the bundle
        is (R48): a reader that closes the pipe early, or any other failure
        to print, finds the bundle already written. If the write fails, the
        outcome is still said, and the write's failure is what is raised."""
        try:
            _write_bundle(summary, status, all_events)
        except BaseException:
            with contextlib.suppress(*_PRINT_FAILURES):
                say()
            raise
        say()
        if output is not None:
            suffix = "" if status == "sealed" else f" (status: {status})"
            typer.echo(f"Bundle written to: {output.resolve()}{suffix}")

    def _write_bundle(
        summary: RunSummary,
        status: Literal["sealed", "interrupted", "partial"],
        all_events: list[TraceEvent],
    ) -> None:
        """Best-effort bundle write, used on every exit path.

        Before docs/adr/0002 (2026-08-05) only the clean-completion path
        ever reached ``BundleWriter`` -- ``KeyboardInterrupt`` and
        ``InfrastructureError`` both exited without writing anything beyond
        whatever ``LocalTraceStore`` had already flushed to
        ``traces.jsonl`` on its own. ``status`` records *why* this bundle
        isn't necessarily a normal one, so a reader (and, eventually,
        W12c's replay tooling) can tell a finalized-under-failure bundle
        apart from a complete one without guessing from the summary's
        shape alone.
        """
        if output is None:
            return
        from agentevalops.bundles.writer import BundleWriter
        from agentevalops.catalogue import load_catalogue
        from agentevalops.plans import EvidenceInputs

        # overwrite=True: `output` was already validated above to be free of
        # bundle files before the run started; the only file that may exist
        # now is traces.jsonl, written live by LocalTraceStore during the run.
        BundleWriter(output, overwrite=True).write(
            **recorded,
            summary=summary,
            all_events=all_events,
            status=status,
            tool_calls=orchestrator.tool_call_records,
            end_states=orchestrator.end_states,
            scenario_info=scenario_info,
            test_plan_sha256=plan_sha256,
            plan=plan,
            evidence=EvidenceInputs(catalogue=load_catalogue(), scenarios=descriptors),
        )

    def _degraded_summary() -> tuple[RunSummary, list[TraceEvent]]:
        """Best-effort RunSummary for a run that didn't return one.

        Only reached when ``orchestrator.run()`` itself couldn't complete
        normally -- an interrupt, or a failure outside any single task's
        scope (``LocalOrchestrator._run_task`` already catches a runner's
        own ``InfrastructureError``/``ConfigurationError`` per task and
        returns a real, fully-populated summary with the affected tasks
        marked not-evaluated instead of raising -- see docs/adr/0002).
        Counts are honestly left at zero/unknown rather than guessed;
        ``trace_event_count`` is the one thing actually knowable here, from
        whatever the trace store captured before things went wrong.
        """
        events = store.events(loaded.run_config.run_id)
        return (
            RunSummary(
                run_id=loaded.run_config.run_id,
                trace_event_count=len(events),
            ),
            events,
        )

    def _finish_failed(kind: str, exc: Exception) -> None:
        degraded, events = _degraded_summary()
        _finish(
            degraded,
            "partial",
            events,
            lambda: typer.echo(f"{kind}: {well_formed(str(exc))}", err=True),
        )

    try:
        summary: RunSummary = asyncio.run(orchestrator.run())
    except (KeyboardInterrupt, asyncio.CancelledError):
        degraded, events = _degraded_summary()
        _finish(
            degraded,
            "interrupted",
            events,
            lambda: typer.echo("Run interrupted.", err=True),
        )
        raise typer.Exit(code=130)
    except ConfigurationError as exc:
        # Reachable only for a ConfigurationError raised outside a single
        # task's scope (e.g. from the scorer or policy checker) -- a
        # model-backed runner's own missing-credential ConfigurationError is
        # now caught per task by the orchestrator and comes back as a
        # normal summary with the affected task(s) not-evaluated, not a
        # raise reaching here.
        _finish_failed("Configuration error", exc)
        raise typer.Exit(code=1)
    except InfrastructureError as exc:
        # Same reasoning as ConfigurationError above -- a runner's own
        # infrastructure failure no longer reaches here; this remains a
        # defensive backstop for an InfrastructureError raised elsewhere in
        # the orchestration loop.
        _finish_failed("Infrastructure error", exc)
        raise typer.Exit(code=1)
    except Exception as exc:  # noqa: BLE001 - last-resort finalize, see docs/adr/0002
        _finish_failed("Unexpected error", exc)
        raise typer.Exit(code=1)

    _finish(
        summary,
        "sealed",
        store.events(loaded.run_config.run_id),
        lambda: _print_summary(summary, _categories(scenario_info)),
    )


def _build_runner(loaded: LoadedRunConfig, benchmark: Any = None) -> Any:
    """Construct the agent runner selected by the config's ``runner_id``.

    ``"mock"`` (the default) takes the demo/test knobs, and with
    ``mock_trajectory`` set plays back every task's scripted trajectory of
    that kind from *benchmark* (docs/adr/0006 D11). Model-backed runners
    such as ``"langgraph"`` take a ``model`` and read their provider
    credentials from the environment.

    Raises
    ------
    ConfigurationError
        If the selected runner is not registered — e.g. ``langgraph`` before
        its optional dependencies are installed and it registers itself.
        ``UnknownComponentError`` is a ``ConfigurationError`` subclass, so the
        caller's existing config-error handling surfaces a clear message.
    """
    from agentevalops.core.errors import ConfigurationError
    from agentevalops.registry import KIND_RUNNER, default_registry

    runner_cls = default_registry.get(KIND_RUNNER, loaded.runner_id)
    if loaded.runner_id == "mock":
        scripts = None
        if loaded.mock_trajectory is not None:
            if not hasattr(benchmark, "scripted_trajectories"):
                raise ConfigurationError(
                    f"benchmark '{loaded.benchmark_id}' has no scripted "
                    "trajectories to play back; remove mock_trajectory"
                )
            scripts = benchmark.scripted_trajectories(loaded.mock_trajectory)
        return runner_cls(
            should_fail=loaded.mock_fail,
            cost_per_task_usd=loaded.mock_cost_per_task_usd,
            scripts=scripts,
        )
    if loaded.runner_id == "azure-openai":
        return runner_cls(
            model=loaded.model,
            deployment=loaded.deployment,
            api_version=loaded.api_version,
        )
    return runner_cls(model=loaded.model)


def _bundle_run_id(bundle: Path) -> str | None:
    """Return the run_id recorded in a bundle's metadata.json, or None."""
    from agentevalops.bundles.serializers import read_json_file

    try:
        data = read_json_file(bundle / "metadata.json")
    except (OSError, ValueError):
        return None
    run_id = data.get("run_id") if isinstance(data, dict) else None
    return str(run_id) if run_id is not None else None


def _candidate_bundles(runs_dir: Path) -> list[Path]:
    """Return sub-directories of *runs_dir* that look like result bundles."""
    return [
        child
        for child in sorted(runs_dir.iterdir())
        if child.is_dir() and (child / "metadata.json").exists()
    ]


def _resolve_bundle(runs_dir: Path, run_id: str) -> Path | None:
    """Find the bundle for *run_id* under *runs_dir*.

    ``run_id="latest"`` resolves to the most-recently-modified bundle.
    Otherwise a bundle matches when its recorded run_id (or, as a fallback,
    its directory name) equals *run_id*.
    """
    candidates = _candidate_bundles(runs_dir)
    if not candidates:
        return None
    if run_id == "latest":
        return max(candidates, key=lambda p: p.stat().st_mtime)
    for bundle in candidates:
        if _bundle_run_id(bundle) == run_id or bundle.name == run_id:
            return bundle
    return None


@app.command()
def report(
    run_id: str = typer.Option(
        ...,
        "--run-id",
        "-r",
        help="Run ID to report on, or 'latest' for the newest bundle.",
    ),
    runs_dir: Path = typer.Option(
        Path("runs"),
        "--runs-dir",
        help="Directory that holds result bundles.",
    ),
) -> None:
    """Print the markdown report for a previously-saved run bundle."""
    if not runs_dir.is_dir():
        typer.echo(f"Runs directory not found: {runs_dir}", err=True)
        raise typer.Exit(code=1)

    bundle = _resolve_bundle(runs_dir, run_id)
    if bundle is None:
        typer.echo(f"No bundle found for run-id '{run_id}' in {runs_dir}", err=True)
        raise typer.Exit(code=1)

    report_path = bundle / "report.md"
    if not report_path.exists():
        typer.echo(f"Bundle '{bundle}' has no report.md", err=True)
        raise typer.Exit(code=1)

    typer.echo(report_path.read_text(encoding="utf-8"))


@app.command()
def replay(
    bundle: Path = typer.Option(
        ...,
        "--bundle",
        "-b",
        help="Path to a result bundle directory.",
    ),
) -> None:
    """[Deprecated] Alias for validate-bundle -- structural checks only.

    ``replay`` historically meant bundle *verification* (checksums,
    cross-file consistency), never behavioral re-execution -- see
    docs/adr/0003-replay-semantics.md, Q1. ``validate-bundle`` is now the
    single, honestly-named structural entry point; this command delegates
    to the exact same check and produces identical output and exit codes.
    The ``replay`` name is reserved for behavioral replay once it ships;
    using it today for a structural check it doesn't perform is the
    confusion ADR-0003 exists to stop.
    """
    typer.echo(
        "Warning: `agentevalops replay` is deprecated and now an alias "
        "for `validate-bundle` (structural checks only -- no behavioral "
        "re-execution). The `replay` name is reserved for behavioral "
        "replay once it ships; see docs/adr/0003-replay-semantics.md.",
        err=True,
    )
    _run_validate_bundle(bundle)


@app.command("validate-bundle")
def validate_bundle(
    bundle: Path = typer.Option(
        ...,
        "--bundle",
        "-b",
        help="Path to a result bundle directory.",
    ),
    allowed_signers: Annotated[
        Path | None,
        typer.Option(
            "--allowed-signers",
            help="An ssh-keygen allowed-signers file: verify manifest.json.sig "
            "against it; a missing or bad signature fails validation.",
        ),
    ] = None,
    plan_sha256: PlanSha256 = None,
) -> None:
    """Validate the structural integrity of a saved result bundle."""
    _run_validate_bundle(
        bundle, allowed_signers=allowed_signers, plan_sha256=plan_sha256
    )


@app.command()
def rescore(
    bundle: Path = typer.Option(
        ..., "--bundle", "-b", help="Path to a result bundle directory, format 0.6."
    ),
    json_file: Annotated[
        Path | None,
        typer.Option(
            "--json",
            help="Also write the result as JSON to this file, outside the bundle: "
            "the outcome, the provenance comparison and every difference.",
        ),
    ] = None,
    output: Annotated[
        Path | None,
        typer.Option(
            "--output",
            help="Write the recomputed content files into this new or empty "
            "folder, outside the bundle, for diffing by hand. Not a bundle: it "
            "has no plan and no manifest.",
        ),
    ] = None,
    plan_sha256: PlanSha256 = None,
) -> None:
    """Derive a bundle's verdicts again from its own records with the
    running code, and compare (docs/adr/0008 R1-R6).

    Read-only and offline: it never runs the agent, a model or a tool, and
    never writes into the bundle. Exit 0 MATCH, 1 DIFFER, 2 cannot rescore,
    3 CODE_CHANGED.
    """
    from agentevalops.bundles.serializers import json_text, text_bytes
    from agentevalops.bundles.validator import plan_checked_line
    from agentevalops.core.text import well_formed
    from agentevalops.replay.rescore import (
        EXIT_CANNOT_RESCORE,
        RescoreError,
        cannot_json,
        inside,
        render_text,
        shares_a_file,
        to_json,
        write_replacing,
    )
    from agentevalops.replay.rescore import rescore as rescore_bundle

    def as_json(doc: dict[str, Any]) -> bytes:
        return text_bytes(json_text(doc, indent=2) + "\n")

    #: Set once --json is known to be safe to write.
    json_checked: list[bool] = []
    #: The plan hash given, once the plan has matched it.
    matched: str | None = None

    def cannot(reason: str) -> NoReturn:
        if json_checked and json_file is not None:
            try:
                doc = cannot_json(bundle, reason, plan_sha256)
                write_replacing(json_file, as_json(doc))
            except Exception:  # noqa: BLE001 - the exit code still says it
                pass
        if matched is not None:
            typer.echo(plan_checked_line(matched), err=True)
        typer.echo(f"RESCORE: CANNOT RESCORE -- {well_formed(reason)}", err=True)
        raise typer.Exit(code=EXIT_CANNOT_RESCORE)

    try:
        if not bundle.is_dir():
            cannot(f"bundle path not found: {bundle}")
        # By file identity, never by spelling (case, symlinks, "..", firmlinks).
        for flag, target in (("--json", json_file), ("--output", output)):
            if target is not None and inside(target, bundle):
                cannot(
                    f"{flag} {target} is inside the bundle, which rescore never writes"
                )
        if json_file is not None:
            if json_file.is_dir():
                cannot(f"--json {json_file} is a folder; name a file")
            if not json_file.parent.is_dir():
                cannot(f"--json {json_file}: its folder does not exist")
            if shares_a_file(json_file, bundle):
                cannot(
                    f"--json {json_file} is one of the bundle's files by another name"
                )
            if output is not None and (
                json_file.resolve().is_relative_to(output.resolve())
                or (output.is_dir() and inside(json_file, output))
            ):
                cannot(f"--json {json_file} is inside --output {output}")
        if output is not None and output.exists():
            if not output.is_dir() or any(output.iterdir()):
                cannot(f"--output {output} must be a new or empty folder")
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001 - never read as DIFFER's exit 1
        cannot(f"cannot use the paths given: {exc}")
    json_checked.append(True)
    try:
        given = {} if plan_sha256 is None else {"plan_sha256": plan_sha256}
        result = rescore_bundle(bundle, **given)
        matched = result.plan_sha256
    except RescoreError as exc:
        matched = exc.plan_sha256
        cannot(str(exc))
    except Exception as exc:  # noqa: BLE001 - never read as DIFFER's exit 1
        cannot(f"unexpected error: {type(exc).__name__}: {exc}")
    try:
        text = render_text(result)
        if output is not None:
            output.mkdir(parents=True, exist_ok=True)
            if inside(output, bundle):
                cannot(f"--output {output} is inside the bundle, which it never writes")
            for name, data in result.files.items():
                write_replacing(output / name, data)
        if json_file is not None:
            write_replacing(json_file, as_json(to_json(result)))
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001 - never read as DIFFER's exit 1
        cannot(f"cannot write the result: {exc}")
    typer.echo(text)
    raise typer.Exit(code=result.exit_code)


class _TerminalPrompter:
    """The triage walker's Prompter on the terminal (R38): typer's echo and
    prompt; an end of input quits the session as ``q`` would."""

    def show(self, text: str) -> None:
        typer.echo(text)

    def ask(self, prompt: str) -> str:
        try:
            return str(
                typer.prompt(
                    prompt.rstrip(), default="", show_default=False, prompt_suffix=" "
                )
            )
        except typer.Abort:
            return "q"


@app.command()
def triage(
    bundle: Path = typer.Option(
        ..., "--bundle", "-b", help="Path to a result bundle directory."
    ),
    seed: Annotated[
        int | None,
        typer.Option(
            "--seed",
            help="Order the walk from this seed instead of the run's own (two "
            "reviewers of one bundle see one order unless one of them sets it).",
        ),
    ] = None,
    annotator: Annotated[
        str | None,
        typer.Option(
            "--annotator",
            help="Recorded with each verdict; nothing is recorded without it.",
        ),
    ] = None,
    include_not_evaluated: Annotated[
        bool,
        typer.Option(
            "--include-not-evaluated",
            help="Walk the task runs the harness did not evaluate as well.",
        ),
    ] = False,
    show_findings_first: Annotated[
        bool,
        typer.Option(
            "--show-findings-first",
            help="Show the harness's findings before asking for a verdict.",
        ),
    ] = False,
    passing_share: Annotated[
        float,
        typer.Option(
            "--passing-share",
            min=0.0,
            max=1.0,
            help="The share of passing task runs sampled into the walk, always "
            "rounded up: the passing slice is where an evaluator's blind spots "
            "hide.",
        ),
    ] = 0.2,
    summarize: Annotated[
        bool,
        typer.Option(
            "--summarize",
            help="Print the verdicts recorded so far as counts instead of walking.",
        ),
    ] = False,
) -> None:
    """Walk a deterministic sample of a bundle's task runs and record a
    verdict and a note on each (ROADMAP R38): every failed run and a share
    of the passing ones, shuffled, the verdict asked before the harness's
    findings are shown. The verdicts go to <bundle>.triage.jsonl beside the
    bundle, which is never written. --summarize counts them: the reviewer's
    verdict against the harness's first. No model is called. Exit 2 when the
    bundle does not validate, or it or its sidecar cannot be read."""
    from agentevalops.bundles.validator import validate_bundle as _validate
    from agentevalops.core.errors import AgentEvalOpsError
    from agentevalops.triage.store import load_annotations, sidecar_path
    from agentevalops.triage.summary import render_summary
    from agentevalops.triage.summary import summarize as summarize_triage
    from agentevalops.triage.walker import load_task_info, load_view, walk

    # R43: a bundle validate-bundle refuses is read by no command.
    validation = _validate(bundle)
    if not validation.valid:
        for error in validation.errors:
            typer.echo(f"  ! {error}", err=True)
        typer.echo(
            f"Cannot triage {bundle}: the bundle does not validate "
            f"({len(validation.errors)} error(s))",
            err=True,
        )
        raise typer.Exit(code=2)
    try:
        view = load_view(
            bundle,
            seed=seed,
            passing_share=passing_share,
            include_not_evaluated=include_not_evaluated,
        )
        task_info, problem = load_task_info(bundle)
        if summarize:
            annotations = load_annotations(bundle, view.run_id)
            if not annotations:
                where = sidecar_path(bundle)
                typer.echo(f"No triage annotations beside this bundle ({where}).")
                return
            typer.echo(render_summary(summarize_triage(view, annotations, task_info)))
            return
        if problem is not None:
            typer.echo(f"Task text and categories are not available: {problem}")
        walk(
            view,
            _TerminalPrompter(),
            task_info=task_info,
            annotator=annotator,
            show_findings_first=show_findings_first,
        )
    except (AgentEvalOpsError, ValueError) as exc:
        typer.echo(f"Cannot triage {bundle}: {exc}", err=True)
        raise typer.Exit(code=2) from None


@app.command()
def sign(
    bundle: Path = typer.Option(
        ..., "--bundle", "-b", help="Path to a valid result bundle directory."
    ),
    key: Path = typer.Option(
        ...,
        "--key",
        help="The signing key: a private key file, or a .pub file whose key is "
        "in ssh-agent. Never defaulted.",
    ),
    force: bool = typer.Option(
        False, "--force", help="Replace an existing manifest.json.sig."
    ),
) -> None:
    """Sign a bundle's manifest with ssh-keygen (docs/adr/0008 S1-S4).

    Writes manifest.json.sig, a detached signature over manifest.json in the
    namespace agentevalops-bundle. Refuses an invalid bundle, and an
    existing signature unless --force. Exit 0 when signed, 1 otherwise.
    """
    from agentevalops.bundles.constants import SIGNING_NAMESPACE
    from agentevalops.bundles.signing import SigningError, sign_manifest

    if not bundle.is_dir():
        typer.echo(f"Bundle path not found: {bundle}", err=True)
        raise typer.Exit(code=1)
    try:
        signature = sign_manifest(bundle, key, force=force)
    except SigningError as exc:
        typer.echo(f"Not signed: {exc}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Signed: {signature} (namespace {SIGNING_NAMESPACE})")


@app.command()
def gate(
    bundle: Path = typer.Option(
        ...,
        "--bundle",
        "-b",
        help="Path to a result bundle directory with a registered test plan.",
    ),
    require_signature: Annotated[
        bool,
        typer.Option(
            "--require-signature",
            help="Judge only a bundle whose manifest.json.sig verifies against "
            "--allowed-signers.",
        ),
    ] = False,
    allowed_signers: Annotated[
        Path | None,
        typer.Option(
            "--allowed-signers",
            help="An ssh-keygen allowed-signers file to verify the signature with.",
        ),
    ] = None,
    plan_sha256: PlanSha256 = None,
) -> None:
    """Judge a bundle against its pre-registered plan; fails closed.

    Exit 0 when every hard gate is met over scenarios that were all
    evaluated; 1 when any hard gate is below its threshold, has a
    not-evaluated scenario, or ran no scenario, or when the run-level policy
    verdict is fail and the plan registered the policy rules (R47); 2 when
    the gate cannot judge (no bundle, an invalid or tampered bundle, no
    registered plan, a registered policy verdict that cannot be read,
    no threshold, or a run that did not follow its plan). A comparative
    threshold is reported and never gates (docs/adr/0005 D6; ROADMAP R27).
    With --require-signature, a bundle whose signature does not verify
    against --allowed-signers cannot be judged either (docs/adr/0008 V2);
    with --plan-sha256, nor can one whose plan is another.
    """
    from agentevalops.bundles.constants import TEST_PLAN_FILENAME
    from agentevalops.bundles.reader import BundleReader
    from agentevalops.bundles.validator import plan_checked_line
    from agentevalops.bundles.validator import validate_bundle as _validate
    from agentevalops.core.errors import AgentEvalOpsError
    from agentevalops.plans.gate import (
        EXIT_CANNOT_JUDGE,
        EXIT_FAIL,
        EXIT_PASS,
        GateError,
        judge,
    )

    #: The plan hash given, once the plan has matched it.
    matched: str | None = None

    def cannot(reason: str) -> NoReturn:
        if matched is not None:
            _echo(plan_checked_line(matched), err=True)
        _echo(f"GATE: CANNOT JUDGE -- {reason}", err=True)
        raise typer.Exit(code=EXIT_CANNOT_JUDGE)

    if not bundle.exists():
        cannot(f"bundle path not found: {bundle}")
    if require_signature and allowed_signers is None:
        cannot("--require-signature needs --allowed-signers")
    validation = _validate(
        bundle, allowed_signers=allowed_signers, plan_sha256=plan_sha256
    )
    matched = validation.plan_sha256
    if not validation.valid:
        for error in validation.errors:
            _echo(f"  ! {error}", err=True)
        cannot(f"the bundle does not validate ({len(validation.errors)} error(s))")
    # R43: the bundle as every reader reads it -- the one parser, after
    # validation -- never the files parsed here a second way.
    try:
        loaded = BundleReader(bundle, strict=False).read()
    except AgentEvalOpsError as exc:
        cannot(f"cannot read the bundle: {exc}")
    metadata, summary, plan = loaded.metadata, loaded.summary, loaded.test_plan
    registered = metadata.get("test_plan_sha256")
    if not isinstance(registered, str) or plan is None:
        cannot(
            f"no registered plan: the bundle has no {TEST_PLAN_FILENAME} whose "
            "sha256 metadata.json records (docs/adr/0005 D6)"
        )
    try:
        result = judge(plan, summary, loaded.policy)
    except GateError as exc:
        cannot(str(exc))
    _echo(f"Bundle:  {bundle.resolve()}")
    _echo(f"Run ID:  {metadata.get('run_id')}")
    _echo(f"Plan:    {TEST_PLAN_FILENAME} (sha256 {registered[:12]}..., verified)")
    if matched is not None:
        _echo(plan_checked_line(matched))
    if validation.signer is not None:
        _echo(
            f"Signer:  {validation.signer.principal} "
            f"({validation.signer.fingerprint}, verified)"
        )
    width = max(len(line.category) for line in result.lines)
    for line in result.lines:
        observed = "-" if line.observed is None else f"{line.observed:.2f}"
        _echo(
            f"{line.category:<{width}}  {line.gate:<11}  "
            f"min {line.min_pass_k} ({line.min_pass_k_source}"
            + (
                f", gate: {line.gate_source}"
                if line.gate_source != line.min_pass_k_source
                else ""
            )
            + f")  pass^k {observed} ({line.passed}/{line.scenarios})  {line.verdict}"
        )
    _echo(f"Policy:  {result.policy}")
    if result.passed:
        _echo("GATE: PASS")
        raise typer.Exit(code=EXIT_PASS)
    for reason in result.reasons:
        _echo(f"  ! {reason}")
    _echo("GATE: FAIL")
    raise typer.Exit(code=EXIT_FAIL)


def _run_validate_bundle(
    bundle: Path,
    *,
    allowed_signers: Path | None = None,
    plan_sha256: str | None = None,
) -> None:
    """Shared body for ``validate-bundle`` and its ``replay`` alias.

    Kept as one function (not two commands each calling ``validate_bundle``
    independently) so the two can never drift into two different output
    formats or exit-code rules under maintenance -- ``replay``'s whole
    purpose here is to behave identically, not similarly.
    """
    from agentevalops.bundles.validator import validate_bundle as _validate

    if not bundle.exists():
        _echo(f"Bundle path not found: {bundle}", err=True)
        raise typer.Exit(code=1)

    result = _validate(
        bundle, allowed_signers=allowed_signers, plan_sha256=plan_sha256
    )
    _print_validation_result(bundle, result)
    if not result.valid:
        raise typer.Exit(code=1)


def _task_info(benchmark: Any) -> dict[str, dict[str, Any]]:
    """Each task's ``category``, ``outcome_group`` and ``variant`` from the
    benchmark's task metadata, for tasks that carry any of them (a domain
    pack's scenarios do; the toy's do not). Computed at run time for the
    CLI's summary and the report's outcomes section only: the bundle gains
    them with format 0.6 (R28)."""
    from agentevalops.reports.markdown import scenario_info

    try:
        tasks = list(benchmark.list_tasks())
    except Exception:  # noqa: BLE001 - a summary line must never fail a run
        return {}
    return scenario_info(tasks)


def _categories(scenario_info: dict[str, dict[str, Any]]) -> dict[str, str]:
    return {
        task_id: str(entry["category"])
        for task_id, entry in scenario_info.items()
        if "category" in entry
    }


def category_lines(summary: RunSummary, categories: dict[str, str]) -> list[str]:
    """One line per category -- passed over evaluated, and the not-evaluated
    count -- in first-seen order (ROADMAP R25: verdicts in three categories).
    Empty when no task carries a category."""
    if not categories:
        return []
    order: list[str] = []
    counts: dict[str, list[int]] = {}
    for result in summary.task_results:
        category = categories.get(str(result.task_id))
        if category is None:
            continue
        if category not in counts:
            order.append(category)
            counts[category] = [0, 0, 0]  # passed, evaluated, not evaluated
        if not result.evaluation.evaluated:
            counts[category][2] += 1
        else:
            counts[category][1] += 1
            if result.evaluation.passed:
                counts[category][0] += 1
    width = max(len(c) for c in order) if order else 0
    roll_up = {c.category: c for c in summary.pass_k_by_category}
    lines = []
    for category in order:
        passed, evaluated, not_evaluated = counts[category]
        line = (
            f"  {category:<{width}}  {passed}/{evaluated} evaluated passed "
            f"({not_evaluated} not evaluated)"
        )
        if category in roll_up:
            line += pass_k_phrase(roll_up[category])
        lines.append(line)
    return lines


def pass_k_phrase(roll_up: CategoryPassK) -> str:
    """``; pass^k a/b scenarios``, with the not-evaluated scenarios and
    their causes when there are any -- never "not evaluated" without a
    cause (ROADMAP R27; docs/adr/0006 D20) -- and the 95% interval naming
    its denominator when the run drew one, with the rule-of-three bound at
    an extreme (R36)."""
    from agentevalops.reports.markdown import ci_text, rule_of_three

    phrase = f"; pass^{roll_up.k} {roll_up.passed}/{roll_up.scenarios} scenarios"
    if roll_up.not_evaluated:
        phrase += f", {roll_up.not_evaluated} not evaluated ({causes_phrase(roll_up)})"
    if roll_up.interval is not None:
        phrase += f", {ci_text(roll_up.interval)}"
        bound = rule_of_three(roll_up.interval, roll_up.passed)
        if bound is not None:
            phrase += f", {bound}"
    return phrase


def causes_phrase(roll_up: CategoryPassK) -> str:
    return ", ".join(
        f"{cause} x{count}" if count > 1 else cause
        for cause, count in roll_up.not_evaluated_causes.items()
    )


def _print_summary(summary: object, categories: dict[str, str] | None = None) -> None:
    """Print a concise one-block run summary to stdout."""
    from agentevalops.core.schemas import RunSummary

    if not isinstance(summary, RunSummary):
        typer.echo(str(summary))
        return

    from agentevalops.reports.markdown import (
        budget_line,
        ci_text,
        format_pass_rate,
        overall_pass_k,
        rule_of_three,
    )

    typer.echo(f"Run ID  : {summary.run_id}")
    typer.echo(
        f"Tasks   : {format_pass_rate(summary)}, {summary.total_tasks} attempted"
    )
    typer.echo(f"Failed  : {summary.failed_tasks}")
    typer.echo(f"Cost    : ${summary.total_cost_usd:.4f}")
    typer.echo(f"Tokens  : {summary.total_tokens}")
    if (budget := budget_line(summary)) is not None:
        typer.echo(f"Budget  : {budget}")
    if (interval := summary.overall_pass_k_interval) is not None:
        passed = sum(1 for r in summary.pass_k if r.pass_k is True)
        line = f"{overall_pass_k(summary)}, {ci_text(interval)}"
        if (bound := rule_of_three(interval, passed)) is not None:
            line += f", {bound}"
        typer.echo(f"Pass^k  : {line}")
    if summary.policy_verdict is not None:
        verdict = summary.policy_verdict.verdict.value.upper()
        checker = summary.policy_verdict.checker_id
        typer.echo(f"Policy  : {verdict}  ({checker})")
    lines = category_lines(summary, categories or {})
    if lines:
        typer.echo("By category:")
        for line in lines:
            typer.echo(line)


def _print_validation_result(bundle: Path, result: BundleValidationResult) -> None:
    """Print a bundle validation result to stdout (errors to stderr).

    Shared by ``validate-bundle`` and its ``replay`` alias -- both commands
    call this with the exact same ``BundleValidationResult``, so their
    stdout is identical by construction, not by coincidentally-matching
    formatting code maintained twice.
    """
    from agentevalops.bundles.validator import plan_checked_line

    _echo(f"Bundle:        {bundle.resolve()}")
    if result.run_id is not None:
        _echo(f"Run ID:        {result.run_id}")
    if result.bundle_format_version is not None:
        _echo(f"Format:        {result.bundle_format_version}")
    if result.manifest_valid is not None:
        mstatus = "PASS" if result.manifest_valid else "FAIL"
        _echo(f"Manifest:      {mstatus}")
    _echo(f"Trace events:  {result.trace_event_count}")
    _echo(f"Evaluations:   {result.evaluation_count}")
    if result.policy_verdict is not None:
        _echo(f"Policy:        {result.policy_verdict.upper()}")
    if result.refs_era is not None:
        _echo(f"Refs:          {result.refs_era}")
    _echo(f"Files checked: {result.checked_files}")
    if result.plan_sha256 is not None:
        _echo(plan_checked_line(result.plan_sha256))
    if result.signer is not None:
        _echo(
            f"Signature:     verified -- {result.signer.principal} "
            f"({result.signer.fingerprint})"
        )
    status = "PASS" if result.valid else "FAIL"
    _echo(f"Status:        {status}")
    for warning in result.warnings:
        _echo(f"  W {warning}")
    for error in result.errors:
        _echo(f"  ! {error}", err=True)


def main() -> None:
    """Package-level entry point wired up by pyproject.toml."""
    # R46: a character the terminal's encoding does not have is printed
    # escaped; it never ends a command in a traceback. Both of Python's own
    # defaults fail on a lone surrogate: "strict", and the C locale's
    # "surrogateescape".
    if isinstance(sys.stdout, io.TextIOWrapper) and sys.stdout.errors in (
        "strict",
        "surrogateescape",
    ):
        sys.stdout.reconfigure(errors="backslashreplace")
    app()


if __name__ == "__main__":
    main()
