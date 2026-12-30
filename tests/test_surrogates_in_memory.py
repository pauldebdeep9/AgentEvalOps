"""A lone surrogate, where the files cannot show it (ROADMAP R46).

Every writer repairs text too, so a bundle looks right even when the agent
or an evaluator was given the raw half. These tests look at what each of
them received, at the run's own summary, and at ``rescore``'s refusals.
They came from the R46 mutation review: each kills a mutant that
``test_surrogates.py`` let through.
"""

from __future__ import annotations

import asyncio
import dataclasses
import io
import json
import sys
from typing import Any

import pytest
from test_agentic_baseline import _SOLVE, _TestPack
from typer.testing import CliRunner

from agentevalops.agents.mock_runner import MockAgentRunner
from agentevalops.benchmarks.agentic_baseline import AgenticBaselineBenchmark
from agentevalops.cli import app
from agentevalops.core.errors import InfrastructureError
from agentevalops.core.schemas import (
    ResourceLimits,
    RunConfig,
    ToolResult,
)
from agentevalops.core.types import BACKEND_LOCAL, AgentId, RunId
from agentevalops.environments import toy_environment
from agentevalops.evaluators.deterministic import DeterministicEvaluator
from agentevalops.orchestration.local import LocalOrchestrator
from agentevalops.policy.basic_checker import BasicPolicyChecker
from agentevalops.replay import rescore as rescore_module
from agentevalops.stores.memory import InMemoryTraceStore

HALF, MARK = "\ud83d", "\ufffd"


class _Leaky:
    """An environment that is not the package's and gives raw halves back."""

    def __init__(self, task_id: Any) -> None:
        self.inner, self.seen = toy_environment(task_id), []

    async def list_tools(self) -> Any:
        return await self.inner.list_tools()

    async def call(self, name: Any, arguments: Any) -> Any:
        self.seen.append((name, arguments))
        done = await self.inner.call(name, arguments)
        return ToolResult(content=done.content + HALF, error=done.error)

    async def snapshot(self) -> Any:
        return {HALF: HALF}

    def records(self) -> Any:
        return [
            dataclasses.replace(
                r, tool_name=r.tool_name + HALF, arguments={HALF: [HALF]}, result=HALF
            )
            for r in self.inner.records()
        ]


class _Evaluator(DeterministicEvaluator):
    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[Any] = []
        self.traces: list[Any] = []

    async def evaluate(
        self, task: Any, output: Any, trace: Any, context: Any = None
    ) -> Any:
        self.contexts.append(context)
        self.traces.append(list(trace))
        return await super().evaluate(task, output, trace, context)


class _Agent(MockAgentRunner):
    got: list[Any]
    end: Exception | None = None

    async def run(self, input: Any, limits: Any) -> Any:
        self.got.append(await input.environment.call("calculator", {"expression": "1"}))
        if self.end is not None:
            raise self.end
        return await super().run(input, limits)


def _go(known_good: Any = _SOLVE, end: Any = None, prepare: Any = None) -> Any:
    envs: list[_Leaky] = []

    class Pack(_TestPack):
        def scenarios(self) -> Any:
            return [dataclasses.replace(super().scenarios()[0], known_good=known_good)]

        def build_environment(self, scenario: Any, task_id: Any) -> Any:
            if prepare is not None:
                raise prepare
            envs.append(_Leaky(task_id))
            return envs[-1]

    ev, agent = _Evaluator(), _Agent(scripts={"add": _SOLVE})
    agent.got, agent.end = [], end
    orch = LocalOrchestrator(
        run_config=RunConfig(
            run_id=RunId("x"),
            agent_id=AgentId("a"),
            backend_id=BACKEND_LOCAL,
            resource_limits=ResourceLimits(),
        ),
        benchmark=AgenticBaselineBenchmark(Pack()),
        runner=agent,
        trace_store=InMemoryTraceStore(),
        evaluator=ev,
        policy_checker=BasicPolicyChecker(),
    )
    return asyncio.run(orch.run()), orch, ev, agent, envs


def _check_context(context: Any) -> Any:
    (first, *_) = context.records
    assert (first.tool_name, first.arguments, first.result) == (
        f"calculator{MARK}",
        {MARK: [MARK]},
        MARK,
    )
    assert context.end_state == {MARK: MARK}


def test_the_agent_and_the_evaluators_see_no_raw_half_from_an_environment() -> None:
    _, orch, ev, agent, _ = _go()
    assert [g.content for g in agent.got] == [f"1{MARK}"]
    _check_context(ev.contexts[-1])
    assert orch.tool_call_records[0].result == MARK


def test_the_preflight_is_judged_on_the_same_text() -> None:
    good = ({"call": "calculator", "arguments": {"expression": HALF}}, {"finish": "4"})
    _, _, ev, _, envs = _go(good)
    _check_context(ev.contexts[0])
    assert envs[0].seen == [("calculator", {"expression": MARK})]
    json.dumps([e.payload for e in ev.traces[0]], ensure_ascii=False).encode()


def test_a_stopped_run_s_reason_is_well_formed_in_memory() -> None:
    summary, *_ = _go(end=InfrastructureError(f"cut {HALF}"))
    assert summary.task_results[0].output.error == f"cut {MARK}"
    assert HALF not in (summary.task_results[0].evaluation.notes or "")


def test_a_failed_preflight_s_reason_is_well_formed_in_memory() -> None:
    summary, *_ = _go(prepare=InfrastructureError(f"cut {HALF}"))
    assert summary.preflight[0].cause.endswith(f"cut {MARK}")


def _rescore(*args: Any) -> Any:
    return CliRunner().invoke(app, ["rescore", *map(str, args)])


def test_an_output_that_turns_out_inside_the_bundle_keeps_its_own_reason(
    reference_bundles: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    calls: list[Any] = []
    real = rescore_module.inside

    def late(path: Any, folder: Any) -> Any:
        calls.append(path)
        return len(calls) > 1 or real(path, folder)  # only the check after mkdir

    monkeypatch.setattr(rescore_module, "inside", late)
    out = tmp_path / "out"
    done = _rescore("--bundle", reference_bundles["toy"].path, "--output", out)
    assert done.exit_code == 2
    assert "is inside the bundle" in done.output
    assert "cannot write the result" not in done.output
    assert done.output.count("CANNOT RESCORE") == 1
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("handler", ["strict", "surrogateescape"])
def test_main_escapes_what_stdout_cannot_encode(monkeypatch: Any, handler: Any) -> None:
    from agentevalops import cli

    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="utf-8", errors=handler)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(cli, "app", lambda: print(f"x{HALF}"))
    cli.main()
    out.flush()
    assert raw.getvalue() == b"x\\ud83d\n"


def test_rescore_json_holds_a_reason_with_a_half(
    reference_bundles: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    def broken(bundle: Any) -> Any:
        raise ValueError(f"cut {HALF}")

    monkeypatch.setattr(rescore_module, "rescore", broken)
    report = tmp_path / "r.json"
    done = _rescore("--bundle", reference_bundles["toy"].path, "--json", report)
    assert done.exit_code == 2
    assert json.loads(report.read_text("utf-8"))["reason"].endswith(f"cut {MARK}")


def test_rescore_json_is_written_with_a_half_in_the_result(
    reference_bundles: Any, tmp_path: Any, monkeypatch: Any
) -> None:
    real = rescore_module.rescore
    monkeypatch.setattr(
        rescore_module,
        "rescore",
        lambda b: dataclasses.replace(real(b), carried=(HALF,)),
    )
    report = tmp_path / "r.json"
    done = _rescore("--bundle", reference_bundles["toy"].path, "--json", report)
    assert done.exit_code == 0, done.output
    assert json.loads(report.read_text("utf-8"))["carried"] == [MARK]


def test_arguments_the_rule_does_not_touch_go_back_byte_for_byte() -> None:
    import fake_clients as fakes

    from agentevalops.agents.openai_runner import OpenAIRunner

    raw = '{"expression":"1 + 1",  "s":"\\ud83d\\ude00 \u00e9"}'
    turn = fakes.OpenAIFakeMessage(
        content=None, tool_calls=[fakes.OpenAIFakeToolCall("i", "calculator", raw)]
    )
    client = fakes.OpenAIFakeClient(
        [
            fakes.OpenAIFakeResponse(turn, finish_reason="tool_calls"),
            fakes.OpenAIFakeResponse(fakes.OpenAIFakeMessage(content="done")),
        ]
    )
    fakes.collect(
        OpenAIRunner(agent_factory=lambda: client),
        fakes.make_input(),
        ResourceLimits(max_tokens=9999, max_wall_seconds=60.0, max_cost_usd=1.0),
    )
    (said,) = [
        m
        for m in client.chat.completions.calls[1]["messages"]
        if m["role"] == "assistant"
    ]
    assert said["tool_calls"][0]["function"]["arguments"] == raw


def test_an_annotation_line_holds_no_half() -> None:
    from agentevalops.triage.store import Annotation

    line = Annotation(
        task_id=HALF,
        repetition=0,
        verdict="fail",
        note="",
        annotated_at="t",
        run_id=HALF,
        annotator=None,
    ).to_line()
    line.encode("utf-8")
    assert json.loads(line)["task_id"] == MARK


def test_two_plan_keys_the_rule_makes_equal_are_one_key(
    reference_bundles: Any, tmp_path: Any
) -> None:
    from agentevalops.plans.io import plan_from_document, read_plan, write_plan

    doc = json.loads(
        (reference_bundles["seed"].path / "test_plan.json").read_text("utf-8")
    )
    plan = dataclasses.replace(
        plan_from_document(doc), seeds=dict([("a\ud83d", (1,)), ("a\ud83e", (2,))])
    )
    write_plan(tmp_path, plan)
    assert json.loads((tmp_path / "test_plan.json").read_text("utf-8"))["seeds"] == {
        f"a{MARK}": [2]
    }
    read_plan(tmp_path)
