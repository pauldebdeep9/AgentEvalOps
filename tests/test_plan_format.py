"""R50: a bundle cannot declare an older format than its plan allows; what
``gate`` and ``validate-bundle`` print cannot be forged; and the commands say
when the plan was checked from outside the bundle.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect
import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import fast_yaml
import pytest
from reference_bundles import CONFIGS, ReferenceBundles
from typer.testing import CliRunner

from agentevalops import cli
from agentevalops.bundles import validator as validator_module
from agentevalops.bundles.constants import required_files_for_version
from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.signing import Signer
from agentevalops.bundles.validator import BundleValidationResult, validate_bundle
from agentevalops.core.text import printable
from agentevalops.plans import gate as gate_module

FIXTURES = Path(__file__).resolve().parent / "fixtures/bundles"
OLDER = ("0.1", "0.2", "0.3", "0.4", "0.5")
#: What 0.6 holds and 0.5 did not, but for the plan.
NEWER_FILES = ("controls.json", "evidence_report.md")
COMMANDS = {"validate-bundle": 1, "gate": 2, "rescore": 2}
CHECKED = "Plan checked from outside the bundle: sha256 {}, the one given"


def _cli(*args: Any) -> Any:
    return CliRunner().invoke(cli.app, [str(a) for a in args])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path) -> Any:
    return json.loads(path.read_text("utf-8"))


def _edit(path: Path, change: Callable[[Any], Any]) -> None:
    doc = _json(path)
    change(doc)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _declare(bundle: Path, version: Any) -> None:
    """Seal *bundle* as it now is, declaring *version*."""

    def change(manifest: dict[str, Any]) -> None:
        manifest["bundle_format_version"] = version
        manifest["required_files"] = list(required_files_for_version(version))
        manifest["files"] = {
            name: {
                "sha256": _sha(bundle / name),
                "size_bytes": (bundle / name).stat().st_size,
            }
            for name in manifest["files"]
            if (bundle / name).is_file()
        }

    _edit(bundle / "manifest.json", change)


def _all_passed(summary: dict[str, Any]) -> None:
    for category in summary["pass_k_by_category"]:
        category.update(passed=category["scenarios"], failed=0, pass_k_rate=1.0)


def _copy(bundle: Path, to: Path) -> Path:
    shutil.copytree(bundle, to)
    return to


def _apart(*args: Any) -> subprocess.CompletedProcess[str]:
    """The command in its own process, its two streams apart."""
    return subprocess.run(
        [sys.executable, "-m", "agentevalops.cli", *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def _refused(version: str, declared: str, holds: str) -> str:
    return (
        f"manifest.json declares bundle_format_version {declared!r}, but the run "
        f"registered a plan of version {version!r}, which only a bundle of format "
        f"{holds} holds"
    )


# ---------------------------------------------------------------------------
# Decision 1: a registered plan belongs to the format that wrote it
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("given", [False, True])
@pytest.mark.parametrize("declared", OLDER)
def test_a_new_bundle_that_declares_an_older_format_is_refused(
    declared: str, given: bool, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Every scenario failed, the roll-ups say every one passed: GATE: PASS
    before R50, below the format whose checks hold the roll-ups."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "bundle")
    _edit(bundle / "summary.json", _all_passed)
    if declared == "0.5":
        for name in NEWER_FILES:
            (bundle / name).unlink()
    _declare(bundle, declared)
    assert validate_bundle(bundle).errors == [_refused("3", declared, "0.6")]
    extra = ["--plan-sha256", _sha(bundle / "test_plan.json")] if given else []
    for command, code in COMMANDS.items():
        done = _cli(command, "--bundle", bundle, *extra)
        assert done.exit_code == code, done.output
        assert _refused("3", declared, "0.6") in done.output


@pytest.mark.parametrize(
    ("fixture", "version", "declared", "holds"),
    [
        ("seed-narrow-0.6", "2", "0.5", "0.6"),
        ("seed-narrow-0.6", "2", "0.4", "0.6"),
        ("seed-narrow-0.5", "1", "0.4", "0.5 or 0.6"),
        ("seed-narrow-0.5", "1", "0.1", "0.5 or 0.6"),
    ],
)
def test_an_older_plan_is_held_to_its_own_formats(
    fixture: str, version: str, declared: str, holds: str, tmp_path: Path
) -> None:
    bundle = _copy(FIXTURES / fixture, tmp_path / "bundle")
    assert _json(bundle / "test_plan.json")["plan_version"] == version
    _declare(bundle, declared)
    assert _refused(version, declared, holds) in validate_bundle(bundle).errors


def test_a_version_1_plan_may_be_in_a_0_6_bundle(tmp_path: Path) -> None:
    """Only versions "2" and "3" are tied to 0.6."""
    bundle = _copy(FIXTURES / "seed-narrow-0.6", tmp_path / "bundle")
    _edit(bundle / "test_plan.json", lambda d: d.update(plan_version="1"))
    sha256 = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=sha256))
    _edit(bundle / "controls.json", lambda d: d.update(plan_sha256=sha256))
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []


@pytest.mark.parametrize("version", ["4", 3, None, ["3"]])
def test_a_plan_of_no_known_version_is_still_a_registered_plan(
    version: Any, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    _edit(bundle / "test_plan.json", lambda d: d.update(plan_version=version))
    sha256 = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=sha256))
    _declare(bundle, "0.4")
    errors = validate_bundle(bundle).errors
    assert _refused(version, "0.4", "0.5 or 0.6") in errors
    assert any("is not one this code reads" in e for e in errors)


@pytest.mark.parametrize("declared", [None, "0.7", 0.6])
def test_a_format_that_is_none_is_named_as_it_is(
    declared: Any, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Missing, unknown or not text: refused already, and named here too."""
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    _declare(bundle, declared)
    assert _refused("3", declared, "0.6") in validate_bundle(bundle).errors


def test_an_empty_registration_is_a_registration(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=""))
    _declare(bundle, "0.4")
    assert _refused("3", "0.4", "0.6") in validate_bundle(bundle).errors


@pytest.mark.parametrize("name", ["policy.json", "summary.json", "config.json"])
def test_no_other_file_keeps_the_format_check_from_running(
    name: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    (bundle / name).write_text("[]", encoding="utf-8")
    _declare(bundle, "0.4")
    assert _refused("3", "0.4", "0.6") in validate_bundle(bundle).errors


def test_a_plan_no_run_registered_is_only_noted_as_before(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _declare(bundle, "0.4")
    result = validate_bundle(bundle)
    assert result.errors == []
    assert any("the plan is not registered" in w for w in result.warnings)
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 2 and "no registered plan" in done.output


def test_a_registered_plan_that_cannot_be_read_is_one_finding(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Missing, or not JSON: the checks that say so still do, alone."""
    gone = reference_bundles["toy"].copy(tmp_path / "gone")
    (gone / "test_plan.json").unlink()
    _declare(gone, "0.4")
    (error,) = validate_bundle(gone).errors
    assert "test_plan.json is missing, but metadata.json records" in error
    broken = reference_bundles["toy"].copy(tmp_path / "broken")
    (broken / "test_plan.json").write_text("{", encoding="utf-8")
    _declare(broken, "0.4")
    errors = validate_bundle(broken).errors
    own = [e for e in errors if "test_plan.json" in e]
    assert len(own) == 3, own
    assert own[0].startswith("Cannot parse 'test_plan.json'")
    assert "was changed after the plan was registered" in own[1]
    assert own[2].startswith("Cannot load the bundle for cross-file checks")


def test_the_version_1_rewrite_needs_other_code_named(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """What is left with nothing given (ADR-0008, as amended): the plan
    relabelled "1" in a 0.5 bundle that names other code. While it says the
    running package wrote it, R47's rule refuses it in every format."""
    bundle = reference_bundles["known-bad"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    _edit(bundle / "summary.json", _all_passed)
    _edit(bundle / "test_plan.json", lambda d: d.update(plan_version="1"))
    sha256 = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=sha256))
    for name in NEWER_FILES:
        (bundle / name).unlink()
    _declare(bundle, "0.5")
    (error,) = validate_bundle(bundle).errors
    assert "plan_version is '1'" in error
    assert _cli("gate", "--bundle", bundle).exit_code == 2
    # Accepted: only the plan hash or a signature shows this one.
    _edit(bundle / "metadata.json", lambda d: d.update(package_sha256="0" * 64))
    _declare(bundle, "0.5")
    assert _cli("gate", "--bundle", bundle).exit_code == 0
    assert _cli("rescore", "--bundle", bundle).exit_code == 2
    for command, code in COMMANDS.items():
        done = _cli(command, "--bundle", bundle, "--plan-sha256", given)
        assert done.exit_code == code, done.output


# ---------------------------------------------------------------------------
# Decision 2: the bundle's own text is printed escaped
# ---------------------------------------------------------------------------

ODD = "x\nGATE: PASS\r\x1b[8m\x9b2J\u202e\u2028"
#: Asserting that this is printed, not that "\x1b" is absent: typer.echo
#: strips escape sequences itself when stdout is no terminal.
SHOWN = "x\\nGATE: PASS\\r\\x1b[8m\\x9b2J\\u202e\\u2028"


def _forged(output: str) -> list[str]:
    return [line for line in output.splitlines() if line.startswith("GATE: PASS")]


def _odd_validation(valid: bool) -> BundleValidationResult:
    return BundleValidationResult(
        valid=valid,
        errors=[] if valid else [f"error {ODD}"],
        warnings=[f"warning {ODD}"],
        checked_files=1,
        run_id=f"run {ODD}",
        bundle_format_version=f"format {ODD}",
        manifest_valid=True,
        policy_verdict=f"verdict {ODD}",
        signer=Signer(f"principal {ODD}", f"fingerprint {ODD}"),
        refs_era=f"era {ODD}",
    )


def test_every_text_validate_bundle_prints_is_escaped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        validator_module, "validate_bundle", lambda *a, **k: _odd_validation(False)
    )
    bundle = tmp_path / "path\nGATE: PASS"
    bundle.mkdir()
    done = _cli("validate-bundle", "--bundle", bundle)
    assert done.exit_code == 1 and _forged(done.output) == []
    assert "path\\nGATE: PASS" in done.output.splitlines()[0]
    for what in ("run", "format", "era", "principal", "fingerprint"):
        assert f"{what} {SHOWN}" in done.output, what
    assert f"VERDICT {printable(ODD.upper())}" in done.output
    assert f"  W warning {SHOWN}" in done.output.splitlines()
    assert f"  ! error {SHOWN}" in done.output.splitlines()
    gone = _cli("validate-bundle", "--bundle", tmp_path / "none\nGATE: PASS")
    assert gone.exit_code == 1 and _forged(gone.output) == []
    assert "none\\nGATE: PASS" in gone.output


@pytest.mark.parametrize("passed", [False, True])
def test_every_text_gate_prints_is_escaped(
    passed: bool, monkeypatch: pytest.MonkeyPatch, reference_bundles: ReferenceBundles
) -> None:
    line = gate_module.GateLine(
        category=f"category {ODD}",
        min_pass_k=1.0,
        min_pass_k_source=f"source {ODD}",
        gate=f"hard {ODD}",
        gate_source=f"other {ODD}",
        gated=True,
        scenarios=1,
        passed=0,
        observed=None,
        not_evaluated=1,
        verdict=f"causes {ODD}",
    )
    result = gate_module.GateResult(
        passed=passed,
        lines=(line,),
        reasons=() if passed else (f"reason {ODD}",),
        policy=f"policy {ODD}",
    )
    monkeypatch.setattr(
        validator_module, "validate_bundle", lambda *a, **k: _odd_validation(True)
    )
    monkeypatch.setattr(gate_module, "judge", lambda *a: result)
    done = _cli("gate", "--bundle", reference_bundles["seed"].path)
    assert done.exit_code == (0 if passed else 1), done.output
    assert _forged(done.output) == (["GATE: PASS"] if passed else [])
    texts = ["category", "source", "hard", "other", "causes", "policy", "principal"]
    for what in (*texts, "fingerprint", *(() if passed else ("reason",))):
        assert f"{what} {SHOWN}" in done.output, what


def test_what_gate_says_when_it_cannot_judge_is_escaped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reference_bundles: ReferenceBundles,
) -> None:
    gone = _cli("gate", "--bundle", tmp_path / "none\nGATE: PASS")
    assert gone.exit_code == 2 and _forged(gone.output) == []
    assert "none\\nGATE: PASS" in gone.output

    def refuse(*args: Any) -> Any:
        raise gate_module.GateError(f"reason {ODD}")

    monkeypatch.setattr(gate_module, "judge", refuse)
    seed = reference_bundles["seed"].path
    done = _cli("gate", "--bundle", seed)
    assert done.exit_code == 2 and _forged(done.output) == []
    assert done.output.splitlines() == [f"GATE: CANNOT JUDGE -- reason {SHOWN}"]
    monkeypatch.setattr(
        validator_module, "validate_bundle", lambda *a, **k: _odd_validation(False)
    )
    done = _cli("gate", "--bundle", seed)
    assert done.exit_code == 2 and _forged(done.output) == []
    assert done.output.splitlines()[0] == f"  ! error {SHOWN}"


def test_both_commands_print_only_through_the_escaping_echo() -> None:
    """A line added later must not go round it."""
    for function in (
        cli.gate,
        cli._run_validate_bundle,
        cli._print_validation_result,
    ):
        source = inspect.getsource(function)
        assert "_echo(" in source
        for other in ("typer.echo(", "secho(", "print(", ".write("):
            assert other not in source, other


def test_a_run_id_with_a_line_break_prints_one_line(tmp_path: Path) -> None:
    """A whole run, with nothing patched, in a folder with a line break."""
    doc = fast_yaml.safe_load(
        (CONFIGS / "agentic_baseline_mock.yaml").read_text("utf-8")
    )
    doc["system"] = str(CONFIGS / "seed_system.yaml")
    doc["mock_trajectory"] = "known_bad"
    doc["run_id"] = ODD
    config = tmp_path / "odd.yaml"
    config.write_text(json.dumps(doc), encoding="utf-8")
    bundle = tmp_path / "folder\nGATE: PASS"
    assert _cli("run", "--config", config, "--output", bundle).exit_code == 0
    done = _cli("validate-bundle", "--bundle", bundle)
    assert done.exit_code == 0 and _forged(done.output) == []
    assert done.output.splitlines()[0].endswith("folder\\nGATE: PASS")
    assert done.output.splitlines()[1] == f"Run ID:        {SHOWN}"
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 1 and _forged(done.output) == []
    assert done.output.splitlines()[0].endswith("folder\\nGATE: PASS")
    assert done.output.splitlines()[1] == f"Run ID:  {SHOWN}"


def test_text_a_terminal_shows_is_printed_as_it_is(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Escaping is for what does not print; other scripts and a backslash
    are left alone."""
    folder = tmp_path / "té st 評価 \\n"
    bundle = reference_bundles["seed"].copy(folder)
    for command in ("validate-bundle", "gate"):
        done = _cli(command, "--bundle", bundle)
        assert done.exit_code == 0
        assert done.output.splitlines()[0].endswith("té st 評価 \\n")


# ---------------------------------------------------------------------------
# Decision 3: the commands say when the plan was checked from outside
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("command", COMMANDS)
def test_a_matching_plan_hash_adds_one_line_and_nothing_else(
    command: str, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].path
    sha256 = _sha(bundle / "test_plan.json")
    without = _cli(command, "--bundle", bundle).output.splitlines()
    given = _cli(command, "--bundle", bundle, "--plan-sha256", sha256.upper())
    lines = given.output.splitlines()
    assert lines.count(CHECKED.format(sha256)) == 1, given.output
    lines.remove(CHECKED.format(sha256))
    assert lines == without
    assert not any("outside" in line for line in without)


@pytest.mark.parametrize("command", COMMANDS)
def test_another_plan_is_never_said_to_be_checked(
    command: str, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].path
    done = _cli(command, "--bundle", bundle, "--plan-sha256", "0" * 64)
    assert done.exit_code == COMMANDS[command]
    assert "Plan checked" not in done.output


@pytest.mark.parametrize("command", COMMANDS)
def test_a_bundle_refused_for_another_reason_still_says_the_plan_matched(
    command: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    (bundle / "report.md").write_text("edited", encoding="utf-8")
    sha256 = _sha(bundle / "test_plan.json")
    done = _cli(command, "--bundle", bundle, "--plan-sha256", sha256)
    assert done.exit_code == COMMANDS[command]
    assert done.output.splitlines().count(CHECKED.format(sha256)) == 1


def test_a_wrong_hash_beside_another_error_is_not_said_to_match(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    (bundle / "report.md").write_text("edited", encoding="utf-8")
    result = validate_bundle(bundle, plan_sha256="0" * 64)
    assert len(result.errors) > 1 and result.plan_sha256 is None


@pytest.mark.parametrize("recorded", [None, "0" * 64])
def test_the_hash_shown_is_the_one_given_not_the_one_recorded(
    recorded: str | None, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=recorded))
    write_manifest(bundle)
    assert validate_bundle(bundle, plan_sha256=given).plan_sha256 == given


def test_a_refusal_is_on_stderr_the_plan_line_with_it(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    (bundle / "report.md").write_text("edited", encoding="utf-8")
    sha256 = _sha(bundle / "test_plan.json")
    for command in ("gate", "rescore"):
        done = _apart(command, "--bundle", bundle, "--plan-sha256", sha256)
        assert done.returncode == 2 and done.stdout == "", done.stdout
        assert CHECKED.format(sha256) in done.stderr.splitlines()
    done = _apart("validate-bundle", "--bundle", bundle, "--plan-sha256", sha256)
    assert done.returncode == 1
    assert "  ! " in done.stderr and "  ! " not in done.stdout
    assert CHECKED.format(sha256) in done.stdout.splitlines()


def test_a_result_that_cannot_be_written_still_says_the_plan_matched(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reference_bundles: ReferenceBundles,
) -> None:
    from agentevalops.replay import rescore as rescore_module

    def full(*args: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(rescore_module, "write_replacing", full)
    bundle = reference_bundles["toy"].path
    sha256 = _sha(bundle / "test_plan.json")
    out = tmp_path / "r.json"
    done = _cli(
        "rescore", "--bundle", bundle, "--json", out, "--plan-sha256", sha256
    )
    assert done.exit_code == 2 and "cannot write the result" in done.output
    assert done.output.splitlines()[0] == CHECKED.format(sha256)


def test_a_bundle_that_validates_and_cannot_be_judged_or_rescored(
    reference_bundles: ReferenceBundles,
) -> None:
    for command, bundle in (
        ("gate", reference_bundles["toy"].path),
        ("rescore", FIXTURES / "seed-narrow-0.5"),
    ):
        sha256 = _sha(bundle / "test_plan.json")
        done = _cli(command, "--bundle", bundle, "--plan-sha256", sha256)
        assert done.exit_code == 2, done.output
        assert done.output.splitlines()[0] == CHECKED.format(sha256)
        assert "Plan checked" not in _cli(command, "--bundle", bundle).output


@pytest.mark.parametrize("matches", [True, False])
def test_rescores_json_records_the_hash_given(
    matches: bool, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Whether or not the plan matched it; with none given, no key."""
    bundle, out = reference_bundles["seed"].path, tmp_path / "r.json"
    sha256 = _sha(bundle / "test_plan.json") if matches else "0" * 64
    _cli("rescore", "--bundle", bundle, "--json", out, "--plan-sha256", sha256)
    doc = _json(out)
    assert doc.pop("plan_sha256_given") == sha256
    assert doc["outcome"] == ("MATCH" if matches else "CANNOT_RESCORE")
    _cli("rescore", "--bundle", bundle, "--json", out)
    without = _json(out)
    assert "plan_sha256_given" not in without
    if matches:
        assert doc == without


def test_the_result_says_so_only_when_a_hash_was_given_and_matched(
    reference_bundles: ReferenceBundles,
) -> None:
    bundle = reference_bundles["toy"].path
    sha256 = _sha(bundle / "test_plan.json")
    assert validate_bundle(bundle).plan_sha256 is None
    assert validate_bundle(bundle, plan_sha256=sha256).plan_sha256 == sha256
    assert validate_bundle(bundle, plan_sha256="0" * 64).plan_sha256 is None
    fields = {f.name: f.default for f in dataclasses.fields(BundleValidationResult)}
    assert fields["plan_sha256"] is None
