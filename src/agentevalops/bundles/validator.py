"""BundleValidator — the single structural entry point for a local result
bundle (docs/adr/0003-replay-semantics.md, Q1).

``validate_bundle`` checks:

1. Bundle path is an existing directory.
2. All required content files are present (version-aware -- see
   ``bundles.constants.required_files_for_version``).
3. ``manifest.json`` is present and parseable.
4. ``bundle_format_version`` in the manifest is a supported value.
5. Every file listed in the manifest exists on disk.
6. File sizes match the manifest.
7. SHA-256 checksums match the manifest.
8. All JSON files (``*.json``) parse successfully.
9. ``traces.jsonl`` parses line-by-line.
10. ``summary.json`` ``trace_event_count`` (if present) matches the number
    of non-empty lines in ``traces.jsonl``.
11. The manifest ``required_files`` list agrees with the version-aware
    canonical set.
    Before it, 10b: the registered plan, its hash, the configuration it
    registers (R47) and the format it allows the bundle to declare (R50).
12. Cross-file consistency (``LocalReplayVerifier``, folded in rather than
    exposed as a parallel ``replay`` check -- ADR-0003 Q1/D2): does
    ``metadata.json``'s ``run_id`` agree with ``summary.json``'s, do
    per-task event counts sum to the actual trace length, and so on.
13. Code-drift, as a warning only (ADR-0003 Q4/D5): does the bundle's
    recorded ``git_sha`` match the current checkout. Never an error, never
    changes ``valid`` -- a bundle written last month is still structurally
    valid today; this is a heads-up for anyone about to *compare* against
    it, not a validity criterion.

The function never raises; it returns a ``BundleValidationResult``. Only
``BundleReader`` raises ``BundleError`` for unreadable bundles.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
from pathlib import Path
from typing import Any

from agentevalops.bundles.constants import (
    BUNDLE_FORMAT_VERSION,
    CONTROLS_FILENAME,
    END_STATES_FILENAME,
    LEGACY_BUNDLE_FORMAT_VERSIONS,
    MANIFEST_FILENAME,
    MANIFEST_SIGNATURE_FILENAME,
    PACKAGE_HASH_FROM,
    PLAN_FORMATS,
    PLAN_VERSION_WITH_CONFIG,
    PLAN_VERSIONS_FROM_0_6,
    PLAN_VERSIONS_WITHOUT_CONFIG,
    TEST_PLAN_FILENAME,
    TOOL_CALLS_FILENAME,
    format_tuple,
    peek_declared_format_version,
    recorded_refs_era,
    required_files_for_version,
)
from agentevalops.bundles.provenance import package_sha256
from agentevalops.bundles.reader import BundleReader, LoadedBundle
from agentevalops.bundles.serializers import (
    LoadError,
    from_jsonable,
    load_control_verdict,
    load_evaluation,
    load_metadata,
    load_run_config,
    parse_json,
    read_text,
    record_lines,
)
from agentevalops.bundles.signing import Signer, SigningError, verify_manifest
from agentevalops.bundles.writer import _GIT_SHA_UNAVAILABLE, _capture_git_provenance
from agentevalops.core.errors import BundleError
from agentevalops.core.schemas import (
    EndStateRecord,
    PolicyVerdict,
    Ref,
    RunSummary,
    ToolCallRecord,
    TraceEvent,
)
from agentevalops.replay.local import LocalReplayVerifier

#: The running package's hash, for the 0.6 drift warning. Module-level so
#: tests inject it, as they inject ``_capture_git_provenance`` for the 0.5
#: branch: the warning must not depend on the checkout's state.
_current_package_sha256 = package_sha256


def _evidence_pack_checks(loaded: LoadedBundle) -> list[str]:
    """Format 0.6's cross-file checks on the evidence pack (docs/adr/0007
    D1; decisions 1 and 5 of 2026-11-02). The evaluator-event count is the
    replay verifier's."""
    errors: list[str] = []
    controls, plan = loaded.controls, loaded.test_plan
    if controls is None or plan is None:
        return errors  # a missing required file is check 2's error
    registered = loaded.metadata.get("test_plan_sha256")
    if controls.get("plan_sha256") != registered:
        errors.append(
            "controls.json is not tied to the registered plan: its plan_sha256 "
            f"is {controls.get('plan_sha256')!r}, metadata.json registers "
            f"{registered!r}"
        )
    scenarios = controls.get("scenarios")
    scenarios = scenarios if isinstance(scenarios, dict) else {}
    chosen = {
        s for s, e in scenarios.items() if isinstance(e, dict) and e.get("selected")
    }
    planned = (
        set(plan.get("selected") or []) if plan.get("declared") is not False else set()
    )
    if chosen != planned:
        errors.append(
            "controls.json's selected scenarios are not the plan's: "
            f"controls.json selects {sorted(chosen)}, test_plan.json "
            f"{sorted(planned)}"
        )
    lines = loaded.end_states
    for control in controls.get("controls") or []:
        if not isinstance(control, dict):
            continue
        for verdict in control.get("verdicts") or []:
            for ref in (
                verdict.get("end_states") or [] if isinstance(verdict, dict) else []
            ):
                if not _points_at(ref, lines):
                    errors.append(
                        f"controls.json: {control.get('id')} cites end state "
                        f"{ref!r}, which is not a line of end_states.jsonl"
                    )
    return errors


def _config_check(
    plan_path: Path, config_path: Path, *, registered: bool, by_this_code: bool
) -> list[str]:
    """R47: the plan holds ``config.json``. A plan of version "1" or "2"
    registered nothing of it and is read as before; a version "3" plan's
    ``config_sha256`` is the hash of the file's bytes. No other version is
    one this code can read, so a *registered* one is refused rather than
    taken for one that holds nothing.

    *by_this_code*: the bundle says the running package wrote it, and that
    package writes version "3" only -- so an older version there is a new
    plan relabelled, which would switch off what it registered.

    Both files are read here, on their own, so no other file of the bundle
    can keep the check from running."""
    try:
        plan = parse_json(read_text(plan_path), TEST_PLAN_FILENAME)
        config = config_path.read_bytes()
    except (ValueError, OSError):
        return []  # checks 2 and 8 report a file that is missing or unreadable
    version = plan.get("plan_version") if isinstance(plan, dict) else None
    if version in PLAN_VERSIONS_WITHOUT_CONFIG:
        if by_this_code:
            return [
                f"{TEST_PLAN_FILENAME}: plan_version is {version!r}, but the code "
                "metadata.json says wrote this bundle writes version "
                f"{PLAN_VERSION_WITH_CONFIG!r}"
            ]
        return []
    if version != PLAN_VERSION_WITH_CONFIG:
        if not registered:
            return []  # check 10b warns: nothing holds this file to a run
        return [
            f"{TEST_PLAN_FILENAME}: plan_version {version!r} is not one this "
            "code reads"
        ]
    expected = plan.get("config_sha256")
    if expected is None:
        return [
            f"{TEST_PLAN_FILENAME} records no config_sha256, which a version "
            f"{version} plan must: nothing holds config.json to the plan"
        ]
    actual = _sha256_bytes(config)
    if expected != actual:
        return [
            "config.json is not the configuration the plan registered: "
            f"{TEST_PLAN_FILENAME} records sha256 {expected!r}, the file "
            f"hashes to {actual}"
        ]
    return []


def _format_check(plan_path: Path, declared: object) -> list[str]:
    """R50: a plan the run registered belongs to the format that wrote it.
    The declared format chooses which checks run, so a bundle that declares
    an older one than its plan allows would switch the newer ones off.

    The plan is read here, on its own, as ``_config_check`` reads it."""
    try:
        plan = parse_json(read_text(plan_path), TEST_PLAN_FILENAME)
    except (ValueError, OSError):
        return []  # check 8 reports a plan that cannot be read
    version = plan.get("plan_version") if isinstance(plan, dict) else None
    allowed = ("0.6",) if version in PLAN_VERSIONS_FROM_0_6 else PLAN_FORMATS
    if declared in allowed:
        return []
    return [
        f"{MANIFEST_FILENAME} declares bundle_format_version {declared!r}, but the "
        f"run registered a plan of version {version!r}, which only a bundle of "
        f"format {' or '.join(allowed)} holds"
    ]


def _points_at(ref: Any, lines: list[dict[str, Any]]) -> bool:
    if not isinstance(ref, dict) or ref.get("stream") != "end_states":
        return False
    index = ref.get("index")
    if not isinstance(index, int) or not 0 <= index < len(lines):
        return False
    line = lines[index]
    return str(line.get("task_id")) == str(ref.get("task_id")) and line.get(
        "repetition"
    ) == ref.get("repetition")


#: Bundle format versions that this validator understands: the current one
#: plus any legacy versions still readable (see LEGACY_BUNDLE_FORMAT_VERSIONS'
#: own docstring for the backward-compatibility policy).
SUPPORTED_FORMAT_VERSIONS: frozenset[str] = (
    frozenset({BUNDLE_FORMAT_VERSION}) | LEGACY_BUNDLE_FORMAT_VERSIONS
)


@dataclasses.dataclass
class BundleValidationResult:
    """Structured result returned by ``validate_bundle``.

    Fields below the first four are absorbed from the now-deleted
    ``replay.local.ReplaySummary`` (docs/adr/0003, D2) -- every one of them
    was already a structural fact, not a behavioral-comparison outcome, so
    they belong on the single validation result rather than a second,
    parallel summary type.

    Attributes
    ----------
    valid:
        ``True`` when all checks passed with no errors.
    errors:
        List of error descriptions (each represents a failed check).
    warnings:
        List of warning descriptions (non-fatal observations) -- including
        code-drift findings (D5), which never affect ``valid``.
    checked_files:
        Number of content files whose size and checksum were verified.
    run_id:
        The ``run_id`` found in ``metadata.json``, or ``None`` if absent.
    bundle_format_version:
        The ``bundle_format_version`` from ``manifest.json``, or ``None``
        when the bundle has no (parseable) manifest.
    manifest_valid:
        ``True`` when a manifest was present and its checksums all passed,
        ``False`` when checksum/size failures were detected, or ``None``
        when no manifest was available at all.
    trace_event_count:
        Number of trace events parsed from ``traces.jsonl``.
    evaluation_count:
        Number of evaluations in ``evaluations.json``.
    policy_verdict:
        The ``verdict`` string from ``policy.json``, or ``None`` when the
        bundle contains no policy verdict.
    """

    valid: bool
    errors: list[str]
    warnings: list[str]
    checked_files: int
    run_id: str | None = None
    bundle_format_version: str | None = None
    manifest_valid: bool | None = None
    trace_event_count: int = 0
    evaluation_count: int = 0
    policy_verdict: str | None = None
    #: Set when ``allowed_signers`` was given and the signature verified
    #: (docs/adr/0008 V1).
    signer: Signer | None = None
    #: R42: the era metadata.json's ``refs_version`` records -- whether a
    #: rescore holds the refs among the deciding fields by the marker alone.
    #: ``None`` when metadata.json does not parse as an object.
    refs_era: str | None = None
    #: R50: the hash given as ``plan_sha256``, when ``test_plan.json`` hashes
    #: to it. ``None`` when none was given or the plan is another.
    plan_sha256: str | None = None


def plan_checked_line(sha256: str) -> str:
    """What every command prints when the plan hash it was given matched."""
    return f"Plan checked from outside the bundle: sha256 {sha256}, the one given"


def _typed(loaded: LoadedBundle, *, trace_events: bool) -> list[str]:
    """R43: every record, loaded by the typed loaders every reader uses --
    so a value one reader would refuse (a bool where a number is read, a
    ``refs_version`` of "1" or 0) fails validation instead of reading two
    ways. Trace events are typed from format 0.6 (*trace_events*): an older
    trace may name a kind the enum has since dropped, and only rescore,
    which needs 0.6, types them; the refs in every bundle's score events
    are typed regardless."""
    errors: list[str] = []

    def attempt(where: str, load: Any) -> None:
        try:
            load()
        except LoadError as exc:
            errors.append(str(exc))
        except (ValueError, TypeError) as exc:
            errors.append(f"{where}: {exc}")

    attempt("metadata.json", lambda: load_metadata(loaded.metadata))
    if "run_config" in loaded.config:
        attempt(
            "config.json", lambda: load_run_config(loaded.config["run_config"])
        )
    attempt(
        "summary.json",
        lambda: from_jsonable(RunSummary, loaded.summary, where="summary.json"),
    )
    for n, row in enumerate(loaded.evaluations):
        attempt(f"evaluations.json[{n}]", lambda row=row: load_evaluation(row))
    if loaded.policy is not None:
        attempt(
            "policy.json",
            lambda: from_jsonable(PolicyVerdict, loaded.policy, where="policy.json"),
        )
    streams: list[tuple[str, list[dict[str, Any]], type]] = [
        ("tool_calls.jsonl", loaded.tool_calls, ToolCallRecord),
        ("end_states.jsonl", loaded.end_states, EndStateRecord),
    ]
    if trace_events:
        streams.insert(0, ("traces.jsonl", loaded.traces, TraceEvent))
    for name, rows, cls in streams:
        for n, row in enumerate(rows):
            where = f"{name}[{n}]"
            attempt(where, lambda row=row, cls=cls, where=where: from_jsonable(
                cls, row, where=where
            ))
    # The third copy of each result's refs rides in an untyped payload.
    for n, event in enumerate(loaded.traces):
        payload = event.get("payload")
        if event.get("kind") == "evaluator.score" and isinstance(payload, dict):
            for m, ref in enumerate(payload.get("refs") or ()):
                where = f"traces.jsonl[{n}].payload.refs[{m}]"
                attempt(where, lambda ref=ref, where=where: from_jsonable(
                    Ref, ref, where=where
                ))
    for i, control in enumerate((loaded.controls or {}).get("controls") or ()):
        if not isinstance(control, dict):
            continue
        for j, verdict in enumerate(control.get("verdicts") or ()):
            where = f"controls.json.controls[{i}].verdicts[{j}]"
            attempt(where, lambda v=verdict, where=where: load_control_verdict(
                v, where
            ))
    return errors


def _record_lines(path: Path) -> list[int]:
    """The line numbers of *path*'s non-empty lines -- what the reader
    loads, in order."""
    try:
        return [n for n, _ in record_lines(path)]
    except (OSError, LoadError):
        return []


def _run(row: dict[str, Any]) -> str:
    return f"{row.get('task_id')}/{row.get('repetition', 0)}"


def _twice(
    file: str, rows: list[Any], key: Any, subject: Any, positions: Any
) -> list[str]:
    """One error per key two of *rows* share, naming the file, the key and
    both positions (R43): ``{file}: {subject(row)}, at {positions(first,
    second)}``, the subject saying what appears twice. *key* returns None
    for a row it does not key."""
    errors: list[str] = []
    first: dict[Any, int] = {}
    for n, row in enumerate(rows):
        if not isinstance(row, dict) or (k := key(row)) is None:
            continue
        if k in first:
            errors.append(
                f"{file}: {subject(row)}, at {positions(first[k], n)}"
            )
        else:
            first[k] = n
    return errors


def _indexed(prefix: str) -> Any:
    return lambda a, b: f"{prefix}[{a}] and {prefix}[{b}]"


def _duplicates(loaded: LoadedBundle, bundle_path: Path) -> list[str]:
    """R43: a key two records share is an error -- controls by id, task
    results by run, per-evaluator rows by run and evaluator id, end states
    by run, tool calls and trace steps by run and index. A reader that keys
    by it (rescore, the evidence report) keeps one copy and drops the
    other. No era gate: no honest writer of any era wrote a duplicate. A
    trace event that names no task run (a legacy bundle's) is not keyed."""
    errors = _twice(
        "controls.json",
        (loaded.controls or {}).get("controls") or [],
        lambda c: c.get("id"),
        lambda c: f"control id {c.get('id')!r} appears twice",
        _indexed("controls"),
    )
    results = loaded.summary.get("task_results") or []
    errors += _twice(
        "summary.json",
        results,
        lambda r: (r.get("task_id"), r.get("repetition", 0)),
        lambda r: f"task run {_run(r)} appears twice",
        _indexed("task_results"),
    )
    for i, result in enumerate(results):
        if isinstance(result, dict):
            errors += _twice(
                "summary.json",
                result.get("evaluations") or [],
                lambda e: e.get("evaluator_id"),
                lambda e, r=result: (
                    f"evaluator {e.get('evaluator_id')!r} appears twice for task "
                    f"run {_run(r)}"
                ),
                _indexed(f"task_results[{i}].evaluations"),
            )
    errors += _twice(
        "evaluations.json",
        loaded.evaluations,
        lambda e: (e.get("task_id"), e.get("repetition", 0), e.get("evaluator_id")),
        lambda e: (
            f"evaluator {e.get('evaluator_id')!r} appears twice for task run "
            f"{_run(e)}"
        ),
        _indexed(""),
    )
    for name, rows, key, subject in (
        (
            END_STATES_FILENAME,
            loaded.end_states,
            lambda r: (r.get("task_id"), r.get("repetition", 0)),
            lambda r: f"end state of task run {_run(r)} appears twice",
        ),
        (
            TOOL_CALLS_FILENAME,
            loaded.tool_calls,
            lambda r: (r.get("task_id"), r.get("repetition", 0), r.get("index")),
            lambda r: (
                f"tool call {r.get('index')} of task run {_run(r)} appears twice"
            ),
        ),
        (
            "traces.jsonl",
            loaded.traces,
            lambda r: None
            if r.get("task_id") is None
            else (r.get("task_id"), r.get("repetition", 0), r.get("step_index")),
            lambda r: (
                f"trace step {r.get('step_index')} of task run {_run(r)} "
                "appears twice"
            ),
        ),
    ):
        lines = _record_lines(bundle_path / name)

        def at(a: int, b: int, lines: list[int] = lines) -> str:
            if b < len(lines):
                return f"lines {lines[a]} and {lines[b]}"
            return f"[{a}] and [{b}]"

        errors += _twice(name, rows, key, subject, at)
    return errors


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def validate_bundle(
    bundle_path: Path,
    *,
    allowed_signers: Path | None = None,
    plan_sha256: str | None = None,
) -> BundleValidationResult:
    """Validate the bundle at *bundle_path* and return a structured result.

    All checks are read-only.  The bundle is never mutated.

    Parameters
    ----------
    bundle_path:
        Path to a directory previously written by ``BundleWriter``.
    allowed_signers:
        Verify the manifest's signature against this file.
    plan_sha256:
        The hash of the plan the run is known to have registered, from
        outside the bundle (R47): ``test_plan.json`` must hash to it.

    Returns
    -------
    BundleValidationResult
        ``valid`` is ``False`` if any error was found.
    """
    errors: list[str] = []
    warnings: list[str] = []
    checked_files: int = 0
    run_id: str | None = None
    trace_event_count: int = 0
    evaluation_count: int = 0
    policy_verdict: str | None = None
    bundle_git_sha: str | None = None
    bundle_git_dirty: bool | None = None
    bundle_package_sha: str | None = None
    registered_plan_sha: str | None = None
    plan_checked: str | None = None
    refs_era: str | None = None

    # ------------------------------------------------------------------ #
    # 1. Directory check
    # ------------------------------------------------------------------ #
    if not bundle_path.exists():
        errors.append(f"Bundle path does not exist: {bundle_path}")
        return BundleValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            checked_files=checked_files,
        )
    if not bundle_path.is_dir():
        errors.append(f"Bundle path is not a directory: {bundle_path}")
        return BundleValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            checked_files=checked_files,
        )

    # ------------------------------------------------------------------ #
    # 2. Required content files presence (version-aware, docs/adr/0003 D3)
    # ------------------------------------------------------------------ #
    # Peeked independently of the real manifest parse below (which reports
    # its own errors for a missing/corrupt manifest) -- this selects which
    # required-file *set* applies before that parse runs. A bundle we can't
    # even determine the declared version of falls back to the pre-"0.4"
    # set, the conservative choice: never invent a requirement for a file
    # a bundle was never obligated to have.
    declared_version = peek_declared_format_version(bundle_path)
    required_files = required_files_for_version(declared_version)

    for filename in required_files:
        if not (bundle_path / filename).exists():
            errors.append(f"Missing required file: {filename}")

    # ------------------------------------------------------------------ #
    # 3. Manifest presence and parse
    # ------------------------------------------------------------------ #
    manifest_path = bundle_path / MANIFEST_FILENAME
    if not manifest_path.exists():
        errors.append(f"Missing manifest file: {MANIFEST_FILENAME}")
        # Without a manifest we cannot run checksum or version checks.
        return BundleValidationResult(
            valid=len(errors) == 0,
            errors=errors,
            warnings=warnings,
            checked_files=checked_files,
        )

    try:
        manifest_text = read_text(manifest_path)
        manifest: object = parse_json(manifest_text, MANIFEST_FILENAME)
    except (OSError, ValueError) as exc:
        errors.append(f"Cannot parse {MANIFEST_FILENAME}: {exc}")
        return BundleValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            checked_files=checked_files,
        )

    if not isinstance(manifest, dict):
        errors.append(
            f"{MANIFEST_FILENAME} must be a JSON object, got {type(manifest).__name__}"
        )
        return BundleValidationResult(
            valid=False,
            errors=errors,
            warnings=warnings,
            checked_files=checked_files,
        )

    # ------------------------------------------------------------------ #
    # 4. bundle_format_version
    # ------------------------------------------------------------------ #
    fmt_version = manifest.get("bundle_format_version")
    bundle_format_version: str | None = (
        fmt_version if isinstance(fmt_version, str) else None
    )
    if fmt_version is None:
        errors.append(f"{MANIFEST_FILENAME} is missing 'bundle_format_version'")
    elif fmt_version not in SUPPORTED_FORMAT_VERSIONS:
        errors.append(
            f"Unsupported bundle_format_version '{fmt_version}'. "
            f"Supported: {sorted(SUPPORTED_FORMAT_VERSIONS)}"
        )

    # ------------------------------------------------------------------ #
    # 5–7. Per-file: existence, size, checksum
    # ------------------------------------------------------------------ #
    files_section = manifest.get("files", {})
    if not isinstance(files_section, dict):
        errors.append(f"{MANIFEST_FILENAME} 'files' must be a JSON object")
        files_section = {}

    manifest_had_mismatch = False
    for filename, info in files_section.items():
        file_path = bundle_path / filename
        if not file_path.exists():
            errors.append(f"Manifest lists '{filename}' but file does not exist")
            manifest_had_mismatch = True
            continue
        if not isinstance(info, dict):
            warnings.append(
                f"Manifest entry for '{filename}' is not an object; "
                "skipping size/checksum checks"
            )
            continue

        # Size check
        actual_size = file_path.stat().st_size
        expected_size = info.get("size_bytes")
        if expected_size is not None and actual_size != expected_size:
            errors.append(
                f"Size mismatch for '{filename}': "
                f"expected {expected_size} bytes, got {actual_size} bytes"
            )
            manifest_had_mismatch = True

        # Checksum check
        expected_sha256 = info.get("sha256")
        if expected_sha256 is not None:
            actual_sha256 = _sha256_bytes(file_path.read_bytes())
            if actual_sha256 != expected_sha256:
                errors.append(
                    f"SHA-256 mismatch for '{filename}': "
                    f"expected {expected_sha256}, got {actual_sha256}"
                )
                manifest_had_mismatch = True
            checked_files += 1

    # Ensure every required file that exists has a manifest entry (otherwise
    # a tampered file could escape checksum verification).
    for filename in required_files:
        if (bundle_path / filename).exists() and filename not in files_section:
            errors.append(
                f"Manifest 'files' section is missing an entry for "
                f"required file '{filename}'"
            )
            manifest_had_mismatch = True

    manifest_valid: bool | None = not manifest_had_mismatch

    # ------------------------------------------------------------------ #
    # 8. JSON files parse
    # ------------------------------------------------------------------ #
    # Every JSON file the bundle holds, through the one parser (R43): a key
    # repeated within one object is named, not silently kept twice.
    json_files = [
        f
        for f in dict.fromkeys([*required_files, CONTROLS_FILENAME, TEST_PLAN_FILENAME])
        if f.endswith(".json") and (bundle_path / f).exists()
    ]
    for filename in json_files:
        path = bundle_path / filename
        try:
            parse_json(read_text(path), filename)
        except LoadError as exc:
            errors.append(str(exc))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f"Cannot parse '{filename}': {exc}")

    # ------------------------------------------------------------------ #
    # 9. traces.jsonl line-by-line parse
    # ------------------------------------------------------------------ #
    traces_path = bundle_path / "traces.jsonl"
    trace_line_count = 0
    if traces_path.exists():
        try:
            for lineno, line in record_lines(traces_path):
                try:
                    obj = parse_json(line, f"traces.jsonl line {lineno}")
                    if not isinstance(obj, dict):
                        errors.append(
                            f"traces.jsonl line {lineno}: expected a JSON object"
                        )
                    else:
                        trace_line_count += 1
                except LoadError as exc:
                    errors.append(str(exc))
                except json.JSONDecodeError as exc:
                    errors.append(f"traces.jsonl line {lineno}: invalid JSON: {exc}")
        except LoadError as exc:
            errors.append(str(exc))
        except OSError as exc:
            errors.append(f"Cannot read traces.jsonl: {exc}")
    trace_event_count = trace_line_count

    # ------------------------------------------------------------------ #
    # 9b. Format 0.5's harness streams parse line-by-line (docs/adr/0006
    # D19). Whether they must exist is check 2's job, by declared version.
    # ------------------------------------------------------------------ #
    for stream in (TOOL_CALLS_FILENAME, END_STATES_FILENAME):
        stream_path = bundle_path / stream
        if not stream_path.exists():
            continue
        try:
            lines = record_lines(stream_path)
        except LoadError as exc:
            errors.append(str(exc))
            continue
        except OSError as exc:
            errors.append(f"Cannot read {stream}: {exc}")
            continue
        for lineno, line in lines:
            try:
                if not isinstance(parse_json(line, f"{stream} line {lineno}"), dict):
                    errors.append(f"{stream} line {lineno}: expected a JSON object")
            except LoadError as exc:
                errors.append(str(exc))
            except json.JSONDecodeError as exc:
                errors.append(f"{stream} line {lineno}: invalid JSON: {exc}")

    # ------------------------------------------------------------------ #
    # 10. trace_event_count cross-check
    # ------------------------------------------------------------------ #
    summary_path = bundle_path / "summary.json"
    if summary_path.exists():
        try:
            summary_obj = parse_json(
                read_text(summary_path), "summary.json"
            )
            if isinstance(summary_obj, dict):
                tec = summary_obj.get("trace_event_count")
                if isinstance(tec, int) and tec != trace_line_count:
                    errors.append(
                        f"trace_event_count mismatch: "
                        f"summary.json says {tec}, "
                        f"traces.jsonl has {trace_line_count} lines"
                    )
        except (ValueError, OSError):
            pass  # already caught by check 8

    # ------------------------------------------------------------------ #
    # Absorbed-field extraction (docs/adr/0003, D2): evaluation_count,
    # policy_verdict, run_id, and the bundle's own recorded git provenance
    # (needed for the drift warning below).
    # ------------------------------------------------------------------ #
    evaluations_path = bundle_path / "evaluations.json"
    if evaluations_path.exists():
        try:
            ev_obj = parse_json(
                read_text(evaluations_path), "evaluations.json"
            )
            if isinstance(ev_obj, list):
                evaluation_count = len(ev_obj)
        except (ValueError, OSError):
            pass  # already caught by check 8

    policy_path = bundle_path / "policy.json"
    if policy_path.exists():
        try:
            policy_obj = parse_json(
                read_text(policy_path), "policy.json"
            )
            if isinstance(policy_obj, dict):
                verdict = policy_obj.get("verdict")
                policy_verdict = verdict if isinstance(verdict, str) else None
        except (ValueError, OSError):
            pass  # already caught by check 8

    metadata_path = bundle_path / "metadata.json"
    if metadata_path.exists():
        try:
            meta_obj = parse_json(
                read_text(metadata_path), "metadata.json"
            )
            if isinstance(meta_obj, dict):
                rid = meta_obj.get("run_id")
                run_id = rid if isinstance(rid, str) else None
                sha = meta_obj.get("git_sha")
                bundle_git_sha = sha if isinstance(sha, str) else None
                dirty = meta_obj.get("git_dirty")
                bundle_git_dirty = dirty if isinstance(dirty, bool) else None
                plan_sha = meta_obj.get("test_plan_sha256")
                registered_plan_sha = plan_sha if isinstance(plan_sha, str) else None
                pkg = meta_obj.get("package_sha256")
                bundle_package_sha = pkg if isinstance(pkg, str) else None
                refs_era = recorded_refs_era(meta_obj.get("refs_version"))[1]
        except (ValueError, OSError):
            pass  # already caught by check 8

    # ------------------------------------------------------------------ #
    # 10b. The pre-registered test plan (docs/adr/0005 D6; R27). The hash
    # in metadata.json was computed before the first task ran; the file
    # must still hash to it. The manifest's own entry (check 5-7) catches
    # an edit too, but a manifest can be rewritten after an edit and this
    # cannot -- so an edited or removed plan fails here whatever the
    # manifest says. A plan file no run registered is only a warning.
    # ------------------------------------------------------------------ #
    plan_path = bundle_path / TEST_PLAN_FILENAME
    if registered_plan_sha is not None:
        if not plan_path.exists():
            errors.append(
                f"{TEST_PLAN_FILENAME} is missing, but metadata.json records "
                f"its sha256 ({registered_plan_sha}): the run registered a "
                "plan before its first task (docs/adr/0005 D6)"
            )
        else:
            actual_plan_sha = _sha256_bytes(plan_path.read_bytes())
            if actual_plan_sha != registered_plan_sha:
                errors.append(
                    f"{TEST_PLAN_FILENAME} was changed after the plan was "
                    f"registered: metadata.json records sha256 "
                    f"{registered_plan_sha}, the file hashes to "
                    f"{actual_plan_sha}"
                )
    elif plan_path.exists():
        warnings.append(
            f"{TEST_PLAN_FILENAME} is present but metadata.json records no "
            "test_plan_sha256: the plan is not registered, and nothing holds "
            "the file to what the run was going to test"
        )

    # R47: the plan checked from outside the bundle, against the hash the
    # caller was given; what the bundle records of itself has no say.
    if plan_sha256 is not None:
        found = (
            f"hashes to {_sha256_bytes(plan_path.read_bytes())}"
            if plan_path.is_file()
            else "is missing"
        )
        if found != f"hashes to {plan_sha256}":
            # First: a reader shown one error is shown the one they asked for.
            errors.insert(
                0,
                f"{TEST_PLAN_FILENAME} is not the plan whose sha256 was given: "
                f"expected {plan_sha256}, the bundle's {found}",
            )
        else:
            plan_checked = plan_sha256
    if registered_plan_sha is not None and plan_path.exists():
        errors.extend(_format_check(plan_path, fmt_version))
    if plan_path.exists():
        errors.extend(
            _config_check(
                plan_path,
                bundle_path / "config.json",
                registered=registered_plan_sha is not None,
                by_this_code=bundle_package_sha is not None
                and bundle_package_sha == _current_package_sha256(),
            )
        )

    # ------------------------------------------------------------------ #
    # 11. required_files agreement (version-aware, docs/adr/0003 D3)
    # ------------------------------------------------------------------ #
    manifest_required = manifest.get("required_files")
    if isinstance(manifest_required, list):
        canonical = set(required_files_for_version(fmt_version))
        listed = set(manifest_required)
        extra = listed - canonical
        missing_from_list = canonical - listed
        if extra:
            warnings.append(
                f"Manifest required_files lists unknown files: {sorted(extra)}"
            )
        if missing_from_list:
            warnings.append(
                f"Manifest required_files is missing canonical files: "
                f"{sorted(missing_from_list)}"
            )

    # ------------------------------------------------------------------ #
    # 12. Cross-file consistency (LocalReplayVerifier, folded in per D2)
    # ------------------------------------------------------------------ #
    # One reader for every cross-file check (docs/adr/0007 D15). A file the
    # full read cannot parse -- the plan, the controls, a harness stream --
    # is a finding, and the checks that need only the core files still run.
    loaded: LoadedBundle | None
    try:
        loaded = BundleReader(bundle_path, strict=False).read()
    except BundleError as exc:
        try:
            loaded = BundleReader(
                bundle_path, strict=False, optional_files=False
            ).read()
            errors.append(f"Cannot load the bundle for cross-file checks: {exc}")
        except BundleError:
            # Bundle too broken to load at all (e.g. several required files
            # missing) -- checks 1-11 above already reported the real
            # reasons; there is nothing further to cross-check.
            loaded = None
    if loaded is not None:
        cross_errors, cross_warnings = LocalReplayVerifier(loaded).check()
        errors.extend(cross_errors)
        warnings.extend(cross_warnings)
        # R43: one reading -- every record types as every reader types it,
        # and no key is held twice.
        declared_now = format_tuple(fmt_version) if fmt_version is not None else None
        errors.extend(
            _typed(
                loaded,
                trace_events=declared_now is not None
                and declared_now >= PACKAGE_HASH_FROM,
            )
        )
        errors.extend(_duplicates(loaded, bundle_path))

    # ------------------------------------------------------------------ #
    # 12b. Format 0.6: the evidence pack agrees with the plan and the
    # streams (docs/adr/0007 D1); a signature is verified against
    # --allowed-signers, or noted as present (docs/adr/0008 V1).
    # ------------------------------------------------------------------ #
    declared = format_tuple(fmt_version) if fmt_version is not None else None
    at_0_6 = declared is not None and declared >= PACKAGE_HASH_FROM
    if at_0_6 and loaded is not None:
        errors.extend(_evidence_pack_checks(loaded))
    if at_0_6 and loaded is not None and loaded.config.get("runner_id") is None:
        warnings.append(
            "config.json records no runner_id: neither report can say whether "
            "the run's trajectories were scripted"
        )
    # docs/adr/0008 V1: asked to verify, a missing or bad signature -- or
    # no usable ssh-keygen -- is an error; not asked, a signature is noted.
    signer: Signer | None = None
    if allowed_signers is not None:
        try:
            signer = verify_manifest(bundle_path, allowed_signers)
        except SigningError as exc:
            errors.append(f"Signature not verified: {exc}")
    elif at_0_6 and (bundle_path / MANIFEST_SIGNATURE_FILENAME).exists():
        warnings.append(
            f"{MANIFEST_SIGNATURE_FILENAME} is present but not verified: pass "
            "--allowed-signers to verify it"
        )

    # ------------------------------------------------------------------ #
    # 13. Code-drift warning (docs/adr/0003, D5) -- never an error, never
    # changes `valid`. By the bundle's format (docs/adr/0007 D8): from 0.6
    # the package hash says whether the code changed, determinate on every
    # install; up to 0.5 git_sha was the invocation's checkout, so it is
    # compared with the current one. Skipped for bundles that predate
    # git_sha (format "0.1").
    # ------------------------------------------------------------------ #
    if at_0_6:
        current_package = _current_package_sha256()
        if bundle_package_sha is None:
            warnings.append(
                "Code-drift check inconclusive: metadata.json records no "
                "package_sha256."
            )
        elif bundle_package_sha != current_package:
            warnings.append(
                f"Code drift: this bundle was written by package_sha256 "
                f"{bundle_package_sha}, but the running package hashes to "
                f"{current_package} (git_sha at writing: {bundle_git_sha}). "
                "Structural validity is unaffected, but a behavioral "
                "comparison against it would not be meaningful without "
                "accounting for this."
            )
    elif bundle_git_sha is not None:
        current_sha, current_dirty = _capture_git_provenance()
        determinate = (
            bundle_git_sha != _GIT_SHA_UNAVAILABLE
            and current_sha != _GIT_SHA_UNAVAILABLE
            and bundle_git_dirty is False
            and current_dirty is False
        )
        if not determinate:
            warnings.append(
                "Code-drift check inconclusive: cannot determine whether "
                "the code has changed since this bundle was written "
                f"(bundle git_sha={bundle_git_sha!r}, "
                f"git_dirty={bundle_git_dirty!r}; current checkout "
                f"git_sha={current_sha!r}, git_dirty={current_dirty!r})."
            )
        elif bundle_git_sha != current_sha:
            warnings.append(
                f"Code drift: this bundle was written at git_sha "
                f"{bundle_git_sha}, but the current checkout is at "
                f"{current_sha}. Structural validity is unaffected -- a "
                "bundle stays valid regardless of code version -- but a "
                "behavioral comparison against it would not be meaningful "
                "without accounting for this."
            )

    return BundleValidationResult(
        valid=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        checked_files=checked_files,
        run_id=run_id,
        bundle_format_version=bundle_format_version,
        manifest_valid=manifest_valid,
        trace_event_count=trace_event_count,
        evaluation_count=evaluation_count,
        policy_verdict=policy_verdict,
        signer=signer,
        refs_era=refs_era,
        plan_sha256=plan_checked,
    )
