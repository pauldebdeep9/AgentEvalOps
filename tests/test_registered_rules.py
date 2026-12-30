"""R47: the rules a run is judged by are registered before it runs, and the
plan can be checked from outside the bundle.

A version "3" plan records ``config_sha256``, the hash of the bytes
``config.json`` will hold; ``validate-bundle`` holds the file to it.
``--plan-sha256`` holds the plan itself to a hash from outside the bundle.
A failed run-level policy verdict fails the gate when the plan registered
the rules, and only then.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import fast_yaml
import pytest
from bundle_inputs import minimal_evidence, reregister, runner_fields
from reference_bundles import CONFIGS, ReferenceBundles
from typer.testing import CliRunner

from agentevalops.bundles import writer as writer_module
from agentevalops.bundles.manifest import write_manifest
from agentevalops.bundles.validator import validate_bundle
from agentevalops.bundles.writer import BundleWriter
from agentevalops.cli import app
from agentevalops.core.errors import BundleError, InfrastructureError
from agentevalops.core.schemas import PolicySpec, ResourceLimits, RunConfig, RunSummary
from agentevalops.core.text import printable
from agentevalops.core.types import AgentId, BackendId, RunId
from agentevalops.orchestration.local import LocalOrchestrator
from agentevalops.plans.builder import undeclared_plan
from agentevalops.plans.gate import GateError, judge
from agentevalops.plans.io import (
    plan_from_document,
    register_plan,
    to_document,
    write_plan,
)
from agentevalops.replay import rescore as rescore_module

FIXTURES = Path(__file__).resolve().parent / "fixtures/bundles"
#: Every config that runs without a paid model, and the gate's exit code.
FREE = {
    "agentic_baseline_mock.yaml": 0,
    "toy_failure.yaml": 2,
    "toy_mixed.yaml": 2,
    "toy_policy_violation.yaml": 2,
    "toy_smoke.yaml": 2,
    "toy_trace_limit.yaml": 2,
}
NOT_REGISTERED = "is not the configuration the plan registered"
NOT_THE_PLAN = "is not the plan whose sha256 was given"
IDENTICAL = "Files:    every recomputed file is byte-identical"
COMMANDS = {"validate-bundle": 1, "gate": 2, "rescore": 2}


def _cli(*args: Any) -> Any:
    return CliRunner().invoke(app, [str(a) for a in args])


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json(path: Path) -> Any:
    return json.loads(path.read_text("utf-8"))


def _edit(path: Path, change: Callable[[Any], Any]) -> None:
    doc = _json(path)
    change(doc)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


def _edit_plan(bundle: Path, change: Callable[[Any], Any]) -> None:
    """Edit the plan, and its hash wherever validation reads it."""
    _edit(bundle / "test_plan.json", change)
    sha256 = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=sha256))
    _edit(bundle / "controls.json", lambda d: d.update(plan_sha256=sha256))
    write_manifest(bundle)


def _as_version_2(bundle: Path) -> None:
    """*bundle* as the code before R47 would have written it: a version "2"
    plan, and another package's hash."""

    def older(plan: dict[str, Any]) -> None:
        plan["plan_version"] = "2"
        del plan["config_sha256"]

    _edit(bundle / "metadata.json", lambda d: d.update(package_sha256="0" * 64))
    _edit_plan(bundle, older)


def _set_policy(bundle: Path, value: Any) -> None:
    (bundle / "policy.json").write_text(json.dumps(value), encoding="utf-8")
    write_manifest(bundle)


# ---------------------------------------------------------------------------
# Decision 1: the plan registers the configuration
# ---------------------------------------------------------------------------


def test_the_free_configs_are_every_config_but_the_paid_ones() -> None:
    paid = {
        p.name
        for p in CONFIGS.glob("*.yaml")
        if fast_yaml.safe_load(p.read_text("utf-8")).get("runner_id", "mock") != "mock"
    }
    assert paid == {"toy_langgraph.yaml", "toy_openai.yaml", "toy_azure_openai.yaml"}
    others = {p.name for p in CONFIGS.glob("*.yaml")} - paid - {"seed_system.yaml"}
    assert others == set(FREE)


@pytest.mark.parametrize("name", FREE)
def test_the_plan_registers_the_config_the_bundle_holds(
    name: str, tmp_path: Path
) -> None:
    bundle = tmp_path / "bundle"
    run = _cli("run", "--config", CONFIGS / name, "--output", bundle)
    assert run.exit_code == 0, run.output
    plan = _json(bundle / "test_plan.json")
    assert plan["plan_version"] == "3"
    assert plan["config_sha256"] == _sha(bundle / "config.json")
    assert _json(bundle / "config.json")["config_name"] == str(CONFIGS / name)
    # The whole hash, on the line that says the plan is registered.
    registered = _sha(bundle / "test_plan.json")
    assert f"(sha256 {registered});" in run.output.splitlines()[0]
    assert validate_bundle(bundle).errors == []
    assert _cli("gate", "--bundle", bundle).exit_code == FREE[name]
    again = _cli("rescore", "--bundle", bundle)
    assert again.exit_code == 0 and IDENTICAL in again.output, again.output


@pytest.mark.parametrize("raised", [KeyboardInterrupt, InfrastructureError, OSError])
def test_a_run_cut_short_writes_the_config_it_registered(
    raised: type[BaseException], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def cut(self: Any) -> Any:
        raise raised("cut")

    monkeypatch.setattr(LocalOrchestrator, "run", cut)
    bundle = tmp_path / "bundle"
    run = _cli("run", "--config", CONFIGS / "toy_smoke.yaml", "--output", bundle)
    assert run.exit_code == (130 if raised is KeyboardInterrupt else 1)
    status = "interrupted" if raised is KeyboardInterrupt else "partial"
    assert _json(bundle / "metadata.json")["status"] == status
    registered = _json(bundle / "test_plan.json")["config_sha256"]
    assert registered == _sha(bundle / "config.json")
    assert not any(NOT_REGISTERED in e for e in validate_bundle(bundle).errors)


def test_a_config_changed_during_the_run_is_recorded_as_registered(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A plugin that writes to the objects it is handed cannot make the
    bundle hold another configuration than the plan."""
    real = LocalOrchestrator.run

    async def meddling(self: Any) -> Any:
        self._config.resource_limits = ResourceLimits(max_tokens=77_777)
        self._config.model = "another"
        return await real(self)

    monkeypatch.setattr(LocalOrchestrator, "run", meddling)
    bundle = tmp_path / "bundle"
    _cli("run", "--config", CONFIGS / "toy_smoke.yaml", "--output", bundle)
    assert validate_bundle(bundle).errors == []
    recorded = _json(bundle / "config.json")["run_config"]
    assert recorded["model"] is None
    assert recorded["resource_limits"]["max_tokens"] != 77_777


def test_a_config_changed_before_registration_is_recorded_as_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """By a component built between loading the config and registering it."""
    from agentevalops import registry
    from agentevalops.config import loader

    loaded: list[Any] = []
    load, build = loader.load_run_config, registry.build_evaluators

    def loading(path: Path) -> Any:
        loaded.append(load(path))
        return loaded[-1]

    def building(kinds: Any) -> Any:
        loaded[-1].run_config.model = "another"
        return build(kinds)

    monkeypatch.setattr(loader, "load_run_config", loading)
    monkeypatch.setattr(registry, "build_evaluators", building)
    bundle = tmp_path / "bundle"
    run = _cli("run", "--config", CONFIGS / "toy_smoke.yaml", "--output", bundle)
    assert run.exit_code == 0, run.output
    assert loaded[-1].run_config.model == "another"
    assert validate_bundle(bundle).errors == []
    assert _json(bundle / "config.json")["run_config"]["model"] is None


def test_one_function_renders_the_config_everywhere(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At registration, at the write and in rescore's own render."""
    real, rendered = writer_module.render_config, []

    def spy(*args: Any, **kwargs: Any) -> bytes:
        rendered.append(real(*args, **kwargs))
        return rendered[-1]

    monkeypatch.setattr(writer_module, "render_config", spy)
    bundle = tmp_path / "bundle"
    _cli("run", "--config", CONFIGS / "toy_smoke.yaml", "--output", bundle)
    assert len(rendered) == 2
    assert _cli("rescore", "--bundle", bundle).exit_code == 0
    assert rendered == [(bundle / "config.json").read_bytes()] * 3


def test_a_writer_given_no_plan_registers_the_config_it_writes(tmp_path: Path) -> None:
    config = RunConfig(RunId("direct"), AgentId("a"), BackendId("local"), seed=5)
    summary = RunSummary(run_id=RunId("direct"))
    bundle = BundleWriter(tmp_path / "bundle").write(
        config,
        summary,
        [],
        policy_spec=PolicySpec(policy_id="direct", max_cost_usd=3.0),
        config_name="c.yaml",
        benchmark_id="toy",
        benchmark_scenario="smoke",
        benchmark_options={"scenario": "smoke"},
        evidence=minimal_evidence(summary),
        # An iterator can be read once; both renderings get its items.
        evaluators=iter(("deterministic",)),
        runner_id="mock",
        mock_trajectory="known_good",
    )
    registered = _json(bundle / "test_plan.json")["config_sha256"]
    assert registered == _sha(bundle / "config.json")
    config_doc = _json(bundle / "config.json")
    assert config_doc["evaluators"] == ["deterministic"]
    assert config_doc["policy_spec"]["max_cost_usd"] == 3.0
    assert config_doc["mock_trajectory"] == "known_good"


@pytest.mark.parametrize("registers", ["nothing", "another config"])
def test_the_writer_refuses_a_plan_that_did_not_register_its_config(
    registers: str, tmp_path: Path
) -> None:
    """Rather than seal a bundle that does not validate."""
    config = RunConfig(RunId("direct"), AgentId("a"), BackendId("local"))
    summary = RunSummary(run_id=RunId("direct"))
    plan = undeclared_plan(config, [])
    if registers == "nothing":
        sha256 = write_plan(tmp_path, plan)
    else:
        plan, sha256 = register_plan(tmp_path, plan, b"{}")
    with pytest.raises(BundleError, match="did not register the config.json"):
        BundleWriter(tmp_path, overwrite=True).write(
            config,
            summary,
            [],
            plan=plan,
            test_plan_sha256=sha256,
            evidence=minimal_evidence(summary),
            **runner_fields(),
        )
    assert [p.name for p in tmp_path.iterdir()] == ["test_plan.json"]


def test_the_config_hash_survives_the_plans_round_trip(
    reference_bundles: ReferenceBundles,
) -> None:
    """And no older plan gains the field."""
    new = _json(reference_bundles["seed"].path / "test_plan.json")
    old = _json(FIXTURES / "seed-narrow-0.6/test_plan.json")
    for doc in (new, old):
        assert json.loads(json.dumps(to_document(plan_from_document(doc)))) == doc
    assert "config_sha256" in new and "config_sha256" not in old


def _swap_policy(doc: dict[str, Any]) -> None:
    doc["policy_spec"]["max_cost_usd"] = 99.0


@pytest.mark.parametrize("taken_over", [False, True])
def test_an_edited_config_no_longer_validates_while_the_plan_is_untouched(
    taken_over: bool, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Alone, or with every file ``rescore --output`` writes for it."""
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit(bundle / "config.json", _swap_policy)
    if taken_over:
        # rescore refuses the edited bundle, so its files come from a copy
        # whose plan is edited too, tied back to the untouched plan.
        twin = reference_bundles["seed"].copy(tmp_path / "twin")
        before = _sha(twin / "test_plan.json")
        _edit(twin / "config.json", _swap_policy)
        after = reregister(twin)
        write_manifest(twin)
        derived = tmp_path / "derived"
        assert _cli("rescore", "--bundle", twin, "--output", derived).exit_code < 2
        for file in derived.iterdir():
            text = file.read_text("utf-8").replace(after, before)
            (bundle / file.name).write_text(text, encoding="utf-8")
    write_manifest(bundle)
    errors = validate_bundle(bundle).errors
    assert len(errors) == 1 and NOT_REGISTERED in errors[0]
    assert _sha(bundle / "config.json") in errors[0]


def test_one_byte_of_formatting_in_the_config_is_seen(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """The bytes are registered, not the document."""
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    with (bundle / "config.json").open("ab") as file:
        file.write(b"\n")
    write_manifest(bundle)
    (error,) = validate_bundle(bundle).errors
    assert NOT_REGISTERED in error


@pytest.mark.parametrize("recorded", ["prefix", "upper", 12, ["a"], {}, "", True])
def test_only_the_whole_hash_as_text_registers_the_config(
    recorded: Any, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    real = _sha(bundle / "config.json")
    value = {"prefix": real[:12] + "0" * 52, "upper": real.upper()}.get(
        str(recorded), recorded
    )
    _edit_plan(bundle, lambda d: d.update(config_sha256=value))
    (error,) = validate_bundle(bundle).errors
    assert NOT_REGISTERED in error


@pytest.mark.parametrize("name", ["policy.json", "summary.json", "evaluations.json"])
def test_no_other_file_keeps_the_config_check_from_running(
    name: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Review: a core file of another shape stopped every cross-file check,
    this one among them, and the edited config validated."""
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    _edit(bundle / "config.json", _swap_policy)
    (bundle / name).write_text("{}" if name == "evaluations.json" else "[]", "utf-8")
    write_manifest(bundle)
    done = _cli("validate-bundle", "--bundle", bundle, "--plan-sha256", given)
    assert done.exit_code == 1 and NOT_REGISTERED in done.output, done.output


@pytest.mark.parametrize("text", ["[]", "null", "[1]", "{}"])
def test_a_config_of_another_shape_is_refused(
    text: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    (bundle / "config.json").write_text(text, encoding="utf-8")
    write_manifest(bundle)
    assert any(NOT_REGISTERED in e for e in validate_bundle(bundle).errors)


def test_a_bundle_relabelled_to_an_older_format_still_holds_its_config(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit(bundle / "config.json", _swap_policy)
    write_manifest(bundle)
    _edit(bundle / "manifest.json", lambda d: d.update(bundle_format_version="0.5"))
    assert any(NOT_REGISTERED in e for e in validate_bundle(bundle).errors)


def test_a_plan_the_bundle_does_not_register_still_holds_the_config(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Its hash dropped from metadata.json and controls.json: the config is
    held to the plan, and the plan to the hash given."""
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _edit(bundle / "controls.json", lambda d: d.update(plan_sha256=None))
    _edit(bundle / "config.json", _swap_policy)
    write_manifest(bundle)
    (error,) = validate_bundle(bundle, plan_sha256=given).errors
    assert NOT_REGISTERED in error
    _edit(bundle / "test_plan.json", lambda d: d.update(thresholds=[]))
    write_manifest(bundle)
    assert NOT_THE_PLAN in validate_bundle(bundle, plan_sha256=given).errors[0]


def test_a_new_plan_relabelled_as_an_older_one_is_refused(
    denied: Path, tmp_path: Path
) -> None:
    """Review: version "3" to "2", its hash put right, switched off what the
    plan registered: GATE: FAIL became PASS and rescore still said MATCH.
    The bundle says the running code wrote it, and that writes "3"."""
    for n, version in enumerate(("1", "2")):
        bundle = _copy(denied, tmp_path / str(n))
        _edit_plan(bundle, lambda d, v=version: d.update(plan_version=v))
        (error,) = validate_bundle(bundle).errors
        assert f"plan_version is '{version}'" in error
        assert _cli("gate", "--bundle", bundle).exit_code == 2
        assert _cli("rescore", "--bundle", bundle).exit_code == 2


def test_a_relabelled_plan_is_refused_registered_or_not(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit_plan(bundle, lambda d: d.update(plan_version="2"))
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _edit(bundle / "controls.json", lambda d: d.update(plan_sha256=None))
    write_manifest(bundle)
    (error,) = validate_bundle(bundle).errors
    assert "plan_version is '2'" in error


def test_the_configs_bytes_are_hashed_line_ends_and_all(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    config = bundle / "config.json"
    config.write_bytes(config.read_bytes().replace(b"\n", b"\r\n"))
    write_manifest(bundle)
    (error,) = validate_bundle(bundle).errors
    assert NOT_REGISTERED in error


def test_a_plan_no_run_registered_must_record_the_config_too(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit_plan(bundle, lambda d: d.pop("config_sha256"))
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _edit(bundle / "controls.json", lambda d: d.update(plan_sha256=None))
    write_manifest(bundle)
    (error,) = validate_bundle(bundle).errors
    assert "records no config_sha256" in error


def test_a_hash_given_does_not_excuse_a_plan_version_nobody_reads(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _edit_plan(bundle, lambda d: d.update(plan_version="4"))
    given = _sha(bundle / "test_plan.json")
    (error,) = validate_bundle(bundle, plan_sha256=given).errors
    assert "is not one this code reads" in error


def test_an_older_writers_plan_is_read_as_before_whatever_it_carries(
    denied: Path, tmp_path: Path
) -> None:
    bundle = _copy(denied, tmp_path / "bundle")
    _as_version_2(bundle)
    _edit_plan(bundle, lambda d: d.update(config_sha256="another"))
    assert validate_bundle(bundle).errors == []


def test_a_stray_plan_of_an_unknown_version_is_still_only_a_warning(
    tmp_path: Path,
) -> None:
    """Up to format 0.5 a plan no run registered is only noted."""
    bundle = _copy(FIXTURES / "seed-narrow-0.5", tmp_path / "bundle")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _edit(bundle / "test_plan.json", lambda d: d.update(plan_version="9"))

    def reseal(manifest: dict[str, Any]) -> None:
        for name in ("metadata.json", "test_plan.json"):
            if name in manifest["files"]:
                manifest["files"][name] = {
                    "sha256": _sha(bundle / name),
                    "size_bytes": (bundle / name).stat().st_size,
                }

    _edit(bundle / "manifest.json", reseal)
    result = validate_bundle(bundle)
    assert result.errors == []
    assert any("the plan is not registered" in w for w in result.warnings)


def test_a_missing_config_or_a_plan_that_is_no_object_is_a_finding(
    denied: Path, tmp_path: Path
) -> None:
    """Never a crash, and never read as a plan that holds nothing."""
    bundle = _copy(denied, tmp_path / "bundle")
    _as_version_2(bundle)
    (bundle / "test_plan.json").write_text("[]", encoding="utf-8")
    sha256 = _sha(bundle / "test_plan.json")
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=sha256))
    write_manifest(bundle)
    errors = validate_bundle(bundle).errors
    assert any("plan_version None is not one this code reads" in e for e in errors)
    bundle = _copy(denied, tmp_path / "no-config")
    (bundle / "config.json").unlink()
    assert "Missing required file: config.json" in validate_bundle(bundle).errors


def test_a_folder_in_the_plans_place_is_not_the_plan_given(tmp_path: Path) -> None:
    bundle = _copy(FIXTURES / "seed-narrow-0.5", tmp_path / "bundle")
    (bundle / "test_plan.json").unlink()
    (bundle / "test_plan.json").mkdir()
    _edit(bundle / "metadata.json", lambda d: d.update(test_plan_sha256=None))
    _edit(bundle / "manifest.json", lambda d: d["files"].pop("test_plan.json", None))
    errors = validate_bundle(bundle, plan_sha256="0" * 64).errors
    assert NOT_THE_PLAN in errors[0] and "is missing" in errors[0]


def test_a_version_3_plan_must_record_the_config(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    for n, change in enumerate(
        (lambda d: d.pop("config_sha256"), lambda d: d.update(config_sha256=None))
    ):
        bundle = reference_bundles["toy"].copy(tmp_path / str(n))
        _edit_plan(bundle, change)
        (error,) = validate_bundle(bundle).errors
        assert "records no config_sha256" in error


@pytest.mark.parametrize("version", ["4", 1, 2, 3, "03", None, "", ["2"], "1 "])
def test_a_plan_version_this_code_does_not_know_is_refused(
    version: Any, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """Never read as a plan that holds nothing."""
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    _edit_plan(bundle, lambda d: d.update(plan_version=version))
    (error,) = validate_bundle(bundle).errors
    assert "plan_version" in error and "is not one this code reads" in error


@pytest.mark.parametrize("fixture", ["seed-narrow-0.5", "seed-narrow-0.6"])
def test_an_older_plan_holds_no_config(fixture: str, tmp_path: Path) -> None:
    """Versions "1" and "2" are read as before."""
    bundle = tmp_path / "bundle"
    shutil.copytree(FIXTURES / fixture, bundle)
    # Not write_manifest: it would relabel the 0.5 fixture.
    _edit(bundle / "config.json", _swap_policy)
    entry = {
        "sha256": _sha(bundle / "config.json"),
        "size_bytes": (bundle / "config.json").stat().st_size,
    }
    _edit(
        bundle / "manifest.json", lambda d: d["files"].update({"config.json": entry})
    )
    assert validate_bundle(bundle).errors == []


# ---------------------------------------------------------------------------
# Decision 2: the plan checked from outside the bundle
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("spell", [str.lower, str.upper])
def test_the_registered_plan_is_accepted_in_either_case(
    spell: Callable[[str], str], reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].path
    given = spell(_sha(bundle / "test_plan.json"))
    for command in COMMANDS:
        done = _cli(command, "--bundle", bundle, "--plan-sha256", given)
        assert done.exit_code == 0, done.output


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize("which", ["zeros", "the last character changed"])
def test_another_plan_is_refused(
    which: str, command: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].path
    real = _sha(bundle / "test_plan.json")
    other = "0" * 64 if which == "zeros" else real[:-1] + "10"[real[-1] == "1"]
    extra = ["--json", tmp_path / "r.json"] if command == "rescore" else []
    done = _cli(command, "--bundle", bundle, "--plan-sha256", other, *extra)
    assert done.exit_code == COMMANDS[command], done.output
    assert NOT_THE_PLAN in done.output and other in done.output
    assert _sha(bundle / "test_plan.json") in done.output
    if command == "gate":
        assert "GATE: CANNOT JUDGE" in done.output
    if command == "rescore":
        assert "RESCORE: CANNOT RESCORE" in done.output
        assert NOT_THE_PLAN in _json(tmp_path / "r.json")["reason"]


def test_the_file_is_hashed_not_what_the_bundle_says_of_it(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    _edit(bundle / "test_plan.json", lambda d: d.update(seed=9))
    write_manifest(bundle)
    assert NOT_THE_PLAN in validate_bundle(bundle, plan_sha256=given).errors[0]


def test_the_hash_given_does_not_excuse_the_hash_recorded(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    given = _sha(bundle / "test_plan.json")
    for name, key in (
        ("metadata.json", "test_plan_sha256"),
        ("controls.json", "plan_sha256"),
    ):
        _edit(bundle / name, lambda d, key=key: d.update({key: "0" * 64}))
    write_manifest(bundle)
    (error,) = validate_bundle(bundle, plan_sha256=given).errors
    assert "was changed after the plan was registered" in error


def test_rescore_names_the_plan_first_among_other_errors(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    """It prints one error of several."""
    bundle = reference_bundles["toy"].copy(tmp_path / "bundle")
    (bundle / "report.md").write_text("edited", encoding="utf-8")
    done = _cli("rescore", "--bundle", bundle, "--plan-sha256", "0" * 64)
    assert done.exit_code == 2 and NOT_THE_PLAN in done.output, done.output


@pytest.mark.parametrize("command", COMMANDS)
@pytest.mark.parametrize(
    "value", ["", "abc", "0" * 63, "0" * 65, "g" * 64, "0" * 64 + "\n", "\u0660" * 64]
)
def test_a_value_that_is_not_a_sha256_is_a_usage_error(
    command: str, value: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    extra = ["--json", tmp_path / "r.json"] if command == "rescore" else []
    bundle = reference_bundles["toy"].path
    done = _cli(command, "--bundle", bundle, "--plan-sha256", value, *extra)
    assert done.exit_code == 2
    assert "64 hex characters" in done.output
    assert "GATE:" not in done.output and "RESCORE:" not in done.output
    assert not (tmp_path / "r.json").exists()


def test_a_bundle_with_no_plan_is_not_the_plan_given(tmp_path: Path) -> None:
    """A format 0.5 bundle needs no plan, unless one is asked for."""
    bundle = tmp_path / "bundle"
    shutil.copytree(FIXTURES / "seed-narrow-0.5", bundle)
    given = _sha(bundle / "test_plan.json")
    assert validate_bundle(bundle, plan_sha256=given).errors == []
    (bundle / "test_plan.json").unlink()
    errors = validate_bundle(bundle, plan_sha256=given).errors
    assert any(NOT_THE_PLAN in e and "is missing" in e for e in errors)


# ---------------------------------------------------------------------------
# Decision 3: a failed run-level policy verdict fails the gate
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def denied(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """An honest seed run, every scenario passing, that calls a tool its
    policy denies."""
    folder = tmp_path_factory.mktemp("denied")
    doc = fast_yaml.safe_load(
        (CONFIGS / "agentic_baseline_mock.yaml").read_text("utf-8")
    )
    doc["system"] = str(CONFIGS / "seed_system.yaml")
    doc["policy"] = {"policy_id": "no-lookups", "deny_tool_ids": ["case_lookup"]}
    config = folder / "denied.yaml"
    config.write_text(fast_yaml.safe_dump(doc), encoding="utf-8")
    run = _cli("run", "--config", config, "--output", folder / "bundle")
    assert run.exit_code == 0 and "Policy  : FAIL" in run.output, run.output
    return folder / "bundle"


def _copy(bundle: Path, to: Path) -> Path:
    shutil.copytree(bundle, to)
    return to


def _policy_line(output: str) -> str:
    (line,) = [x for x in output.splitlines() if x.startswith("Policy:")]
    return line


def test_a_failed_policy_verdict_fails_the_gate_and_says_why(denied: Path) -> None:
    done = _cli("gate", "--bundle", denied)
    assert done.exit_code == 1, done.output
    assert _policy_line(done.output) == "Policy:  FAIL (registered in this plan; gates)"
    reasons = [x for x in done.output.splitlines() if x.startswith("  ! ")]
    notes = printable(_json(denied / "policy.json")["notes"])
    assert "denied tool 'case_lookup'" in notes
    assert reasons == [
        "  ! policy: the run-level verdict of policy 'no-lookups' is fail, by "
        f"the rules this plan registered: {notes}"
    ]
    assert done.output.splitlines()[-1] == "GATE: FAIL"


def test_under_a_version_2_plan_it_is_shown_and_does_not_gate(
    denied: Path, tmp_path: Path
) -> None:
    bundle = _copy(denied, tmp_path / "bundle")
    _as_version_2(bundle)
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 0, done.output
    assert _policy_line(done.output) == (
        "Policy:  FAIL (not registered in this plan; does not gate)"
    )
    assert done.output.splitlines()[-1] == "GATE: PASS"


@pytest.mark.parametrize("verdict", ["pass", "warn"])
def test_a_pass_or_a_warn_is_shown_and_does_not_gate(
    verdict: str, tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _set_policy(bundle, {**_json(bundle / "policy.json"), "verdict": verdict})
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 0, done.output
    assert _policy_line(done.output) == (
        f"Policy:  {verdict.upper()} (registered in this plan; only a fail gates)"
    )


def test_a_registered_verdict_that_cannot_be_read_cannot_be_judged(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].copy(tmp_path / "bundle")
    _set_policy(bundle, None)
    assert validate_bundle(bundle).errors == []
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 2, done.output
    assert "policy.json holds no run-level verdict that can be read" in done.output
    # Under an older plan it never gated, and does not now.
    _as_version_2(bundle)
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 0, done.output
    assert "Policy:  not recorded (not registered in this plan" in done.output


@pytest.mark.parametrize("policy", [None, [], "pass", {}, {"verdict": "PASS"}])
def test_the_gate_reads_no_verdict_from_another_shape(
    policy: Any, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["seed"].path
    plan, summary = _json(bundle / "test_plan.json"), _json(bundle / "summary.json")
    with pytest.raises(GateError, match="no run-level verdict"):
        judge(plan, summary, policy)


def test_a_failed_policy_is_named_when_no_category_ran(
    denied: Path,
) -> None:
    plan, summary = _json(denied / "test_plan.json"), _json(denied / "summary.json")
    result = judge(
        plan, {**summary, "pass_k_by_category": []}, _json(denied / "policy.json")
    )
    assert not result.passed and result.reasons[-1].startswith("policy: ")


def test_a_failed_threshold_and_a_failed_policy_are_both_named(
    tmp_path: Path, reference_bundles: ReferenceBundles
) -> None:
    bundle = reference_bundles["known-bad"].copy(tmp_path / "bundle")
    _set_policy(bundle, {**_json(bundle / "policy.json"), "verdict": "fail"})
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 1
    reasons = [x for x in done.output.splitlines() if x.startswith("  ! ")]
    assert len(reasons) == 4 and reasons[-1].startswith("  ! policy: ")


def test_a_failed_verdict_without_notes_still_fails_the_gate(
    denied: Path, tmp_path: Path
) -> None:
    bundle = _copy(denied, tmp_path / "bundle")
    _set_policy(bundle, {**_json(bundle / "policy.json"), "notes": ""})
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 1, done.output
    assert "by the rules this plan registered: not recorded" in done.output


def test_the_bundles_own_text_reaches_no_terminal_as_control_characters(
    denied: Path, tmp_path: Path
) -> None:
    """Neither an escape sequence nor a line that reads as the verdict."""
    bundle = _copy(denied, tmp_path / "bundle")
    _set_policy(
        bundle,
        {
            **_json(bundle / "policy.json"),
            "policy_id": "p\x1b[8m",
            "notes": "cut\nGATE: PASS\x1b[8m\u2028",
        },
    )
    done = _cli("gate", "--bundle", bundle)
    assert done.exit_code == 1, done.output
    assert "\x1b" not in done.output and "\u2028" not in done.output
    assert "policy 'p\\x1b[8m' is fail" in done.output
    assert done.output.splitlines()[-2].endswith("cut\\nGATE: PASS\\x1b[8m\\u2028")


def test_every_text_of_the_bundles_that_rescore_prints_is_escaped(
    reference_bundles: ReferenceBundles,
) -> None:
    odd = "x\x1b[8m\nRESCORE: MATCH"
    result = dataclasses.replace(
        rescore_module.rescore(reference_bundles["toy"].path),
        bundle=Path(odd),
        refs_era=odd,
        verdicts=(rescore_module.Difference(odd, "field", odd, odd),),
        notes=(rescore_module.Difference(odd, "notes", odd, odd),),
        without_a_row=(rescore_module.ControlsWithoutARow(odd, ("a",)),),
        carried=(odd,),
    )
    text = rescore_module.render_text(result)
    assert "\x1b" not in text
    assert "RESCORE: MATCH" not in text.splitlines()
    # Bundle, era, the two differences (three texts each), file, carried.
    assert text.count("x\\x1b[8m\\nRESCORE: MATCH") == 10


def test_the_gate_judges_what_the_bundle_records_and_rescore_derives(
    denied: Path, tmp_path: Path
) -> None:
    """Decision 4, accepted: a verdict edited alone passes the gate, and is
    a DIFFER at rescore."""
    bundle = _copy(denied, tmp_path / "bundle")
    _set_policy(bundle, {**_json(bundle / "policy.json"), "verdict": "pass"})
    assert _cli("gate", "--bundle", bundle).exit_code == 0
    again = _cli("rescore", "--bundle", bundle)
    assert again.exit_code == 1
    assert "  ! policy: verdict recorded pass, rescored fail" in again.output


def test_rescore_passes_the_plan_hash_to_validation(
    reference_bundles: ReferenceBundles,
) -> None:
    with pytest.raises(rescore_module.RescoreError, match=NOT_THE_PLAN):
        rescore_module.rescore(reference_bundles["toy"].path, plan_sha256="0" * 64)
