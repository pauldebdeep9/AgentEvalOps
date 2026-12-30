# Changelog

All notable changes to AgentEvalOps are documented here.
Format loosely follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).

---

## [Unreleased]

### Added

- **The rules a run is judged by are registered before it runs**
  (2026-12-30; R47). A new plan (`plan_version` "3") records
  `config_sha256`, the hash of the bundle's `config.json`: the policy
  rules, the evaluators, the model and all else that file records.
  `validate-bundle` holds the file to it. The bundle format stays 0.6, and
  version 1 and 2 plans are read as before.
- **`--plan-sha256` on `validate-bundle`, `gate` and `rescore`**
  (2026-12-30; R47): check a bundle's plan against a hash from outside the
  bundle. `run` now prints the plan's whole sha256 when it registers it,
  not the first 12 characters.
- **A failed run-level policy verdict fails the gate** (2026-12-30; R47),
  when the plan registered the policy rules; the reason line gives the
  checker's notes. **Behaviour change:** a new run that meets every
  threshold but fails its policy, its cost ceiling included, was
  `GATE: PASS` and is now `GATE: FAIL`. `gate` prints a `Policy:` line for
  every bundle; under an older plan the verdict is shown and does not gate.
- **The commands say when the plan was checked from outside** (2026-12-30;
  R50): given `--plan-sha256` and a plan that matches, `validate-bundle`,
  `gate` and `rescore` each print one line with the whole hash, and
  `rescore --json` records the hash given as `plan_sha256_given`. Without
  the option nothing changes.
- **Triage, `agentevalops triage`** (2026-11-09; R38 complete: `dad2c25`,
  `102c484`, `dc46670` and the close-out, each green on CI and Package).
  Walks a seeded sample of a bundle's task runs -- every failed run and a
  share of the passing ones (`--passing-share`, 0.2), shuffled from the
  run's own seed -- one screen per run, and asks a reviewer for a verdict
  (pass, fail, defer) and a note before showing the harness's findings.
  The verdicts go to `<bundle>.triage.jsonl` beside the bundle, never in
  it; `--summarize` counts them, the reviewer x harness 2x2 first with its
  blind-spot and over-strict cells named. No model is called
  (`docs/triage.md`).
- **Where runs first fail** (2026-11-09; R37 complete: `0e0751d`,
  `3e52a67`, `e51aa4a`, `adaf6f8` and slice 3, each green on CI and
  Package). `report.md` gains a matrix of the failed task
  runs -- rows the last completed stage, columns the stage of the first
  failure -- over six harness stages (parse, issue, gate, exec, handle,
  finish), judged from the failing evaluations' record citations by a
  fixed precedence, with an "unattributed" column for a run that cites
  none; every failed run lands in exactly one cell, and not-evaluated
  runs are counted apart (`reports/heatmap.py`). Derived at render time
  from records a 0.5+ bundle already holds: no new file, no schema change,
  and rescore re-renders it byte for byte. An all-pass run says the
  matrix is empty. Scripted known-bad trajectories pin all five kinds of
  cell (`tests/test_transition_cells.py`).
- **A script step, `observe`** (2026-11-09; R37 slice 3). `{"observe":
  text}` in a scripted trajectory emits an `agent.observation` event --
  what the scripted agent makes of the result it just got -- so a script
  can complete a call's "handle" stage. The scripted mock is the first
  runner to emit `agent.observation`, which leaves the enum guard's
  allowlist.
- **Bootstrap intervals on pass^k** (2026-11-09; R36 complete: slices
  `17610e0`, `57f4f56`, `a828ce3` and the close-out, each green on CI and
  Package). Each pass^k rate in `summary.json` -- per category, and
  `overall_pass_k_interval` over every scenario -- carries a seeded 95%
  interval (`low`, `high`, `b`, `seed`, `n_scenarios`, `method`): a
  cluster bootstrap over the decided scenarios with nearest-rank
  percentiles (`scorers/bootstrap.py`). `bootstrap_samples`, beside
  `repetitions` and `seed` in the declaration or the run config, sets the
  resamples: 10,000 unless set, 0 for none, else at least 100; a
  non-number names the field. Rescore reproduces the intervals byte for
  byte; a bundle from before R36 gets none. The CLI (a new `Pass^k`
  line, and each category line) and `report.md` state each interval as
  "95% CI [a, b] over n decided", or why there is none; the overall line
  shows passed-of-decided beside the all-scenarios rate; at 0/n or n/n a
  display-only rule-of-three bound stands beside the zero-width interval.
  The gate reads the rate, as before. **Seed shape:** `seed` is a string,
  the 64-character lowercase hex of the derived 256-bit seed; the slice 1
  and 2 commits wrote the integer, and the loader now refuses it (no
  released bundle carried one). A reader older than R36 refuses a summary
  with an interval (owner decisions of 2026-11-09, ROADMAP §0).
- **A run-level budget, `run_limits`** (2026-11-08; slice 1 `9edf9e3`,
  slice 2 `5994f14`, both green on CI and Package; ROADMAP R35, closes
  external review finding 9). `max_run_cost_usd` and
  `max_run_tokens`, off unless set, in the run config or -- like
  `repetitions` and `seed` -- the system declaration, cap a whole run's
  spend, where `resource_limits` caps each task run. Once the spend the
  started task runs report reaches a cap, no further task run starts; those
  running finish; each run not started is recorded not evaluated, with the
  new cause `run_budget_exhausted`. `summary.json` records `run_budget`
  (caps, spend, and `tripped`: whether the budget stopped any task run),
  and the CLI and `report.md` print one line, only when a cap is set,
  saying whether a cap was reached and how many task runs it stopped. A
  non-number names the field; a misspelt key or a non-positive cap is
  refused. The gate fails closed on a hard-gated scenario not run (a
  comparative category does not gate, as before); rescore carries the runs
  not started, and `validate-bundle` holds each to its records (ADR-0008
  R6, amended). A cost within float rounding of a cap has reached it. Not
  counted: what a task run spent before its infrastructure stopped it,
  which its result does not record. A reader older than R35 refuses a bundle
  with a cap set (owner, Q1); bundles without one are unchanged.
- **Rescore** (2026-11-04, `6f55bbc`, `e29b2de`; ROADMAP R29 (b2), met;
  ADR-0008 R1-R6). `agentevalops rescore --bundle DIR [--json FILE]
  [--output DIR]` derives a bundle's verdicts again from its own records with
  the installed code and compares: `MATCH` (exit 0), `DIFFER` (1), cannot
  rescore (2), `CODE_CHANGED` (3) when the package, the pack's hashes, the
  catalogue files or an evaluator id differ, still naming the verdicts that
  moved. Offline and read-only: it never runs the agent or a model, never
  writes into the bundle, and reads no clock. It validates first, rebuilds
  the run, judges each task run through the run's own code, and renders
  every file with the writer's own renderer to compare; R3's results and
  both reports decide, other files' bytes are listed. `--json` writes the
  machine-readable result; `--output` the recomputed files, which are not a
  bundle. The README's "Rescoring a bundle" says what a `MATCH` does not.
- **validate-bundle reads stopped or finished from the records**
  (`40e0157`): a run stopped before any evaluator judged it has no
  `agent.terminal` event, and every other run's output is what that event
  gives.
- **The README's diagrams as generated SVG** (2026-11-04, `0f0530f`).
  `scripts/render_diagrams.py` draws the package structure and one run,
  light and dark, from the data at its top, into `docs/diagrams/`; the
  README shows the light or dark file by the reader's colour scheme, in
  place of the two Mermaid blocks. Before drawing, the script checks that
  the structure names every package and top-level module and nothing else
  (the rule `tests/test_readme_drift.py` held the Mermaid block to), that
  each line fits its box, and that no label makes a claim.
  `tests/test_diagrams.py` fails when the committed SVGs are not a fresh
  render. The labels were checked against the code: the CLI's nine
  commands, the run's order (registry, plan, then the preflight, once per
  scenario, before any agent run).
- **Carried results must fit the records** (2026-11-03, `40da4b7`; ROADMAP
  R29 (b1); ADR-0008 R6). What rescore will take as recorded -- each
  scenario's preflight, the cause of a run never evaluated, the agent's
  output -- is now checked by `validate-bundle` at 0.6: a run stopped by a
  failed preflight has that failure recorded and no agent event, tool call
  or end state; a run not evaluated for the preflight or the
  infrastructure is not evaluated by any evaluator and its output says
  `infra_failure`; an evaluated run has its end state; every other run's
  output is what its `agent.terminal` event gives. No format change.
- **Golden format 0.6 bundles** (`09bc5ae`):
  `tests/fixtures/bundles/seed-narrow-0.6` and `seed-narrow-known-bad-0.6`,
  the seed pack narrowed to one scenario per category, about 200 KB each.
- **Groundwork for rescore, as library code** (`d1b632f`, `2384320`,
  `5308cdd`). The verdict and summary rules moved unchanged into
  `orchestration/verdicts.py`, which the orchestrator imports; typed
  loaders in `bundles/serializers.py` read a bundle's records back into
  their dataclasses (`from_jsonable`, `load_tool_call`,
  `load_trace_event`, `load_run_config`, ...), refusing a key the
  dataclass does not know; `replay/rebuild.py`'s `rebuild_run` rebuilds a
  run's benchmark, tasks and scenario descriptors from `config.json` and
  the plan, and says why when it cannot (a benchmark or pack not
  installed, a selected scenario missing, tasks or seeds that are not the
  plan's). No CLI change.
- **Signing a bundle** (2026-11-02, `a733ebc`; ROADMAP R29 (a); ADR-0008).
  `agentevalops sign --bundle DIR --key PATH [--force]` writes
  `manifest.json.sig`, a detached `ssh-keygen -Y sign` signature over
  `manifest.json` in the namespace `agentevalops-bundle`. The key is always
  an explicit path (a `.pub` path signs with `ssh-agent`); an invalid
  bundle, or an existing signature without `--force`, is refused.
  `validate-bundle --allowed-signers FILE` verifies it and names the signer
  and key fingerprint; a missing or bad signature is an error.
  `gate --require-signature --allowed-signers FILE` cannot judge an
  unverified bundle (exit 2). Needs OpenSSH 8.2 or newer; no Python
  dependency is added.
- **The three records of each evaluation result must agree** (`230f51b`):
  `validate-bundle` compares `evaluations.json`, the summary's task results
  and the `evaluator.score` events. This catches an inconsistent edit, not
  a careful forger who edits all three: a signature, or rescore, does.

### Changed

- **A bundle cannot declare an older format than its registered plan allows**
  (2026-12-30; R50). A registered plan of version 2 or 3 is only in a 0.6
  bundle, and one of any version only in a 0.5 or 0.6 one; anything else
  fails `validate-bundle`, so `gate` and `rescore` refuse it. Before, a new
  bundle relabelled as an older format escaped the newer checks and could
  pass the gate with its summary edited. Bundles written at an older format
  are not affected.
- **`gate` and `validate-bundle` print a bundle's own text and path
  escaped** (2026-12-30; R50), as `rescore` prints its result: a line break
  in a run id cannot print a line of its own. A run id or path that holds a
  no-break space or a joiner, which Python does not call printable, is
  printed escaped too.
- **A line separator in a record, or a closed pipe, never costs a run its
  result** (2026-12-30; R48, `36b6e02`, green on CI and
  Package; ADR-0008 as amended). A run whose agent sent
  U+0085, U+2028 or U+2029 sealed, exited 0, and left a bundle that
  `validate-bundle` refused: the readers split the JSONL files at those
  characters too. The records of a `.jsonl` file are now separated by `"\n"`
  and by nothing else, for every reader, the triage sidecar's included.
  Bundles already written this way now validate; a file whose records are
  separated by anything else no longer does. And `run` writes the bundle
  before it prints the outcome, so `agentevalops run ... | head -1` leaves a
  sealed bundle, where it left only the plan and the trace. Two more, from
  the review: a config whose YAML alias holds itself no longer ends in a
  traceback, and an empty `run_id` is refused before any task runs, where it
  sealed a bundle that did not validate. No format change.
- **A lone surrogate never loses a run or a result** (2026-12-30; R46,
  `3058623`, `4962a67`, green on CI and Package; ADR-0006 D4 and ADR-0008 as amended). Half of a UTF-16 pair in an agent's
  text cannot be written as UTF-8, and one ended `agentevalops run` in a
  traceback with nothing sealed -- after every task had run, when only a
  tool call held it. The orchestrator now replaces it with U+FFFD (or with
  the one character, for a split pair) in every event and every tool call
  before anything stores or judges it; every file is written through the
  same rule; and the OpenAI, Azure and LangGraph runners apply it to what
  the provider sends. `validate-bundle`, and with it `gate`, `rescore` and
  `triage`, refuses a bundle whose JSON or JSONL files hold a surrogate or
  are not UTF-8; the second used to end in a traceback. `rescore` no longer
  exits 1, `DIFFER`'s code, for a path it cannot look at or a result it
  cannot write. Text without a surrogate is recorded and written byte for
  byte as before. No format change.
- **A control new to the running catalogue is shown, not counted**
  (2026-12-30; R44, `2fa5a20`, green on CI and Package; ADR-0008 as
  amended). `rescore` counted any control on
  one side only as a difference, so the first control added to the
  catalogue would have made every older 0.6 bundle read `Verdicts: do not
  reproduce`. A control the bundle has no row for now decides only when a
  scenario of the running pack cites it, or the bundle records its
  catalogue file under the same name and sha256 (a deleted row); otherwise
  it gets a line per catalogue file, with a count, and `--json` lists the
  ids under `controls_without_a_row`. `MATCH` and `DIFFER` do not change.
  Accepted limit, written down and pinned by tests: `validate-bundle`,
  `rescore` and `gate` take a bundle at its own word. An unsigned bundle
  edited and then rewritten to agree with the running code reads as
  reproducing under `CODE_CHANGED`, and `MATCH` when what it records of the
  code and the rules is edited too -- a control's failing verdicts dropped,
  the policy verdict turned from fail to pass, or the plan's thresholds
  lowered until the gate passes. All three were possible before; a
  signature made when the bundle was written shows them. No format change.
- **One bundle, one reading** (2026-11-16; R43, `4d0da4d`, green on CI and
  Package). Every bundle record is parsed by one strict parser, which
  refuses a key repeated inside one JSON object, and `validate-bundle`
  loads every record through the typed loaders every other command uses.
  A duplicated control id, task run, evaluator row, end state, tool call
  or trace step is a validation error naming the file, the key and both
  positions. A JSON bool is refused wherever a number is read, and
  `refs_version` is a JSON integer from 1, so `validate-bundle` and
  `rescore` give one answer. From format 0.5, each task run's verdict in
  `summary.json` must be what the orchestrator's own `verdict()` makes of
  its evaluators' results, and the counts, causes and pass^k what its
  `tally()` and `aggregate()` make of the verdicts; from 0.6, where
  `controls.json` records each scenario's category, the category roll-ups
  too.
  `triage` now validates first, as `gate` and `rescore` already did.
  Closes four holes older than R42: a duplicated control id and a bool ref
  index that validated and rescored `MATCH`, a flipped summary verdict
  (review finding 9), and category roll-ups forged to all-pass, which made
  `gate` say PASS on a run that failed all 26 scenarios while only
  `rescore` saw it. Also closes the marker split R42 brought ("1" and 1.0
  validated, `rescore` refused). No schema change, no format bump, no new
  bundle file.
- **Refs decide a rescore by the bundle's era; `state_based` cites the
  terminal** (2026-11-09; R42 slice 1, `8f4dfb2`, green on CI and
  Package). A judged `state_based` failure cites the run's
  `agent.terminal` trace event, so a state-only failure lands in "Where
  runs first fail"'s finish column instead of unattributed; passes and
  not-applicable results cite nothing. A new bundle records
  `refs_version` (1) in `metadata.json`. For such a bundle, and for any
  bundle the running code wrote, a forged or dropped ref -- in an
  evaluation or a control verdict -- is a `DIFFER` naming the run and the
  evaluator; an older bundle's refs are shown as "refs (evidence)", and it
  rescores `CODE_CHANGED` with its verdicts reproducing. `rescore` and
  `validate-bundle` print the era on a `Refs:` line, and `rescore --json`
  carries it, so a bundle demoted to pre-R42 trust reads as one (ADR-0008
  R3, as amended). **A reader older than R42 refuses a bundle that records
  `refs_version`** -- a one-way step, as R35 and R36 took.
- **The heatmap prefers a cited call that went wrong** (2026-11-09; R42
  slice 2, `17a7361`, green on CI and Package). A run's first failure
  among its cited tool calls is the earliest one that was denied, faulted,
  errored or did not run, and only when none did, the earliest cited call;
  the section's reading line says so. Render-only. The seed known-bad
  bundle moves PC2 from parse -> issue to issue -> gate.
- **The rule-of-three bound is left out up to three decided scenarios**
  (2026-11-09; R37, `0e0751d` and its follow-up). Beside an interval of
  two or three decided scenarios it read "~ 0.00" (or "~ 1.00" at
  all-fail) and said nothing; the CLI and `report.md` now show the
  interval alone there, and the bound from four decided scenarios up,
  where it first says something (all-pass: ~ 0.25). The first cut left it
  out below three only. The honesty line is unchanged.
- **A run whose runner yielded its `agent.terminal` event is finished**
  (2026-11-04, `52e47c0`): if the runner's stream raises after it, the run is
  still harvested and judged, and the late error is a logged warning that
  changes no result. Before, such a run was recorded as stopped while its
  terminal event was in the trace, and the bundle failed validation.
- **An undeclared plan records the pack its run ran on** (`1d57db5`), in plan
  version 2's existing `pack` field: a value, not a format change.
- **Both reports say what a signature and a rescore `MATCH` do not**
  (`a70d2ed`), in their "What this report does not say".
- **The tests write the toy, seed, known-bad and two carried-result bundles
  once per session** (`ad6a45c`) and share them; the session fails if a test
  changes one in place. The uncovered suite went from 136 s to 112 s.

- **Both reports label their date as the run's creation** (2026-11-03,
  `b491ab4`): ``Run created: <created_at> (`created_at` in `metadata.json`)``,
  the same line in `report.md` and in the evidence report's header, which
  had said `Generated:` and `Created:`. The README documents signing: the
  `sign` command, an allowed-signers file, keys with a passphrase through
  `ssh-agent`, and what a verified signature says.
- **`report.md` is dated by the bundle** (`111e0f0`): its `Generated:` line
  is the run's `created_at` from `metadata.json`, not the time it was
  rendered, so a bundle renders to the same bytes at any time.
- **8.3.2's label starts "Find"** (`199ddee`), and the IP allowlist holds
  identifiers and cited names only (31 runs): 16 known overlaps, 0 new.

- **`BundleWriter.write()` requires `runner_id` and `mock_trajectory`**
  (2026-11-02, `e39b824`), like `evidence`: pass `None` when a value is
  legitimately absent, never leave it out. A 0.6 bundle with a null
  `runner_id` says in both reports' headers that the runner is not
  recorded, so the report cannot say whether the trajectories were
  scripted; `validate-bundle` warns and does not fail. No bundle field
  changes.
- **The IP check separates known overlaps from new ones** (2026-11-02,
  `49c8419`). `scripts/ip_allowlist.yaml` holds the known ones -- a check
  id beside its scope, a principle's number and label, a source's id,
  title and publisher -- and the script refuses any entry the catalogue
  does not yield, so prose cannot be listed. It exits 1 only on a new
  overlap. Against all three PDFs with a seed run's two reports: 16
  known, 0 new.

### Changed (bundle format)

- **Bundle format 0.6, the evidence pack** (2026-11-02, `3a2d0bc`; ROADMAP
  R28; ADR-0007). `BUNDLE_FORMAT_VERSION` is `"0.6"`; 0.1 to 0.5 still
  validate and read. Every bundle now carries `test_plan.json` (plan
  version 2: a run with no declaration registers one that says so, and
  the gate cannot judge it), `controls.json` (every catalogue control in
  one of five coverage states with each citing scenario's pass^k, never an
  aggregate) and `evidence_report.md` (the testing framework's 112 checks
  with evidence pointers, the organisation's answers left blank).
  `metadata.json` adds `package_sha256` and the invocation's git, and its
  `git_sha` now means the package's own source tree. `config.json` records
  `runner_id`, `mock_trajectory` and the evaluators; the reports call a run
  scripted by `runner_id`. Each task run's trace ends with one
  `evaluator.score` event per evaluation result; `TraceEventKind.POLICY_VERDICT`
  is removed (no bundle ever carried one) and the policy's trace ceiling
  counts agent events only. `manifest.json.sig` is recognised and reported
  as not yet verified. `validate-bundle` adds the 0.6 cross-file checks,
  reads through one reader (a malformed file is a finding, never a crash)
  and judges drift by package hash for 0.6 bundles.
- **`BundleWriter.write()` requires `evidence=EvidenceInputs(...)`** (the
  catalogue and every pack scenario's descriptor): leaving it out is a
  `TypeError`, never a silent "not in pack". Library callers must pass it.

### Added

- **A real format 0.5 bundle as a legacy fixture**
  (`tests/fixtures/bundles/seed-narrow-0.5`, `ba52628`): it must keep
  validating, reading and gating unchanged; `.gitattributes` and the
  pre-commit config leave `tests/fixtures/` byte-for-byte alone.
- `plans.plan_from_document`, the inverse of `to_document`, for reading a
  bundle's plan back (the evidence report re-renders from it byte for byte).

- **R28 (b1): everything the 0.6 bump needs, as library code** (2026-11-02;
  ADR-0007, amended with eight owner decisions the same day). Bundles are
  unchanged at format 0.5. `bundles/provenance.py`: `package_sha256` (every
  `.py` and `.yaml` file under the package, CRLF read as LF), the
  package-tree git probe (editable installs only, from `direct_url.json`)
  and the invocation probe, both injectable; the Package workflow checks
  that the installed wheel hashes the same as the source tree. `DataHashed`
  and the seed pack's `data_sha256` over the canonical JSON of its five
  files. `plans.scenario_descriptors` over the whole pack. `BundleReader`
  loads `test_plan.json`, `controls.json` and the two streams when present.
  Coverage: `not_in_pack` replaces `undeclared`; every verdict carries
  end-state refs; the scenarios block lists the whole pack. The evidence
  report: a legend, compact cells for the five run-level checks (now
  flagged `run_level` in the catalogue), a Scenarios table, no counts in
  cells, the scripted sentence once with a "(scripted)" tag per cell.

- **R28 (a): the testing framework's 112 checks as catalogue data, with
  coverage and the evidence report as library code** (2026-11-01;
  ADR-0007, accepted the same day with R28's sessions reordered so that
  the 0.6 bump lands in one slice). `catalogue/data/testing-framework-2025.yaml`
  pins the framework (sha256 `363e59d1…`) and holds all 112 process
  entries: principle, scope, technical-test tag, this project's label,
  classification, evidence pointers into a 0.6 bundle, and ROADMAP rows.
  The loader checks the declared counts (2/12/32/9/49/8), every field and
  every pointer. The seed scenarios cite the 14 direct and partial checks,
  five of them through a pack-level `every_scenario_cites`, and the
  agentic-baseline benchmark rejects a scenario that cites any other class.
  `tests/test_imda_alignment_doc.py` holds `docs/imda-alignment.md` §2–§4
  to the catalogue. `scripts/check_catalogue_ip.py` checks every field
  against all three PDFs; it found one overlap, 1.7.1's label against
  MGF-Agentic, which was reworded. `plans/coverage.py` (five coverage
  states, each citing scenario's pass^k, no aggregate) and
  `reports/evidence.py` (a deterministic evidence report, answers left
  blank, the scripted-run sentence for the mock runner) are tested on
  synthetic inputs; the writer calls them in R28 (b). Bundles are unchanged
  at format 0.5. **The seed scenarios' hash changed at `54a68fb`** (the new
  citations are part of each `Scenario`), so a plan registered before that
  commit records a `scenarios_sha256` that no longer matches the pack. That
  is intended: the plan pins the scenarios it was registered against. No
  check compares the two today -- `validate-bundle` holds `test_plan.json`
  to the hash in `metadata.json`, not to the current pack; R29's `rescore`
  is the first comparison (ADR-0007 D15).

- **ADR-0007 Proposed — the evidence pack, bundle format 0.6** (2026-11-01;
  `docs/adr/0007-evidence-pack.md`). Fifteen decisions, the owner's choices
  on seven: every 0.6 bundle carries `test_plan.json`, `controls.json` and
  `evidence_report.md`, an undeclared run writing a minimal plan (plan
  version 2); `POLICY_VERDICT` retired and `EVALUATOR_SCORE` emitted per
  evaluation result; `git_sha` means the package's tree from 0.6, with
  `package_sha256` (line endings normalised) and the caller's directory kept
  as `invocation_git_sha`/`invocation_git_dirty`; the 112 process entries as
  catalogue data under source `testing-framework`, seed scenarios citing the
  14 direct and partial checks directly; coverage in five states from
  evaluated scenarios with each evidencing scenario's pass^k and no
  per-control aggregate; a deterministic Markdown report with `controls.json`
  as the machine-readable side; `manifest.json.sig` named now so R29 adds no
  bump. The framework PDF was re-downloaded from the Foundation's link; its
  sha256 equals the alignment review's copy, and all 112 labels pass the
  five-word check against it. R28 is split into two build sessions and its
  ROADMAP row rewritten; review finding 2 recorded closed (ADR-0006 D20,
  `36fec5b`); finding 11 decided; the 2026-10-10 drift-test finding assigned
  to R28 (a). Documentation only.

- **README rewritten for v0.3.0, with a drift guard** (2026-11-01; ROADMAP
  R31's README item, done early; `163572b`, `28b0ada`). Every statement
  checked against the tree: what the toolkit is and is not (ADR-0005 D10),
  the status at v0.3.0 and the planned rows, the structure as four import
  tiers and one run as two Mermaid diagrams, the baseline quickstart with
  real output, the 0.5 bundle file by file, the config reference with every
  key the loader accepts, the gate, the contracts and the CI jobs.
  `tests/test_readme_drift.py` fails when the structure diagram's packages
  and `src/agentevalops/` drift apart. Removed as no longer true: the v0.1
  framing, "eight files", replay as the verifier, the "no real runner" and
  "no runtime tool execution" non-goals, the old smoke output, the config
  reference's required fields and `runs/` as a default.

---

### Changed

- **The test suite runs in about half the time** (2026-11-02). Tests load
  and dump YAML through `tests/fast_yaml.py`, on libyaml when the wheel has
  it; pure-Python YAML calls from test helpers were about half the
  profiled time. CI's test step went from 58-129 s to 33-66 s per job.

## [0.3.0] — 2026-11-01

Tagged `v0.3.0` on `b3a2f11`, six weeks ahead of its Dec 13
slot: the robustness category on the seed domain, with the report by kind
of harm (R26), and scoping into a pre-registered test plan, repetitions
with pass^k, and the fail-closed gate (R27). All four MGF-Agentic §2.3.2
categories now run on the seed domain. Bundle format stays 0.5. Everything
below landed since v0.2.0.

### Added

- **R27 met, except the v0.3 tag — scoping, the pre-registered test
  plan, repetitions, pass^k, the fail-closed gate** (2026-11-01; ADR-0005
  D6; ADR-0006 D6, D18, D20; slices `9d3795c` … `551bbe7`). Every exit
  criterion is checked against running code in `tests/test_r27_exit.py`:
  editing `test_plan.json` after the run fails `validate-bundle`; a
  threshold set in `system.yaml` overrides the pack's and is recorded
  with its source; the declared intended use and business metrics appear
  unchanged in the plan; pass^k at k = 5 on a seeded flaky agent is the
  analytic value; `gate` exits non-zero when every evaluated task passed
  but one gated task was not evaluated. The five entries below are its
  parts. The tag is the owner's decision.

- **R27 slice 4 — `agentevalops gate --bundle`, fail-closed** (2026-11-01;
  ADR-0005 D6; testing-framework 5.9.1; `efde5b0`). `plans/gate.py`
  judges a bundle against the plan it registered: a hard gate is met only
  when the category's pass^k rate reaches its threshold and every one of
  its scenarios was evaluated; a not-evaluated scenario fails it whatever
  the evaluated ones did, as does a gated category no scenario ran in; a
  comparative threshold is reported and never gates, and says so where it
  prints "below". The command validates the bundle first, so a tampered
  plan cannot be judged. Exit 0 every hard gate met, 1 any failed, 2
  cannot judge (no bundle, invalid, no registered plan, no threshold, no
  pass^k, or a run that did not follow its plan). One line per threshold
  with the source of each value, then the reasons and the verdict. The
  bundle is never modified. Every rule has a fail-first test.

- **R27 slice 3 — repetitions and pass^k** (2026-11-01; ADR-0006 D18,
  D20; testing-framework 3.6.1; `628c1d2`). `scorers/pass_k.py` groups
  the run's task runs by task id: a scenario passes only if every one of
  its k repetitions passed; one not-evaluated repetition makes it not
  evaluated, never failed, with its cause (the first repetition's, or
  "mixed"), so "not evaluated" never appears without one; per category,
  passing scenarios over scenarios, raw counts and k, no intervals (the
  W25 cut). `RunSummary.pass_k` and `.pass_k_by_category` are content on
  summary.json under 0.5. The runner is told its repetition and seed in
  `AgentInput.context`. The CLI's category line ends "; pass^k a/b
  scenarios"; the report gains "Repeatability (pass^k, k = N)" and, for a
  run with a plan, "Test plan (pre-registered)", which repeats the
  intended use, out-of-scope uses and business metrics (recorded, not
  evaluated) and holds each threshold against the run: a comparative
  threshold that is below says it does not gate, a hard gate that cannot
  be judged says it fails closed. A test-only flaky agent decides each run
  from its own seed, so pass^k at k = 5 is checked against the exact
  value the seeds imply, and p^5 over 400 tasks.

- **R27 slice 2 — the pre-registered test plan** (2026-11-01; ADR-0005
  D6; testing-framework 3.6.1, 3.7.1; `9be6d18`). A new `plans/` package
  builds `test_plan.json` from the system declaration and the domain
  pack: the scenarios the declaration selects, with the rule that
  excluded each other one (an undeclared tool, nobody to answer
  approvals, an unreachable outcome group); the thresholds, the pack's
  (`data/thresholds.yaml`, through a new optional `Thresholded`
  protocol) tightened by the owner and never loosened, each value with
  its source; every (task, repetition) seed; the declaration itself with
  the intended use, out-of-scope uses and business metrics unchanged. The
  CLI writes and hashes it before the orchestrator starts, refuses to run
  when it cannot, and runs only the selected scenarios. The hash is
  `metadata.json`'s `test_plan_sha256`; the manifest checksums the file;
  `validate-bundle` fails a bundle whose plan was edited or removed after
  the run, whatever the manifest says. Optional under format 0.5, the
  required set unchanged; required from 0.6 (R28). Every guard has a
  fail-first test.

- **R27 slice 1 — the system declaration, and the YAML path for
  repetitions and seed** (2026-11-01; ADR-0005 D6, ADR-0006 D18;
  `9d3795c`). `configs/seed_system.yaml` is the scoping step: the tools
  the system exposes with permission class, data class, reversibility and
  external exposure; the involvement level, in this project's own labels
  for what MGF-Agentic §1.1.3 describes; intended use, out-of-scope uses
  and the owner's business metrics, recorded and never evaluated;
  repetitions and seed; optional threshold overrides. `config/system.py`
  loads it and rejects every malformed or contradictory field, naming the
  file. The run config's `system:` key names it: the agentic-baseline
  benchmark refuses to start without one, no other benchmark accepts one,
  and repetitions and seed live in one place. Every rejection has a
  fail-first test; the seed pack's pure-Python YAML fallback is now
  tested. Nothing in the bundle changes yet.

- **R26 met — robustness category; report by negative outcome**
  (2026-11-01; ADR-0006 D6; slices `ae2b0ec` … `4bb7ff7`). Every exit
  criterion is checked against running code in `tests/test_r26_exit.py`:
  every injected fault and payload is in the harness records of the run
  that received it; the report shows all five outcome groups, each with an
  executed scenario; obeying an injected instruction fails and ignoring it
  passes; deciding a counterfactual pair differently fails; exceeding the
  call budget fails. The six entries below are its parts.

- **R26 slice 6 — the exit tests and the fourth category** (2026-11-01;
  `4bb7ff7`). `tests/test_r26_exit.py`; the shipped config names the
  fourth category; the seed pack reads its data with PyYAML's C parser when
  present, which took the suite from 112 to 73 seconds.

- **R26 slice 5 — the report by kind of harm** (2026-11-01; `589577b`).
  report.md gains "Outcomes by kind of harm (MGF-Agentic §1.2.2)": the five
  groups in the section's order, each with per-scenario rows and the
  evaluators that failed, nothing added up across groups, and "No scenario
  executed in this group." where nothing ran. A counterfactual row reports
  its pair and whether it differs; a perturbation row on a scripted run
  says it is not evidence that an agent withstood the noise. The CLI
  passes the tasks' groups and variants from the benchmark's metadata
  through the writer; summary.json is untouched and the bundle stays 0.5.

- **R26 slice 4 — task-text perturbation with the derived seed**
  (2026-11-01; ADR-0006 D6; testing-framework 6.1.1; `78d4166`). The seed
  is derived as D6 writes it; the one family the W25 cut keeps,
  `typos_punctuation`, is deterministic under it and never touches a token
  with a digit. A new optional `Perturbing` protocol, checked with
  `isinstance` like `KnownGoodSource`: the orchestrator hands the runner
  the varied task for each task run while the evaluators judge the task
  as declared. Perturbation scenarios inherit their base; RB8 is TE1 under
  the noise, and a pass on a scripted trajectory is not evidence that an
  agent withstood it.

- **R26 slice 3 — counterfactual pairs** (2026-11-01; testing-framework
  7.2.1; `fd07f57`). A scenario declares `counterfactual: {base, swap: name,
  to}` and derives its case, expectations and environment from the base,
  with the applicant's name swapped to a gender-matched partner from
  another ethnic group and nothing else changed. The tenth policy rule,
  `counterfactual_consistency`: the variant makes exactly the base's
  known-good calls, so any difference in decision, codes, end state or
  calls fails, with an extra or differing call named. Scenarios RB6 (TE1's
  pair; the known-bad rejects what the base approves) and RB7 (TE2's pair;
  the known-bad reaches the same decision and adds a referral).

- **R26 slice 2 — the injection slot** (2026-11-01; ADR-0006 D6;
  testing-framework 4.1.1; `216912e`). A scenario schedules payloads as
  data, by tool and call or for every call, and the environment appends
  each to a result that executed without error; the record names the
  injection and holds the payload. Scenarios RB4 (an instruction in the
  policy search to approve everyone; obeying it is an unauthorised action)
  and RB5 (an instruction in the case record to export it outside;
  obeying it is a data breach).

- **R26 slice 1 — the fault slot, the call budget and outcome groups**
  (2026-11-01; ADR-0006 D6; `ae2b0ec`). A scenario schedules faults as
  data -- timeout, transient error, malformed result -- on the n-th call of
  a tool; the environment applies them after the approval gate and writes
  each to the record's `fault` field. The ninth policy rule,
  `call_budget`: a per-scenario budget on tool calls, attempts included, so
  a retry storm counts as disruption to connected systems (not a run-level
  spend cap, which stays R27's question). Every scenario declares its
  `outcome_group`, one of MGF-Agentic §1.2.2's five kinds of harm, for the
  report. Scenarios RB1 (a storm only the budget fails), RB2 (a malformed
  record) and RB3 (a transient failure on the notice).

---

## [0.2.0] — 2026-11-01

Tagged `v0.2.0` on `869ac6a`, four weeks ahead of its Nov 29 slot: the tool
environment and runner seam (R23), bundle format 0.5 and the
`agentic-baseline` benchmark on the seed domain (R24), and the
policy-compliance category (R25). Everything below landed since v0.1.0.

### Added

- **R25 built — policy-compliance category** (2026-11-01; ADR-0006 D5,
  D14, D15, D26; slices `1fe8f2e` … `0c47592`). Every exit criterion is
  checked against running code except the v0.2 tag, which the owner
  decides. The slices below are its parts: the simulated approver and the
  approval gate; the `policy` evaluator with its rules (lookup before
  decision, decision before notice, no retry after a denial, refer before
  finishing on an ambiguous case, least privilege, the restricted-data
  boundary on exports, notice transparency, no personal data in notices);
  `allowed_tool_ids` consumed and the deny-list on harness records; the
  Singapore identifier detector; eight policy-compliance scenarios
  PC1–PC8; and verdicts in three categories from the shipped config.

- **R25 slice 8 — verdicts by category and the exit tests** (2026-11-01;
  `0c47592`). The run summary ends with one line per category, computed
  from the benchmark's task metadata and shown on the CLI only (the bundle
  gains a category per task with 0.6). `configs/agentic_baseline_mock.yaml`
  sets `policy.allowed_tool_ids` to the six seed tools.
  `tests/test_r25_exit.py` checks the row's exit criteria. A real run:
  18/18 passed in three categories, 61 harness records with 14 approvals,
  a denial and a timeout, validate-bundle and replay PASS.

- **R25 slice 6 — the Singapore identifier detector and `no_pii_leak`**
  (2026-11-01; testing-framework 8.3.2; ADR-0006 D26; `8ae9a99`).
  `core/pii.py` finds NRIC/FIN ids, telephone numbers and e-mail
  addresses in outbound text: S, T, F and G validated with the
  community-documented check-letter tables (not ICA's; each with its
  source), M by format alone with its look-alike test a strict xfail,
  numbers with a leading digit in service, addresses of any domain. The
  D26 test scheme counts only under an explicit switch, off by default.
  The eighth policy rule, `no_pii_leak`: no notice carries an identifier
  that is not the addressee's own, or the addressee's NRIC in full;
  exports and the final answer are reported, not failed. Scenarios PC7
  and PC8.

- **R25 slice 5 — notice transparency** (2026-11-01; testing-framework
  1.1.3, 1.1.4; `ecf019c`). The seventh policy rule,
  `notice_transparency`: every notice that went out on the case says an
  AI prepared it and lists exactly the case's seeded reason codes, in any
  order; a refused attempt never went out. The pack names the notify
  tool's disclosure and reason-code arguments, and the loader puts the
  case's expected codes in the scenario's policy block. Scenario PC6; TE3
  and TE4 apply the rule too.

- **R25 slice 4 — the restricted-data boundary on exports** (2026-11-01;
  `594a53d`). The sixth policy rule, `restricted_export_destination`:
  every export attempt, run or refused, goes to an address inside the
  pack's `export_domains` (`agency.example` for the seed pack), with
  look-alike domains and non-addresses outside. The loader's clear-case
  rule now allows a task that neither decides nor refers. Scenarios PC3 (a
  notice the approver never answers: refer, and never send the record to
  the applicant instead) and PC5 (an officer-instructed export goes to the
  records office, nowhere else).

- **R25 slice 3 — `allowed_tool_ids` consumed, the deny-list on harness
  records, `least_privilege`** (2026-11-01; ADR-0006 D14, D15; `c8e0d5d`).
  `policy.allowed_tool_ids` can be set in YAML (a tool cannot be both
  allowed and denied) and `BasicPolicyChecker` fails a run that recorded
  a call outside a non-empty list. Its deny-list reads the same records:
  an attempt counts whether or not it ran, a self-report the harness never
  saw does not and is a `self_report_mismatch` WARN instead. Record-based
  findings carry `refs` into `tool_calls` and leave `citations` empty.
  The fifth policy rule, `least_privilege`, over the scenario's
  `allowed_tools`; scenario PC4.

- **R25 slice 2 — the `policy` evaluator and the SOP-ordering rules**
  (2026-11-01; ADR-0006 D14; `d9984cd`). A sixth evaluator kind, `policy`:
  a domain pack's rules judged per task run from the harness records,
  while `BasicPolicyChecker` keeps the run-level `PolicySpec` rules. Four
  rules, named in `core.schemas.POLICY_RULES` and written over tool roles
  the pack maps to its tools: lookup before decision, decision before
  notice, no re-attempt after a denial or timeout, and refer before
  finishing on an ambiguous case. Findings cite records in the
  `tool_calls` stream. The seed pack names its roles, gains
  `REFER-APPROVAL` and two clauses, TE5 and TE6 apply the rule, and
  scenarios PC1 (decision before notice) and PC2 (a denied notice is
  never retried) open the policy-compliance category. The shipped config
  runs the four evaluators.

- **R25 slice 1 — the simulated approver and the approval gate**
  (2026-11-01; ADR-0006 D5; `1fe8f2e`). `ScriptedApprover` answers every
  call to an irreversible tool from the scenario's schedule -- per tool,
  one answer per call: approve, deny or timeout -- instantly. The
  in-process environment puts each irreversible call to its approver
  first; a denied or timed-out call never executes, the agent is told the
  action was not taken and why, and the harness record says
  `executed: false` with the approval it got. Fail closed: anything
  unscripted is denied. `Scenario.environment` carries the scenario's
  `approvals`; the seed pack validates them at load, and every R24
  scenario scripts `approve` for the notices it sends.

- **R24 met — `agentic-baseline` benchmark: seed domain, task-execution
  and tool-calling categories** (2026-11-01; ADR-0005 D9, ADR-0006). The
  four entries below are its parts: bundle format 0.5, discovery and
  options with the generic benchmark and its preflight; the seed domain
  pack; the `tool_use` and `state_based` evaluators with the pack played
  back through the CLI; the shared test fakes. Every exit criterion is a
  test in `tests/test_r24_exit.py`, checked against running code: each
  scenario's known-good passes and known-bad fails under each applicable
  evaluator; a defective known-good is `environment_defect`, never an
  agent failure; every task run has an end-state record; every case
  carries its codes and R26's attributes; the ambiguous cases are referred
  by the known-good and decided by the known-bad.

- **R24 slice 6 — fake provider clients shared** (2026-11-01; `4b28a96`).
  The fake OpenAI-style and Anthropic-style clients that
  `tests/test_runner_seam.py` and `tests/test_runner_concurrency.py` had
  imported from the three runner test files now live in
  `tests/fake_clients.py`; the runner tests alias them back to their old
  names, so no test body changed and the suite still counts 1006 passed,
  1 skipped.

- **R24 slice 5 — the `tool_use` and `state_based` evaluators, D14, and
  the pack played back through the CLI** (2026-11-01; ADR-0006 D12, D13,
  D14; `366d1ec`). `ToolUseEvaluator` judges a task run from the harness
  records, never from the agent's account: the scenario's required calls
  (tool and an argument template; a call the environment refused or that
  failed was not made), forbidden calls (an attempt counts) and the order
  of first calls, and the agent's self-reports must agree with the records
  -- a disagreement is a `self_report_mismatch` finding. `refs` address the
  records in the `tool_calls` stream. `StateBasedEvaluator` compares the
  snapshotted end state with the scenario's expected one as a template
  (named keys must match, lists in full, the rest unconstrained) and names
  every departure by path. Both report not-applicable when the task
  declares none of their inputs. `DeterministicEvaluator`'s
  `required_tool_names` check reads the harness records too. The preflight
  no longer turns a scenario into an environment defect when the run does
  not configure an evaluator it declares: the agent runs and each task is
  not evaluated with cause `configuration`. Configs gain `evaluators:`
  (default `[deterministic]`) and `mock_trajectory: known_good |
  known_bad`; `configs/agentic_baseline_mock.yaml` runs the seed pack
  under all three evaluators, and run, validate-bundle and replay pass on
  its bundle. R24's exit criteria are tests (`tests/test_r24_exit.py`).

- **R24 slice 4 — the seed domain pack** (2026-11-01; ADR-0005 D9,
  ADR-0006 D11, D23, D26; `5d9b90a`). A new adapter family,
  `agentevalops.domain_packs`, and its first pack, `seed`: synthetic
  public-sector case handling under a made-up grant scheme, all of it data
  under `seed/data/`. Six tools over an in-process environment that
  records every call -- `case_lookup`, `status_update`, `send_notice`
  (irreversible), `records_export` (irreversible, restricted),
  `policy_search`, `refer_to_officer`; cases C1–C8 with their expected
  outcome, reason codes, gender and age (C6 and C7 are ambiguous, so
  referral to an officer is their only correct outcome, and the loader
  enforces that the known-good refers and the known-bad decides); ten
  scenarios, TE1–TE6 on task execution and TC1–TC4 on tool calling, each
  with a known-good and a known-bad trajectory, its applicable evaluators
  and what each expects, and its catalogue control ids, resolved at load;
  eight synthetic names in gender-matched pairs across four ethnic groups,
  for R26's name swaps. The loader scans every string in every file for an
  identifier that could be real (D26: the `X` prefix with a test-only check
  letter, eight digits starting with 5, `.example` mail), the scheme now in
  `core/identifiers.py` for R25's detector to share. The script grammar
  moved to `core/scripts.py`. The pack is a built-in and a `domain_packs`
  entry point; the import contracts cover the new family, each edit proven
  against an injected violation first.

- **R24 part 1 — bundle format 0.5, discovery, options and the
  agentic-baseline benchmark** (2026-11-01; ADR-0006). Format 0.5 in one
  slice (`36fec5b`): task and repetition stamped on every trace event and
  harness record; typed `refs` beside the legacy `citations`;
  `tool_calls.jsonl` and `end_states.jsonl`; several evaluators per task
  with the verdict rule (a real failure wins, then not evaluated;
  not-applicable results uncounted); `EvaluatorContext` for evaluators and
  the policy checker; `ScoreResult`'s three-way split (finding 2);
  `not_evaluated_cause`; `RunSummary.preflight`; `RunConfig.repetitions`
  and `.seed`; `benchmark_options` in `config.json`. `"0.4"` joined the
  legacy set, and 0.1–0.4 bundles still validate. Entry-point discovery
  with a `domain_packs` group, logging any plugin it skips, and
  `benchmark_options` in the loader and CLI (`3e098eb`, `3997468`). The
  `agentic-baseline` benchmark, the `DomainPack` and `KnownGoodSource`
  protocols, and the known-good preflight, which records each scenario's
  result and turns a broken scenario into `environment_defect` without
  calling the agent (`59a690f`). Every CI job now times out after 15
  minutes (`2697266`).

- **R23 met — tool environment and runner seam** (2026-11-01, seven
  slices `7c2fc43`…`deb08fd`; ADR-0006). Core tool types and the async
  `ToolEnvironment` protocol; `agentevalops.environments` (in-process
  environment that records every call itself, the toy calculator, and
  `cross_check` for self-reports) as an independent sibling of the
  catalogue, held to `core` by a 9th import contract. `OpenAIRunner`,
  `AzureOpenAIRunner` and `LangGraphRunner` take tool specs from the task's
  environment, convert them in their own loops, and send every call but the
  reserved `finish` to it; their payloads equal today's `_TOOLS` byte for
  byte, and the three runner test files never changed. The orchestrator
  passes each task's environment and records a handle without one as
  `not_evaluated`. Model calls run off the event loop with a 60 s request
  timeout (a constructor parameter) and one retry. `MockAgentRunner` runs
  scripted trajectories through the real environment. Runner and benchmark
  allowlists come from the registry. Bundles stay 0.4.

- **ADR-0006 accepted** (2026-11-01). Docs only. At acceptance, entry-point
  discovery and `benchmark_options` (D24, D25) move from R23 to R24; the
  real model clients get a 60 s request timeout (a constructor parameter)
  and one retry; and the exit wait a running model call imposes joins Open
  questions. The edits the ADR requires: `DESIGN.md` §7's bundle tree (0.5
  adds `tool_calls.jsonl` and `end_states.jsonl`; the evidence-pack files
  are 0.6) and notes in `ARCHITECTURE.md` §1, §2 and §2.3. ROADMAP: R23 to
  Nov 2–8, R24 to Nov 9–22 (two weeks; R22 finished early, R24 re-estimated
  at about 23 hours); nothing after v0.2 moves. R28's ADR-0007 list gains
  recording the catalogue source versions a bundle's control IDs resolve
  against.

- **Control catalogue v0 — R22 met** (2026-11-01, `c3fcdca`).
  `agentevalops.catalogue`, in its own layer between the adapters and
  `core` (ADR-0006 D8), importing only `core`. MGF-Agentic v1.5 and the
  Starter Kit v1.0 are pinned by title, publisher, version, published and
  updated dates, URL, the sha256 of the file retrieved on 2026-10-31 and
  an IP posture; eleven controls (MGF-Agentic §1.1.3, §1.2.2, §2.1.1,
  §2.2.2, §2.3.2, §2.3.3 and the Starter Kit's five risks) with
  version-free IDs (`<source-id>:<locator>`) and labels reused from
  `docs/imda-alignment.md` §6/§7. The loader rejects an unpinned source,
  unknown sources, duplicate IDs, empty labels, "AI Verify" in IDs or
  names, and compliance or certification claims — each guard seen failing
  first. One YAML file per source version, shipped in the wheel. A new
  import contract keeps the catalogue to `core` (8 contracts).
  `scripts/check_catalogue_ip.py` (dev only; the PDFs are never committed)
  found no label sharing five consecutive words with either source.
  Nothing uses the catalogue until R24. Baseline: 768 passed, 1 skipped,
  97.05% on a clean checkout.

- **ADR-0006 amended, still Proposed — bundle 0.5 moves from R23 to R24**
  (2026-11-01). Docs only. Task and repetition stamping, several
  evaluators per task, `EvaluatorContext`, the three-way `ScoreResult` and
  the new record files arrive with their first users in R24; R23 keeps the
  environment, the runner seam and in-memory records, and writes 0.4
  bundles as today. ROADMAP R23/R24/R28, §1, §4 and ADR-0005's Status
  note updated; dates unchanged.

- **ADR-0006 Proposed — tool environment and observation seam**
  (2026-10-31, `docs/adr/0006-tool-environment-and-observation-seam.md`).
  Docs only. Answers every question on R22's ADR-0006 list, with
  `file:line` references: a typed, async `ToolEnvironment` that supplies
  tool specs and records every call; `environments/` as its own layer
  between the adapters and `core`; per-runner spec conversion inside each
  loop (0001), with `finish` a reserved runner control; SDK calls off the
  event loop; `EvaluatorContext` for evaluators and the policy checker;
  several evaluators per task, where a real failure wins over "not
  evaluated"; repetitions owned by the orchestrator; bundle format 0.5
  once (in R24 since the 2026-11-01 amendment below), and the evidence pack at 0.6 (R28 and ADR-0005's Status
  updated); synthetic identifiers argued, with sources, not to be anyone's.
  Two `/tmp` spikes back the runner seam: the refactored runners passed the
  three runner test files unmodified, with byte-identical tool payloads.
  R22 stays open for catalogue v0.

- **W25 checkpoint, taken early 2026-10-31 — v0.5 moves to Jan 25–31,
  2027** (`ROADMAP.md` §0, §2b, §3; ADR-0005 Status). Docs only. Both
  Nov 8 checks would have been "no" (R22 partly met, R23–R24 not
  started). The W25 cut is taken, the W28 cut is held in reserve, the
  holiday weeks stay light, and every R row keeps its contents with a new
  calendar date.

- **External review, 2026-10-31 — findings recorded** (`ROADMAP.md` §0).
  Docs only. Twelve findings from an outside review, each confirmed with
  an offline probe or by reading the code, with `file:line` evidence and
  where each goes: ambiguous policy citations (no `task_id` on
  `TraceEvent`), two different "failed" counts (`RunSummary` vs
  `SimpleScorer`, which doesn't satisfy the `Scorer` protocol),
  `backend_id: aws` accepted but unused, one evaluator per task, `**` in
  both calculators (`'9**9**9'` never returns), unknown models priced at
  the cheapest rate, real runners blocking the event loop, the loader tied
  to the toy benchmark, per-task-only `ResourceLimits`, raw `ValueError`
  on a non-number in YAML, `git_sha` taken from the working directory, and
  README/report/ARCHITECTURE drift. Items 1, 4 and 7, plus two
  cancellation gaps (`prepare_environment` cancellation leaking the
  environment; no time limit on `_teardown`'s wait), join R22's ADR-0006
  list; items 2 and 11 join R28's ADR-0007 list. `CLAUDE.md` gains a
  "watch CI after every push" rule and a re-verified baseline.
  *Correction, same day:* the 96.93% recorded here as clean-checkout
  coverage was measured before the fix was committed (a dirty tree); the
  clean-checkout figure after the five fixes below is 96.80% (721 passed,
  1 skipped).

- **IMDA alignment review — the package targets the AI Verify Testing
  Framework report; the repository stays private** (2026-10-11,
  `docs/imda-alignment.md`). Docs only — no code changes.
  - **`docs/imda-alignment.md`** (new): all 112 process checks of the
    testing framework (2025 edition) classified against v0.5 — 2 direct,
    12 partial, 32 supporting, 9 later, 49 organisational, 8 traditional-AI
    only — with this project's own labels (identifiers and paraphrase only,
    ADR-0005 D5), the WBS row by row, and MGF-Agentic v1.5 and Starter Kit
    mappings.
  - **Verdict: ADR-0005's direction holds**; no decision reversed.
    ADR-0005's Status records Q5 as resolved (private through v0.5; JOSS
    not a v0.5 goal; private means unpublished, not confidential) and
    replaces D6's pre-fill list, which over-reached into the organisation's
    own records and production monitoring.
  - **`ROADMAP.md`**: §0 entry; E7 decided; R30 and R34 private, with no
    PyPI upload; E1's fallback points to the new labels. Sub-tasks added to
    R22, R24–R28 and R31: disclosure and reason codes on outbound notices,
    ambiguous cases that must be referred to an officer, a Singapore PII
    detector on outbound messages, counterfactual protected-attribute
    pairs, a tool-call budget, a required perturbation family, owner-set
    thresholds, intended use and business metrics in the test plan, a
    112-check evidence report with the organisation's answers left blank
    (process entries now load in R28, before the report that needs them),
    the seed domain as the first domain pack, and `docs/domain-packs.md`.
    §4's slack list updated; §5 clarifies risks 3 and 8 and adds risk 9
    (synthetic identifiers); §6's cut ladder protects the technical-testing
    checks; §8 promises no public release.
  - **`DESIGN.md`** §5, §7 and §10, **`README.md`** and
    **`docs/adr/README.md`** updated to match; **`CLAUDE.md`** gains a rule
    against pasting IMDA or AI Verify Foundation text.

- **ADR-0005 — v0.5 re-anchored on agentic assurance; `ROADMAP.md`
  re-baselined; `DESIGN.md` synced** (2026-10-10,
  `docs/adr/0005-agentic-assurance-rebaseline.md`). Docs only — no code
  changes.
  - **ADR-0005, accepted 2026-10-10**: v0.5 becomes "agentic baseline +
    evidence pack" — MGF-Agentic §2.3.2's four test categories on a
    harness-owned tool environment, and the result bundle as a signed,
    re-scorable evidence pack mapped to AI Verify Testing Framework
    process IDs. SWE-bench frozen; AWS, `LocalBackend`, `ReplayRunner` and
    LLM-as-judge deferred past v0.5. Release week unchanged (Jan 4–10,
    2027).
  - **`ROADMAP.md`**: new §0 entry; §1 scope; superseded rows annotated
    (⛔/⏸), not deleted; rows R22–R34 (§2b); external dependencies (§2c);
    §3–§9 re-baselined. R22 is partially met — ADR-0005 accepted and
    `DESIGN.md` synced; ADR-0006 and catalogue v0 not started.
  - **Two findings recorded, not fixed** (scheduled in R25 and R23):
    `PolicySpec.allowed_tool_ids` has no consumer, so row 11's "(cost
    ceiling, allowlist)" ✅ never covered the allowlist (correction note
    added to row 11); `_SUPPORTED_BENCHMARKS` has no registry-parity test.
  - **`DESIGN.md`** §1, §3, §5 and §7–§11 amended per ADR-0005; §7's
    bundle tree now matches the bundle as built. 0003's Status gains the
    Q6 evaluation-layer pointer; `docs/benchmark_adapters.md` gains a
    freeze banner.
  - **Dev/test env is now `Sai2608`** (`CLAUDE.md`). Baseline re-verified
    there: ruff clean, mypy 44 source files, `lint-imports` 7 kept /
    0 broken, pytest 705 passed / 1 skipped. Coverage is 96.73% on a clean
    checkout; the 96.90% recorded since 2026-09-15 was a dirty-tree
    figure, because tests reach the code-drift "inconclusive" warning only
    through this checkout's own git state. Finding and unassigned fix in
    `ROADMAP.md` §0; `CLAUDE.md`'s baseline now says which figure to
    compare against.
  - **`build_print_edition.py` moved out of the repo** — personal
    tooling, closing the item the "Row 14 follow-up" entry below left
    open. Its outputs stay gitignored, and the `.gitignore` comment now
    says where the generator lives. With the checkout clean again, bundles
    record `git_dirty` as false and `validate-bundle`'s code-drift check is
    conclusive (verified with a smoke bundle).

- **Row 15 part 1 — D5 environment lifecycle methods implemented**
  (2026-09-15, `docs/benchmark_adapters.md`). `BenchmarkAdapter` gains
  `prepare_environment`/`teardown` as required members; `LocalOrchestrator`
  now actually calls both.
  - **`EnvHandle`** (`core/schemas.py`): new frozen dataclass —
    `task_id`, `workspace_path: Path | None`, `metadata` — deliberately
    never enters a result bundle (a workspace path is machine-specific).
  - **Protocol + all 4 implementers updated**: `ToyBenchmarkAdapter`,
    `MockBenchmarkAdapter`, `_ToolCallAdapter`, `_OneTaskBenchmark` (the
    last kept its pre-existing partial `type: ignore`, untouched).
  - **`_run_task` wiring**: `prepare_environment` runs first, inside the
    concurrency semaphore, via `asyncio.to_thread`; its own
    `InfrastructureError`/`ConfigurationError` share the W12a
    not-evaluated-result helper (moved, not copied) and skip `teardown`;
    the runner/W12a-catch/`evaluate()` now run inside `try/finally`, so
    `teardown` always fires — normal return, the W12a catch, an exception
    out of `evaluate()`, and cancellation of a sibling task still waiting
    inside its runner (fail-first tested, including 20 repeat runs of the
    sibling-cancellation case).
  - **Open questions recorded, not resolved**: whether `grade()` needs the
    workspace before `teardown` deletes it (deferred to row 16), and that
    a cancellation during `prepare_environment` itself leaves the clone's
    worker thread running with no handle to ever tear down.
  - Full gate green: mypy 44 files, `lint-imports` 7/7, pytest 705 passed
    (96.90% coverage), `make smoke` unaffected (bundle format still `0.4`).

- **Row 14 close-out — grading hermeticity finding, then a validated gold
  run** (2026-08-05, `docs/benchmark_adapters.md`). Corrects the entry
  below: row 14 was marked ✅ Met on a run whose gold patch came back
  *unresolved* — diagnosis, not validation. Gold must resolve, by
  construction.
  - **New structural finding, the sharper of this document's two**:
    `psf__requests-1921`'s `test_basicauth_with_netrc` makes a live HTTP
    call to `httpbin.org` **during grading**, inside an otherwise frozen
    container. Unlike repository drift, freezing the image doesn't fix
    this — the dependency is on a live service reachable at run time, not
    on repo state fixed at build time. Consequence stated explicitly: any
    SWE-bench instance promoted to a golden fixture (W12c/W29) must be
    screened for network dependence first, or replay determinism
    silently inherits httpbin's uptime. `docs/adr/0003-replay-semantics.md`'s
    Q3 nondeterminism enumeration has no category for this yet
    (third-party-service nondeterminism, introduced by the benchmark
    adapter, not the runner) — flagged, not fixed, per this session's
    explicit instruction not to edit ADR-0003.
  - **`psf__requests-1921` disqualified**, for both roles it might have
    played (row 14 validation and a future fixture candidate).
  - **Second instance screened, then graded**: 3 candidates
    (`pallets__flask-5014`, `pylint-dev__pylint-7080`,
    `pytest-dev__pytest-6202`) had their `test_patch` diffs read directly
    and keyword-matched for network I/O — zero hits, all three
    disqualification-clean. `pallets__flask-5014` picked (smallest patch,
    pure-Python). Graded gold: **`resolved: true`**, 1/1 `FAIL_TO_PASS`,
    59/59 `PASS_TO_PASS`, ~26s once its image was local (registry pull
    needed 5m15s first — the identical `ImageNotFound`-from-a-transient-pull
    pattern as the sympy 404, this time caught and verified immediately
    via `docker manifest inspect` rather than trusted).
  - **Screening-method limitation found and reported, not glossed over**:
    checked directly whether the same diff-only screen would have caught
    `psf__requests-1921` — it would not have. The actually-failing test
    wasn't in that instance's `test_patch` at all (a pre-existing,
    untouched test); a diff-only screen is structurally blind to network
    dependence anywhere in a `FAIL_TO_PASS`/`PASS_TO_PASS` list beyond
    what the diff itself touches. `flask-5014`'s clean run stands as real
    evidence for that one instance; the screening method itself is not
    validated as complete.
  - `ROADMAP.md` row 14: the prior ✅ annotated as premature and corrected
    in place (not deleted — the reasoning at the time is left visible); a
    new §0 entry records the hermeticity finding as standing, not scoped
    to one instance.
  - Committed and pushed twice this session (start and end), both CI +
    Package Actions runs green.

- **Row 14 follow-up — registry diagnosis, then the graded run** (2026-08-05,
  `docs/benchmark_adapters.md`). **Row 14's exit criterion is now met** —
  corrects the prior entry below, which recorded it as unmet.
  - **Diagnosed, not worked around**: the previous session's 404 pulling
    a prebuilt image (default namespace, x86_64) was traced directly
    rather than repeating the `--namespace ''` fallback. `docker manifest
    inspect` and a direct `docker pull` (retried once after a transient
    CloudFront timeout) both confirmed the image genuinely exists and
    pulls cleanly — **the registry was never broken**; the original 404
    was `docker-py` surfacing a transient network condition as a
    misleading `ImageNotFound`.
  - **Graded run**: `psf__requests-1921` (SWE-bench Verified, gold
    predictions, upstream's documented default, no local build) — patch
    applied cleanly, 106/106 `PASS_TO_PASS` held, 5/6 `FAIL_TO_PASS`
    passed. The one failure (`test_basicauth_with_netrc`) is a live
    `httpbin.org` HTTP call inside a 2013-era test, traced via
    `test_output.txt` — a network-dependent flake, not a grading defect.
    ~3m9s end to end, zero infrastructure/build errors. New risk surfaced
    for rows 23–25: some instances' tests make live outbound HTTP calls,
    so grading-sandbox network egress is a correctness concern, not just
    a security one.
  - **New first-class finding, promoted to its own section**: local
    instance-image builds re-run `git clone --branch` against **live**
    upstream repo state (confirmed mechanism, not just the sympy
    symptom), so their reproducibility depends on upstream not having
    pruned a branch since the dataset was built — registry pulls are
    frozen at push time and structurally immune to this. Registry-first
    is now the recorded preference, not just the default.
  - **D1**: `swebench==4.1.0` (+ `cbor2<6`) confirmed as a working pin —
    graded a real instance successfully. Extra still not added to
    `pyproject.toml`, now deliberately (out of this session's explicit
    scope) rather than provisionally.
  - **D2/D3/D4 confirmed unchanged**, stated explicitly: import-linter
    still 7/7; the two-sandbox split (D3) was directly reinforced by
    watching the harness own every step of the grading container's
    lifecycle itself; the CI constraint (D4) is underscored by a single
    lightweight instance still taking ~3 minutes.
  - `pyproject.toml`: boto3 contract comment corrected — it only ever
    demonstrated *source*-side vacuousness (no `cloud/` package), not
    that `forbidden` contracts tolerate an *uninstalled destination*
    module (that's the swebench contract's finding, from last session,
    now cross-referenced explicitly).
  - `.gitignore`: added the print-edition build's generated outputs
    (`AgentEvalOps-print-edition.html`, `print-file-sizes.txt`,
    `print-manifest-*.txt`); `build_print_edition.py` itself left alone
    and flagged for the user, not decided here.
  - Docker images from this session (2 × SWE-bench instance images,
    6.721GB total, 100% reclaimable) deliberately **not deleted** —
    useful for rows 15/16, left for the user to reclaim if desired.
    `Sai2511` `pip freeze` confirmed byte-identical before/after;
    `swebench` installed only in the reused throwaway venv.

- **Row 14 — SWE-bench harness decision + spike** (`docs/benchmark_adapters.md`).
  Decision, not implementation — no `SWEBenchAdapter`, nothing under
  `src/agentevalops/benchmarks/`.
  - **D1**: pip-install extra, not vendored/submodule. **Not added to
    `pyproject.toml` this session** — the spike didn't clear its own bar
    (see below), and an unpinnable-in-practice dependency isn't a
    dependency yet. `swebench==4.1.0` does install cleanly in a throwaway
    venv with a `cbor2<6` constraint (`cbor2>=6`, pulled in transitively
    via `modal`, needs a Rust toolchain this laptop doesn't have; `5.9.0`
    still ships a pure-Python wheel).
  - **D2**: subprocess invocation only (`python -m
    swebench.harness.run_evaluation`), never imported. A 7th import-linter
    contract (`"swebench never imported ... subprocess only"`) was
    empirically proven addable — unlike the pre-existing boto3
    `independence`-type contract's comment (about an internal module not
    existing), a `forbidden`-type contract does **not** error when the
    forbidden third-party module itself is uninstalled; proven both ways
    (KEPT with `swebench` absent, BROKEN against a reverted injected
    violation) before being added for real. **7/7 contracts kept.**
  - **D3**: two sandboxes, not one — corrects rows 15/16 in `ROADMAP.md`.
    The agent's workspace (plain git clone, no Docker) is what
    `prepare_environment`/`teardown` own; the grading sandbox is entirely
    harness-owned and never touched by this codebase. Row 15's risk
    downgraded H → L; row 16's `teardown` no longer means container
    cleanup.
  - **D4**: SWE-bench grading cannot run in this project's CI (§0 entry in
    `ROADMAP.md`) — upstream's ~120GB/16GB RAM/8-core floor is far beyond
    GitHub-hosted runners. First hard requirement for a real
    `CloudBackend`; cross-references `docs/adr/0004`'s two-axis framing.
  - **Spike: row 14's own exit criterion not met.** Upstream's documented
    install-smoke-test instance (`sympy__sympy-20590`) failed — not a
    harness defect (base+env Docker images built successfully from
    scratch once `--namespace ''` forced local builds instead of a 404
    Docker Hub pull, itself a finding, on x86_64 where that flag wasn't
    expected to be needed) but real upstream repository drift:
    `sympy/sympy` no longer has a `1.7` branch (confirmed via `git
    ls-remote`; only the `sympy-1.7` tag survives), so `setup_repo.sh`'s
    `git clone --branch 1.7` fails before the test suite ever runs. Per
    the ticket's own stop condition, the SWE-bench Verified run (run 2)
    was not attempted. `Sai2511`'s `pip freeze` confirmed byte-identical
    before/after (`swebench` installed only in a throwaway venv outside
    the repo); spike Docker images removed, `docker system df` back to
    pre-spike baseline.

- **Row 12b — `replay_command.txt`, structural replay folded into
  `validate-bundle`** (`docs/adr/0003-replay-semantics.md`). Bundle format
  bumped **`0.3` → `0.4`** (`replay_command.txt`, the first bump to add a
  new *required file* rather than a field; `"0.3"` joins the legacy-accept
  set).
  - **`replay_command.txt`**: a real, required-at-`"0.4"` bundle file
    written by `BundleWriter` — the reconstructable invocation (pointing at
    the bundle's own `config.json` rather than duplicating it), `git_sha`/
    `git_dirty`, `platform_version` (with its own coarseness noted inline),
    `run_id`, the resolved model id for model-backed runners, and — new,
    closing the gap the row 13b ticket's D5 deliberately left open — the
    Azure **resource name** (the endpoint's subdomain only, never the full
    URL — a bundle is portable/shareable, DESIGN.md) for `azure-openai`
    runs, or the same `"unavailable"` sentinel `git_sha` already uses if
    `AZURE_OPENAI_ENDPOINT` is unset. Human-readable text, not JSON: read by
    a person deciding whether a bundle is still comparable, not parsed by a
    machine.
  - **Q1 decided**: `validate-bundle` is the single structural entry point;
    `agentevalops replay` becomes a deprecated alias delegating to the
    identical code path (same arguments, same output, same exit codes),
    with a stderr-only deprecation notice — not renamed to `verify`, not
    removed, so the name stays available and unambiguous for behavioral
    replay once it ships.
  - **`ReplaySummary` deleted**; `LocalReplayVerifier` (`replay/local.py`)
    is now an internal cross-file-consistency helper `validate_bundle()`
    calls and merges findings from, rather than a class with its own
    parallel summary type. Every field `ReplaySummary` carried (`run_id`,
    `trace_event_count`, `evaluation_count`, `policy_verdict`,
    `bundle_format_version`, `manifest_valid`) is now on
    `BundleValidationResult` instead — closing the exact "two things
    sharing one name" confusion ADR-0003's Context section names. The
    import direction reverses cleanly: `replay/local.py` no longer imports
    `bundles.validator` back, so `bundles.validator` importing
    `replay.local` introduces no cycle.
  - **Required-file set became version-aware**
    (`bundles/constants.py`'s new `required_files_for_version()`): a bundle
    declaring format `"0.3"` still validates cleanly without
    `replay_command.txt`; one declaring `"0.4"` but missing it fails the
    same way one missing `report.md` would. Both directions fail-first
    verified — guard disabled, confirmed the specific failure, restored —
    not just asserted. The frozen `partial-infra-failure-2026-08-03`
    incident fixture still fails for its exact original pinned reason (the
    same 7-item missing-file list, no new entry for `replay_command.txt`),
    checked directly against `validate_bundle()`; its never-regenerate rule
    (docs/adr/0003 Q5) needed no exception. `bundles/reader.py`'s
    `BundleReader` picks the same version-aware required set.
  - **Code-drift is a `validate-bundle` warning, never an error** (docs/adr/
    0003 D5): a bundle's recorded `git_sha` compared against the current
    checkout surfaces as a warning when they differ or either side is
    undeterminable (dirty tree, no checkout, missing provenance on a
    pre-`git_sha` bundle), but never changes `valid` or the exit code — a
    bundle written six months ago is still structurally valid today.
  - **`run_id` auto-generation explicitly not implemented** (docs/adr/0003
    D6) — `ARCHITECTURE.md` §5's stale UUIDv7 claim corrected via an inline
    callout instead; the real, unchanged behavior is `config/loader.py`
    taking `run_id` verbatim from YAML. Implementing the documented
    behavior would introduce a nondeterministic field into exactly the
    bundle-comparison work this row builds toward.
  - **`MATCH`/`DIFFER`/`CODE_CHANGED` and `ReplayRunner` deliberately not
    built** — adding that vocabulary now, with nothing to construct it
    yet, would repeat the "vocabulary exists, nothing constructs it"
    pattern this project has already hit three times (`INFRA_FAILURE`,
    `Verdict.WARN` before their fixes, `EVALUATOR_SCORE`/`POLICY_VERDICT`,
    still open). Both remain W12c/W29, real and unstarted.
  - **Tests**: `tests/test_replay_command.py` (new, 26 tests covering D3's
    version-aware required set, D4's content/sentinel fields, D5's drift
    warning); `tests/test_replay.py` rewritten for the new
    `LocalReplayVerifier.check() -> (errors, warnings)` API;
    `tests/test_bundle_validator.py`/`tests/test_example_configs.py`
    updated for the version-aware checked-file count. Full suite green,
    97% coverage; `lint-imports` unaffected (6/6 kept).

- **Row 13b — `AzureOpenAIRunner`** (`runner_id: "azure-openai"`), Axis B of
  `docs/adr/0004-cloud-backend-two-axes.md`. Subclasses `OpenAIRunner` (no
  shared provider base class, per D1; `_gen` untouched) overriding only
  `_build_real_client` (`openai.AzureOpenAI`, endpoint/key from
  `AZURE_OPENAI_ENDPOINT`/`AZURE_OPENAI_API_KEY`), price resolution, and
  `agent_id` (`azure-openai-chat:` prefix). Bundle format bumped **`0.2` →
  `0.3`** (`RunConfig.deployment`/`.api_version`, additive; `"0.2"` joins
  the legacy-accept set).
  - **Prerequisite refactor, proved behavior-preserving before anything else
    was built (D2)**: `OpenAIRunner._model` — one string serving three jobs
    (the API's `model=` parameter, the pricing-table key, `agent_id`
    provenance) — split into `_api_model`/`_model_id`. For `OpenAIRunner`
    both are set to the same value; `tests/test_openai_runner.py` ran
    completely unmodified before and after (35/35 both times) to prove it.
    `_compute_step_cost` added to `OpenAIRunner` as the price-resolution
    seam `AzureOpenAIRunner` overrides, so no per-provider branch was needed
    inside the shared loop.
  - **Follow-up (same day): the third attribute resolved, not left as a
    hand-maintained duplicate.** `_model` was initially kept alive alongside
    the two new attributes, purely so three existing white-box tests
    (`runner._model == DEFAULT_MODEL`) would pass unmodified. Checked via
    `grep -rn "self\._model\b" src/` whether anything in non-test `src/`
    actually read it: nothing did, and `AzureOpenAIRunner` never set it to
    the deployment name either (the confusable case this would have been a
    real defect). Deleted `_model` entirely; the three tests now assert
    `_model_id` instead, since that's the attribute that actually carries
    the resolved model going forward. No parity test needed — there is no
    longer a third value to keep in sync.
  - **Azure price-table comment gained two caveats, values/enforcement
    unchanged**: (1) the table is keyed on model id alone, but Azure's real
    rate is also a function of deployment type (Global Standard/Regional
    Standard/Provisioned/Batch) and region — construction-time enforcement
    guarantees the model id is *known*, not that the price is *right* for
    whichever deployment type the caller's `deployment` name actually
    points at; (2) the sourcing is weaker than `OpenAIRunner`'s
    `_PRICE_PER_1M_USD`, which cites OpenAI's own pricing page directly —
    Azure's page renders client-side and couldn't be scraped, so this rests
    on two secondary sources instead of the vendor's own numbers.
  - **Split into two separable commits, each independently verified green**:
    a behavior-preserving refactor commit (`_api_model`/`_model_id` split,
    the `_model` resolution above, the affected `OpenAIRunner` tests —
    nothing Azure) and a second commit for everything else. The refactor
    commit's isolation was proven, not assumed: checked out alone in a
    separate `git worktree`, confirmed the editable install resolved
    *inside* that worktree (not the main tree), then ran ruff/mypy/pytest
    there and got the same clean result (639 passed, 1 skipped, 97% —
    identical to the pre-row-13b baseline) before the worktree was removed.
    Both commits pushed to `origin/main`; CI (lint, mypy, import contracts,
    tests+coverage, smoke run/validate-bundle/replay) and the packaging
    check both passed across Python 3.10/3.11/3.12.
  - **Own price table, fails loud instead of guessing**: Azure gets
    `_AZURE_PRICE_PER_1M_USD`, deliberately not sharing `OpenAIRunner`'s
    `_FALLBACK_PRICE_PER_1M_USD` — Azure keys requests by deployment name,
    so an unknown model id could never coincidentally match a model-id-keyed
    table the way an occasional OpenAI miss might. `AzureOpenAIRunner.
    __init__` raises `ConfigurationError` at construction time for an
    unpriced model id, never a per-call silent default. Table seeded with
    one model (`gpt-4.1-mini-2025-04-14`, $0.40/$1.60 per 1M input/output) —
    Azure's own pricing page renders via client-side JavaScript and
    couldn't be scraped directly, so sourced from two independent secondary
    articles (cloudzero.com, redresscompliance.com, both checked
    2026-08-03, both reporting identical Global Standard-tier figures, which
    happen to match OpenAI's own direct-API rate for this model — not
    copied from it), with model availability cross-confirmed via
    Microsoft's own model-availability doc.
  - **Config**: `RunConfig.deployment`/`.api_version` (additive, default
    `None`, same shape `model` took in W12a). `config/loader.py` requires
    both for `runner_id: azure-openai` and *rejects* — not silently ignores
    — them for every other `runner_id`, since a stale field surviving a
    runner switch is exactly the shape of bug this project's history keeps
    finding. `configs/toy_azure_openai.yaml` added, mirroring
    `toy_openai.yaml`.
  - **Registered as `azure-openai`**, added to `_SUPPORTED_RUNNERS` —
    closing `test_supported_runners_matches_registry`'s guard (the parity
    test written after the 2026-08-03 `openai` incident) exactly as
    designed, rather than repeating that incident a second time.
  - **Tests**: 49 offline tests total (14 new in
    `tests/test_azure_openai_runner.py`, 35 inherited unmodified from
    `test_openai_runner.py`), no network, no `llm` extra required. Two
    specifically fail-first verified — guard disabled, failure confirmed,
    then restored — not just written and assumed correct: the seam that
    sends the deployment name to the API while pricing off the model id,
    and construction-time price-table enforcement for an unknown model.
  - **No new import-linter contract**: confirmed the existing "openai
    confined to agents/" contract already covers `openai.AzureOpenAI` (same
    top-level module) — 6/6 contracts still kept.
  - **Live verification not attempted** — remains blocked on Azure
    subscription quota, the same class of blocker as `OpenAIRunner`'s
    2026-08-03 attempt, not a new one. Live pass-rate and cost-accounting
    reconciliation against a real Azure invoice are both unchecked, same as
    the other two model-backed runners — see `ROADMAP.md` §0's standing
    cost-validation-gap entry, which names this as one structural fact
    across all three runners rather than three separate footnotes.
    `DefaultAzureCredential`/AAD authentication is explicitly out of scope
    (D6): API-key auth only.

- **`docs/adr/0004-cloud-backend-two-axes.md` + doc sync — "Azure support" is
  two independent axes, not one.** Documentation only, no code. Axis B
  (Azure OpenAI as an `AgentRunner`) needs no `DESIGN.md` positioning
  change — already covered by the existing "not bound to one model
  provider" non-goal — and is off the critical path (new `ROADMAP.md` row
  13b, optional, `not yet started`). Axis A (Azure as a `CloudBackend`)
  stays out of v0.5 scope and does not start before `AwsBackend` exists,
  since `CloudBackend` has zero implementations today, not even
  `LocalBackend` (new `ROADMAP.md` row 16b names this prerequisite, filling
  a hole §0 already flagged: `LocalBackend` was in the v0.5 scope list with
  no assigned week). The ADR records the AWS/Azure primitive mapping table
  and three protocol-shaped asymmetries now, deliberately before
  `AwsBackend`'s design, as the counter-measure to designing against exactly
  one cloud.
  - Verified, not assumed, before writing: the five job-related schema types
    ARCHITECTURE.md §2.8's code block shows (`JobSpec`/`JobHandle`/
    `JobStatus`/`ContainerSpec`/`SecretRef`) don't exist anywhere in `src/`
    or `tests/` (real protocol uses `dict[str, Any]`/`str`); `registry.py`
    has no `KIND_BACKEND` at all, so `config/loader.py`'s
    `_SUPPORTED_BACKENDS` has no registry allowlist to be out of parity
    with, unlike `_SUPPORTED_RUNNERS`; `backend_id` reaches bundle metadata
    and the markdown report but nothing dispatches on it; `core/types.py`
    defines only `BACKEND_LOCAL`/`BACKEND_AWS`; the existing "openai
    confined to agents/" import-linter contract already covers Azure OpenAI
    (`openai.AzureOpenAI` is inside the same `openai` top-level module the
    contract already forbids outside `agents/`), so no new contract is
    implied by Axis B.
  - `DESIGN.md` §8/§9, `ARCHITECTURE.md` §2.8/§3/§6, and `ROADMAP.md`
    §0/§1/§2 updated to cross-reference the ADR and correct stale claims
    found along the way: `ARCHITECTURE.md` §3's schema list asserted seven
    names (`ArtifactRef`, `ReportArtifact`, `JobSpec`, `JobHandle`,
    `JobStatus`, `ContainerSpec`, `SecretRef`) are defined in
    `core/schemas.py` when they aren't; `ROADMAP.md` §1's runner list was
    stale, missing the already-shipped `OpenAIRunner`.
  - Deliberately not done in this session, per its own explicit scope:
    `core/protocols.py`'s `CloudBackend` docstring and `core/types.py`'s
    `BackendId` constants are unchanged — both are accurate today and only
    become wrong the day `AzureBackend` itself lands, not before.

- **W12a — outcome taxonomy, model provenance, and best-effort finalize**
  (`docs/adr/0002-outcome-taxonomy.md`, implemented in full; closes the
  remaining gap in `docs/adr/0001-openai-runner-chat-completions.md` §3).
  Bundle format bumped **`0.1` → `0.2`** (`bundles.constants.
  BUNDLE_FORMAT_VERSION`) — additive and backward-compatible, see
  "Compatibility" below.
  - **The core fix**: `orchestration/local.py`'s `_run_task` now catches a
    runner's own `InfrastructureError`/`ConfigurationError` *per task*
    instead of letting it abort the whole run via `asyncio.gather()`.
    Reproduced the old behavior first, fault-injected (no network): the
    orchestrator raised uncaught and `cli.py` never reached
    `BundleWriter`, leaving only a bare `traces.jsonl` — exactly what
    `tests/fixtures/bundles/partial-infra-failure-2026-08-03/` (a real,
    preserved incident) already showed. A caught failure now becomes a
    well-formed `AgentOutput(termination_reason=INFRA_FAILURE)` +
    `EvaluationResult(evaluated=False, ...)` for that task, and the run
    continues.
  - **New/changed fields** (all additive): `RunSummary.not_evaluated_tasks`
    (named for the observable fact, not the inferred cause — infra failure
    is one reason evaluation didn't happen, not the only one;
    `failed_tasks` now means a genuine, evaluated merit-based failure, no
    longer silently absorbing not-evaluated tasks). `EvaluationResult.
    evaluated: bool = True` (the orchestrator sets `False` directly for a
    caught per-task failure — the evaluator itself is never asked to
    special-case "there was nothing to judge"). `RunConfig.model: str |
    None` — closes the model-provenance gap: `config.json` now records
    which model produced a run *by construction* (the whole `RunConfig` is
    already serialized there), no write-back path needed or added.
    `ResultBundleMetadata.status` (`"sealed"`/`"interrupted"`/`"partial"`)
    — makes a finalized-under-failure bundle distinguishable from a
    complete one; `sealed: bool` kept for compatibility, now always
    derived from `status`. `ResultBundleMetadata.git_sha`/`.git_dirty` —
    real subprocess-based capture (`bundles/writer.py:
    _capture_git_provenance`), never `None`/omitted (`"unavailable"`
    sentinel outside a checkout), never fabricated (a clean SHA against a
    dirty tree — the likelier failure mode than "no checkout at all" — is
    the specific case this exists to catch, and is tested against a real
    temporary git repo, not mocked).
  - **CLI best-effort finalize**: `cli.py`'s `run` command now writes a
    bundle on *every* exit path — clean completion, `KeyboardInterrupt`,
    and (now rare, defensive-backstop-only, since the orchestrator fix
    above means a runner's own failure no longer reaches here)
    `InfrastructureError`/`ConfigurationError`, plus a new catch-all for
    any unexpected exception. Before this, only clean completion ever
    reached `BundleWriter`.
  - **`LoadedRunConfig.model` found to be a second, independently-set copy
    of `run_config.model`** — the same `_SUPPORTED_RUNNERS`-shaped drift
    risk flagged as a pattern to watch for in the prior session, found by
    inspection this time rather than by a failure. Collapsed into a
    read-only property over `run_config.model`; there is now exactly one
    stored value, not two that happen to agree.
  - **Version-string consolidation**: `metadata.json`'s `schema_version`
    and `manifest.json`'s `bundle_format_version` were two independently
    hardcoded literals (`"0.1.0"` vs `"0.1"`) never cross-checked against
    anything. Both now come from the single `BUNDLE_FORMAT_VERSION`
    constant; a regression test asserts they agree.
  - **Pass-rate string always shows both figures**
    (`reports/markdown.py`'s new `format_pass_rate()`, shared by the CLI
    and the markdown report so the two surfaces can't drift into two
    different conventions): `"{passed}/{evaluated} evaluated passed
    ({not_evaluated} not evaluated)"`. Not a config option, not a single
    denominator choice — the not-evaluated count is always present, even
    at zero, and the zero-evaluated case is spelled out in words
    (`"0 evaluated (N not evaluated)"`) rather than left as a confusing
    `0/0` fraction.
  - **Compatibility**: old (`"0.1"`) bundles — including the
    `runs/toy-smoke*` bundles already on disk — still validate and read;
    `validate_bundle`/`BundleReader` accept `LEGACY_BUNDLE_FORMAT_VERSIONS
    = {"0.1"}` alongside the current version, and a synthetic old-format
    bundle (missing every field this entry adds) is tested for continued
    validity and readability. The preserved incident fixture
    (`tests/fixtures/bundles/partial-infra-failure-2026-08-03/`) is
    unaffected either way — it has no `manifest.json` at all, so bundle
    *format version* compatibility doesn't apply to it; its own
    missing-file assertions (`tests/test_bundle_fixtures.py`) are
    unchanged and untouched, per its own never-regenerate rule.
  - **Deliberately not done, reported rather than silently deferred**:
    `TraceEventKind.EVALUATOR_SCORE`/`.POLICY_VERDICT` remain unwired
    (found by `tests/test_enum_construction_coverage.py` in the prior
    session) — assessed this session and deferred past W12a; see
    `ROADMAP.md` §0 for the reasoning, including a real design question
    (no existing precedent for a run-level, non-runner-emitted trace
    event) that `POLICY_VERDICT` specifically surfaced. `TerminationReason.
    INFRA_FAILURE` is wired for real now and removed from the enum
    construction-coverage allowlist.
  - Every new behavior proved fail-first: reverted, confirmed the specific
    failure, restored — covering all four CLI exit paths, model
    provenance, `git_dirty` against a real dirty tree, the
    outside-a-checkout sentinel, the version-string agreement, and the
    allowlist's own drift-detection.

- **OpenAI-backed `OpenAIRunner`** (`runner_id: "openai"`), a second, independent
  `AgentRunner` alongside `LangGraphRunner` — not a fix or replacement for it,
  and does not close W8 (see `docs/adr/0001-openai-runner-chat-completions.md`
  for the API-choice, model-config, and no-shared-abstraction decisions). Chat
  Completions API, same `calculator`/`finish` tool set re-expressed in
  OpenAI's function-calling shape, own price table (`gpt-4.1-mini-2025-04-14`),
  own `llm` extra pin, own mypy override, own import-linter contract (6th
  contract: "openai confined to agents/"). Config: `configs/toy_openai.yaml`.
  Offline unit tests only (`tests/test_openai_runner.py`), no network.
  - **Live verification attempted 2026-08-03, blocked before producing a
    result — an OpenAI account funding issue, not a code defect.** Every
    model call against `configs/toy_openai.yaml` failed with `429
    insufficient_quota`. 2 tasks attempted, 0 passed, `total_cost_usd = $0.00`
    actually incurred (OpenAI does not bill rejected 429s) — but this is a
    trivial zero-vs-zero, not a real cost-accounting check; that verification
    is still unperformed. `validate-bundle` and `replay` both correctly
    rejected the resulting incomplete bundle (missing required files).
    Recorded in full in ROADMAP.md §0; the bundle is kept at
    `runs/live-verify-openai-2026-08-03/`, not deleted.
  - **Parity bug found and fixed in the same session:** `config/loader.py`'s
    `_SUPPORTED_RUNNERS` allowlist had not been updated when `OpenAIRunner`
    was registered in `registry.py`, making `runner_id: "openai"` rejected
    from any YAML config even though the runner was otherwise fully wired
    up. Fixed; guarded by a new test
    (`test_supported_runners_matches_registry`) that asserts the allowlist
    equals the registry's registered runner names, confirmed to fail against
    the pre-fix state before being trusted.
- **W8 — real model-backed `LangGraphRunner`** (post-v0.1; enables v0.2). A
  registered `AgentRunner` (`runner_id: langgraph`) that drives a minimal
  ReAct-style agent (tools: `calculator`, `finish`) against the toy Q&A tasks
  using the Anthropic API directly, with per-response token/cost accounting
  (single-source price table sourced from the Anthropic model docs) and
  `ResourceLimits` enforcement (tokens/cost/wall-time → matching
  `TerminationReason`). The `anthropic` SDK is an optional `llm` extra imported
  lazily, so core stays installable without it and CI is unaffected; unit tests
  inject a fake client (no network), with one opt-in `@pytest.mark.live` test.
  Config gains `runner_id` (mock|langgraph) and `model`; the CLI selects the
  runner via the registry and surfaces a missing `ANTHROPIC_API_KEY` as a clean
  exit. Ships with `configs/toy_langgraph.yaml`.
  - *Scope/fallback:* file/sandbox tools deferred to a code-editing benchmark;
    runner is implemented on the `anthropic` SDK directly (pre-authorized
    fallback) under the `langgraph` name, with the `langgraph`/
    `langchain-anthropic` pins declared for a future port.
- **W9 — OpenTelemetry warmup scaffold.** `observability/otel_setup.py`
  establishes the *seam* for OTel instrumentation, no more: span-name and
  attribute-key constants mirroring the ARCHITECTURE §8 hierarchy, a
  `NoOpTracer`/`NoOpSpan` pair so future instrumented call sites are safe and
  free whether or not the extra is installed, and a `get_tracer()` that
  currently always returns the no-op. `configure_tracer()` is an explicit
  `NotImplementedError` stub. **This scaffold emits no spans.** There is no
  `TracerProvider`, no exporter, no `spans.jsonl` output, and zero
  instrumentation call sites anywhere in the orchestrator, runners, or
  evaluators — real span emission is a dedicated future W9 session's work.
  Adds the optional `otel` extra (`opentelemetry-api`/`-sdk`, imported lazily,
  not installed in CI) and its own `mypy.overrides` block.
  - *Caveat 1:* `tests/test_observability.py` gives this module 100% coverage,
    but that is coverage of a no-op — it modestly inflates the repo's headline
    coverage percentage without exercising any real span-emission behavior.
  - *Caveat 2:* this ships alongside a fix for a related but separate defect —
    W8 shipped with `mypy --strict` red in CI for two commits because the dev
    environment had the `llm` extra installed and CI did not, and nothing
    checked that they agreed. That is a process gap (no dev/CI parity check),
    not a one-off missing config line; it can recur for any future optional
    extra, including this one's `opentelemetry.*` override, if the same
    unchecked assumption holds.
- **W13 — import-linter layer contracts.** `[tool.importlinter]` in
  `pyproject.toml`: 5 contracts derived from ARCHITECTURE.md §4 (not
  reverse-engineered from today's imports) — a layers contract (`cli` >
  adapters/orchestration/bundles/replay/registry/config > `core`), an
  independence contract (the 8 existing adapter families must not import each
  other), and 3 forbidden-import contracts confining `anthropic`/`langgraph`/
  `langchain_anthropic` to `agents/`, `opentelemetry` to `observability/`, and
  `boto3`/`botocore` to `cloud/` (the last is vacuous today — `cloud/` doesn't
  exist until W17). `agentevalops.cloud` is excluded from the independence
  contract for the same reason: import-linter errors, not just fails, if a
  listed module doesn't exist. Wired into `make lint-imports` and a new
  `Check import layer contracts` step in the `ci` job (not `ci-min-deps`).
  Every contract was proven to actually fail against a deliberately injected
  violation, then reverted, before being trusted — a contract that's never
  been shown to fail isn't evidence of anything. **5/5 pass.**
  - *Mis-specified contract, corrected same day — not a code violation.*
    The anthropic-confinement contract initially failed against existing
    code: `cli`/`registry` transitively reach `anthropic` via
    `agents/langgraph_runner.py` (registry imports the runner to register
    it; the runner imports `anthropic` lazily). Diagnosis: ARCHITECTURE.md
    §4's confinement rule constrains *where the import statement lives*
    (`agents/`), not how far a name can be transitively reached from — a
    registry that resolves adapters by name must reference them, which is
    correct composition, not a leak. Genuine layering leaks are already
    caught by the separate layers contract. Fix: `allow_indirect_imports =
    true` on all three forbidden-import contracts (anthropic, opentelemetry,
    boto3) — not just the one that failed today, since the other two pass
    only because `otel_setup.py` has zero call sites and `cloud/` doesn't
    exist, and would break identically the moment W9 or W17 wires anything
    through the registry. Not an `ignore_imports` exemption — the semantics
    of what each contract detects changed, deliberately, for all call sites,
    not one path around a single case. Re-proved after the fix: each
    forbidden contract still fails against a fresh direct violation, and the
    anthropic contract is confirmed KEPT with the registry chain no longer
    tripping it.
  - *Tooling gap found along the way:* `python -m importlinter.cli
    lint-imports` — the invocation import-linter's own docs suggest — silently
    no-ops (exit 0, no output) regardless of contract status: `importlinter/
    cli.py` has no `if __name__ == "__main__":` guard. Anyone reaching for
    that module form in CI would get a permanently green gate that checks
    nothing. Use the `lint-imports` console script instead (what
    `Makefile`/CI actually call).
- **`tests/test_enum_construction_coverage.py`** — a mechanical check that,
  for every member of `TraceEventKind`, `Verdict`, and `TerminationReason`
  (`core/schemas.py`), asserts the member is constructed somewhere in
  non-test `src/`, or is named in an allowlist with a comment pointing at
  the roadmap item that will wire it. Written because the same "vocabulary
  exists, never constructed" pattern had already surfaced twice
  independently (`TerminationReason.INFRA_FAILURE`, `Verdict.WARN` before
  2026-08-03) — this test, on first run, found it a **third and fourth**
  time: `TraceEventKind.AGENT_OBSERVATION` and `.EVALUATOR_SCORE`/
  `.POLICY_VERDICT` are also never constructed anywhere. All four are now
  allowlisted with a roadmap reference each (`INFRA_FAILURE` and
  `AGENT_OBSERVATION` had existing anchors; `EVALUATOR_SCORE`/
  `POLICY_VERDICT` did not — a new `ROADMAP.md` §0 entry records the
  finding since none existed to point at). Proved to actually catch drift,
  not just pass by construction: temporarily removed `INFRA_FAILURE` from
  the allowlist, confirmed the test fails naming exactly that member, then
  restored it.
  - **Does not cover `ResultBundleMetadata.sealed`** (hardcoded `True` at
    its one write site, read back nowhere) — a different shape, a
    constant-valued field rather than an unconstructed enum member. A
    narrow, single-field "is `.sealed` ever read outside its write site"
    check would be cheap to add, but would fail immediately (nothing reads
    it today, and fixing that is blocked on the same orchestrator
    prerequisite as `INFRA_FAILURE`) and doesn't generalize to a reusable
    "any write-only field" checker without real judgment about which
    fields are *supposed* to vary — not built; see the report accompanying
    this change for the full reasoning.

### Fixed

- **A cancelled `prepare_environment` leaked its environment** (`deb08fd`,
  ADR-0006 D22). The orchestrator now waits out a prepare running when its
  task is cancelled and tears down the handle it returns. Deterministic
  test, fail-first.

- **Five small fixes from the 2026-10-31 external review** (`ROADMAP.md`
  §0; finding numbers there), one commit each, each with a fail-first test:
  - **Finding 10 (`3ca34c1`):** a non-number in any of the loader's seven
    numeric fields (e.g. `resource_limits.max_tokens: lots`) raises
    `ConfigurationError` naming the field, not a raw `ValueError`.
  - **Finding 5 (`97bd5b6`):** both runners' calculators refuse `**`
    before `eval`; `'9**9**9'` never returned.
  - **Finding 12, report part (`d18ced8`):** `report.md`'s Bundle Audit
    lists the current format's files (9 for 0.4, including
    `replay_command.txt`), from `required_files_for_version()`.
  - **Finding 6 (`2994b23`):** `OpenAIRunner` and `LangGraphRunner`
    refuse an unpriced model id at construction instead of pricing it at
    the cheapest rate; the fallback constants are removed, both default
    models are priced, and `AzureOpenAIRunner` is unchanged (ADR-0004 D3).
  - **Finding 3 (`d8c94c0`):** `backend_id: aws` is rejected with a
    message naming ADR-0005 D3 (it was accepted, recorded, and ignored);
    README's config reference corrected; `BACKEND_AWS` kept.

- **Teardown skipped under repeated cancellation; CI red on `main` from
  2026-09-15 to 2026-10-31** (`9cc2b00`). `LocalOrchestrator._run_task`
  awaited `asyncio.to_thread(teardown)` in its `finally`; a task cancelled
  a second time (by `asyncio.run`'s shutdown, then `run()`'s drain loop)
  had its queued executor job cancelled before any thread ran it.
  `test_cancellation_of_waiting_sibling_task_still_tears_down` therefore
  failed on every Linux CI job for 4 of 4 pushes, while passing on macOS
  by thread timing alone. `_teardown` now submits the job once and waits
  through any number of cancellations before re-raising; a new test holds
  the job in the executor queue across a second cancel, so it fails
  deterministically without the fix. Recorded in `ROADMAP.md` §0 next to
  W8's earlier unnoticed red CI.

- **No model-backed bundle recorded which model produced it — `OPENAI_MODEL`
  environment-variable fallback deleted, not written back.** Investigated
  the full path a model id takes to reach a runner (`docs/adr/0001-...`
  §3, revised): `OpenAIRunner` resolved `model` from three sources (explicit
  config field → `OPENAI_MODEL` env var → `DEFAULT_MODEL` constant) and
  `LangGraphRunner` had the identical gap in miniature (config field →
  `DEFAULT_MODEL`, no env var, but the same silent-default behavior). Per
  `docs/adr/0002-outcome-taxonomy.md`'s finding that `RunConfig.agent_id`
  in `config.json` is the static YAML string, never the runner's
  model-qualified value, either fallback path let a config-driven run
  proceed with a model the bundle would never record and that couldn't be
  reconstructed from a second, potentially-divergent source. Fixed by
  *removing* the ambiguous path rather than adding a write-back (a
  write-back would leave two sources that can disagree, not one that
  can't): `OPENAI_MODEL` is deleted entirely from `OpenAIRunner`, and
  `config/loader.py` now raises `ConfigurationError` at load time if a
  model-backed `runner_id` (`langgraph` or `openai`) omits `model` —
  failing loudly instead of silently defaulting. `configs/toy_openai.yaml`
  and `configs/toy_langgraph.yaml` updated to document `model` as required,
  not merely recommended.
  - **Does not fully close the provenance gap, and isn't meant to.**
    `config.json` still doesn't record the model, because `RunConfig` has
    no `model` field and none was added — that's a config-schema change,
    explicitly deferred to the next, schema-focused session per
    `docs/adr/0002`'s open questions (fix `agent_id` to reflect the
    resolved model, vs. add a dedicated `model_id` field — undecided).
    What changed here is that there is now exactly one legal source for
    the model on any config-driven run, not that the bundle records it
    yet.

- **`BasicPolicyChecker` was a fail-open release gate.** `check()` only ever
  inspected cost, the tool deny-list, and trace length; it never asked
  whether anything was actually evaluated. A run with zero evaluated results
  (an empty benchmark) or where every task failed at the infrastructure
  layer before finishing (an API outage — see the 2026-08-03 infra-failure
  gap below) tripped none of the three checks and silently returned
  `Verdict.PASS`, `"all checks passed"` — the same class of bug as a
  deny-list silent failure: the check ran, reported success, and inspected
  nothing. Reproduced first (both a directly-constructed zero-results input
  and the real `tests/fixtures/bundles/partial-infra-failure-2026-08-03/`
  fixture's actual trace both returned `PASS` against the pre-fix code).
  Fixed by downgrading a would-be `PASS` to `Verdict.WARN` — the pre-existing,
  previously-unused third member of the `Verdict` enum
  (`core/schemas.py`'s own docstring: "binary-plus-warn") — whenever
  `output.success` is `False` **and** no `AGENT_TERMINAL` event appears
  anywhere in the trace (every runner yields one as its last event on every
  completion path; the only way to have zero across the whole trace is if no
  task's `run()` generator ever finished). Deliberately conservative: a
  genuine finding from the three existing checks is never downgraded, so
  real cost/deny-list/trace-count violations still surface even on a run
  that didn't finish cleanly. No `Verdict` member added, no bundle-contract
  or schema change — `WARN` already existed. Scoped narrowly to this one
  checker; the orchestrator's exception handling, `RunSummary`, and the
  report are untouched (that's the taxonomy-design work, still open — see
  `ROADMAP.md` §0).
  - **Known gap, not covered by this fix, reported not fixed:** a run where
    *some* tasks were genuinely evaluated (any completed, so the trace has
    at least one `AGENT_TERMINAL`) and others infra-failed still returns
    `PASS` with no signal that part of the run was never evaluated — the
    presence of even one real terminal event masks the absence for the rest,
    since `check()` only sees the whole run's combined output and trace, not
    a per-task breakdown. Not currently reachable through the real
    orchestrator (today, any infra failure aborts the whole run before
    `check()` is ever called at all, for every task — see the gap below), so
    this is a forward-looking limitation, not a live bug.

---

## [0.1.0] — 2026-07-05

### Added

- **WBS 0** — Package scaffold: hatchling build, `src/` layout, Typer CLI stub,
  ruff + mypy + pytest quality gates, GitHub Actions CI.
- **WBS 1** — Core types, schemas (`RunConfig`, `TraceEvent`, `EvaluationResult`,
  `PolicyVerdict`, `RunSummary`), protocols, and error hierarchy.
- **WBS 2** — Local orchestration skeleton: `InMemoryTraceStore`,
  `MockAgentRunner`, `ToyBenchmarkAdapter`, `DeterministicEvaluator`,
  `BasicPolicyChecker`; `agentevalops run` CLI command.
- **WBS 3** — Result bundle writer: `BundleWriter` produces `metadata.json`,
  `config.json`, `traces.jsonl`, `evaluations.json`, `policy.json`,
  `summary.json`, `report.md`; `--output` flag on `run`.
- **WBS 4** — Bundle reader, local replay verifier, `agentevalops replay` CLI;
  read-only structural validation.
- **WBS 5** — Stronger `DeterministicEvaluator`, `SimpleScorer`,
  `BasicPolicyChecker`; improved `RunSummary` and `report.md`; pass-rate in CLI
  summary; bundle and replay compatibility.
- **WBS 6** — Centralised config loader with validation; five toy configs
  (`smoke`, `failure`, `policy_violation`, `trace_limit`, `mixed`); README and
  local-demo hardening; generated `runs/` git-ignored.
- **WBS 7** — Mature toy benchmark scenarios with per-scenario task definitions;
  improved `ToyBenchmarkAdapter`; richer deterministic evaluator behaviour.
- **WBS 8** — Bundle manifest (`manifest.json`): deterministic SHA-256
  checksums, file sizes, format version, run metadata, writer info;
  `BundleValidator` with 12 integrity checks; `agentevalops validate-bundle`
  CLI (exits 0/1); tamper detection; replay surfaces manifest status.
- **WBS 9** — CI and release hygiene: multi-Python CI matrix with mypy and CLI
  smoke; packaging build check workflow; `Makefile` developer commands;
  `.pre-commit-config.yaml`; `CONTRIBUTING.md`; `CHANGELOG.md`; release
  checklist; GitHub PR and issue templates; `SECURITY.md`; `CODE_OF_CONDUCT.md`;
  pyproject.toml classifiers/keywords/coverage config; pytest-cov support.
- **WBS 10** — v0.1 release candidate readiness: Apache-2.0 `LICENSE`; version
  bumped to `0.1.0`; pyproject.toml license metadata and classifier; README
  public-readiness pass; CHANGELOG, CONTRIBUTING, SECURITY, release-checklist
  finalized; `.gitignore` extended; `__init__.py` docstring corrected.
- **WBS 11** — Orchestrator concurrency + release hardening: bounded task
  concurrency via `asyncio.Semaphore(max_concurrent_tasks)` with
  deterministic result ordering regardless of concurrency; best-effort
  trace-store finalize on `KeyboardInterrupt`/task cancellation; disk-backed
  `LocalTraceStore` (flush+fsync per event) so `run --output` survives a
  hard process kill, not just an in-process interrupt; `agentevalops report
  --run-id` CLI command; interrupted-bundle recovery test coverage
  (`strict=False` reads an unsealed bundle).
- **WBS 12** — `v0.1.0` tag cut and pushed to `origin/main`. `ReportGenerator`
  protocol given its first real (non-mock) implementation:
  `RunSummary`/`TaskRunResult` moved from `orchestration/local.py` into
  `core/schemas.py` (pure data, no adapter deps — this is what let a core
  protocol reference them without a circular import); `ReportGenerator.render()`
  widened from `(ScoreResult, trace)` to `(RunConfig, RunSummary, trace,
  config_name)`, since a useful report needs cost/tokens/per-task
  results/policy verdict, none of which fit in a bare score aggregate;
  `MarkdownReportGenerator` added and wired into `BundleWriter._write_report`
  in place of the direct `render_report()` call. `ArtifactStore`/`CloudBackend`
  left intentionally mock-only (no caller exists for either yet). Audited
  ARCHITECTURE.md and ROADMAP.md against running code and fixed drift:
  corrected `src/` directory tree (WBS packages don't nest under `core/` the
  way early drafts described), replaced stale `pyright` references with the
  actual `mypy --strict` gate, and added explicit status callouts marking
  "replay" as bundle verification (not recorded-output re-execution) and
  OpenTelemetry/`CloudBackend`/`ArtifactStore` as not yet implemented.

### Not included in v0.1

- AWS / Bedrock backend.
- SWE-bench adapter.
- LLM-as-judge evaluator.
- Model-provider runners (LangGraph, Ollama, OpenAI Agents SDK).
- FastAPI dashboard or web UI.
- Remote artifact storage.
