# R38 plan: reliable long multi-step work on open models

Owner goal: AMAZONIA completes long multi-step research, code and HPC tasks with free open
models (reference: Nemotron 3 Super 120B-A12B on UF NaviGator, 1M served context, compute
nodes reach NaviGator) more reliably than any other harness, and is friendlier in the CLI.
Deeper, not bigger: prefer fixing, configuring and deleting over adding.

Evidence base: the R38 review (two critique rounds). Key facts:

- Clean baseline from `scripts/r38_metrics.py` (pytest fixture checkpoints excluded; the
  earlier "1,335 checkpoints" figure included 1,157 fixtures): 178 real sessions, 166 of
  them Nemotron with 401 calls; none over 30 calls or ~28k prompt tokens; zero
  compactions; `cached_tokens` 0 on every NaviGator call.
- Nemotron tool calls: 129 of 255 fail (50.6%); 113 (44.3%) are the generic "Check
  required fields, types and bounds" error (`tool_errors.py:24`).
- B4: every run hit its six-step budget; the minimal arm made 4/5 valid submissions vs 3/5.
- The binding digest (`binding = digest(...)` in `egin_runtime.py`, line 231 before P1.8) covers Egin revision, binary hash, route,
  `agent.toml` settings, instructions and tool specs. Changing any of these strands
  checkpoints.
- Modules over 400 lines fail `scripts/architecture_check.py`. `chat.py` and
  `egin_runtime.py` were at 399 (147 and 238 after P1.8).

## Rules for every task

1. Read AGENTS.md first. Keep one Egin identity, the eight Home capabilities, approval
   fingerprints and revision checks.
2. Mark each change binding-safe or binding-breaking. Binding-breaking changes go only into
   phase 3, together with a migration tested on R37 checkpoints.
3. Split a module before it crosses 400 lines. Never weaken the architecture check.
4. Test first. Each task has acceptance checks; add them to the Stage A corpus where they
   apply.
5. No research data, credentials or machine-specific files in Git. Benchmark state stays
   in `~/AMAZONIA-bench`.
6. Gates for every task:
   - `python -m pytest -q -p no:cacheprovider --basetemp C:/Users/lunar/.r38pt` (the default
     temp dir is not writable here and long temp paths break git worktree tests on Windows;
     baseline on `main`: 567 passed, 57 skipped)
   - `python scripts/architecture_check.py --check`
   - CI's ruff gate: `ruff check src/amazonia --select E4,E7,E9,F821,F822,F823`
     (full `ruff check src tests scripts` has 127 baseline findings on `main`; touched
     files must not add new ones)
   - `python -m compileall -q src/amazonia`
   - native Egin tests when `AMAZONIA_EGIN_TEST_STATE` is set
   - CI green on Windows and Linux before merge
7. Every task gets an independent reviewer pass before it is marked done. The reviewer
   checks invariants, binding safety, tests and wishful claims.

Status markers: `[ ]` todo, `[~]` in progress, `[x]` done (with commit or PR),
`[B]` blocked on a person (say who and what).

## Phase 0. Baseline

- [x] P0.1 Branch `r38/reliability` from `main`. Commit this plan.
- [x] P0.2 Run every gate on unchanged `main`. Record results in `docs/R38_PROGRESS.md`.
- [x] P0.3 Write `scripts/r38_metrics.py`, a read-only script over checkpoints. It reports:
  - the generic-error rate
  - errors per tool
  - calls per session
  - largest prompt
  - share of reasoning text
  - compactions and nudges

  Record the baseline numbers.
- [x] P0.4 (b5-base2) Run B5-baseline on `main`, unchanged:
  - the five B2 MLE-bench tasks
  - 60-step budget (the runtime caps one turn at 60 in `_validate_turn`; the plan's
    original 80 is not reachable on unchanged `main`), 10 executions, 3600 s wall,
    3 samples each
  - two arms: full harness and minimal identity
  - same NaviGator route

  Extend `scripts/benchmark_b2.py` or `b3.py`; don't add a new one-off verify script.
  Needs Docker Desktop running. Use a fresh run ID. Never edit checkpoints.

## Phase 1. Binding-safe reliability (ships without stranding chats)

- [x] P1.1 Stage A corpus, package `tests/r38/`, on the loopback mock and fixtures.
  - Replay the recorded failing argument sets, with host names stripped.
  - Inject: malformed and partial tool calls, parallel calls, the 64-call cap, timeouts,
    429 and 5xx responses, SSH drop, precondition failure, binding change mid-task.
  - Target cases are `xfail(strict=True)` naming their task; each must fail on its target
    assertion on `main` and its marker is removed when the task lands. Plain tests are
    guards for safety behaviour that already holds (redaction, reconcile-after-effect,
    binding pin of Home tool specs and instructions, slice/queue refusals).
- [x] P1.2 Structured tool errors.
  - `core_tools.py` raises `ToolError` with the field, the allowed values and a
    "did you mean".
  - `Capabilities.invoke` maps `sig.bind` `TypeError` to a structured error.
  - Aliases inside function bodies, e.g. `key` treated as `campaign`.
  - Keep the `tool_errors` leaf-layer rule.
  - Accept: corpus green; generic-error rate near 0 on replay.
- [x] P1.3 (57af37f) `amazonia trace <session>` and per-step telemetry: time, prompt, cached and
  reasoning tokens, tool, error code, elision and compaction, 429 and 5xx counts. Read-only.
- [x] P1.4 (2b1ebce) Context:
  - (a) Strip `reasoning_content` from assistant messages before the last real user
    message, in `prepare_step`. Never inside the current tool chain.
  - (b) Progressive compaction: drop the oldest exchanges within a turn in chunks. Never
    drop the whole tail.
  - (c) Filter `egin_*` user-role messages out of the anchors.
  - Accept: a scripted 200-step mock session keeps every user request and the current
    chain.
- [x] P1.5 (51606e5) Precondition failures. Add a typed "precondition failed, no effect" exception
  that ends as `failed`, not `needs_reconciliation`. Audit every raise site so that
  anything after a possible effect still reconciles.
- [x] P1.6 (15bf1f3) Readable outputs: ISO time plus age, and summarized activity with the raw
  records on request.
- [x] P1.7 (8cd02d6) Continuation:
  - Widen continuation slices to all replay-safe reads.
  - The queue accepts a route the operator declares covered from the terminal, with step
    and time caps. The model can never declare it.
- [x] P1.8 (2a70fe4) Split `chat.py` and `egin_runtime.py` along existing responsibilities, before
  P1.4 and P4.

## Phase 2. Measure

- [x] P2.1 (b5-after) Run B5-after-phase-1 with the same design as P0.4. Compare paired by task and
  report the confidence interval. State plainly if the full harness does not beat the
  minimal arm.
- [x] P2.2 (trace analysis) Use the traces to fix the phase 3 settings: context budget, and whether a
  "take stock" note at continuation boundaries is needed.

- [x] P2.3 (7f60a80; B5 re-run b5-after2 recorded separately) No-argument tools tolerate stray arguments (found in P2.2): Nemotron sends
  `{"filename": ""}`, `{"foo": "bar"}` and similar to tools that take no
  parameters; 1,779 of 1,789 `run_solution` calls were rejected. For a tool with no
  parameters, ignore the arguments object instead of rejecting it, and record that it
  was ignored. Binding-safe: schemas unchanged. Check every Home capability for the same
  shape. Re-run B5 (`b5-after2`) to measure it before phase 3.

## Phase 3. One binding-breaking release with migration

- [x] P3.1 (2118600) Per-route `context_limit` in `model_settings`.
  - NaviGator Nemotron starts at 128k. Read `max_model_len` from `/v1/models`.
  - The global `agent.toml` and the other routes stay unchanged.
- [x] P3.2 (43de8eb; ships only with P3.5) List the valid choices in the schemas: action names in `action_schema`, and
  conditional fields stated in descriptions.
- [x] P3.3 (d4763a2; ships only with P3.5) Guidance appears once, in the system prompt, through model-family profiles
  instead of the exact route URL (`chat.py:48` `_home_guidance`) or model name (`egin_runtime.py:38` `_turn_guidance`).
  - Also from b5-after2: the reporting guidance tells the model to state the outcome of its
    last execution, and to keep a working result instead of replacing it with an untested
    one. Acceptance: a test in which a final reply after a failed last run is flagged.
- [x] P3.4 (76da3f7; no binary change, connect timeout deferred) Egin patch:
  - skip the Vercel model-list lookup when `context_limit` is set
  - add an HTTP connect timeout
  - `reasoning_effort` / sampling only if the profile needs them
- [x] P3.5 (620783f) Migration of settled R37 checkpoints, extending `_upgrade_home_prompt`. Add
  `amazonia sessions --archive` for anything that cannot migrate. Verify on records
  generated by R37.
  - From the P3.2 review:
    - Migrate through a table of known previous Home specs, `{release: specs}`, not a
      one-off. `_upgrade_home_prompt` must accept the R37 specs
      (`tests/r38/fixtures/home_specs_r37.json`) and the R36/PR33 prompt-era specs
      together. Today it rebuilds the old binding with the current specs, so P3.2 broke the
      R36/PR33 path too.
    - Note in `action_dispatch` that adding an action changes the specs and needs a fixture
      plus a migration entry.
  - Settled (`done`) and paused (`running`) checkpoints migrate. In-flight checkpoints never
    migrate: they are listed for `sessions --archive`. Queued `turn_continuation` slices must
    not fail silently.
  - Release gate: P3.2 and P3.5 reach main together, in one PR; P3.2 never merges alone.
- [x] P3.6 (b5-after3, recorded below) Run B5 again (third run). Phase 3 must not regress against P2.1.
  - Script note: the P3.6 benchmark change alters the script digests, so b5-base2, b5-after and b5-after2 can take no further runs; all three were checked complete with nothing to replace.
  - Compare against both b5-after (P2.1) and b5-after2 (P2.3).
  - The run store must carry the NaviGator `model_contexts` record (P3.1 review M3), and
    the check must assert `context_ceiling == 131072` in the pilot checkpoint. Otherwise
    the run measures 32k.

## Phase 4. CLI experience

- [x] P4.1 (7af81fb) Chat banner: model and route name, mode (supervised or workspace autonomy, the
  free offline sandbox), context %, pending approvals, running cluster owners.
- [x] P4.2 (8d971dc) Setup:
  - add sandbox, autonomy, SSH and context steps
  - show the summary after verification
  - add a terminal-only `/mode` command
- [x] P4.3 One `/resume` that picks the right kind. Keep the old commands as aliases. (c2cbd5b)
- [x] P4.4 (5e814f9) `amazonia sessions` flags stranded and stuck checkpoints and offers reconcile
  or archive.
- [x] P4.5 (8a11a67) Prebuilt hash-pinned Egin binaries for Windows and Linux from CI.
  - `amazonia install` downloads and verifies against the pinned sha256, with cargo as a
    fallback.
- [x] P4.6 (2b3d3aa) Read-only local inspection, as a `propose` action:
  - registered roots only
  - deny-list for `.ssh`, `.env` and credentials
  - resolve junctions before checking the root
  - contents marked as untrusted
  - auto-approved only under a grant made in the terminal

## Phase 5. Cluster readiness (code and fixtures only)

- [x] P5.1 (99bf1d1) NaviGator key delivery to compute nodes: a 0600 key file read at step time, and
  `sbatch --export=NONE` plus explicit variables.
- [x] P5.2 (e152e97) The Remote bootstrap uses the prebuilt Linux Egin binary.
- [x] P5.3 (a82b7eb) `answer` directive, alongside pause and resume, recorded as a researcher event.
  Check whether it affects the grant fingerprint.
- [x] P5.4 (871e1d1) A status/answer command on the login node, usable over plain SSH or Open
  OnDemand.
- [x] P5.5 (66ccfe1) Cluster sandbox policy: `run_experiment` is off on the cluster unless an
  operator-configured Apptainer wrapper exists.
- [x] P5.7 (abd996b) Evolution worker isolation (found in P1.7 review): `_evolve` runs with
  `--state <store.root>` inside the operator wrapper, and model-generated programs run in
  the same wrapper, so they could write any Home record (proposals, autonomy grants,
  covered routes). Give the worker only the state it needs (its lease and results), or run
  candidate programs in the read-only Docker sandbox.
- [x] P5.8 (ef1220a, docs in 7a36567) A blocked queue row cannot be cleared or re-enqueued (`cancel` keeps it;
  `enqueue` refuses an existing row). Add a terminal `turn-queue clear` for terminal
  states, keeping the record in history.
- [B] P5.6 HiPerGator synthetic project (R36 checklist, `afterany` under kill and
  eviction, real Duo login). Blocked on:
  - the owner's explicit authorization for real cluster jobs
  - admin answers on QOS for an idle controller, a key file on `/blue`, and Apptainer
    isolation

## Phase 6. Deploy

- [x] P6.1 (#45, #46, #47, #48, #49) PRs to `main`, one per phase or smaller. CI green on Windows and Linux, and
  reviewer approval, before each merge.
- [x] P6.2 (see the next commit) Write `docs/R38.md`: short release notes with measured results only.
  Update the README for modes and setup.
- [x] P6.3 (tag v0.1.0a1-r38 on 3fb14e0; pins in this PR) Tag the release, build the wheel, publish the Egin binaries as release assets.
- [x] P6.4 (2026-12-27; backup ~/.amazonia-backup-20261227-085935) Upgrade the owner's local Home:
  - back up `~/.amazonia` first
  - run `amazonia install` and `amazonia setup`
  - check that old chats migrate or are archived
  - run a short NaviGator chat smoke test

## Done means

- Every box is `[x]`, or `[B]` with a named person and question.
- B5 results are reported honestly.
- `main` holds the release, and the local install is upgraded.
