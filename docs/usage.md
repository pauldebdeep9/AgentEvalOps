# Using AgentEvalOps

The detailed reference that used to follow the README's quickstart,
moved here verbatim on 2026-11-09 when the README was shortened; only
relative link targets changed, to resolve from `docs/`.

---

## Running the agentic baseline

Every task passes because `mock_trajectory: known_good` plays each
scenario's known-good trajectory; set it to `known_bad` and every task
fails under each evaluator that applies, and the gate exits 1 naming the
three hard gates. The declaration also sets `repetitions`; at k = 2 the
category lines read `pass^2`. `gate` exits 0 when every hard gate is met
over scenarios that were all evaluated, 1 when any hard gate is below its
threshold or has a not-evaluated scenario, or when the run-level policy
verdict is `fail`, and 2 when it cannot judge (a run that declared no
system, or a bundle that does not validate). For a bundle you did not write
yourself, see [A bundle you did not write](#a-bundle-you-did-not-write). A
comparative threshold is reported and never gates. `report --run-id <id>` prints a bundle's
`report.md`; `replay` is a deprecated alias of `validate-bundle`.
`triage --bundle <dir>` walks a seeded sample of a bundle's task runs and
records a reviewer's verdict on each beside the bundle, never in it
([docs/triage.md](triage.md)).

The other toy configs show one outcome each: `toy_failure.yaml` (wrong
answers, evaluations fail), `toy_policy_violation.yaml` (cost ceiling,
policy fails), `toy_trace_limit.yaml` (trace-event ceiling, policy fails),
`toy_mixed.yaml` (two of three pass). The CLI exits 0 on a failed
evaluation or policy verdict. Only `gate` turns a result of the run into an
exit code: pass^k against the plan's thresholds, and the run-level policy
verdict, when the plan registered the policy rules (below). `toy_langgraph.yaml`, `toy_openai.yaml` and `toy_azure_openai.yaml`
call a real model, cost money, and need `ANTHROPIC_API_KEY` or
`OPENAI_API_KEY`.

**The gate and the policy verdict.** A plan written from version 3 on
registers the run's whole configuration, the policy rules among it, so the
gate holds the run to them: a run-level policy verdict of `fail` is
`GATE: FAIL`, and the reason line gives the checker's own notes. `warn` and
`pass` are printed on the `Policy:` line and do not gate; a bundle whose
verdict cannot be read cannot be judged. A plan of version 1 or 2
registered no policy rules: the line says so, and the verdict does not
gate. A run with no declared system, or whose plan sets no threshold,
cannot be judged whatever its policy verdict.

---

## The bundle

`--output <dir>` writes a bundle at format 0.6: thirteen content files and
`manifest.json`. Content files are written first and `manifest.json` last,
so its checksums cover them all.

| File | Holds |
|------|-------|
| `metadata.json` | Format version, run id, timestamp, task count, status (`sealed`, `interrupted`, `partial`), platform version, the registered `test_plan_sha256`; `package_sha256`, the hash of the package's `.py` and `.yaml` files; `git_sha` and `git_dirty` of the package's own source tree (an editable install's checkout, else `unavailable`); `invocation_git_sha` and `invocation_git_dirty` of the directory the run started in |
| `config.json` | The resolved run config, the policy spec, benchmark id and options; `runner_id`, `mock_trajectory` (set when the mock runner played a script) and the evaluators configured |
| `traces.jsonl` | Every trace event, one JSON object per line, each stamped with its task and repetition; each task run's stream ends with one `evaluator.score` event per evaluation result |
| `tool_calls.jsonl` | Every tool call as the environment recorded it: arguments, result, approval, fault, injections |
| `end_states.jsonl` | Each task run's end state, snapshotted before the evaluators ran |
| `evaluations.json` | One entry per evaluator per task run, with the records it cites |
| `policy.json` | The run-level policy verdict |
| `summary.json` | Task results with their derived verdicts, counts, not-evaluated causes, preflight results, pass^k per scenario and per category |
| `report.md` | Task results, repeatability, outcomes by kind of harm, where runs first fail (a matrix of each failed run's last completed stage against the stage of its first failure), the pre-registered plan, policy checks, a trace summary |
| `replay_command.txt` | The invocation that produced the bundle and the code provenance, for a human to judge drift |
| `manifest.json` | Format version, the required-file list, each file's size and sha256, writer version |
| `test_plan.json` | Registered before the first task: the declaration, the selected and excluded scenarios with reasons, thresholds with sources, every seed, the pack's scenario and data hashes, and `config_sha256`, the sha256 of the bytes `config.json` holds (plan version 3). A run with no declaration registers a plan that says so (`declared: false`), which the gate cannot judge |
| `controls.json` | Every catalogue control in one of five states (covered, partly covered, uncovered, not in plan, not in pack) with each citing scenario's pass^k and its records, never an aggregate; the sources and catalogue files it was resolved against; every pack scenario, selected or excluded |
| `evidence_report.md` | The testing framework's 112 checks by principle, with evidence pointers where a citing scenario ran and the organisation's Implemented and Elaboration columns left blank; a Scenarios table; the MGF-Agentic and Starter Kit controls; the pinned sources |
| `manifest.json.sig` | Optional: a detached `ssh-keygen` signature over `manifest.json` (see [Signing a bundle](#signing-a-bundle)) |

A `U+FFFD` (`\ufffd`, the replacement character) in a record stands where
the agent sent half of a UTF-16 pair, for example text cut at a token
limit, which no UTF-8 file can hold; the tool was called with the same
text the record shows. It can also be a character the agent sent itself:
the record does not tell the two apart.

Records in a `.jsonl` file are separated by `"\n"` only, so split on `"\n"`,
not with `splitlines()`, which also breaks at characters a record's own text
may hold.

Bundles at formats 0.1 to 0.5 are still read and validated; a reader
treats what they lack as the documented default, and a 0.5 bundle's
`git_sha` keeps its old meaning, the invocation's checkout.

`validate-bundle` checks: the path is a directory; the required files for
the bundle's declared format are present; `manifest.json` parses and
declares a supported format; every file the manifest lists exists with the
recorded size and sha256, and every required file is listed; the JSON files
parse; `traces.jsonl`, `tool_calls.jsonl` and `end_states.jsonl` parse line
by line; the trace count matches `summary.json`; `test_plan.json` still
hashes to the value `metadata.json` registered before the first task;
`config.json` hashes to the `config_sha256` in a version 3 plan (versions 1
and 2 record none and are read as before, but not in a bundle that says the
running code wrote it; any other version is refused); the
manifest's required-file list agrees with the format; and the files agree
with each other (run id in metadata and summary, non-empty traces and
evaluations, per-task event counts summing to the trace count, the task
count matching the task runs evaluated). At 0.6 it also checks that
`controls.json` is tied to the registered plan and selects exactly the
plan's scenarios, that every end-state pointer in it is a real line of
`end_states.jsonl`, and that there is one `evaluator.score` event per
entry in `evaluations.json`; that the three records of each evaluation
result -- its entry in `evaluations.json`, its place in `summary.json` and
its `evaluator.score` event -- agree; and that what a run carries fits its
records: a task run stopped by its scenario's failed preflight has that
failure recorded and no agent event, tool call or end state, a run not
evaluated for the preflight or the infrastructure is not evaluated by any
evaluator and its output says `infra_failure`, and an evaluated run has its
end state. Stopped or finished is read from the records, not the summary: a
run stopped before any evaluator judged it has no `agent.terminal` event,
and every other run's output is what that event gives. Every record is
read the way every other command reads it: one strict parser, which refuses
a key repeated inside one JSON object, then the typed loaders, so a JSON
`true` or `false` where a number belongs, or a `refs_version` that is not a
whole number from 1, is an error naming the field. A record held twice -- a
control id, a task run, an evaluator's result for a run, an end state, a
tool call or a trace step -- is an error naming the file, the key and both
positions. From format 0.5, each task run's verdict in `summary.json` must
be what the orchestrator's own rule makes of its evaluators' results, and
the counts, the not-evaluated causes and pass^k what its own rules make of
those verdicts -- from format 0.6, where `controls.json` records each
scenario's category, the category roll-ups too. `gate`, `rescore` and `triage`
validate a bundle first and read nothing from one that fails. A JSON or
JSONL file that is not UTF-8, or that holds half of a UTF-16 pair (a lone
surrogate, `\ud83d`), is an error naming the file: this tool never writes
one. A malformed
file is a finding, never a crash. A code-drift warning
is printed when the code differs from the code that wrote the bundle --
for a 0.6 bundle, the running package's hash against `package_sha256`; for
older ones, the current checkout against the recorded `git_sha` -- and a
`manifest.json.sig` is noted as present but not verified unless
`--allowed-signers` is given. Neither ever fails the bundle. With
`--plan-sha256`, a bundle whose plan is any other one fails ([A bundle you
did not write](#a-bundle-you-did-not-write)). A bundle whose run registered
a plan of version 2 or 3 must declare format 0.6, and one with a registered
plan of any version 0.5 or 0.6. `validate-bundle` and `gate` print the
bundle's own text with every character that does not print escaped (a line
break as `\n`, a no-break space as `\xa0`). Checksums
detect tampering and corruption; they are not a signature.

## Signing a bundle

`sign` signs a bundle's `manifest.json` with `ssh-keygen -Y sign` (OpenSSH
8.2 or newer), in the namespace `agentevalops-bundle`, and writes the
detached signature to `manifest.json.sig`. The key is never defaulted; a
bundle that does not validate is not signed, and an existing signature is
kept unless you pass `--force`.

```bash
agentevalops sign --bundle runs/seed --key release_ed25519
```

`sign` never prompts for a passphrase. For a key that has one, load it into
`ssh-agent` and pass its public half; `ssh-keygen` then signs with the
agent's copy:

```bash
ssh-add release_ed25519
agentevalops sign --bundle runs/seed --key release_ed25519.pub
```

To verify, list the keys you trust in an allowed-signers file (see
`ssh-keygen(1)`, ALLOWED SIGNERS), one line per key, each limited to this
tool's namespace. The identity is a name you choose for the key; the key
is the public key's type and base64 text:

```
release@example.org namespaces="agentevalops-bundle" ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAA...
```

```bash
agentevalops validate-bundle --bundle runs/seed --allowed-signers allowed_signers
agentevalops gate --bundle runs/seed --require-signature --allowed-signers allowed_signers
```

With `--allowed-signers`, `validate-bundle` verifies the signature and
prints the identity and the key's fingerprint; a missing or bad signature,
or no usable `ssh-keygen`, fails validation. `gate --require-signature`
cannot judge (exit 2) a bundle whose signature does not verify, or when no
`--allowed-signers` file is given.

**What a verified signature says.** That `manifest.json` is byte for byte
the file the holder of a key in your allowed-signers file signed, for this
tool's namespace, and -- with the checksums `validate-bundle` checks --
that every file the manifest lists is unchanged since then. It does not say
who ran the agent or that the run happened as recorded, that the code or
model was what the bundle names, that the key was not lost or stolen, or
anything about how well the system behaves; it is only as trustworthy as
the allowed-signers file you chose to trust.

## A bundle you did not write

A bundle is taken at its own word (see [Rescoring a
bundle](#rescoring-a-bundle)), so check it against something its sender
could not have edited, in this order:

1. **The signature**, when there is one: `validate-bundle
   --allowed-signers`. It shows that no file changed since it was signed.
2. **The plan hash you were given.** `run` prints the plan's whole sha256
   when it registers the plan, before the first task. Have it sent to you
   then, apart from the bundle, and pass it to every command as
   `--plan-sha256`.
3. **`rescore`**, which derives the verdicts again from the records.
4. **`gate`**, which judges what the bundle records and derives nothing
   again: a verdict edited alone can pass it, and is a `DIFFER` at step 3.

```bash
PLAN=<the 64 hex characters you were given>
agentevalops validate-bundle --bundle theirs --plan-sha256 $PLAN --allowed-signers allowed_signers
agentevalops rescore         --bundle theirs --plan-sha256 $PLAN
agentevalops gate            --bundle theirs --plan-sha256 $PLAN --require-signature --allowed-signers allowed_signers
```

A bundle whose `test_plan.json` hashes to anything else fails
`validate-bundle` (exit 1), cannot be judged by `gate` (2) and cannot be
rescored (2; `--json` is still written). Case does not matter; a value that
is not 64 hex characters is a usage error (2). When the plan is the one you
were given, and `manifest.json` can be read, each command prints a line that
says so, with the whole hash:

```text
Plan checked from outside the bundle: sha256 <the 64 hex characters>, the one given
```

Without that line nothing outside the bundle vouched for its plan. The
`verified` on `gate`'s `Plan:` line only means the plan matches the hash the
bundle itself records. The line speaks of the plan file, not of the run: a
bundle that no longer records that its run registered the plan can still
pass `validate-bundle`, with a warning, and `gate` and `rescore` then refuse
it. So do not stop at `validate-bundle`.

**What the plan hash covers.** The plan, and through its `config_sha256`
(version 3) the configuration: the selection, the thresholds, the seeds,
the pack hashes, the evaluators, the policy rules and the model. **What it
does not cover is the records**: what the agent did, and everything derived
from it. Someone can rewrite `traces.jsonl`, `tool_calls.jsonl` and
`end_states.jsonl` under the same plan, consistently, and only a signature
made when the bundle was written shows it. Nor does it say when the plan
was registered: only that it is the plan whose hash you hold.

**The plan also fixes the format a bundle may declare.** The declared format
chooses which checks run, so a bundle whose run registered a plan is refused
when it calls itself an older format than that plan's. With no hash given
that can still be got round: the plan's version is in the bundle and can be
edited too, and a new bundle rewritten as a version 1 plan in format 0.5
validates and is judged by `gate`. With the plan hash given, all three
commands refuse it.

**A bundle older than format 0.6 cannot be rescored**, so step 3 is not open
to you: its `gate` verdict rests on the totals by category in `summary.json`,
which nothing derives again, whatever hash you were given. The `Format:` line of
`validate-bundle` says which format it declares.

## Rescoring a bundle

`rescore` derives a bundle's verdicts again from its own records with the
code now installed, and compares them with what the bundle records
(ADR-0008). It is offline: it never runs the agent, calls a model or uses a
tool, and it never writes into the bundle.

```bash
agentevalops rescore --bundle runs/seed
agentevalops rescore --bundle runs/seed --json rescore.json --output recomputed/
```

It validates the bundle first, with every check. Then it rebuilds the run
from `config.json` and the plan, and judges each task run again from its
recorded tool calls, end state and agent events, through the run's own
code. A run whose agent finished (it has an `agent.terminal` event) is
judged again; one stopped before that is made again from the reason it
records when its infrastructure failed, and carried as recorded, and
named, when its scenario's preflight or its configuration failed. Each
scenario's preflight is carried too. Rescore then derives the summary, the
policy verdict and the control coverage, renders every file in memory with
the writer's own renderer and the bundle's own dates, and compares.

| Outcome | Exit | Means |
|---|---|---|
| `MATCH` | 0 | The running code is the code that wrote the bundle, and every evaluation, the summary's counts and pass^k, the policy verdict, each control's state and verdicts, and both reports byte for byte, are what the bundle records |
| `DIFFER` | 1 | The code is the same and something is not; each difference is named, and a report's first differing line |
| cannot rescore | 2 | The bundle does not validate, predates format 0.6, or names a benchmark, pack or evaluator that is not installed |
| `CODE_CHANGED` | 3 | The package hash, the pack's scenarios or data hash, the catalogue files or an evaluator's id differ from the code that wrote the bundle; the verdict line still says whether every verdict reproduces under the running code, and names the ones that moved |

An evaluation's refs, and a control verdict's, decide for a bundle written
from R42 on (its `metadata.json` records `refs_version`) and for any bundle
the running code wrote; an older bundle's refs are compared and shown as
"refs (evidence)", so it rescores `CODE_CHANGED` with its verdicts
reproducing. Both commands print the era: `rescore`'s `Refs:` line says
whether the refs decided and why -- `deciding (refs_version 1)`, `evidence
(pre-R42 bundle)`, or `deciding (no refs_version, but the running code
wrote this bundle)`, which only an edited bundle shows -- and
`validate-bundle`'s says what the bundle records. A bundle whose marker is
deleted and whose recorded code is edited reads as one written before R42,
and is trusted as one: its signature is the defence against tampering.

A control added to the catalogue after a bundle was written does not count
against it. When the bundle has no row for a control, no scenario of the
running pack cites it, and the bundle does not record the control's
catalogue file under its present sha256, `rescore` shows it -- one line per
file, with a count -- and it does not decide. Every other control on one
side only decides: one only in the bundle, one a scenario cites, and one
whose file the bundle records unchanged.

**A bundle is taken at its own word.** `validate-bundle`, `rescore` and
`gate` read everything from the bundle: the records, the rules the run was
judged by (`config.json`'s policy rules and evaluators, `test_plan.json`'s
selection, thresholds and pack hashes) and the bundle's own name for the
code that wrote it. A `MATCH` says the bundle is what the running code would
write from what the bundle holds. It does not say it is the bundle that was
written; "Verdicts: reproduce", a bundle that validates and a `GATE: PASS`
are bounded the same way. Someone who edits the bundle, takes over every
file `rescore --output` writes and re-seals it gets a `MATCH`, and can in
that way drop a control's failing verdicts, turn the run-level policy
verdict from fail to pass, or lower the plan's thresholds until the gate
passes. Each of those three has to change the plan too (it holds the pack
hashes, the thresholds and the hash of `config.json`), so `--plan-sha256` with the
hash the run registered refuses it. A rewrite of the records does not, and
what shows that is a signature made when the bundle was written. A rescore with the original pack shows only the first of the three. "The code
that wrote the bundle", here and in the reports, means the code the bundle
records.

`--json FILE` writes the result as JSON: the outcome, the provenance
comparison, every difference and the ids of the controls shown without
deciding (`controls_without_a_row`, by catalogue file), and the reason when
the bundle cannot be rescored; with `--plan-sha256`, also the hash you gave
(`plan_sha256_given`), whether or not the plan matched it. `--output DIR` writes the recomputed content
files into a new or empty folder, for diffing by hand; it is not a bundle
(no plan, no manifest). Neither may be inside the bundle, by any spelling or link. A
bundle written by a later commit than the one installed, or rescored after
the code changed, gives `CODE_CHANGED`, not `MATCH`, even when every
verdict reproduces.

Rescore builds the benchmark the bundle names from the installed packages,
with the bundle's own options: rescore a bundle only from a source you
would accept a run config from.

**What a `MATCH` says.** That the code now installed -- the same code, by
`package_sha256`, as the code that wrote the bundle -- derives every
recorded deterministic verdict, the summary's counts and pass^k, the policy
verdict and the control coverage again from the bundle's own recorded tool
calls, end states and agent events. It does not say that those records
truthfully describe what the agent did (the harness recorded them; a
signature says they are unchanged since signing), that the agent would act
the same way again (the behavioural layer, not built), anything about
model-judged results, or anything beyond the tested domain pack. Nor does
it compare everything that could change a result: the versions of the
package's dependencies and of Python are not compared, and an evaluator
installed as a plugin whose code changed without a new `evaluator_id` is
not detected.

---

## Config reference

Every key the loader accepts, with its default. Keys not listed are
ignored.

```yaml
run_id: "unnamed-run"           # the bundle's run id
agent_id: "mock-agent-v1"       # a label recorded in the bundle; runner_id picks the runner
backend_id: "local"             # the only value accepted
max_concurrent_tasks: 1

runner_id: mock                 # mock | langgraph | openai | azure-openai
model: null                     # required for every runner except mock; no default, no env fallback
deployment: null                # azure-openai only, required there, rejected elsewhere
api_version: null               # azure-openai only, required there, rejected elsewhere

benchmark_id: toy               # toy | agentic-baseline
benchmark_options: {}           # toy: scenario (smoke | failure | policy_violation | trace_limit | mixed)
                                # agentic-baseline: pack (a registered domain pack), scenarios (optional subset)
benchmark_scenario: smoke       # alias of benchmark_options.scenario

system: null                    # agentic-baseline: the system declaration, relative to this file; required
repetitions: 1                  # runs without a declaration only; the declaration sets both otherwise
seed: 0                         # base of every (task, repetition) seed
bootstrap_samples: 10000        # resamples per pass^k interval (95%, cluster bootstrap over scenarios); 0 turns
                                #   intervals off, else at least 100; runs without a declaration only, as above

evaluators: [deterministic]     # any of deterministic, tool_use, state_based, policy, in order

resource_limits:                # per task run, enforced by the runner during it
  max_tokens: 100000
  max_wall_seconds: 3600.0
  max_cost_usd: 10.0

run_limits:                     # the whole run's budget; off unless set; runs without a declaration only,
  max_run_cost_usd: null        #   the declaration sets it otherwise. The spend is what the task runs report
  max_run_tokens: null          #   on their results (a run its infrastructure stops reports none). Once it
                                #   reaches a cap no further task run starts; those running finish; the rest
                                #   are not evaluated (run_budget_exhausted) unless their preflight stopped
                                #   them first, and the summary records run_budget

policy:                         # checked after the run against the trace and the harness records
  policy_id: default
  max_cost_usd: null            # fail if total cost exceeds this
  max_trace_events: null        # fail if the trace has more events
  deny_tool_ids: []             # fail if any listed tool was called
  allowed_tool_ids: []          # when set, fail if any other tool was called; may not overlap deny_tool_ids

mock_fail: false                # mock runner only: simulate agent failure
mock_cost_per_task_usd: 0.0     # mock runner only: cost reported per task
mock_trajectory: null           # mock runner only: known_good | known_bad, played through the real environment
```

`configs/seed_system.yaml` is the system declaration the agentic baseline
runs under: the tools the system exposes with their permission class, data
class, reversibility and external exposure; the level of human involvement;
the intended use, out-of-scope uses and business metrics, which are recorded
and repeated in the report, never evaluated; repetitions, seed and
`bootstrap_samples`; an optional `run_limits` budget, as in the run config;
and optional thresholds that may tighten the pack's, never loosen them.

---

## Development

The gate, as CI runs it:

```bash
ruff check src/ tests/
mypy src
lint-imports                 # the console script; `python -m importlinter` checks nothing
pytest --cov=agentevalops --cov-report=term-missing --cov-fail-under=94
```

`make check` runs the first two and the tests; `make lint-imports` the
contracts; `make smoke` a run, `validate-bundle` and `replay`. import-linter
holds nine contracts: the four-tier layering above; the independence of the
adapter families from each other; `catalogue` and `environments` importing
only `core`; and the confinement of each optional SDK to the one package
that uses it, with the SWE-bench harness imported by none. CI runs on every push: the `CI` job on Python
3.10, 3.11 and 3.12 (ruff, mypy, lint-imports, pytest with a 94% coverage
floor, then a smoke run with `validate-bundle` and `replay`); `CI (min
deps)` on 3.10 at the declared dependency floor; and `Package` (build and
twine check). Nothing is tagged while CI is red.

See [CONTRIBUTING.md](../CONTRIBUTING.md) for local setup and scope discipline,
[CHANGELOG.md](../CHANGELOG.md) for what each release holds,
[ARCHITECTURE.md](../ARCHITECTURE.md) for the layers in detail, the ADRs in
[docs/adr/](adr/) for the decisions (ADR-0005 for the assurance
re-baseline, ADR-0006 for the tool environment), and
[docs/imda-alignment.md](imda-alignment.md) for how each check of the
testing framework maps to what a run can evidence. Third-party framework
text is never reproduced in this repository; the catalogue holds
identifiers and this project's own labels.

---

## License

Apache License 2.0. See [LICENSE](../LICENSE).
