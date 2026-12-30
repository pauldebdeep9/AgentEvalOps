"""Rescore: a bundle's verdicts derived again from its own records with the
running code, and compared (docs/adr/0008 R1-R6; R29 (b2)).

MATCH is tested on bundles this code wrote in the session (T1); the golden
fixtures, which an older commit wrote, assert only the verdict line. The
outcome is decided by R3's results and both reports' bytes; CODE_CHANGED by
R2's five items, with the verdict line still reported. Rescore never writes
into a bundle and reads no clock.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from bundle_inputs import reregister
from reference_bundles import (
    KINDS,
    Reference,
    ReferenceBundles,
    edited_seed_data,
    registry_with_broken_pack,
)
from test_bundle_0_6 import _CLAIM
from test_signing import _allowed, _key, home  # noqa: F401 -- home is a fixture
from test_three_records import EVALUATOR, FLIPS, REP, TASK
from typer.testing import CliRunner

from agentevalops import registry as registry_module
from agentevalops.benchmarks.agentic_baseline import adapter as adapter_module
from agentevalops.bundles import manifest as manifest_module
from agentevalops.bundles import serializers as serializers_module
from agentevalops.bundles import writer as writer_module
from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.provenance import package_dir, package_sha256
from agentevalops.bundles.validator import validate_bundle
from agentevalops.catalogue import load_catalogue
from agentevalops.cli import app
from agentevalops.core import schemas as schemas_module
from agentevalops.domain_packs.seed import SeedDomainPack
from agentevalops.evaluators.deterministic import DeterministicEvaluator
from agentevalops.plans import builder as builder_module
from agentevalops.plans import pack_data_sha256, scenarios_sha256
from agentevalops.plans.coverage import COVERAGE_STATES
from agentevalops.registry import KIND_DOMAIN_PACK, KIND_EVALUATOR
from agentevalops.replay import rescore as rescore_module
from agentevalops.replay.rescore import REPORTS

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/bundles"
GOLDEN = ["seed-narrow-0.6", "seed-narrow-known-bad-0.6"]
REPRODUCE = "Verdicts: reproduce -- "


def _rescore(bundle: Path, *extra: str) -> Any:
    return CliRunner().invoke(app, ["rescore", "--bundle", str(bundle), *extra])


def _last(result: Any) -> str:
    return str(result.output).rstrip().splitlines()[-1]


def _hashes(bundle: Path) -> dict[str, str]:
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in bundle.iterdir()
    }


def _with_broken_pack(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The edited pack the carried-preflight run used, registered under its
    own name, so that the run rebuilds as it ran."""
    monkeypatch.setattr(
        registry_module,
        "default_registry",
        registry_with_broken_pack(reference_bundles.broken_pack_data),
    )


# ---------------------------------------------------------------------------
# MATCH: every bundle this code wrote
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_a_bundle_this_code_wrote_rescores_as_a_match(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    if kind == "carried-preflight":
        _with_broken_pack(reference_bundles, monkeypatch)
    result = _rescore(reference_bundles[kind].path)
    assert result.exit_code == 0, result.output
    assert _last(result) == "RESCORE: MATCH"
    assert "Code:    unchanged" in result.output
    assert any(line.startswith(REPRODUCE) for line in result.output.splitlines())
    assert "Files:    every recomputed file is byte-identical" in result.output


def test_a_toy_run_records_no_pack_and_says_so(
    reference_bundles: ReferenceBundles,
) -> None:
    out = _rescore(reference_bundles["toy"].path).output
    assert "pack scenarios_sha256  not compared: no pack recorded" in out
    assert "pack data_sha256       not compared: no pack recorded" in out


def test_what_is_carried_is_listed(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run stopped by its infrastructure is made again from the reason it
    records, through the run's own ``stopped``; one stopped by its
    scenario's preflight is carried as recorded, and named."""
    infra = _rescore(reference_bundles["carried-infra"].path).output
    assert (
        "task run PC5/0, stopped by its infrastructure: the reason it records, "
        "its result made again from it"
    ) in infra
    assert "the agent's output of 3 task run(s), from their agent.terminal" in infra
    _with_broken_pack(reference_bundles, monkeypatch)
    preflight = _rescore(reference_bundles["carried-preflight"].path).output
    assert (
        "the preflight of 4 scenario(s), as summary.json records it; failed: TE3"
        in (preflight)
    )
    assert (
        "task run TE3/0, stopped before the agent finished (environment_defect): "
        "its recorded result"
    ) in preflight
    assert "Verdicts: reproduce -- 7 evaluation(s) over 3 task run(s)" in preflight


# ---------------------------------------------------------------------------
# DIFFER: the careful forger, and a report edited alone
# ---------------------------------------------------------------------------


def _forged(reference_bundles: ReferenceBundles, tmp_path: Path) -> Path:
    """One verdict flipped in all three of its records, the manifest
    re-sealed: validate-bundle cannot see it (ADR-0008 C1)."""
    bundle = reference_bundles["seed"].copy(tmp_path / "forged")
    for flip in FLIPS.values():
        flip(bundle)
    write_manifest(bundle)
    return bundle


def test_the_careful_forger_passes_validation_and_rescore_names_the_verdict(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = _forged(reference_bundles, tmp_path)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 1, result.output
    assert _last(result) == "RESCORE: DIFFER"
    assert "Verdicts: do not reproduce -- " in result.output
    assert f"  ! {TASK}/{REP} {EVALUATOR}: passed recorded " in result.output


@pytest.mark.parametrize("name", REPORTS)
def test_a_report_edited_alone_differs_at_its_first_changed_line(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "edited")
    lines = (bundle / name).read_text("utf-8").split("\n")
    lines[5] = lines[5] + " (edited)"
    (bundle / name).write_text("\n".join(lines), encoding="utf-8")
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 1, result.output
    assert _last(result) == "RESCORE: DIFFER"
    assert f"Reports:  {name} differs at line 6" in result.output
    assert any(line.startswith(REPRODUCE) for line in result.output.splitlines())


# ---------------------------------------------------------------------------
# CODE_CHANGED: each of R2's five items, with the verdict line
# ---------------------------------------------------------------------------


def _code_changed(result: Any, item: str, under: str = "reproduce") -> None:
    """CODE_CHANGED on *item*, still reporting whether the verdicts
    reproduce under the running code (R2)."""
    assert result.exit_code == 3, result.output
    assert "Code:    changed" in result.output
    assert any(
        line.startswith(f"  {item}") and " differs: recorded " in line
        for line in result.output.splitlines()
    ), result.output
    assert any(
        line.startswith(f"Verdicts: {under} -- ") for line in result.output.splitlines()
    ), result.output
    assert _last(result) == (
        f"RESCORE: CODE_CHANGED -- the verdicts {under} under the running code"
    )


@pytest.mark.parametrize("suffix", [".py", ".yaml"])
def test_a_one_byte_change_to_a_package_file_is_code_changed(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
) -> None:
    """The running package is a copy with one byte added to one file."""
    package = tmp_path / "agentevalops"
    shutil.copytree(
        package_dir(), package, ignore=shutil.ignore_patterns("__pycache__")
    )
    target = sorted(package.rglob(f"*{suffix}"))[0]
    target.write_bytes(target.read_bytes() + b"#")
    bundle = reference_bundles["seed"].path
    recorded = json.loads((bundle / "metadata.json").read_text("utf-8"))
    assert package_sha256(package) != recorded["package_sha256"]
    monkeypatch.setattr(
        rescore_module, "package_sha256", lambda: package_sha256(package)
    )
    result = _rescore(bundle)
    _code_changed(result, "package_sha256")
    assert _last(result) == (
        "RESCORE: CODE_CHANGED -- the verdicts reproduce under the running code"
    )


def test_a_pack_data_change_is_code_changed(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def edit(doc: dict[str, Any]) -> None:
        doc["scenarios"][0]["description"] += " Edited."

    data = edited_seed_data(tmp_path, "scenarios.yaml", edit)
    fresh = registry_module.build_default_registry()
    fresh.register(KIND_DOMAIN_PACK, "seed", lambda: SeedDomainPack(data), replace=True)
    monkeypatch.setattr(registry_module, "default_registry", fresh)
    result = _rescore(reference_bundles["seed"].path)
    _code_changed(result, "pack scenarios_sha256")
    _code_changed(result, "pack data_sha256")


def test_a_catalogue_change_is_code_changed(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shipped = [
        Path(str(f)) for f in (package_dir() / "catalogue" / "data").glob("*.yaml")
    ]
    copies = []
    for path in sorted(shipped):
        copy = tmp_path / path.name
        copy.write_bytes(path.read_bytes())
        copies.append(copy)
    copies[0].write_bytes(copies[0].read_bytes() + b"\n# edited\n")
    monkeypatch.setattr(
        rescore_module, "load_catalogue", lambda: load_catalogue(copies)
    )
    _code_changed(_rescore(reference_bundles["seed"].path), "catalogue files")


def test_a_changed_evaluator_id_is_code_changed(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Renamed(DeterministicEvaluator):
        evaluator_id = "deterministic-v2"

    fresh = registry_module.build_default_registry()
    fresh.register(KIND_EVALUATOR, "deterministic", Renamed, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", fresh)
    result = _rescore(reference_bundles["seed"].path)
    _code_changed(result, "evaluator ids")
    assert '"deterministic": "deterministic-v2"' in result.output


# ---------------------------------------------------------------------------
# Cannot rescore (exit 2)
# ---------------------------------------------------------------------------


def test_a_format_0_5_bundle_cannot_be_rescored() -> None:
    result = _rescore(FIXTURES / "seed-narrow-0.5")
    assert result.exit_code == 2, result.output
    assert (
        "RESCORE: CANNOT RESCORE -- format 0.5 predates package_sha256; rescore "
        "needs format 0.6"
    ) in result.output


def test_an_invalid_bundle_cannot_be_rescored(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "invalid")
    (bundle / "summary.json").write_text("{", encoding="utf-8")
    result = _rescore(bundle)
    assert result.exit_code == 2, result.output
    assert "RESCORE: CANNOT RESCORE -- the bundle does not validate" in result.output


def test_a_benchmark_that_is_not_installed_cannot_be_rescored(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "elsewhere")
    config = json.loads((bundle / "config.json").read_text("utf-8"))
    config["benchmark_id"] = "no-such-benchmark"
    (bundle / "config.json").write_text(json.dumps(config, indent=2), encoding="utf-8")
    reregister(bundle)
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 2, result.output
    assert (
        "'no-such-benchmark'" in result.output and "is not installed" in result.output
    )


def test_a_missing_bundle_cannot_be_rescored(tmp_path: Path) -> None:
    result = _rescore(tmp_path / "nothing")
    assert result.exit_code == 2
    assert "RESCORE: CANNOT RESCORE -- bundle path not found" in result.output


# ---------------------------------------------------------------------------
# The golden fixtures: the verdict line only (ADR-0008 T1)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", GOLDEN)
def test_the_golden_fixtures_verdicts_reproduce(name: str) -> None:
    """Written at 40da4b7: every later commit changes the code, so only the
    verdict line is asserted, never the outcome."""
    result = _rescore(FIXTURES / name)
    assert (
        "Verdicts: reproduce -- 10 evaluation(s) over 4 task run(s), the summary's "
        "counts and pass^k, the policy verdict and the controls"
    ) in result.output.splitlines()


# ---------------------------------------------------------------------------
# Read-only, outside the bundle, and no clock
# ---------------------------------------------------------------------------


def test_rescore_never_writes_into_the_bundle(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    bundle = reference_bundles["seed"].path
    before = _hashes(bundle)
    out, report = tmp_path / "out", tmp_path / "rescore.json"
    result = _rescore(bundle, "--json", str(report), "--output", str(out))
    assert result.exit_code == 0, result.output
    assert _hashes(bundle) == before
    written = sorted(p.name for p in out.iterdir())
    assert "manifest.json" not in written and "test_plan.json" not in written
    for name in written:
        assert (out / name).read_bytes() == (bundle / name).read_bytes(), name
    doc = json.loads(report.read_text("utf-8"))
    assert doc["outcome"] == "MATCH" and doc["exit_code"] == 0
    assert doc["layer"] == "evaluation" and doc["verdicts_reproduce"] is True


@pytest.mark.parametrize("flag", ["--json", "--output"])
@pytest.mark.parametrize("inner", ["sub/target", "."])
def test_a_target_inside_the_bundle_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, flag: str, inner: str
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    before = _hashes(bundle)
    result = _rescore(bundle, flag, str(bundle / inner))
    assert result.exit_code == 2, result.output
    assert f"RESCORE: CANNOT RESCORE -- {flag} " in result.output
    assert "is inside the bundle" in result.output
    assert _hashes(bundle) == before and not (bundle / "sub").exists()


def test_an_output_folder_that_is_not_empty_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    out = tmp_path / "out"
    out.mkdir()
    (out / "mine.txt").write_text("keep", encoding="utf-8")
    result = _rescore(reference_bundles["toy"].path, "--output", str(out))
    assert result.exit_code == 2
    assert "must be a new or empty folder" in result.output
    assert [p.name for p in out.iterdir()] == ["mine.txt"]


class _Stopped(datetime):
    """A clock that must not be read."""

    @classmethod
    def now(cls, tz: Any = None) -> Any:
        raise AssertionError("rescore read the clock")


def test_two_rescores_agree_and_no_clock_is_read(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    """Every clock the package reads, made to fail: rescore still gives the
    same text, JSON and files. The typed loader's cache of type hints,
    warmed by the first rescore, is cleared afterwards, so the stand-in
    clock cannot outlive the test."""
    bundle = reference_bundles["known-bad"].path

    def once(label: str) -> tuple[str, str, dict[str, bytes]]:
        out, report = tmp_path / f"out-{label}", tmp_path / f"{label}.json"
        result = _rescore(bundle, "--json", str(report), "--output", str(out))
        assert result.exit_code == 0, result.output
        files = {p.name: p.read_bytes() for p in out.iterdir()}
        return result.output, report.read_text("utf-8"), files

    first, second = once("first"), once("second")
    request.addfinalizer(serializers_module._hints.cache_clear)
    for module in (schemas_module, builder_module, manifest_module, writer_module):
        monkeypatch.setattr(module, "datetime", _Stopped)
    stopped_clock = once("no-clock")
    assert first == second == stopped_clock


# ---------------------------------------------------------------------------
# What a MATCH cannot see, and a signature can (ADR-0008 E)
# ---------------------------------------------------------------------------


def test_a_consistent_edit_of_the_records_rescores_as_a_match_and_breaks_a_signature(
    reference_bundles: ReferenceBundles,
    home: Path,  # noqa: F811
) -> None:
    """A recorded tool call edited, every derived file brought into line from
    rescore's own --output, the manifest re-sealed: validate-bundle passes
    and rescore says MATCH -- both claims paragraphs say so -- and only the
    signature made before the edit shows it."""
    bundle = reference_bundles["seed"].copy(home / "bundle")
    key = _key(home, "alice")
    signed = CliRunner().invoke(
        app, ["sign", "--bundle", str(bundle), "--key", str(key)]
    )
    assert signed.exit_code == 0, signed.output
    allowed = _allowed(home, alice=key)
    assert validate_bundle(bundle, allowed_signers=allowed).errors == []

    path = bundle / "tool_calls.jsonl"
    records = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    for record in records:
        if (record["task_id"], record["tool_name"]) == ("TE1", "status_update"):
            record["arguments"]["decision"] = "rejected"
            record["arguments"]["reason_codes"] = ["INC-OVER"]
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records),
        encoding="utf-8",
    )
    write_manifest(bundle)
    derived = home / "derived"
    moved = _rescore(bundle, "--output", str(derived))
    assert moved.exit_code == 1, moved.output
    assert "  ! TE1/0 " in moved.output

    for file in derived.iterdir():
        (bundle / file.name).write_bytes(file.read_bytes())
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    assert _rescore(bundle).exit_code == 0
    unsigned = validate_bundle(bundle, allowed_signers=allowed)
    assert any(e.startswith("Signature not verified") for e in unsigned.errors)


# ---------------------------------------------------------------------------
# The wording guard (ADR-0005 D10, ADR-0007 D7) over rescore's output
# ---------------------------------------------------------------------------


def test_rescore_output_makes_no_claim(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed: Reference = reference_bundles["seed"]
    outputs = []
    for name, bundle in (
        ("match", seed.path),
        ("differ", _forged(reference_bundles, tmp_path)),
        ("legacy", FIXTURES / "seed-narrow-0.5"),
        ("golden", FIXTURES / GOLDEN[1]),
    ):
        report = tmp_path / f"{name}.json"
        result = _rescore(bundle, "--json", str(report))
        outputs.append(result.output)
        if report.exists():
            outputs.append(report.read_text("utf-8"))
    for text in outputs:
        assert not _CLAIM.search(text), text
        assert "ai verify" not in text.lower()


# ---------------------------------------------------------------------------
# What decides, one result at a time; what is only shown (R3)
# ---------------------------------------------------------------------------


def _resealed(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str, change: Any
) -> Path:
    bundle = reference_bundles["seed"].copy(tmp_path / "edited")
    doc = json.loads((bundle / name).read_text("utf-8"))
    change(doc)
    (bundle / name).write_text(json.dumps(doc, indent=2), encoding="utf-8")
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    return bundle


def _control_state(doc: dict[str, Any]) -> None:
    doc["controls"][0]["state"] = "uncovered"


def _control_dropped(doc: dict[str, Any]) -> None:
    del doc["controls"][0]


def _policy_verdict(doc: dict[str, Any]) -> None:
    doc["verdict"] = "fail"


def _summary_pass_k(doc: dict[str, Any]) -> None:
    # A roll-up's bootstrap interval: R43's validation holds every count to
    # the verdicts, and leaves the interval, which only rescore remakes.
    doc["pass_k_by_category"][0]["interval"]["low"] += 0.01


@pytest.mark.parametrize(
    ("name", "change", "named"),
    [
        (
            "controls.json",
            _control_state,
            "  ! control mgf-agentic:1.1.3: state recorded ",
        ),
        (
            "controls.json",
            _control_dropped,
            "  ! control mgf-agentic:1.1.3: present recorded false, rescored true",
        ),
        ("policy.json", _policy_verdict, "  ! policy: verdict recorded "),
        (
            "summary.json",
            _summary_pass_k,
            "  ! summary: pass_k_by_category recorded ",
        ),
    ],
)
def test_each_result_r3_names_decides_on_its_own(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    name: str,
    change: Any,
    named: str,
) -> None:
    result = _rescore(_resealed(reference_bundles, tmp_path, name, change))
    assert result.exit_code == 1, result.output
    assert named in result.output
    assert _last(result) == "RESCORE: DIFFER"


def test_notes_and_formatting_are_shown_and_do_not_decide(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """A note edited in both records that carry it, and evaluations.json
    re-indented: listed, and still a MATCH."""
    bundle = reference_bundles["seed"].copy(tmp_path / "noted")
    for name in ("evaluations.json", "summary.json"):
        path = bundle / name
        doc = json.loads(path.read_text("utf-8"))
        entries = (
            doc if name == "evaluations.json" else doc["task_results"][0]["evaluations"]
        )
        entries[0]["notes"] = "rewritten"
        path.write_text(json.dumps(doc, indent=4), encoding="utf-8")
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 0, result.output
    assert "  note: TE1/0 deterministic-v1: notes recorded rewritten, rescored " in (
        result.output
    )
    assert "Files:    differing in bytes: evaluations.json, summary.json" in (
        result.output
    )


# ---------------------------------------------------------------------------
# CODE_CHANGED still names the verdicts that moved (R2)
# ---------------------------------------------------------------------------


def test_code_changed_still_names_the_verdicts_that_moved(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bundle = _forged(reference_bundles, tmp_path)
    monkeypatch.setattr(rescore_module, "package_sha256", lambda: "0" * 64)
    result = _rescore(bundle)
    _code_changed(result, "package_sha256", under="do not reproduce")
    assert f"  ! {TASK}/{REP} {EVALUATOR}: passed recorded " in result.output


def test_an_evaluator_whose_id_is_its_kind_is_still_compared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Written with an evaluator whose id equals its kind, rescored with a
    new id for it: R2's fifth item sees it."""

    class Plain(DeterministicEvaluator):
        evaluator_id = "deterministic"

    class Renamed(DeterministicEvaluator):
        evaluator_id = "deterministic-v2"

    written = registry_module.build_default_registry()
    written.register(KIND_EVALUATOR, "deterministic", Plain, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", written)
    bundle = tmp_path / "plain"
    run = CliRunner().invoke(
        app,
        [
            "run",
            "--config",
            str(ROOT / "configs/toy_smoke.yaml"),
            "--output",
            str(bundle),
        ],
    )
    assert run.exit_code == 0, run.output
    assert _rescore(bundle).exit_code == 0
    rescored = registry_module.build_default_registry()
    rescored.register(KIND_EVALUATOR, "deterministic", Renamed, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", rescored)
    _code_changed(_rescore(bundle), "evaluator ids")


# ---------------------------------------------------------------------------
# An undeclared run on a pack: the pack is compared, never skipped
# ---------------------------------------------------------------------------


def _packed(data: Path | None) -> registry_module.Registry:
    from agentevalops.benchmarks.agentic_baseline import AgenticBaselineBenchmark
    from agentevalops.registry import KIND_BENCHMARK

    fresh = registry_module.build_default_registry()
    fresh.register(
        KIND_BENCHMARK,
        "packed-baseline",
        lambda scenarios=None: AgenticBaselineBenchmark(
            SeedDomainPack(data), scenarios=scenarios
        ),
    )
    return fresh


def test_an_undeclared_run_on_a_pack_has_its_pack_compared(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import fast_yaml

    monkeypatch.setattr(registry_module, "default_registry", _packed(None))
    doc = fast_yaml.safe_load(
        (ROOT / "configs/agentic_baseline_mock.yaml").read_text("utf-8")
    )
    del doc["system"]
    doc["benchmark_id"] = "packed-baseline"
    doc["benchmark_options"] = {"scenarios": ["TE1", "TC1"]}
    config = tmp_path / "run.yaml"
    config.write_text(fast_yaml.safe_dump(doc), encoding="utf-8")
    bundle = tmp_path / "undeclared"
    run = CliRunner().invoke(
        app, ["run", "--config", str(config), "--output", str(bundle)]
    )
    assert run.exit_code == 0, run.output
    same = _rescore(bundle)
    assert same.exit_code == 0, same.output
    assert "  pack scenarios_sha256  same" in same.output
    assert "  pack data_sha256       same" in same.output

    def edit(doc: dict[str, Any]) -> None:
        doc["scenarios"][0]["description"] += " Edited."

    monkeypatch.setattr(
        registry_module,
        "default_registry",
        _packed(edited_seed_data(tmp_path, "scenarios.yaml", edit)),
    )
    moved = _rescore(bundle)
    _code_changed(moved, "pack scenarios_sha256")
    _code_changed(moved, "pack data_sha256")


def test_the_json_result_says_no_pack_was_recorded(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    report = tmp_path / "toy.json"
    assert _rescore(reference_bundles["toy"].path, "--json", str(report)).exit_code == 0
    items = {i["item"]: i for i in json.loads(report.read_text("utf-8"))["provenance"]}
    for name in ("pack scenarios_sha256", "pack data_sha256"):
        assert items[name]["status"] == "not compared"
        assert items[name]["note"] == "not compared: no pack recorded"


# ---------------------------------------------------------------------------
# Cannot rescore: never a traceback, never DIFFER's exit
# ---------------------------------------------------------------------------


def test_a_pack_that_is_not_installed_cannot_be_rescored(
    reference_bundles: ReferenceBundles,
) -> None:
    result = _rescore(reference_bundles["carried-preflight"].path)
    assert result.exit_code == 2, result.output
    assert "seed-te3-broken" in result.output and "not installed" in result.output


def test_a_record_without_its_time_cannot_be_rescored(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Loaded, it would take the clock's time; rescore reads no clock."""
    bundle = reference_bundles["seed"].copy(tmp_path / "timeless")
    path = bundle / "tool_calls.jsonl"
    lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
    del lines[0]["timestamp"]
    path.write_text("".join(json.dumps(r) + "\n" for r in lines), encoding="utf-8")
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 2, result.output
    assert "tool_calls.jsonl line 1 records no timestamp" in result.output


@pytest.mark.parametrize(
    ("name", "edit"),
    [
        ("metadata.json", "created_at"),
        ("replay_command.txt", "not utf-8"),
    ],
)
def test_an_error_after_validation_is_cannot_rescore(
    reference_bundles: ReferenceBundles, tmp_path: Path, name: str, edit: str
) -> None:
    """Fail-first: these raised a traceback and exited 1, DIFFER's code."""
    bundle = reference_bundles["seed"].copy(tmp_path / "broken")
    path = bundle / name
    if edit == "created_at":
        doc = json.loads(path.read_text("utf-8"))
        doc["created_at"] = "not a date"
        path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    else:
        path.write_bytes(path.read_bytes() + b"\xff")
    write_manifest(bundle)
    errors = validate_bundle(bundle).errors
    if edit == "created_at":
        # R43: validation loads metadata.json as rescore does, so it refuses
        # what rescore could not read -- one answer, and still no traceback.
        assert any(e.startswith("metadata.json") for e in errors), errors
    else:
        assert errors == []
    report = tmp_path / "result.json"
    result = _rescore(bundle, "--json", str(report))
    assert result.exit_code == 2, result.output
    assert "RESCORE: CANNOT RESCORE -- " in result.output
    assert "Traceback" not in result.output
    doc = json.loads(report.read_text("utf-8"))
    assert doc["outcome"] == "CANNOT_RESCORE" and doc["exit_code"] == 2


def test_rescore_never_builds_or_runs_a_runner(
    reference_bundles: ReferenceBundles, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentevalops.registry import KIND_RUNNER

    def no_runner(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("rescore built a runner")

    fresh = registry_module.build_default_registry()
    fresh.register(KIND_RUNNER, "mock", no_runner, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", fresh)
    result = _rescore(reference_bundles["seed"].path)
    assert result.exit_code == 0, result.output


# ---------------------------------------------------------------------------
# Stopped or finished, from the records (R6)
# ---------------------------------------------------------------------------


def test_a_relabel_with_its_terminal_event_deleted_is_carried_and_named(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """The known limit, which the MATCH paragraph describes: a finished run
    relabelled as stopped by its configuration, with its agent.terminal
    event deleted and every derived record made to match, validates; with
    no terminal event, rescore carries it -- named -- and says MATCH. Only a
    signature made when the bundle was written shows the edit."""
    from test_carried_results import _relabel_as_stopped

    bundle = reference_bundles["seed"].copy(tmp_path / "relabelled")
    _relabel_as_stopped(bundle, "TE1", drop_terminal=True)
    out = tmp_path / "derived"
    first = _rescore(bundle, "--output", str(out))
    for file in out.iterdir():
        (bundle / file.name).write_bytes(file.read_bytes())
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 0, (first.output, result.output)
    assert (
        "task run TE1/0, stopped before the agent finished (configuration): its "
        "recorded result"
    ) in result.output


# ---------------------------------------------------------------------------
# Writing outside the bundle: by file identity, never through an inode
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", ["--json", "--output"])
def test_a_symlink_into_the_bundle_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, flag: str
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    link = tmp_path / "link"
    link.symlink_to(bundle, target_is_directory=True)
    before = _hashes(bundle)
    result = _rescore(bundle, flag, str(link / "target"))
    assert result.exit_code == 2, result.output
    assert "is inside the bundle" in result.output
    assert _hashes(bundle) == before


@pytest.mark.parametrize("flag", ["--json", "--output"])
def test_a_dot_dot_path_into_the_bundle_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, flag: str
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    (tmp_path / "beside").mkdir()
    result = _rescore(bundle, flag, str(tmp_path / "beside" / ".." / "bundle" / "x"))
    assert result.exit_code == 2, result.output
    assert "is inside the bundle" in result.output


@pytest.mark.parametrize("flag", ["--json", "--output"])
def test_a_differently_cased_path_into_the_bundle_is_refused(
    reference_bundles: ReferenceBundles, tmp_path: Path, flag: str
) -> None:
    """Fail-first: compared by spelling, BUNDLE/x got past the check on a
    case-insensitive disk and rescore wrote into the bundle."""
    bundle = reference_bundles["toy"].copy(tmp_path / "Bundle")
    if not (tmp_path / "BUNDLE").exists():
        pytest.skip("this disk is case-sensitive: BUNDLE is another folder")
    before = _hashes(bundle)
    result = _rescore(bundle, flag, str(tmp_path / "BUNDLE" / "summary.json"))
    assert result.exit_code == 2, result.output
    assert "is inside the bundle" in result.output
    assert _hashes(bundle) == before


def test_a_hard_link_to_a_bundle_file_is_never_written_through(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Fail-first: --json rewrote the inode it shared with report.md."""
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    link = tmp_path / "result.json"
    link.hardlink_to(bundle / "report.md")
    before = _hashes(bundle)
    result = _rescore(bundle, "--json", str(link))
    assert result.exit_code == 2, result.output
    assert "is one of the bundle's files by another name" in result.output
    assert _hashes(bundle) == before


def test_write_replacing_replaces_a_hard_link_instead_of_writing_through(
    tmp_path: Path,
) -> None:
    from agentevalops.replay.rescore import write_replacing

    original = tmp_path / "original"
    original.write_text("keep", encoding="utf-8")
    link = tmp_path / "link"
    link.hardlink_to(original)
    write_replacing(link, b"new")
    assert original.read_text("utf-8") == "keep"
    assert link.read_bytes() == b"new"


@pytest.mark.parametrize("where", ["inside-output", "a-folder", "no-folder"])
def test_a_json_target_that_cannot_be_written_is_refused_before_rescoring(
    reference_bundles: ReferenceBundles, tmp_path: Path, where: str
) -> None:
    out = tmp_path / "out"
    target = {
        "inside-output": out / "result.json",
        "a-folder": tmp_path,
        "no-folder": tmp_path / "missing" / "result.json",
    }[where]
    result = _rescore(
        reference_bundles["toy"].path, "--output", str(out), "--json", str(target)
    )
    assert result.exit_code == 2, result.output
    assert "Verdicts:" not in result.output
    assert not out.exists()


def test_control_characters_in_the_bundle_reach_no_terminal(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """A report line hiding the outcome line with a terminal escape is
    printed escaped."""
    bundle = reference_bundles["toy"].copy(tmp_path / "escaped")
    lines = (bundle / "report.md").read_text("utf-8").split("\n")
    lines[5] = "RESCORE: MATCH\x1b[8m"
    (bundle / "report.md").write_text("\n".join(lines), encoding="utf-8")
    write_manifest(bundle)
    result = _rescore(bundle)
    assert result.exit_code == 1, result.output
    assert "\x1b" not in result.output
    assert "recorded: RESCORE: MATCH\\x1b[8m" in result.output


class _Packless:
    """The packed benchmark, without its pack."""

    def __init__(self, scenarios: Any = None) -> None:
        from agentevalops.benchmarks.agentic_baseline import AgenticBaselineBenchmark

        self._inner = AgenticBaselineBenchmark(SeedDomainPack(), scenarios=scenarios)

    def __getattr__(self, name: str) -> Any:
        if name == "pack":
            raise AttributeError(name)
        return getattr(self._inner, name)


def _undeclared_run(tmp_path: Path, pack: Any, monkeypatch: pytest.MonkeyPatch) -> Path:
    import fast_yaml

    from agentevalops.benchmarks.agentic_baseline import AgenticBaselineBenchmark
    from agentevalops.registry import KIND_BENCHMARK

    fresh = registry_module.build_default_registry()
    fresh.register(
        KIND_BENCHMARK,
        "packed-baseline",
        lambda scenarios=None: AgenticBaselineBenchmark(pack(), scenarios=scenarios),
    )
    monkeypatch.setattr(registry_module, "default_registry", fresh)
    doc = fast_yaml.safe_load(
        (ROOT / "configs/agentic_baseline_mock.yaml").read_text("utf-8")
    )
    del doc["system"]
    doc["benchmark_id"] = "packed-baseline"
    doc["benchmark_options"] = {"scenarios": ["TE1"]}
    config = tmp_path / "run.yaml"
    config.write_text(fast_yaml.safe_dump(doc), encoding="utf-8")
    bundle = tmp_path / "bundle"
    run = CliRunner().invoke(
        app, ["run", "--config", str(config), "--output", str(bundle)]
    )
    assert run.exit_code == 0, run.output
    return bundle


def test_a_pack_with_no_data_hash_on_either_side_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pack that is not DataHashed, written and rescored: the one lookup
    of a pack's data hash, which the plan builder and rescore share, finds
    none on either side."""
    monkeypatch.setattr(builder_module, "pack_data_sha256", lambda pack: None)
    monkeypatch.setattr(rescore_module, "pack_data_sha256", lambda pack: None)
    bundle = _undeclared_run(tmp_path, SeedDomainPack, monkeypatch)
    plan = json.loads((bundle / "test_plan.json").read_text("utf-8"))
    assert plan["pack"]["data_sha256"] is None
    result = _rescore(bundle)
    assert result.exit_code == 0, result.output
    assert (
        "  pack data_sha256       not compared: neither pack has a data hash"
        in result.output
    )
    assert "  pack scenarios_sha256  same" in result.output


def test_a_recorded_pack_the_installed_benchmark_lacks_cannot_be_rescored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from agentevalops.registry import KIND_BENCHMARK

    bundle = _undeclared_run(tmp_path, SeedDomainPack, monkeypatch)
    packless = registry_module.build_default_registry()
    packless.register(KIND_BENCHMARK, "packed-baseline", _Packless)
    monkeypatch.setattr(registry_module, "default_registry", packless)
    result = _rescore(bundle)
    assert result.exit_code == 2, result.output
    assert (
        "the bundle records pack 'seed', but the installed benchmark" in result.output
    )


# ---------------------------------------------------------------------------
# A control new to the running catalogue is shown, not counted (R44; ADR-0008)
# ---------------------------------------------------------------------------

NEW_FILE = "addendum-1.0.yaml"
NEW_CONTROL = "addendum:1.1"
MGF_FILE = "mgf-agentic-1.5.yaml"
#: In the shipped catalogue: one no seed scenario cites, one several do.
UNCITED, CITED = "mgf-agentic:2.1.1", "mgf-agentic:2.3.2"
#: One no seed scenario cites from each shipped file, whatever its place in
#: the bundle's list of files.
UNCITED_BY_FILE = [
    UNCITED,
    "starter-kit:risk.undesirable-content",
    "testing-framework:1.1.1",
]


def _catalogue_copy(tmp_path: Path) -> Path:
    folder = tmp_path / "catalogue"
    folder.mkdir()
    for path in (package_dir() / "catalogue" / "data").glob("*.yaml"):
        (folder / path.name).write_bytes(path.read_bytes())
    return folder


def _with_new_file(folder: Path) -> tuple[str, str]:
    """One more source file, holding one control no scenario cites."""
    import fast_yaml

    source = {
        "id": "addendum",
        "title": "A Test Document",
        "publisher": "Test Publisher",
        "version": "1.0",
        "published": "2026-01-15",
        "url": "https://example.test/doc.pdf",
        "sha256": "a" * 64,
        "retrieved_on": "2026-10-31",
        "ip_posture": "identifiers-and-own-labels",
    }
    control = {
        "id": NEW_CONTROL,
        "kind": "section",
        "locator": "1.1",
        "label": "Our own label for section one",
    }
    (folder / NEW_FILE).write_text(
        fast_yaml.safe_dump({"source": source, "controls": [control]}),
        encoding="utf-8",
    )
    return NEW_FILE, NEW_CONTROL


def _with_appended_control(folder: Path) -> tuple[str, str]:
    """One control no scenario cites, appended to a shipped file."""
    path = folder / MGF_FILE
    path.write_text(
        path.read_text("utf-8").rstrip("\n")
        + "\n\n  - id: mgf-agentic:99.1\n    kind: section\n"
        '    locator: "99.1"\n    label: Our own label for a later section\n',
        encoding="utf-8",
    )
    return MGF_FILE, "mgf-agentic:99.1"


def _running(monkeypatch: pytest.MonkeyPatch, folder: Path) -> Any:
    """Make the catalogue in *folder* the running one."""
    catalogue = load_catalogue(sorted(folder.glob("*.yaml")))
    monkeypatch.setattr(rescore_module, "load_catalogue", lambda: catalogue)
    return catalogue


def _controls_edited(bundle: Path, change: Any) -> Path:
    path = bundle / "controls.json"
    doc = json.loads(path.read_text("utf-8"))
    change(doc)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    return bundle


def _drop(doc: dict[str, Any], control_id: str) -> None:
    kept = [c for c in doc["controls"] if c["id"] != control_id]
    assert len(kept) == len(doc["controls"]) - 1
    doc["controls"] = kept


def _reseal_file(doc: dict[str, Any], name: str) -> None:
    (entry,) = [f for f in doc["catalogue"]["files"] if f["name"] == name]
    entry["sha256"] = "0" * 64


def _shown_line(name: str, count: int = 1) -> str:
    return (
        f"  note: catalogue file {name}: {count} control(s) with no row in "
        "the bundle, the file not recorded by the bundle under its present sha256, "
        "and no scenario of the running pack citing them (shown, do not decide)"
    )


@pytest.mark.parametrize("add", [_with_new_file, _with_appended_control])
@pytest.mark.parametrize("name", GOLDEN)
def test_a_new_uncited_control_is_shown_and_does_not_decide(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, add: Any
) -> None:
    """Fail-first: one uncited control added to the catalogue made every
    older bundle's verdicts read as not reproducing."""
    folder = _catalogue_copy(tmp_path)
    file, control_id = add(folder)
    _running(monkeypatch, folder)
    report = tmp_path / "result.json"
    result = _rescore(FIXTURES / name, "--json", str(report))
    _code_changed(result, "catalogue files")
    assert f"{REPRODUCE}10 evaluation(s) over 4 " in result.output
    assert _shown_line(file) in result.output.splitlines()
    for text in (result.output, report.read_text("utf-8")):
        assert not _CLAIM.search(text) and "ai verify" not in text.lower()
    doc = json.loads(report.read_text("utf-8"))
    assert doc["verdicts_reproduce"] is True and doc["verdicts_moved"] == []
    assert doc["controls_without_a_row"] == [{"file": file, "controls": [control_id]}]


def test_new_controls_are_counted_by_file(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """In file-name order, which here is not the control ids' order."""
    folder = _catalogue_copy(tmp_path)
    _with_new_file(folder)
    (folder / NEW_FILE).rename(folder / "zz-addendum.yaml")
    _with_appended_control(folder)
    path = folder / MGF_FILE
    path.write_text(
        path.read_text("utf-8") + "\n  - id: mgf-agentic:99.2\n    kind: section\n"
        '    locator: "99.2"\n    label: Our own label for another section\n',
        encoding="utf-8",
    )
    _running(monkeypatch, folder)
    result = _rescore(reference_bundles["toy"].path)
    _code_changed(result, "catalogue files")
    lines = [
        line
        for line in result.output.splitlines()
        if line.startswith("  note: catalogue file ")
    ]
    assert lines == [_shown_line(MGF_FILE, 2), _shown_line("zz-addendum.yaml")]


def test_a_match_shows_no_new_control(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    report = tmp_path / "result.json"
    result = _rescore(reference_bundles["seed"].path, "--json", str(report))
    assert result.exit_code == 0, result.output
    assert "with no row in the bundle" not in result.output
    doc = json.loads(report.read_text("utf-8"))
    assert doc["controls_without_a_row"] == []


@pytest.mark.parametrize("control_id", UNCITED_BY_FILE)
def test_a_deleted_row_of_a_recorded_file_decides(
    reference_bundles: ReferenceBundles, tmp_path: Path, control_id: str
) -> None:
    """Guards (b): the bundle records the file with the same sha256, so a
    control of it that is missing was deleted, though no scenario cites
    it."""
    bundle = _controls_edited(
        reference_bundles["seed"].copy(tmp_path / "bundle"),
        lambda doc: _drop(doc, control_id),
    )
    result = _rescore(bundle)
    assert result.exit_code == 1, result.output
    assert _last(result) == "RESCORE: DIFFER"
    assert f"  ! control {control_id}: present recorded false, rescored true" in (
        result.output
    )


@pytest.mark.parametrize("control_id", UNCITED_BY_FILE)
def test_a_deleted_row_of_a_file_recorded_among_changed_ones_decides(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    control_id: str,
) -> None:
    """Guards (b) under CODE_CHANGED: another file is new, but the deleted
    row's own file is recorded as it is -- whatever else its entry says."""
    folder = _catalogue_copy(tmp_path)
    _with_new_file(folder)
    _running(monkeypatch, folder)

    def change(doc: dict[str, Any]) -> None:
        _drop(doc, control_id)
        for entry in doc["catalogue"]["files"]:
            entry["remark"] = "edited"

    bundle = _controls_edited(
        reference_bundles["seed"].copy(tmp_path / "bundle"), change
    )
    result = _rescore(bundle)
    _code_changed(result, "catalogue files", under="do not reproduce")
    assert f"  ! control {control_id}: present recorded false" in result.output
    assert f"  ! control {NEW_CONTROL}:" not in result.output
    assert _shown_line(NEW_FILE) in result.output.splitlines()


def test_a_file_recorded_under_another_name_is_new(
    reference_bundles: ReferenceBundles,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """(b) reads the name and the sha256 together: the new file's bytes
    recorded under another name, and its name with other bytes, are not
    it."""
    folder = _catalogue_copy(tmp_path)
    _with_new_file(folder)
    sha = dict(_running(monkeypatch, folder).files)[NEW_FILE]

    def change(doc: dict[str, Any]) -> None:
        doc["catalogue"]["files"] += [
            {"name": "other.yaml", "sha256": sha},
            {"name": NEW_FILE, "sha256": "0" * 64},
        ]

    bundle = _controls_edited(
        reference_bundles["seed"].copy(tmp_path / "bundle"), change
    )
    result = _rescore(bundle)
    _code_changed(result, "catalogue files")
    assert _shown_line(NEW_FILE) in result.output.splitlines()


def test_a_deleted_cited_control_decides_whatever_its_file_says(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Guards (a): the file's recorded sha256 is edited too, so it reads as
    changed, but the control carries verdicts."""

    def change(doc: dict[str, Any]) -> None:
        _drop(doc, CITED)
        _reseal_file(doc, MGF_FILE)

    bundle = _controls_edited(
        reference_bundles["seed"].copy(tmp_path / "bundle"), change
    )
    result = _rescore(bundle)
    _code_changed(result, "catalogue files", under="do not reproduce")
    assert f"  ! control {CITED}: present recorded false, rescored true" in (
        result.output
    )


def test_a_deleted_uncited_row_with_its_file_edited_reads_as_new(
    reference_bundles: ReferenceBundles,
    home: Path,  # noqa: F811
) -> None:
    """Accepted (R44, decision 5): the row was not_in_pack, so nothing about
    the run is hidden; the outcome is CODE_CHANGED, the output names the
    file, and a signature made before the edit fails."""
    bundle = reference_bundles["seed"].copy(home / "bundle")
    key = _key(home, "alice")
    signed = CliRunner().invoke(
        app, ["sign", "--bundle", str(bundle), "--key", str(key)]
    )
    assert signed.exit_code == 0, signed.output
    allowed = _allowed(home, alice=key)
    assert validate_bundle(bundle, allowed_signers=allowed).errors == []

    def change(doc: dict[str, Any]) -> None:
        (row,) = [c for c in doc["controls"] if c["id"] == UNCITED]
        assert row["state"] == "not_in_pack"
        _drop(doc, UNCITED)
        _reseal_file(doc, MGF_FILE)

    _controls_edited(bundle, change)
    result = _rescore(bundle)
    _code_changed(result, "catalogue files")
    assert _shown_line(MGF_FILE) in result.output.splitlines()
    unsigned = validate_bundle(bundle, allowed_signers=allowed)
    assert any(e.startswith("Signature not verified") for e in unsigned.errors)


def test_a_control_only_in_the_bundle_decides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The running catalogue lost one control of a file: what it no longer
    holds still decides, as before R44."""
    import fast_yaml

    folder = _catalogue_copy(tmp_path)
    path = folder / MGF_FILE
    doc = fast_yaml.safe_load(path.read_text("utf-8"))
    doc["controls"] = [c for c in doc["controls"] if c["id"] != UNCITED]
    for control in doc["controls"]:
        control["links"] = [t for t in control.get("links") or [] if t != UNCITED]
    path.write_text(fast_yaml.safe_dump(doc), encoding="utf-8")
    _running(monkeypatch, folder)
    result = _rescore(FIXTURES / GOLDEN[0])
    _code_changed(result, "catalogue files", under="do not reproduce")
    assert f"  ! control {UNCITED}: present recorded true, rescored false" in (
        result.output
    )


def test_a_new_control_a_scenario_cites_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cited by a scenario the plan selects (TE3), so it carries a verdict,
    and by one it does not (TE1), so it carries none: both decide."""
    for scenario in ("TE3", "TE1"):
        base = tmp_path / scenario
        base.mkdir()
        folder = _catalogue_copy(base)
        _with_new_file(folder)
        catalogue = _running(monkeypatch, folder)

        def cite(doc: dict[str, Any], scenario: str = scenario) -> None:
            (entry,) = [s for s in doc["scenarios"] if s["scenario_id"] == scenario]
            entry["control_ids"].append(NEW_CONTROL)

        pack = SeedDomainPack(
            edited_seed_data(base, "scenarios.yaml", cite), catalogue=catalogue
        )
        fresh = registry_module.build_default_registry()
        fresh.register(KIND_DOMAIN_PACK, "seed", lambda p=pack: p, replace=True)
        monkeypatch.setattr(registry_module, "default_registry", fresh)
        monkeypatch.setattr(adapter_module, "load_catalogue", lambda c=catalogue: c)
        result = _rescore(FIXTURES / GOLDEN[0])
        _code_changed(result, "catalogue files", under="do not reproduce")
        assert f"  ! control {NEW_CONTROL}: present recorded false, rescored true" in (
            result.output
        )
        assert "with no row in the bundle" not in result.output


@pytest.mark.parametrize("state", COVERAGE_STATES)
def test_only_a_not_in_pack_control_is_shown(state: str) -> None:
    """Every state a cited control can have decides, evaluated or not."""
    row = {"id": NEW_CONTROL, "state": state, "verdicts": []}
    deciding, shown, rowless = rescore_module._compare_controls(
        [], [row], True, {NEW_CONTROL: NEW_FILE}
    )
    assert shown == []
    if state == "not_in_pack":
        assert (deciding, rowless) == ([], [NEW_CONTROL])
    else:
        assert rowless == []
        assert [(d.where, d.field) for d in deciding] == [
            (f"control {NEW_CONTROL}", "present")
        ]


@pytest.mark.parametrize(
    "block",
    [
        None,
        "files",
        [],
        {},
        {"files": None},
        {"files": 1},
        {"files": ["mgf-agentic-1.5.yaml"]},
        {"files": [{"sha256": "0" * 64}]},
        {"files": [{"name": MGF_FILE}]},
        {"files": [{"name": MGF_FILE, "sha256": []}]},
    ],
    ids=lambda block: json.dumps(block)[:40],
)
def test_a_catalogue_block_of_another_shape_records_no_file(
    tmp_path: Path, block: Any
) -> None:
    """validate-bundle does not check the block: one that is not the
    writer's reads as recording no file, so the outcome is CODE_CHANGED, as
    before R44, and a deleted uncited row is shown (decision 5)."""

    def change(doc: dict[str, Any]) -> None:
        _drop(doc, UNCITED)
        doc["catalogue"] = block

    bundle = tmp_path / "bundle"
    shutil.copytree(FIXTURES / GOLDEN[0], bundle)
    result = _rescore(_controls_edited(bundle, change))
    _code_changed(result, "catalogue files")
    assert _shown_line(MGF_FILE) in result.output.splitlines()


# Decision 6, accepted: a bundle edited to agree with a pack that no longer
# cites a control reads as reproducing under CODE_CHANGED.

DROPPED, DROPPED_FILE = "testing-framework:4.3.1", "testing-framework-2025.yaml"


def _uncited_by_the_running_pack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The running pack is an edited copy no scenario of which cites
    DROPPED."""

    def uncite(doc: dict[str, Any]) -> None:
        for scenario in doc["scenarios"]:
            scenario["control_ids"] = [
                c for c in scenario["control_ids"] if c != DROPPED
            ]

    pack = SeedDomainPack(edited_seed_data(tmp_path, "scenarios.yaml", uncite))
    assert all(DROPPED not in s.control_ids for s in pack.scenarios())
    fresh = registry_module.build_default_registry()
    fresh.register(KIND_DOMAIN_PACK, "seed", lambda: pack, replace=True)
    monkeypatch.setattr(registry_module, "default_registry", fresh)


def _known_bad_copy(to: Path) -> Path:
    """The known-bad golden bundle, which records DROPPED as covered, by a
    failing PC5."""
    shutil.copytree(FIXTURES / GOLDEN[1], to)
    doc = json.loads((to / "controls.json").read_text("utf-8"))
    (row,) = [c for c in doc["controls"] if c["id"] == DROPPED]
    assert row["state"] == "covered"
    assert [(v["scenario_id"], v["pass_k"]) for v in row["verdicts"]] == [
        ("PC5", False)
    ]
    return to


def _delete_dropped(doc: dict[str, Any]) -> None:
    _drop(doc, DROPPED)
    _reseal_file(doc, DROPPED_FILE)


def _rewrite_dropped(doc: dict[str, Any]) -> None:
    (row,) = [c for c in doc["controls"] if c["id"] == DROPPED]
    row.update(
        state="not_in_pack", declared_by=[], excluded={}, not_evaluated={}, verdicts=[]
    )


def test_an_honest_bundle_names_a_control_the_pack_no_longer_cites(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accepted behaviour (R44, decision 6): unedited, the control decides."""
    _uncited_by_the_running_pack(tmp_path, monkeypatch)
    result = _rescore(FIXTURES / GOLDEN[1])
    _code_changed(result, "pack scenarios_sha256", under="do not reproduce")
    assert f"  ! control {DROPPED}: state recorded covered, rescored not_in_pack" in (
        result.output
    )


def test_a_covered_row_deleted_to_agree_with_the_running_pack_reads_as_reproducing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accepted behaviour, a known limit (R44, decision 6): the running pack
    no longer cites the control, its row is deleted and its file's recorded
    sha256 edited. The note names the file; PC5's own failure stays in
    summary.json and evaluations.json."""
    _uncited_by_the_running_pack(tmp_path, monkeypatch)
    bundle = _controls_edited(_known_bad_copy(tmp_path / "bundle"), _delete_dropped)
    result = _rescore(bundle)
    _code_changed(result, "catalogue files")
    assert _shown_line(DROPPED_FILE) in result.output.splitlines()


def test_a_covered_row_rewritten_to_agree_with_the_running_pack_reads_as_reproducing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accepted behaviour, a known limit older than R44 (decision 6): the
    row is rewritten to what the running pack gives, and nothing names the
    control. No structural check holds a control row to controls.json's own
    scenarios block: proposed as R45."""
    _uncited_by_the_running_pack(tmp_path, monkeypatch)
    bundle = _controls_edited(_known_bad_copy(tmp_path / "bundle"), _rewrite_dropped)
    result = _rescore(bundle)
    _code_changed(result, "pack scenarios_sha256")
    assert DROPPED not in result.output
    assert "with no row in the bundle" not in result.output


def test_a_signature_shows_the_deleted_covered_row(
    home: Path,  # noqa: F811
) -> None:
    """Accepted behaviour (R44, decision 6): what rescore cannot show of
    that edit, a signature made before it does."""
    bundle = _known_bad_copy(home / "bundle")
    key = _key(home, "alice")
    signed = CliRunner().invoke(
        app, ["sign", "--bundle", str(bundle), "--key", str(key)]
    )
    assert signed.exit_code == 0, signed.output
    allowed = _allowed(home, alice=key)
    assert validate_bundle(bundle, allowed_signers=allowed).errors == []
    _controls_edited(bundle, _delete_dropped)
    unsigned = validate_bundle(bundle, allowed_signers=allowed)
    assert any(e.startswith("Signature not verified") for e in unsigned.errors)


def test_the_same_rewrite_under_the_pack_that_wrote_the_bundle_is_a_differ(
    reference_bundles: ReferenceBundles, tmp_path: Path
) -> None:
    """Accepted behaviour (R44, decision 6): the limit needs a changed pack;
    with the pack that wrote the bundle, the rewritten row decides."""
    bundle = _controls_edited(
        reference_bundles["seed"].copy(tmp_path / "bundle"), _rewrite_dropped
    )
    result = _rescore(bundle)
    assert result.exit_code == 1, result.output
    assert _last(result) == "RESCORE: DIFFER"
    assert f"  ! control {DROPPED}: state recorded not_in_pack, rescored covered" in (
        result.output
    )


# Decision 9, accepted: a bundle is taken at its own word. An edit to what
# the bundle holds -- the code and pack it names, the rules it was judged by
# -- with every file `rescore --output` writes taken over and the manifest
# re-sealed, is a MATCH. Three routes; only a signature shows all three.

RECORD_FILES = ("traces.jsonl", "tool_calls.jsonl", "end_states.jsonl")


def _signed(bundle: Path, home: Path) -> Path:  # noqa: F811
    """Sign *bundle* with a throwaway key; returns the allowed-signers
    file it verifies under."""
    key = _key(home, "alice")
    signed = CliRunner().invoke(
        app, ["sign", "--bundle", str(bundle), "--key", str(key)]
    )
    assert signed.exit_code == 0, signed.output
    allowed = _allowed(home, alice=key)
    assert validate_bundle(bundle, allowed_signers=allowed).errors == []
    return allowed


def _edit_json(path: Path, change: Any) -> None:
    doc = json.loads(path.read_text("utf-8"))
    change(doc)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _edit_plan(bundle: Path, change: Any) -> None:
    """Edit test_plan.json and put its new hash where the bundle records
    it, the manifest re-sealed."""
    _edit_json(bundle / "test_plan.json", change)
    sha256 = hashlib.sha256((bundle / "test_plan.json").read_bytes()).hexdigest()
    _edit_json(
        bundle / "metadata.json", lambda doc: doc.update(test_plan_sha256=sha256)
    )
    _edit_json(bundle / "controls.json", lambda doc: doc.update(plan_sha256=sha256))
    write_manifest(bundle)


def _rewritten(bundle: Path, derived: Path, allowed: Path, registered: str) -> Any:
    """Finish a consistent rewrite of the edited *bundle*: every file
    `rescore --output` writes taken over, and re-sealed. It validates, it is
    a MATCH with every recomputed file byte-identical, and the signature
    made before the edit no longer verifies. Given *registered*, the hash of
    the plan the run registered, every command refuses it (R47)."""
    _rescore(bundle, "--output", str(derived))
    for file in derived.iterdir():
        (bundle / file.name).write_bytes(file.read_bytes())
    write_manifest(bundle)
    assert validate_bundle(bundle).errors == []
    result = _rescore(bundle)
    assert result.exit_code == 0, result.output
    assert _last(result) == "RESCORE: MATCH"
    assert "Files:    every recomputed file is byte-identical" in result.output
    unsigned = validate_bundle(bundle, allowed_signers=allowed)
    assert any(e.startswith("Signature not verified") for e in unsigned.errors)
    for command, code in (("validate-bundle", 1), ("gate", 2), ("rescore", 2)):
        refused = CliRunner().invoke(
            app, [command, "--bundle", str(bundle), "--plan-sha256", registered]
        )
        assert refused.exit_code == code, refused.output
        assert "is not the plan whose sha256 was given" in refused.output
    return result


def _gate(bundle: Path, *extra: str) -> Any:
    return CliRunner().invoke(app, ["gate", "--bundle", str(bundle), *extra])


def test_a_rewrite_by_the_pack_hashes_is_a_match_the_original_pack_shows(
    reference_bundles: ReferenceBundles,
    home: Path,  # noqa: F811
) -> None:
    """Accepted behaviour, a known limit (R44, decision 9): the running pack
    no longer cites a control the bundle records with failing verdicts, and
    the bundle is rewritten to name that pack as its own. The run's own
    verdicts do not move; the pack that wrote the bundle names the
    control."""
    honest = _hashes(reference_bundles["known-bad"].path)
    bundle = reference_bundles["known-bad"].copy(home / "bundle")
    allowed = _signed(bundle, home)
    with pytest.MonkeyPatch.context() as patch:
        _uncited_by_the_running_pack(home, patch)
        pack = registry_module.default_registry.get(KIND_DOMAIN_PACK, "seed")()
        _edit_plan(
            bundle,
            lambda doc: doc["pack"].update(
                scenarios_sha256=scenarios_sha256(pack),
                data_sha256=pack_data_sha256(pack),
            ),
        )
        result = _rewritten(
            bundle, home / "derived", allowed, honest["test_plan.json"]
        )
        assert DROPPED not in result.output
    now = _hashes(bundle)
    for name in ("summary.json", "evaluations.json", "policy.json", *RECORD_FILES):
        assert now[name] == honest[name], name
    original = _rescore(bundle)
    _code_changed(original, "pack scenarios_sha256", under="do not reproduce")
    assert f"  ! control {DROPPED}: " in original.output


def test_a_rewrite_of_the_policy_rules_turns_a_failed_policy_verdict_to_pass(
    home: Path,  # noqa: F811
) -> None:
    """Accepted behaviour, a known limit (R44, decision 9): the run-level
    policy rules are read from the bundle's own config.json. Edited alone
    they no longer validate: the plan registered them (R47). With the plan
    edited too they are a DIFFER; with the files rewritten, a MATCH."""
    import fast_yaml

    doc = fast_yaml.safe_load(
        (ROOT / "configs/agentic_baseline_mock.yaml").read_text("utf-8")
    )
    doc["system"] = str(ROOT / "configs/seed_system.yaml")
    del doc["policy"]["allowed_tool_ids"]
    doc["policy"]["deny_tool_ids"] = ["case_lookup"]
    config = home / "denied.yaml"
    config.write_text(fast_yaml.safe_dump(doc), encoding="utf-8")
    bundle = home / "bundle"
    run = CliRunner().invoke(
        app, ["run", "--config", str(config), "--output", str(bundle)]
    )
    assert run.exit_code == 0, run.output
    honest = _hashes(bundle)

    def verdict() -> str:
        return str(json.loads((bundle / "policy.json").read_text("utf-8"))["verdict"])

    assert verdict() == "fail"
    allowed = _signed(bundle, home)
    _edit_json(
        bundle / "config.json",
        lambda doc: doc["policy_spec"].update(deny_tool_ids=[]),
    )
    write_manifest(bundle)
    alone = _rescore(bundle)
    assert alone.exit_code == 2, alone.output
    assert "is not the configuration the plan registered" in alone.output
    # In the writer's own bytes: the plan holds the file `rescore` renders.
    with (bundle / "config.json").open("a", encoding="utf-8") as file:
        file.write("\n")
    reregister(bundle)
    write_manifest(bundle)
    with_the_plan = _rescore(bundle)
    assert with_the_plan.exit_code == 1, with_the_plan.output
    assert "  ! policy: verdict recorded fail, rescored pass" in with_the_plan.output
    _rewritten(bundle, home / "derived", allowed, honest["test_plan.json"])
    assert verdict() == "pass"
    now = _hashes(bundle)
    assert [now[n] for n in RECORD_FILES] == [honest[n] for n in RECORD_FILES]


def test_a_rewrite_of_the_thresholds_turns_a_failed_gate_to_pass(
    reference_bundles: ReferenceBundles,
    home: Path,  # noqa: F811
) -> None:
    """Accepted behaviour, a known limit (R44, decision 9): the gate reads
    its thresholds from the bundle's own plan, held only to a hash the
    bundle records. Edited alone the plan does not validate; with the hash
    edited too, a run that failed every scenario passes the gate. A gate
    that requires a signature cannot judge it."""
    honest = _hashes(reference_bundles["known-bad"].path)
    bundle = reference_bundles["known-bad"].copy(home / "bundle")
    summary = json.loads((bundle / "summary.json").read_text("utf-8"))
    assert (summary["passed_tasks"], summary["failed_tasks"]) == (0, 26)
    allowed = _signed(bundle, home)
    require = ("--require-signature", "--allowed-signers", str(allowed))
    failed = _gate(bundle, *require)
    assert failed.exit_code == 1 and "GATE: FAIL" in failed.output, failed.output

    def lower(doc: dict[str, Any]) -> None:
        assert doc["thresholds"]
        for threshold in doc["thresholds"]:
            threshold["min_pass_k"] = 0.0

    alone = reference_bundles["known-bad"].copy(home / "alone")
    _edit_json(alone / "test_plan.json", lower)
    write_manifest(alone)
    assert validate_bundle(alone).errors != []

    _edit_plan(bundle, lower)
    assert validate_bundle(bundle).errors == []
    assert _gate(bundle).exit_code == 0
    assert _last(_rescore(bundle)) == "RESCORE: DIFFER"
    _rewritten(bundle, home / "derived", allowed, honest["test_plan.json"])
    passed = _gate(bundle)
    assert passed.exit_code == 0 and "GATE: PASS" in passed.output, passed.output
    refused = _gate(bundle, *require)
    assert refused.exit_code == 2, refused.output
    assert "GATE: CANNOT JUDGE" in refused.output
    now = _hashes(bundle)
    assert [now[n] for n in RECORD_FILES] == [honest[n] for n in RECORD_FILES]
