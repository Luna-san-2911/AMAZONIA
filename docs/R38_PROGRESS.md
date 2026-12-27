# R38 progress log

Append-only. Each entry: task, what changed, evidence, metrics before/after, reviewer verdict, open items.

## P0.1 Branch and plan

- Branch `r38/reliability` created from `origin/main` 61a2ebf (merge of PR #44). Upstream unset so
  nothing pushes to `main` by accident; push with `-u origin r38/reliability`.
- Docker Engine 29.10.2 reachable (needed for B5).
- Plan committed as `docs/R38_PLAN.md`.
- No git identity is configured on this machine; commits use
  `git -c user.name="Pablo Luna-Rodriguez" -c user.email=<owner's GitHub email>` per command (no config change).

## P0.2 Baseline gates on unchanged main (61a2ebf + plan)

- `pytest -q` with the default temp dir: 464 errors, all `PermissionError` on
  `AppData\Local\Temp\pytest-of-lunar` (environment, not code).
- With `--basetemp` in the long scratchpad path: 564 passed, 57 skipped, 3 failed
  (`test_learning_assets.py`, git worktree "Filename too long"). With the short
  `--basetemp C:/Users/lunar/.r38pt` those 3 pass. Baseline: **567 passed, 57 skipped, 0 failed**.
- `architecture_check.py --check`: pass. `compileall`: pass. CI ruff selection: pass.
- Full `ruff check src tests scripts` (default rules): 127 findings on `main`; not used as a gate
  (plan rule 6 updated to CI's selection plus "no new findings in touched files").
- Native Egin tests were skipped (`AMAZONIA_EGIN_TEST_STATE` unset); they will run where noted.

## P0.3 Metrics script and clean baseline

- Added `scripts/r38_metrics.py` (read-only, stdlib, aggregates only) and
  `tests/test_r38_metrics.py` (10 tests; 9 failed before the script, the majority-model
  test passed on the first draft too).
- First draft counted pytest fixture checkpoints left in `~/AMAZONIA-bench` (1,157 of 1,335
  files, all 165 compactions). The review caught it; fixtures are now excluded by default and
  counted in `files.excluded`. The plan's evidence lines were corrected.
- Clean baseline saved as `docs/R38_BASELINE_METRICS.json` (aggregate numbers, tool and model
  names only). Nemotron 3 Super: 166 sessions, 401 calls, 255 tool results, 129 errors
  (50.6%), generic INVALID_ARGUMENTS 113 (44.3%), EDIT_TARGET_MISSING 14,
  OPERATION_BLOCKED 2; max 30 calls/session, median 1, p90 6; largest prompt 27,549 tokens;
  cached 0 of 1,283,654 prompt tokens; reasoning is 30.5% of context bytes and 81.5% of
  completion tokens; 0 compactions; 1 nudge marker (`egin_empty_nudge`).
  Most failing Nemotron tools: `read_public` 34, `prerequisite_findings` 21,
  `check_approved_tests`/`edit_code`/`list_code` 14 each, `run_solution` 13.
- Reviewer: CHANGES REQUIRED (1 high, 3 med) then APPROVE after fixes. Open lows: fixture
  rule is name-based (documented limits); `by_model` tie order; `/` model names bucket to
  `unknown`.

## P0.4 B5 runner and baseline launch

- Extended `scripts/benchmark_b3.py` (+ new `scripts/benchmark_b5_lib.py`, small changes to
  `benchmark_b2.py`/`benchmark_b2_pilot.py`, `tests/test_benchmark_b5.py`, `docs/B3.md`), commit
  `0c0f0a2`. Frozen source is read from git blobs and verified on reuse; arm identity is checked
  against the composed instructions; plans freeze limits, order, binary, scripts and inputs; every
  run writes an intent first, crashed runs are reconciled and replaced explicitly; an environment
  preflight (Docker image, route credential, MLE-bench revision) runs before the intent. Defaults
  reproduce B2-B4; `summarize b3-` reproduces the docs/B3.md table.
- Deviation: 60 steps instead of 80 (unchanged runtime caps a turn at 60 steps / 3600 s).
- Reviewer: four rounds. Last MED (the summary dropped valid submissions from early-stopped runs)
  fixed directly: `valid` is again the official grader count; `no_model_call` and `stopped_early`
  are reported separately; only unverified arm identity is excluded.
- Plan `b5-base` frozen at `799b3e7` (src identical to origin/main 61a2ebf): 5 tasks x 2 arms x 3
  samples = 30 runs, steps 60, executions 10, wall 3600 s, scripts commit clean.
- Launched 2026-12-24 17:35 as a detached sequential runner
  (`~/AMAZONIA-bench/run-b5.ps1 -Plan b5-base`, log `~/AMAZONIA-bench/b5-base.log`). It stops at
  the first failed run for reconciliation. Docker Desktop had stopped once and was restarted.
- Open: results pending. Owner should keep the PC awake (not authorized to change power settings).

## P1.1 Stage A replay and fault-injection corpus

- New package `tests/r38/` (errors, faults, context, actions, continuation, native) and an
  extended `mock_provider` in `tests/conftest.py` (int statuses, stalls, raw-string arguments,
  call lists; existing call ids unchanged).
- 50 `xfail(strict=True)` targets naming P1.2, P1.4a/b/c, P1.5, P1.6, P1.7; every one fails on its
  target assertion with `--runxfail` (not in setup). 24 plain guards hold today: third-party
  exception redaction (including Blocked stderr with host/path and a body TypeError with a
  secret), transport errors not retryable, NO_PROGRESS, the 64-call cap with parallel calls,
  reconcile-after-effect on real post-effect raise sites, binding pin of the Home tool specs
  (`fc5ab395...`) and instructions (`e0a6212c...`), slice and queue refusals, payload within budget,
  model cannot declare a covered route. 6 native guards (loopback mock only): 429 retry without
  duplicate dispatch, 5xx and stall leave safe checkpoints, truncated arguments recover,
  `<function=...>` markup never executes, effect intent recorded before an unsafe dispatch.
- Recorded-failure replays come from the Home checkpoints and bench worker shapes, host and path
  data stripped. One recorded case (`scope:"intent"`) was prompt-induced, not a Nemotron error,
  and is labelled so.
- Gates: full suite 620 passed, 63 skipped, 50 xfailed; architecture check, ruff clean.
- Reviewer: CHANGES REQUIRED twice (3 high, 7 med, then 2 med), then all addressed.
- Open: on pinned Egin, `<function=...>` markup in a reply ends the turn and shows raw markup to
  the user (candidate for P3.3/P3.4). Run concurrent pytest sessions with separate `--basetemp`
  folders (they wipe each other's).
- Incident: a T3 server restart left `tests/conftest.py` full of null bytes; restored from HEAD.

## P1.2 Structured tool errors

- New `src/amazonia/tool_arguments.py` (schema-driven argument checks; `_valid` moved unchanged)
  and helpers in `tool_errors.py` (`closest`, `hint`, `ArgumentError`, `require_id`; still a leaf).
  Curated `ToolError`s at the harness raise sites in `core_tools.py`, `home.py` (`UNKNOWN_HOST`),
  `actions.py` (`UNKNOWN_PROPOSAL`) and `action_contracts.py` (unknown action lists actions, SSH
  hint only for ssh/connect). `key` is accepted as `campaign` for campaign-like scopes.
- Payload: `code`, `message`, `retryable`, `suggested_tools`, plus `field`, `allowed` (shown list
  capped at 64), `did_you_mean` (always a member of `allowed`), `expected`, `parameters`.
  Identifiers (hosts, focus projects) use strict suggestions only (exact case-insensitive or
  difflib >= 0.9) so the model is never pointed at a different real target.
- Bridge: every admitted call counts toward the 64-call cap; schema-invalid calls are recorded
  (NO_PROGRESS works on them) but never dispatched; unknown tools get `TOOL_NOT_AUTHORIZED` with
  the tool list; continuation slices get `TERMINAL_REQUIRED` before any argument check; budget
  exhaustion is `CALL_BUDGET_EXHAUSTED` (not retryable). Third-party exception text is still
  redacted exactly as before.
- Binding: unchanged (pin test `fc5ab395...` / `e0a6212c...` passes; spec code untouched).
- Metrics: all 31 P1.2 targets pass (markers removed); the generic message no longer appears for
  any recorded failing call shape in the corpus. The real-session rate will be measured from the
  B5-after-phase-1 run (P2.1), not claimed here.
- Behaviour change: an invalid last call leaves the turn phase `blocked` (pinned by a test).
- Gates: 689 passed, 63 skipped, 19 xfailed; architecture, CI ruff, compileall clean.
- Reviewer: CHANGES REQUIRED (2 med: identifier suggestions could name another real target;
  slice refusal came after argument checks) then APPROVE.
- Open (still generic for the model): `propose` parameter checks in `actions.py`; about 35
  contract checks in `models.py` (campaign steps/resources); `review_science` bounds and
  `research.py` dossier checks; `context_window.recall` Blocked messages and "Conversation is not
  registered"; `environment_planning.plan_toolsets` (10); `software_contracts.normalize` (8);
  the `compare:` query format. Schema-side improvements (action names, conditional fields) are
  binding-breaking and belong to P3.2.

## P1.8 Split chat.py and egin_runtime.py

- Pure refactor along existing responsibilities. `chat.py` 399 -> 147 lines plus
  `chat_commands.py` (slash commands), `chat_display.py` (banner, rendering, proposals),
  `chat_approvals.py` (approve/reject/details flow), `chat_steering.py` (Hub steering).
  `egin_runtime.py` 399 -> 238 plus `egin_step.py` (step loop, parse, usage deltas,
  `DispatchMarker` effect-intent marker, retry-once) and `egin_checkpoint.py` (recover, resume
  budget, start turn, prepare task).
- Binding identity, digest order and `_upgrade_home_prompt` byte-identical (pin test passes).
  Patch points kept: `egin_runtime._turn_guidance`, `egin_runtime.AGENT` (minimal arm),
  `chat._home_guidance`. Only re-exports with importers kept (`_usage_deltas`, `_command`).
- Gates: 689 passed, 63 skipped, 19 xfailed (unchanged); native 33 passed; architecture, CI ruff,
  compileall clean. Largest new functions: `_command` 84 lines, `run_steps` 60; `turn` 140 -> 48.
- Reviewer: APPROVE, no high/med. Lows fixed: unused re-exports removed, misleading comment,
  stale plan line references. Open (low): `run_steps` reaches into `owner._steer`/`owner._reply`
  and takes 11 keyword arguments; revisit if P1.3/P1.4 grow it. `bootstrap_package.py` and
  `scripts/check_distribution.py` required-file lists do not name the two new egin modules
  (wheel still ships them; check compares every file).

## P0.4 B5 baseline relaunched as b5-base2

- `b5-base` stopped after 25 of 30 runs: `b5-base-full-leaf-s3` produced a submission that
  mlebench graded invalid ("rows should sum to one"); `grade_csv` returns `score=None` and the
  pilot crashed on `float(None)`. Retrying only that run would bias the baseline toward valid
  samples, and the plan freezes the script digests, so the fix (bfe30db) cannot join it.
- Fix: `official_report` in `benchmark_b2.py` (used by both runners) records an invalid
  submission as `score=None, valid_submission=False`. Tests: invalid report kept; pilot no longer
  calls `float(official.score)`.
- Second finding: every group showed `mixed: first_message`. Egin's system prompt embeds the
  per-step temp workspace (`amazonia-egin-<random>\workspace`), so the digest differed per run.
  The digest now normalizes that name. The digest only differed between runs (each run gets its own temp
  workspace). Correction (from P1.3's native test): Egin writes its system prompt once, on the
  first turn, and keeps it, so the prefix does not change per step; the zero cached tokens in the
  baseline are not explained by this. P1.3 records a per-step prefix-digest flag to confirm.
- `b5-base2` frozen at 799b3e7 with the same limits, tasks and samples (scripts at bfe30db);
  launched 2026-12-24 via `run-b5.ps1 -Plan b5-base2`. The partial `b5-base` stays on disk as a
  pilot and is not mixed into comparisons. Partial b5-base (25 runs, valid/runs full vs minimal):
  spaceship 1/3 vs 3/3, spooky 2/3 vs 3/3, leaf 2/3 vs 1/2, pizza 0/2 vs 0/2, nomad 1/2 vs 1/2.

## P1.3 Per-step log and `amazonia trace` (57af37f)

- New `step_log.py` (record per completed, stopped or failed native step, store namespace
  `egin_step_log`, newest 2000 kept, written after each checkpoint put, never fails the turn) and
  `trace.py` (`amazonia trace <session> [--json] [--last N]`, read-only). `prepare_step(observe=)`
  reports compaction sizes without changing its output; `run_steps` gained a `log`.
- Fields: wall time, Egin `Stats` deltas (prompt, cached, completion, reasoning; `n/a` when Egin
  did not report), Egin model-call ms, tool names (closed set: Egin built-ins plus this session's
  capabilities), error codes (closed set `tool_errors.CODES`, else other/opaque/unparsed),
  AMAZONIA compaction and Egin elision/summary/timeout/stall events, final HTTP status of a call
  Egin gave up on, dispatch counts on stopped steps, system-message digest flag.
- Honest limits: Egin retries 429/5xx inside a call for 600 s and emits no retry event, so
  in-step retries are not countable; counts are `n/a` unless a final status was seen, and an
  outage longer than a step deadline below 600 s ends as `process_timeout`. Older sessions are
  reconstructed from the checkpoint (per-call model and tool times, no step wall times).
- Correction recorded: Egin keeps the first turn's system message, so the prefix is stable
  across steps (native test); the baseline's zero cached tokens need another explanation.
- Binding unchanged (pin test passes); checkpoint contents unchanged.
- Gates: 715 passed, 65 skipped, 19 xfailed; native 125 passed, 19 xfailed; architecture, CI
  ruff, ruff on touched files, compileall clean.
- Reviews: round 1 CHANGES REQUIRED (4 med: secrets via free-form codes/tool names; 429/5xx shown
  as 0; false "no timings"; unlogged failure paths); round 2 CHANGES REQUIRED (1 med: completions
  AMAZONIA rejects unlogged); all fixed and verified by the lead. Open (low): log file rewritten
  each step (~1.8 MB at cap); `trace` reads without a lock (Windows replace race, same as other
  read commands); in-flight steps recovered by `recover_local_step` are not logged.

## P0.4 B5 baseline result (b5-base2, frozen 799b3e7)

5 competitions x {full, minimal} x 3 samples, 60 steps, 10 executions, 3600 s; 30/30 runs
finished, all identity flags ok, no mixed inputs. Valid submissions / runs, paired by task:

| competition | full | minimal | above median full / minimal |
|---|---|---|---|
| spaceship-titanic | 1/3 | 3/3 | 1 / 2 |
| spooky-author-identification | 3/3 | 2/3 | 0 / 0 |
| leaf-classification | 2/3 | 2/3 | 0 / 0 |
| random-acts-of-pizza | 0/3 | 0/3 | 0 / 0 |
| nomad2018 | 2/3 | 3/3 | 1 / 1 |
| total | 8/15 | 10/15 | 2 / 3 |

- The full harness does not beat the minimal arm on this baseline: 8/15 vs 10/15 valid, 2 vs 3
  above median. With 3 samples per cell the difference is within noise; it matches B4's
  direction (minimal 4/5 vs 3/5).
- Failure shapes: 14 of 30 runs ended with the 60-step budget spent (`running`); 7 ended `done`
  without a valid submission (full 5: pizza x3, spaceship s1, leaf s1; minimal 2), i.e. the model
  declared completion without a gradeable artifact. pizza produced no valid submission in either
  arm (6/6), so it measures the harness only through that failure.
- `b5-base2-full-pizza-s1` took about 2 h 50 min of runner wall time, though the run itself
  recorded 64 s of model wall time. The gap was outside the measured run (probably the host was
  asleep or Docker stalled), so its result is unaffected.
- Targets for P2.1 (after phase 1): fewer `done` without a submission, and fewer budget-exhausted
  runs, at no loss of valid/above-median counts. Command:
  `freeze b5-after --like b5-base2 --commit <phase-1 sha>`.

## P1.4 Context: strip old reasoning, progressive compaction, clean anchors (2b1ebce)

- `prepare_step` removes `reasoning_content` from assistant rows before the last real user
  request (role user without `egin_*`/`for_calls`, Egin's own `from_person`), never in the
  current chain or while Hub steering is pending. Reasoning-only replies there are dropped with
  their empty-reply nudge. Stripping is permanent in `state["messages"]`; the text stays in
  Egin's `assistant` events and archives store the stripped rows. Within a turn the prefix is
  byte-stable between compactions.
- Compaction (still at 88%) keeps the current request verbatim and the latest exchange whole,
  keeps Egin notes with the reply they answer (no user->user adjacency introduced), drops the
  oldest whole exchanges down to 50% and fills observations to 60%. An oversized latest
  exchange is excerpted, then its guidance suffix removed, then cut to equal shares; otherwise
  Blocked ("start a new chat session"), state unchanged. The old whole-tail drop is gone.
- Anchors: Egin notes (marked rows, retained archives, opening sentences of the pinned
  templates), tool images and their old JSON shape never become user requests.
- Migration: three fixtures generated by the previous code (8ade646): tail starting at a
  nudge, two compactions in one turn, and the old oversized fallback. All keep the latest
  exchange and the real request.
- Split: `context_window.py` 111 lines + new `context_compaction.py` 313.
- Metrics (offline, read-only copies of real checkpoints): Nemotron c026 41,411 -> 38,215 bytes
  on resume (-7.7%), -9.1% on a new request; glm sessions -25% to -59% (largest 43,261 bytes of
  reasoning). Nothing compacts at the recorded 81,887-byte budget.
- Gates: 745 passed, 66 skipped, 4 xfailed (from 19: all P1.4 targets pass); native 156
  passed; architecture, CI ruff, compileall clean. Binding unchanged.
- Reviews: round 1 CHANGES REQUIRED (high: previous-release checkpoint lost its chain and Egin
  returned the capsule as the answer; med: adjacent user rows in 138/200 simulated payloads;
  med: oversized exchange left the session stuck). Round 2 CHANGES REQUIRED (med: stale note
  anchors in other old shapes). All fixed; gates verified by the lead.
- Open: no in-place command to abandon a turn blocked by context size (P4.3/P3.5);
  `anthropic_content` thinking blocks are not stripped; the 50%/60% targets are for P2.2 to tune;
  a future Egin note template must be added to the openings list.

## P1.5 Precondition failures end as failed (51606e5)

- New `PreconditionFailed(Blocked)` (`storage.py`), effect ledger (`effects.py`, ContextVar) and
  read-only checks (`action_preflight.py`). `dispatch_action` opens one checks region before
  any handler. A proposal ends `failed` ("failed before any effect: ...", next step: correct
  it and propose a new action) only when that exact exception escapes the first region of a
  fresh `execute()` with no effect marked. Every later raise, any marked effect (Store writes,
  `process.run`, `Remote.request`) and any resume still reconcile. `failed` is terminal:
  execute, reject, resume_code, resume_investigation and cancel refuse it.
- Audit: about 25 action families moved local read-only refusals into preflight (unknown host,
  unregistered project, fingerprint/contract mismatches, missing files, invalid policies, the
  Egin binary and model selection for code_task). Remote checks, the Docker probe, coding
  budget, reasoning slot and `run_worker` parameter errors stay in the effect phase. Shared
  predicates (`campaign_conflict`, `authorization_conflict`, `approved_method`,
  `check_selection`, `check_test_request`, `browser_runtime`, `configured_model`, ...) keep
  both phases aligned; effect-phase text and lock scope unchanged.
- `tests/r38/test_r38_preflight_readonly.py` runs every check on a passing and a failing
  parameter set under an audit hook (write-mode open, mkdir/rename/replace/remove, Popen,
  socket, sqlite, urllib). Corrupt JSON or text in a record reconciles (lead fix).
- Binding, schemas, fingerprints, prompts and `REPORTING_GUIDANCE` unchanged (pin test passes).
- Gates: 878 passed, 66 skipped, 3 xfailed; native 254 passed; architecture, CI ruff,
  compileall clean.
- Reviews: round 1 CHANGES REQUIRED (med: read-only property not enforced); round 2 APPROVE
  (lows; the lead fixed corrupt-record handling and three overstated docstrings).
- Open (low): audit-hook list lacks utime/putenv/exec/spawn/flock/winreg and thread starts;
  some check branches are not exercised under the hook (method passing, explicit model,
  submit with depends_on/qc_plan, browser with worktree, record_method validation proposal);
  `Remote._ssh` session commands are not marked; Egin binary hashed twice per code_task.
- Phase 3 (binding-breaking): add `failed` to `REPORTING_GUIDANCE` in `task_runtime.py`.

## P1.6 Readable outputs (15bf1f3)

- New `readable_outputs.py`. A `@presented` decorator on inspect_status, action_history,
  read_context, software_context and review_science shows `*_at`, next/last_review, expires and
  deadline epochs (>= 2000-01-01) as ISO UTC plus a sibling `*_age` ("2h ago"), with a
  top-level `as_of`. Stored records, fingerprints and the telemetry chain are unchanged.
- Activity defaults to a bounded summary: counts by kind and status, subjects, totals only for
  real counters (calls, tokens, wall seconds), latest/max for snapshots (context_*, *_pct,
  running totals), the newest 10 rows, and an explicit truncation note.
  `inspect_status(scope="activity", key="raw")` returns the old full records; any other key is
  an INVALID_ARGUMENTS error (no recorded call passed one).
- Size (real metric set): 30 events 2,889 bytes by default vs 16,429 raw; 3 events 813 vs
  1,860.
- Binding: specs, descriptions, signatures and replay-safe flags identical to HEAD
  (reviewer diffed the generated specs; pin test passes).
- Gates: 922 passed + 1 loopback-socket flake in tests/test_hub.py (passed 3/3 on rerun), 66
  skipped, 2 xfailed; native 299 passed; architecture, CI ruff, compileall clean.
- Review: CHANGES REQUIRED (med: snapshot metrics were summed, e.g. 30,000,000 context-limit
  tokens); fixed with an explicit counter allow-list and a test on the real turn_metrics key
  set; the lead moved `attempts` (a running count) to latest/max.
- Open: `read_context brief` still embeds an epoch in text rendered by project_memory (also
  stored in the vault); `key='raw'` is discoverable only from the summary text until the
  descriptions can change (phase 3).

## P1.7 Continuation slices and covered routes (8cd02d6)

- Slices: the allow-list is every Home capability marked `replay_safe_read` (action_history,
  action_schema, skill_library, software_context); others get TERMINAL_REQUIRED. Slices run on
  `turn_continuation.slice_view(home)`: a copy whose `remote_factory` refuses and whose SSH
  sessions are empty, so no slice contacts a Remote.
- `amazonia covered-route show|declare|revoke` (new `covered_routes.py`): terminal-only, the
  confirmation names route, endpoint host, caps and that spending is limited only by step and
  hour counts; a non-TTY needs `--yes`. Stored in a dedicated table keyed by selection hash
  with endpoint host only (BYOK paths redacted); `show` prints a short id that `revoke`
  accepts, `revoke --all`, exit 1 when nothing was revoked.
- Queue: enqueue accepts a free route (ollama-local on loopback, not a `:cloud`/`-cloud`
  tag) or a covered route within its caps; each tick re-checks the exact declaration digest,
  endpoint host and caps and blocks with `route_no_longer_covered`. Rows from the previous
  release keep working for free routes; cloud-tag rows now block.
- Model isolation: no capability, action or proposal imports or writes the declaration; an
  audit test checks the import closure, fixed table names and literals.
- Binding: unchanged (pin test; reviewer compared generated settings for ollama-local,
  ollama-cloud, openai, anthropic and four BYOK routes incl. NaviGator: byte-identical).
- Gates: 966 passed, 66 skipped, 0 xfailed (all R38 Stage A targets pass); native 342
  passed; architecture, CI ruff, compileall clean.
- Review: CHANGES REQUIRED (med: BYOK declarations could not be revoked from `show`'s label
  and a failed revoke exited 0; med: Ollama cloud-offload tags counted as free). Fixed, with
  the lows (re-declare blocks queued rows, slice view guards internal Remote calls, wording).
- Open: caps are per queued session (no total, no expiry); cloud tags detected by name only;
  pre-existing: the evolution worker can write Home state (new P5.7); a blocked queue row
  cannot be cleared (new P5.8).

## Phase 1 complete

All Stage A targets pass (50 strict xfails at 9fcc0c8 -> 0). Phase 1 source commit: 8cd02d6.

## P2.1 launched; phase 4 work starts in parallel

- `b5-after` frozen with `--like b5-base2` at 8cd02d6 (phase-1 source; same limits, tasks,
  samples, binary and scripts digests) and launched with `run-b5.ps1 -Plan b5-after`.
  A first attempt with a short SHA was refused by `freeze` and wrote no intents.
- Decision (conservative, noted per loop rule 8): while the benchmark runs on frozen source,
  binding-safe phase 4 tasks proceed; P2.2 and phase 3 wait for P2.1. P4.6 adds a `propose`
  action, which changes the action list the model sees, so it ships with the phase 3
  binding-breaking release.

## P4.1 Chat banner (7af81fb)

- New `chat_banner.py` (320 lines) and `/status`. Rows: Model (friendly route; "free, runs on
  this computer" only for loopback non-cloud Ollama; "provider route (host)" otherwise; BYOK
  host only), Mode (supervised or workspace-autonomy limits per approved coding task, the
  command to change it, "model calls on a paid route still cost"), Sandbox (recorded image,
  Docker on PATH, engine not probed), Context (estimated % of input budget, compaction point,
  token limit), Turn (the command that recover/resume would accept, or reconciliation, or
  "start a new chat"), Approvals (pending and needs-reconciliation for this session), Cluster
  (active owners from the store with record age; uncertain dispatches shown separately).
- Store reads only, no Remote/network/subprocess, rows at most 100 characters, a failing source
  prints "unavailable (<type>)". Bidi overrides are stripped from terminal text.
  `providers.NAVIGATOR_URL` is the single definition; the prompt route string is unchanged.
- Gates: 994 passed, 66 skipped; native 378 passed; architecture, CI ruff, compileall clean.
- Review: CHANGES REQUIRED (med: resume hint shown where recovery refuses; dead-end hint for
  waiting/cancelled turns; uncertain dispatches counted as active owners; autonomy called
  "free" on paid routes). Fixed with the lows; gates verified by the lead.
- Open: banner is 8-10 rows; owner age uses local file mtimes.

## P4.2 Setup steps and /mode (8d971dc)

- Guided setup is [1/9]..[9/9]: model, Obsidian, GitHub, Entire, offline sandbox (mentions the
  one-time image download; never starts Docker), autonomy (plain explanation; grants only when
  the word `autonomy` is typed), HPC Remote (key-only `amazonia ssh`; Duo/password clusters
  stated as unsupported; status from profile/host records), context (read-only budget and
  compaction explanation), verification, then the summary table and next command last.
- `/mode`, `/mode autonomy`, `/mode supervised` in chat: refuses on a non-TTY, same
  `set_workspace` record as the CLI; Hub text, steering and model replies never reach it
  (tests); an AST guard limits who can write the autonomy record.
- Shared row formatting moved to `banner_text.py`.
- Gates: 1048 passed, 66 skipped; native 432 passed; architecture, CI ruff, compileall clean.
- Review: CHANGES REQUIRED (med: no TTY check on /mode autonomy; misleading Duo text;
  claim that paid model calls need approval). Fixed with the lows; gates verified by the lead.
- Open: `amazonia autonomy grant` itself still grants without a prompt (kept for scripts).

## P2.1 B5 after phase 1 (b5-after, frozen 8cd02d6) vs baseline (b5-base2, 799b3e7)

30/30 runs, all identity flags ok, same limits, tasks, samples, binary and scripts. Rates with
95% Wilson intervals; paired tests are exact McNemar on the 15 (competition, sample) pairs.

| measure | full base | full after | minimal base | minimal after |
|---|---|---|---|---|
| valid submission | 8/15 [0.30,0.75] | 9/15 [0.36,0.80] | 10/15 [0.42,0.85] | 5/15 [0.15,0.58] |
| valid and not trivial | 7/15 [0.25,0.70] | 6/15 [0.20,0.64] | 7/15 [0.25,0.70] | 3/15 [0.07,0.45] |
| above median | 2/15 | 2/15 | 3/15 | 1/15 |
| 60-step budget exhausted | 6/15 | 4/15 | 11/15 | 8/15 |
| `done` without a valid submission | 5/15 | 4/15 | 3/15 | 4/15 |

- Full arm, base -> after: valid +3/-2 (p=1.00); non-trivial +1/-2 (p=1.00). No measurable
  change. Minimal arm (same phase-1 code, minimal instructions) fell 10 -> 5 valid (+1/-6,
  p=0.12): not significant, and a reminder of how large sample-to-sample variance is here
  (spaceship minimal went 3/3 -> 0/3).
- Full vs minimal after phase 1: 9 vs 5 valid (+5/-1, p=0.22), 6 vs 3 non-trivial (p=0.38).
  At baseline minimal led 10 vs 8. Neither difference is significant; the honest summary is
  that with 15 pairs per arm this benchmark cannot distinguish the arms or the releases.
- "Trivial" valid submissions: leaf log-loss 4.5951 = ln 99 (uniform over 99 classes),
  spooky 1.0986 = ln 3 (uniform), spaceship 0.50345 (constant class). The grader counts
  them valid; they are excluded from the second row. Phase 1 did not change how often the
  model submits a placeholder.
- Budget exhaustion fell in both arms (full 6 -> 4, minimal 11 -> 8); `done` without a valid
  submission stayed at 4-5 in the full arm. Phase 1 targeted errors, context and recovery,
  not task strategy, so this is consistent with expectations rather than a win.
- Per-step traces now exist for every b5-after run (P1.3 step log); P2.2 uses them.
- Decision for phase 3: there is no benchmark win to protect, so P3.6's bar is "no
  regression beyond these intervals" plus the trace metrics in P2.2, and the benchmark needs
  more samples (or more tasks) to detect effects of the size phase 3 can plausibly have.

## P2.2 Trace analysis: settings for phase 3

Data: 30 b5-after runs (1,444 logged steps) and 30 b5-base2 runs (reconstructed). Every
run used NaviGator nemotron-3-super-120b-a12b with the 32,768-token limit and an 84,246-byte
input budget.

- Dominant failure (not context): tools that take no parameters. Nemotron calls
  `run_solution` with `{"filename": ""}`, `{"content": ""}`, `{"foo": "bar"}` and similar;
  only 10 of 1,789 calls were accepted (6 after phase 1, 4 before). 24 of 30 after runs never
  ran their own solution; most valid submissions came from the evaluator running the untested
  file. The phase-1 message ("takes no parameters; call it with an empty object") and
  NO_PROGRESS did not change this (median rejected calls per run 34 -> 28). Error rate per
  tool result stayed 0.80. New task P2.3.
- `done` without a valid submission (8 per release): all stopped at 28-53 of 60 steps, none
  had run its solution successfully, none claimed a submission; final replies blame the tool
  interface. Budget-exhausted runs: mostly `run_solution` rejection loops in the last 10
  calls (8 of 12 after); none waiting on executions or editing in loops.
- Context at 32k: 20 of 30 after runs compacted (steps 32-58), at only 7.8k-28k real prompt
  tokens, because the trigger is byte-based (text about 4 bytes per token) while numeric
  CSV runs at about 1.8 bytes per token: 11 leaf runs exceeded 32,768 real tokens before any
  shrinking. No evidence compaction hurt (repeated reads 15 -> 16, rejected calls 126 -> 77
  around compactions). 128k would have removed every compaction and elision; 64k all but one.
- Latency: model time is 92-93% of wall time, 1.2 s per call at p50, barely dependent on
  prompt size. Cached tokens are 0 in all 60 runs although the system message never changed.
  Three runaway outputs (63k-243k completion tokens, up to 497 s) took 27% of model time;
  `max_tokens` is not set. No HTTP failures, stalls or measurable model-list lookup time.

Decisions for phase 3:
- P3.1: NaviGator Nemotron context 128k if `/v1/models` reports max_model_len >= 131,072;
  raise Egin's `context_focus` with it; calibrate the byte budget at <= 2 bytes per token (or
  on reported prompt_tokens) so numeric data cannot overflow.
- check_in / take-stock note: keep off. At 20 calls it would land inside a rejection loop in
  25 of 29 runs and its "give your final answer now" branch would add early stops. Revisit
  after P2.3 as a separate arm.
- P3.3: put "call no-argument tools with {}" in the Nemotron profile once.
- P3.4: set `max_tokens` for the route (8,192 would not have cut any of 2,941 normal calls);
  the model-list skip is for correctness, not speed; the connect timeout has little evidence.
- Benchmark: the B5 tools (`read_public`, `write_solution`, `run_solution`) live in the
  benchmark scripts; changing them breaks comparability with P2.1, so only harness-level
  fixes (P2.3) are measured, under a fresh plan.

## P4.3 One `/resume` (c2cbd5b)

What changed:
- `chat_resume.py` (319 lines): `/resume` surveys local records for this chat, in order:
  an unfinished SSH check, the model turn, approved coding tasks at a safe checkpoint, then
  unsettled investigations. It also lists what needs attention and is never retried here: an
  uncertain, stopped or blocked turn, and any proposal still `executing` or
  `needs_reconciliation`. `/resume <id>` dispatches directly; `/resume-turn`,
  `/resume-code` and `/resume-investigation` remain as aliases.
- `resume_rules.py` (90 lines): the acceptance predicates moved out of `actions.py`,
  `verification.py`, `egin_checkpoint.py` and `chat_banner.py`. The functions that resume call
  them.
- Safety:
  - A lone SSH check or turn runs at once, also without a terminal, as at HEAD; neither has
    a recorded effect to repeat, and `test_ssh_onboarding.py` relies on it.
  - A coding task or investigation needs `/resume <id>` or a y/N confirmation in a terminal
    naming the ID. With several candidates and no terminal, nothing runs.
  - Every displayed field goes through `clean()`.
- `tests/test_upgrade.py`: the PR 33 legacy in-flight checkpoint is checked through `/resume`
  (listed, not run, provider request count unchanged), then through `/resume-turn`.

Evidence:
- `tests/r38/test_r38_resume.py`: 54 tests. Of the 52 in the first fix round, 49 failed on
  HEAD source. The 3 that passed are guards: the aliases and the literal truth tables of
  `resume_code` (24 rows) and `resume_investigation` (20 rows), which hold at HEAD and now.
- A reviewer fuzzed the refactored predicates against HEAD: 72,701 cases, 0 differences.
- Gates:
  - full suite: 1101 passed, 66 skipped, plus the known `test_learning` "0s/1s ago" timing
    flake, which fails 3 in 12 on HEAD too and passed 3/3 on rerun;
  - native: 486 passed;
  - architecture check and the CI ruff gate: clean;
  - ruff on touched files: no new findings.
- `test_upgrade.py` could not run locally (it builds PR 33 wheels, which needs network). The
  implementer simulated it with the real `chat()` and the installed Egin; CI's Linux
  integration job is the real check.

Reviews:
- Round 1:
  - HIGH: `test_upgrade.py` would fail in CI.
  - MEDIUM: an executing code task was hidden.
  - MEDIUM: a bare `/resume` ran a `needs_reconciliation` proposal.
  - 5 LOW.
  - All fixed.
- Round 2, fresh reviewer: no HIGH.
  - MEDIUM: a bare `/resume` still runs a lone SSH check or turn without a TTY. Decision: keep
    HEAD's behaviour (the conservative option for compatibility, since no step that may have
    acted is retried) and document the exception in ARCHITECTURE.
  - LOWs fixed by the lead:
    - narrowed the `resume_rules` docstring;
    - a blocked turn now gets a `/work` row;
    - the sort no longer crashes on mixed timestamp types;
    - the ARCHITECTURE warning now applies only to executing or needs-reconciliation
      proposals;
    - 2 tests added.

Open:
- `test_offered_*_are_exactly_those_resume_*_accepts` partly checks the code against itself
  (the literal tables are the independent check).
- A blank answer at a prompt resumes nothing.

## P2.3 Tools without parameters ignore stray arguments (7f60a80)

What changed:
- `tool_arguments.ignored_arguments`: a tool whose schema has no properties now accepts any
  of these and runs with `{}`:
  - an arguments object with any keys;
  - JSON null;
  - a blank string.

  Other non-objects (`"abc"`, a JSON-encoded string, a list, a number) are still rejected
  with the existing message. Tools with parameters are unchanged.
- `egin_bridge.invoke`: the arguments become `{}` after the call-budget and
  TERMINAL_REQUIRED checks and before NO_PROGRESS. Loop detection, `observe_tool`,
  `before_unsafe`, receipts and progress events therefore see the empty call.
- The model is told what happened: a dict result gets a fixed `arguments_ignored` note
  (never a value), added after the receipt digests the tool's own result.
- No-parameter tools get a different NO_PROGRESS text: "...before calling it again" instead
  of "change the arguments".
- The step log (`ignored_arguments`: key count and at most eight identifier-like key names)
  and `amazonia trace` (count per step, plus a total) record the ignored calls. Only calls
  that actually ran are recorded.
- Unchanged:
  - tool schemas;
  - approval fingerprints;
  - the binding inputs (the pin test passes unmodified);
  - revision checks.

  Old receipts for no-parameter tools were already `digest({})`, because stray-argument
  calls were rejected before a receipt was made.

Audit:
- None of the eight Home capabilities has zero parameters.
- Bridge tools that do:
  - `review_evidence`;
  - `read_dossier_evidence`;
  - `prerequisite_findings`;
  - `evaluation_reference`;
  - `inspect_project`;
  - `render_evidence`;
  - `list_code`;
  - `check_approved_tests` (has effects: it uses up the diagnostic test round, the same as a
    call with `{}`);
  - the benchmark `run_solution` (also has effects).

  The visual review's single-callback bridge has no step log, so its ignored arguments are
  not recorded (documented).

Evidence:
- `tests/r38/test_r38_noarg_tools.py` has 36 tests. On the old code 24 of the first 29
  failed; the 5 that passed are guards.
- It includes a native end-to-end test: the installed Egin sends `{"filename": ""}` and an
  object with a secret. The tool runs, the note appears, and the secret is not recorded.
- Three P1.2 replay-error cases that required rejection on no-parameter tools were turned
  into "runs and is recorded" cases.
- Gates:
  - full suite 1138 passed, 67 skipped;
  - native 523 passed;
  - architecture check clean;
  - CI ruff gate clean;
  - full ruff on touched files clean.

Reviews:
- Round 1: no HIGH.
- MEDIUM, fixed:
  - the model was not told its arguments were ignored (risky for `check_approved_tests`);
  - the audit was incomplete.
- LOW, fixed:
  - a call cancelled in `before_unsafe` was counted as ignored;
  - the NO_PROGRESS advice could not be followed for these tools;
  - three ordering tests were added (call budget, continuation slice, `before_unsafe`);
  - the docs overstated the recording.
- The lead checked the round-2 diff and gates.

Open:
- Stringified JSON arguments (`"{}"`) are still rejected. Whether any of the 1,779 B5
  rejections were strings shows in `b5-after2`.
- Short secret-like key names fit the identifier pattern and can be stored in the step log.
  This follows the P1.2 precedent; the trace shows counts only.
- The B5 effect is not measured yet: `b5-after2`.

## b5-after2 launched (P2.3 measurement)

- `b5-after2` was frozen with `--like b5-base2` at 7f60a80, the P2.3 source. It has the same
  limits, tasks, samples and binary, and the same benchmark script digests. Docker Desktop was
  started first (engine 29.10.2). The plan was launched detached with
  `run-b5.ps1 -Plan b5-after2`.
- The first run was full, spaceship, sample 1: a valid submission, above the median, with a
  bronze medal, in 12 model calls. This is one run, not evidence of an improvement.
- Decision (conservative, loop rule 8): the benchmark extracts its source from the frozen
  commit, so phase 3 work may proceed in the working tree while it runs. The phase 3 release
  and P3.6 wait for the b5-after2 result.

## P3.1 note: what NaviGator's /v1/models reports (one authorized GET, 2026-12-25)

`GET https://api.navigator.ai.ufl.edu/v1/models` returns one row:
`{"id": "nemotron-3-super-120b-a12b", "object": "model", "created": 1677610602, "owned_by": "openai", "mode": "completion", "max_input_tokens": 262144, "max_output_tokens": 262144}`.

- There is no `max_model_len`. This is a LiteLLM-style gateway, so P3.1 reads
  `max_input_tokens` (and `max_model_len` where a vLLM server reports it).
- 262,144 is less than the 1M the owner quoted. AMAZONIA's ceiling for the route stays
  131,072 as planned.
- The P3.1 reviewer flagged this assumption before the call.

## P2.3 measured: b5-after2 (frozen 7f60a80) vs b5-after (8cd02d6) vs b5-base2 (799b3e7)

All 30 runs completed with no failures. Limits, tasks, samples, binary and benchmark tool
scripts were the same as the two earlier plans. Rates are shown with 95% Wilson intervals.
Paired tests are exact McNemar tests on the 15 (competition, sample) pairs. The analysis
script is in the session scratchpad (`p23/compare.py`) and is read-only.

| measure | full base2 | full after | full after2 | minimal base2 | minimal after | minimal after2 |
|---|---|---|---|---|---|---|
| valid submission | 8/15 [0.30,0.75] | 9/15 [0.36,0.80] | 7/15 [0.25,0.70] | 10/15 [0.42,0.85] | 5/15 [0.15,0.58] | 12/15 [0.55,0.93] |
| valid and not trivial | 7/15 [0.25,0.70] | 6/15 [0.20,0.64] | 7/15 [0.25,0.70] | 7/15 [0.25,0.70] | 3/15 [0.07,0.45] | 12/15 [0.55,0.93] |
| above median | 2/15 [0.04,0.38] | 2/15 [0.04,0.38] | 2/15 [0.04,0.38] | 3/15 [0.07,0.45] | 1/15 [0.01,0.30] | 6/15 [0.20,0.64] |
| 60-step budget exhausted | 6/15 | 4/15 | 0/15 | 11/15 | 8/15 | 1/15 |
| done without valid | 5/15 | 4/15 | 8/15 | 3/15 | 4/15 | 2/15 |
| run_solution accepted/calls | 2/424 | 3/406 | 67/85 | 2/506 | 3/453 | 72/100 |
| runs that ran own solution | 2/15 | 3/15 | 15/15 | 2/15 | 3/15 | 15/15 |
| median model calls | 44 | 46 | 14 | 60 | 60 | 20 |
| median wall s | 72 | 82 | 37 | 84 | 86 | 51 |

Mechanism: P2.3 worked as intended.
- `run_solution` calls accepted: about 1% before (2-3 of 400-500), 72-75% after.
- Every run executed its own solution at least once (before: 2-3 of 15).
- Budget exhaustion fell from 4-11 runs to 0-1.
- Median model calls fell from 44-60 to 14-20.
- Median wall time fell from 72-86 s to 37-51 s.

Outcomes:
- Minimal arm:
  - non-trivial valid submissions: 3 -> 12 against b5-after (+9/-0, p=0.004), and 7 -> 12
    against the baseline (+5/-0, p=0.06);
  - above the median: 1 -> 6 (p=0.06).
- Full arm: no change.
  - valid: 9 -> 7 (+2/-4, p=0.69);
  - non-trivial: 6 -> 7 (p=1.0);
  - above the median: 2 -> 2.
- Full against minimal in b5-after2: minimal leads, 12 against 7 non-trivial (+1/-6,
  p=0.125). That is not significant, but it points the wrong way for the full harness, and
  it is reported as such.

Why the full arm did not improve:
- 7 of its 15 runs (minimal: 3) had a run with exit 0 that wrote a submission. The model then
  rewrote `solution.py` to "improve" it. The last run failed or wrote no submission, and the
  model ended `done` with a final reply describing success.
- Typical attempt sequences are `[(0, True), (1, False)]` and
  `[(0, True), (0, False) x9]`.
- No run did this in either earlier plan, because almost no run could execute.
- All 3 nomad runs and all 3 pizza runs in the full arm ended this way or with no valid output.
- Two causes are separable:
  - the benchmark tool layer keeps only the last attempt's output;
  - the model reports success after a failed last attempt.

  The first is benchmark-specific and stays unchanged for comparability. The second is a
  general reliability problem for AMAZONIA: the final reply contradicts the last tool
  result.

Decisions:
- P3.3 acceptance gains a check: the reporting guidance tells the model to state the outcome
  of its last execution and to keep a working result rather than replace it with an untested
  one. `failed` is added to REPORTING_GUIDANCE as planned.
- P3.6 must compare against both b5-after and b5-after2.
- P3.6 must make the benchmark run store carry the route's `model_contexts` record (P3.1
  review M3). Otherwise the third run measures 32k, not the raised context.

## P3.1 Per-route context limit (2118600)

What changed:
- New module `route_context.py` (156 lines).
  - It probes `/v1/models` only at setup (the context step) and from `model-check
    --allow-external`, never during a turn.
  - It reads `max_input_tokens` (NaviGator, LiteLLM-style) or `max_model_len` (vLLM), and
    takes the smaller value when both are present.
  - It stores `model_contexts/digest(selection)` with the reported value, the field and the
    time. No secret is stored.
  - The key is sent only to the route's own `/models` URL. Redirects are refused, each socket
    operation has an 8 s timeout, and responses are capped at 4 MiB. Malformed HTTP and
    deeply nested JSON become Blocked.
- Which sessions are raised:
  - A new NaviGator Nemotron checkpoint pins `context_ceiling` from the record: 131,072 when
    the reported value is at least 131,072, otherwise 32,768.
  - Later turns use the pin, whatever the record says now.
  - Unpinned checkpoints use 32,768.
  - A corrupt pin is Blocked rather than silently changing the binding.
- Budget:
  - A raised session budgets 1.75 bytes per token: 218,079 bytes at 131k, about 126.4k tokens
    of numeric data at 1.75 B/token, inside the 126,976 tokens left after the reply reserve.
  - Every other session keeps 3 bytes per token. A 60 KB prose request on 32k routes is still
    accepted (tested).
- Setup and model-check report the outcome: raised, kept, or probe failed with the record
  kept.

Binding:
- Unchanged for every other route (digests pinned from the pre-change code).
- Unchanged for every existing NaviGator checkpoint. This is tested on
  `tests/fixtures/r38-p31-previous-release-navigator-home.json`, generated at 575dd04 by
  `tests/fixtures/r38_p31_generate.py`.
- Only new NaviGator Nemotron sessions after a sufficient record get a new binding, so nothing
  is stranded.
- The pin test `test_phase_one_keeps_the_home_binding_inputs` (renamed `test_home_binding_inputs_are_pinned` in P3.2) passes unmodified.

Evidence:
- One authorized GET to NaviGator (recorded above) showed it reports `max_input_tokens:
  262144`, not `max_model_len`. The first implementation would never have raised the limit.
- 60 tests in `tests/r38/test_r38_route_context.py`. Against HEAD source: 15 failed, 27
  errors, 6 passed. The 6 that pass are the "unchanged" guards.
- Gates:
  - full suite: 1198 passed, 67 skipped;
  - native: 583 passed;
  - architecture check, the CI ruff gate, compileall and full ruff on touched files: clean.

Reviews:
- Round 1, two HIGH, both fixed:
  - a later probe flipped live sessions' bindings and stranded them;
  - NaviGator does not report `max_model_len`.

  Two MEDIUM, both fixed:
  - the 1.75 budget had been applied to every route;
  - the docs overstated "cannot overflow".
- Round 2, no HIGH. MEDIUM, all fixed:
  - only a pin matching the current CEILINGS was honoured;
  - there was no previous-release fixture.

  Also from round 2: P3.6 must carry the record into the benchmark run store. This was added
  to the plan.

Open:
- A record never expires (L5).
- A concurrent refresh can make a new session pin 32k (L6, rare).
- The previous-release fixture test uses the fake step runner, because the real NaviGator URL
  is part of the binding. Native Egin accepted a raised 131k configuration in the reviewer's
  scratch run.
- The local install has no `model_contexts` record yet. After the upgrade, setup or
  model-check must run once before new chats get 131k.

## P3.2 Valid choices in the schemas (43de8eb)

Binding-breaking: this changes the Home tool definitions (specs), which are part of the binding.
It does not reach main without P3.5.

What changed:
- `action_schema.action` is now a sorted enum of the 40 dispatchable action names, plus
  `""`. The names come from a leaf module, `action_names.py`; `action_dispatch` raises at
  import if its handler keys differ from it.
- An unknown name sent to `action_schema` or `propose` gets one curated error: the field,
  the allowed names, did-you-mean, and the `/ssh-connect` hint. It never echoes the model's
  value. The error comes from a general bridge hook (`invalid_argument`) that can only
  reword an error the schema has already raised, never accept a value.
- `inspect_status`, `read_context`, `software_context`, `skill_library` and `action_history`
  state their per-scope fields in a "By scope:" section. The reviewer checked every statement
  against the code.
- A capability without a docstring is refused (this matters under `python -OO`). 18
  test-only fixture capabilities got docstrings.
- Tool names, parameter names, types, required fields and approval fingerprints are
  unchanged (the fingerprint pinned at `003f0a41`).

Metrics:
- Home specs grew from 3,105 to 4,936 bytes (+59%): the enum adds 803 bytes and the scope
  text about 1,030. That is about 2% of the 32k input budget and under 1% at 131k. The bound
  is pinned at 5,430 bytes.
- The specs digest went from `fc5ab395` to `8b272f41`. The previous specs are frozen in
  `tests/r38/fixtures/home_specs_r37.json`; that file plus the current identity reproduces a
  previous-release checkpoint's binding exactly.
- The pin test was renamed `test_home_binding_inputs_are_pinned`. It still asserts that the
  instructions digest `e0a6212c` is unchanged.

Evidence:
- `tests/r38/test_r38_schema_choices.py`: 48 tests fail on the old code. The 6 that pass are
  invariant checks: fixture digest, determinism, structure, binding inputs, fingerprint and
  size.
- Determinism holds across three hash seeds in subprocesses.
- Gates:
  - full suite: 1262 passed, 67 skipped;
  - native: 647 passed;
  - architecture check, CI ruff, compileall and full ruff on touched files: clean.
  - One earlier run had a `test_hub` loopback flake that passed on rerun.

Reviews:
- No HIGH.
- MEDIUM, fixed:
  - the SSH hint was unreachable through the enum;
  - "same curated error" was false;
  - the strict xfail was replaced by an inline `pytest.raises` with a `TODO(P3.5)`.
- MEDIUM, moved into the P3.5 plan text:
  - the R36/PR33 migration path also breaks;
  - every new action is binding-breaking;
  - the release order.
- LOW, fixed:
  - trimmed text;
  - exact "By scope:" text tests;
  - the test rename;
  - the leaf module;
  - durable-only ARCHITECTURE wording;
  - the docstring guard.

Open:
- Until P3.5 lands, the previous-release NaviGator fixture test asserts "binding changed".
- Every Home checkpoint of the previous release is refused until P3.5.

## P3.3 Model-family profiles and the failed-execution flag (d4763a2)

Binding-breaking for Home chats: the Home instructions change. This ships only with P3.5.

What changed:
- The Home system prompt is `instructions.md` + REPORTING_GUIDANCE + a family profile from
  `agent/profiles/`.
  - The family is resolved from the model name only; the only family with its own profile
    is `nemotron`, and everything else is `generic`.
  - A listed family whose profile file is missing raises.
  - The prompt is the same on Windows and Linux (CRLF is normalized; tested).
- The static `<home-verification-guidance>` block no longer goes with every user message
  or approval follow-up.
  - The saved-SSH state stays per message, as `<home-session-state>`.
  - So does the short-turn line, for nemotron turns of 3 steps or fewer.
- REPORTING_GUIDANCE now covers `failed`, and asks the model to state the outcome of its
  last execution and to keep a working result rather than replace it with an untested one.
- The flag `reply_after_failed_execution`:
  - What counts as failed:
    - a returned top-level int `exit_code`/`returncode` that is non-zero;
    - a null exit code, unless the status is idle, starting or running;
    - an approved action's receipt that failed or needs reconciliation, or reports
      `passed: false` or a non-zero exit;
    - a later raise from the tool that produced the execution.
  - Where it shows: task state, the step log, `amazonia trace`, and the Home chat line "Note:
    the last execution in this turn failed; the reply may overstate success."
  - The reply text is never altered.

Metrics (Nemotron Home):
- System prompt: 2,435 -> 4,627 bytes.
- Static text per user message: 2,042 -> 0 bytes.
- Over a 20-turn chat: about 43.3 KB -> 4.6 KB of guidance stored in the history.
- For the generic family: 39.3 KB -> 4.4 KB.

Binding:
- Every Home checkpoint changes. The previous prompt is frozen in
  `tests/r38/fixtures/home_prompt_r37.md` as `R37_HOME_PROMPT_SHA256 6de10387`. The reviewer
  checked it independently against `git archive` of cf1747d.
- New instruction digests: generic `4631eacf`, nemotron `a9e20a11`.
- Unchanged: specs `8b272f41`, fingerprint `003f0a41`, and non-Home sessions.

B5:
- Both arms send byte-identical prompts and messages before and after
  (`scratchpad/b5_view.py`). `start_turn` adds per-turn guidance only for Home chat.
- Consequence for P3.6: it can measure the flag (B5's `run_solution` returns `exit_code`), but
  not the new reporting sentence, which is Home-only.
- Conservative decision: keep it out of `instructions.md`. Putting it there would change
  every worker and investigation binding, and P3.5 migrates only Home.

Evidence:
- `tests/r38/test_r38_profiles.py`: 32 tests failed on the old code; 6 invariants passed.
- Gates:
  - full suite: 1325 passed, 68 skipped;
  - native: 711 passed;
  - architecture check, CI ruff, compileall and ruff on touched files: clean.

Reviews:
- No HIGH.
- MEDIUM, fixed:
  - the flag could not reach real Home turns (now it reads approved-action receipts);
  - Home-only guidance (recorded above);
  - `verify_r20` and `verify_r23` were broken or invalidated (both repaired; R20 is marked
    not directly comparable);
  - a running diagnostic counted as failed;
  - a raise after a success escaped the flag.
- My own M3 premise, that B5 lost per-turn guidance, was wrong. Non-Home sessions never
  received it.
- LOW, fixed:
  - running steps record None;
  - the family table now lists only families that have files;
  - new tests: CRLF, continuation slice, old trace records;
  - the docs were made verifiable.

Open:
- The flag ignores exit codes nested deeper than a receipt's `result`.
- Hub-queued continuations do not show the notice; it is in the step log and trace.
- The wheel build was not run locally (no setuptools offline); CI's distribution check covers
  the profile packaging.

## P3.4 Output cap and cut outputs, without an Egin rebuild (76da3f7)

Decision (conservative, loop rule 8): the Egin binary is unchanged in R38. Its sha256 is part of
every session's binding on every route. Rebuilding it would strand far more than P3.5 migrates,
and would need new binaries everywhere.

Plan items:
- Model-list lookup: it is already never made in AMAZONIA's configuration. The existing
  PATCHES entry covers `run.rs:452`, and `vision`, `review` and `helper` are false.
  - Verified natively: with HTTP(S)_PROXY pointed at a recording proxy that refuses
    everything, the proxy saw nothing and the mock saw only chat completions.
  - Positive control: with external mode off, Egin went to `api.you.com`.
  - For a bare model id, Egin's lookup targets the You.com router, not Vercel.
  - Guards: the PATCHES entry, the `agent.toml` flags, and no `deadline` (which keeps the
    low-effort `reasoning_effort` retry off).
- `reasoning_effort` and sampling: not set. The Nemotron profile needs none.
- Connect timeout: deferred. It would need a new binary. Today a hung connect is bounded by
  the turn deadline (600 s by default for Home); the step ends as `process_timeout` with a safe
  checkpoint and continues with `/resume-turn`. Egin itself retries failed calls for up to
  600 s.

What changed:
- `max_tokens = 8192` for NaviGator Nemotron through route settings, pinned per session as
  `output_limit` beside `context_ceiling`.
  - New sessions always pin it. Unpinned checkpoints get no cap and keep their binding.
  - A corrupt pin is Blocked.
  - Other routes are byte-identical.
  - B5 runs use a fresh store, so P3.6 runs get the cap.
- The input budget reserves `max(reserve, max_tokens)`:
  - 32k: 67,768 bytes (was 80,056 without the cap). Compaction now starts around 14.9k
    prose tokens, down from about 17.6k. A 60 KB Home request still fits.
  - 131k: 209,080 bytes.
- Cut outputs: an assistant event with usage.completion at or above the pin counts as cut,
  because Egin discards `finish_reason`.
  - A cut final reply leaves the turn `unverified`.
  - A cut tool call that Egin still dispatched (blank arguments become `{}`; a provider may
    re-close cut JSON) is flagged as `cut_tool_call_dispatched` (tool names only). It makes
    the turn `blocked` when the tool is not a replay-safe read.
  - The model gets one fixed note to split large content.
  - Home chat notices; the step log and trace record cuts everywhere.

Evidence:
- B5 data: the largest normal completion is 3,969 tokens, reasoning included. Completion is
  at least reasoning in all 4,902 events, with a median reasoning share of 0.71. Only 5 events
  reached 8,192, all runaways of 62,965 tokens or more.
- Tests: `tests/r38/test_r38_route_output.py` (31 of 34 failed on the old code; 3 guards
  passed) and `tests/r38/test_r38_output_cuts.py` (8 of 15 fail with the fixes disabled; the
  rest are negative cases).
- Natively confirmed: a cut tool call with invalid JSON is not dispatched; a cut call with
  blank arguments is dispatched and gets flagged and blocked; the provider receives exactly one
  note.
- Gates:
  - full suite: 1372 passed, 72 skipped (one flake on the first run; a clean rerun);
  - native: 762 passed;
  - architecture check, CI ruff, compileall and ruff on touched files: clean.

Reviews:
- No HIGH.
- MEDIUM, fixed:
  - the docs overstated Egin's refusal of cut tool calls (cut dispatches are now detected and
    flagged);
  - the model was never told its output was cut;
  - the input budget had no room for the cap.
- LOW, fixed:
  - detection relies on reported usage;
  - the evidence comment on `OUTPUT_LIMITS`;
  - accurate connect-timeout wording;
  - notices appear in Home chat only;
  - approval phase precedence;
  - the `deadline` guard.

Open:
- Detection needs reported usage; a provider that sends none (completion 0) is never flagged.
- Hub and workers show cut and failed-execution flags only in the step log and trace.
- The connect timeout waits for a release that changes the binary anyway.

## P3.5 checkpoint migration and chat archive (620783f)

- What changed: Home checkpoints whose stored binding exactly reproduces a known
  earlier definition (R37 6de10387, R36 f4ab6c42, PR33 c2c040cb done-only; frozen
  specs fc5ab395) migrate to the R38 definition. In-flight checkpoints never migrate.
  Chats that cannot migrate are blocked (queue row `checkpoint_cannot_migrate` with a
  next step) and can be archived and restored with `amazonia sessions --archive/--restore`
  (`--force` for an idle runnable chat). Copies are verified raw bytes, and the archive
  survives a crash at any write. Proposals of archived chats are tagged and need an
  explicit approve, with no follow-up turn. Code-task IDs are scoped per chat once a
  name has an archive.
- Evidence: fixtures generated by R37 (61a2ebf), R36 (746ccda) and PR33 (def6b7b) code;
  68 archive tests including an every-write crash matrix; `test_upgrade_r37` from source.
  Gates: full suite 1477 passed / 73 skipped; native 900 passed / 4 skipped (browser);
  architecture check, ruff and compileall clean. Specs 8b272f41, fingerprint 003f0a41
  and the binding formula are unchanged.
- Real install (read-only copy): 12 chats; 6 migratable (all R36), 3
  in_flight_uncertain, 2 not_migratable, 1 not_started.
- Review: six rounds. A HIGH was found in rounds 1–5 (crash recovery across rounds,
  name reuse stranding uncertain chats, a current-binding in-flight chat blocking a
  restore); all are fixed with tests. Round 6 had no HIGH; its two MEDIUMs (bulk archive
  of recoverable current chats, reconciliation advice) were fixed afterwards. That
  final fix round was not re-reviewed, as no HIGH was open.
- Open:
  - The CI wheel-upgrade step for R37 is unverified until CI runs.
  - An uncertain step can only be reconciled by the previous release (old chats) or
    by /work and /resume (current chats).
  - session_archive.py is at 362 lines.

## P3.6 launch (b5-after3)

- The benchmark scripts were extended in b1eba19 (review: one HIGH, wrong-pin runs counted
  as valid, fixed and re-reviewed clean). Plan b5-after3 was frozen at source 31e94d5 with
  `model_context_pins` {context_ceiling 131072, output_limit 8192} from one authorized
  NaviGator `/v1/models` probe. Both arms get the record, so the comparison stays
  instructions-only. Note that b5-after and b5-after2 ran at 32k.
- Launched 2026-12-26 14:27 via run-b5.ps1; the first full run (spaceship s1) scored 0.81264, bronze, in 9 model calls.

## P3.6 results: b5-after3 (source 31e94d5, 131k context, 8192 output cap, both arms)

All 30 runs completed between 14:27 and 14:57. No run was flagged wrong_context, and every checkpoint pinned 131072/8192.

| arm | valid (of 15) | above median | budget hit (60 calls) |
|---|---|---|---|
| full, base2 / after / after2 / **after3** | 8 / 9 / 7 / **12** | 2 / 2 / 2 / **5** | 6 / 4 / 0 / **2** |
| minimal, base2 / after / after2 / **after3** | 10 / 5 / 12 / **13** | 3 / 1 / 6 / **7** | 11 / 8 / 1 / **0** |

Paired by task (valid, full vs minimal):

| task | full | minimal |
|---|---|---|
| leaf | 3/3 | 3/3 |
| nomad | 3/3 | 3/3 |
| spaceship | 3/3 | 3/3 |
| spooky | 3/3 | 3/3 |
| pizza | 0/3 | 1/3 |

Pizza full: two runs used all 60 calls, and one ended at 40 calls with model_status `running` and no submission.

Above median, full vs minimal:

| task | full | minimal |
|---|---|---|
| nomad | 3 | 3 |
| spaceship | 2 | 3 |
| pizza | 0 | 1 |

Leaf full s2 scored 4.2788 (log-loss), a valid but trivial submission. Spooky mean: full 0.618, minimal 0.593 (lower is better).

- Phase 3 does not regress against P2.1. The full arm goes from 9 (after) and 7 (after2) valid to 12, and from 2 to 5 above median.
- The full harness still does not beat the minimal arm: 12 vs 13 valid and 5 vs 7 above median. The gap is pizza plus one spaceship sample, and the difference is within noise at n=15.
- Confound: b5-after and b5-after2 ran at 32k with no output cap. This run changes the context, the output cap, the profiles (P3.3) and the schema enums (P3.2) together, so it cannot attribute the gain to any one of them.
- Open: the full arm on pizza (text and tabular). Two runs exhausted the budget without a valid submission; check their traces before claiming the full harness helps on harder tasks.

## P4.4 stuck-session listing (5e814f9)

- Audit: before this change `amazonia sessions` showed only the migration status. It did
  not show blocked queue rows, an unfinished SSH check, an unresolved code task or
  investigation, a proposal that needs reconciling, or a leftover legacy lock.
- Change: each row now has `attention` flags and one exact `next` command (plus `in` when the command is typed in the chat). A count goes to stderr, and `--stuck` filters.
  - Listing stays read-only and the stdout JSON shape is unchanged.
  - An uncertain chat gets the read-only `amazonia trace` first, with reconcile-then-archive in `why`.
  - The queue-lock probe creates nothing.
  - Unknown blocked reasons get `/work`.
- Evidence: 16 new tests in tests/r38/test_r38_session_attention.py. Full suite 1501 passed
  / 73 skipped; native 865 passed; arch, ruff and compile clean.
- Review: the first round found one HIGH (uncertain chats were sent to `--archive`) and
  four MEDIUMs, all fixed. The re-review approved, and its LOW cleanups were applied.
- Open: `clock_moved_backwards` maps to `/resume`, which may stop again until the clock is fixed.
  Listing still creates per-chat interactive lock files through `is_active`, as P3.5 already did.
  Commit 3f4198c accidentally included an early P4.4 DEPLOYMENT.md edit; it is completed here.

## P4.5 prebuilt Egin binaries (8a11a67)

- Change: a hash-pinned download with cargo fallback, an `egin-binaries.yml` release workflow, and `scripts/pin_egin_binaries.py`.
  - An existing verified binary is never replaced by default. P3.5 migration does not cover a binary sha change, so replacing it would strand every chat.
  - The pin table ships empty: binaries can only be pinned after the first tag build (two-step release, see DEPLOYMENT.md).
- Evidence: 23 tests against a loopback server. Full suite 1524 passed / 73 skipped;
  native 897 passed; arch, ruff and compile clean. Egin uses rustls, so the CI libssl `ldd` check should pass.
- Review: no HIGH. Four MEDIUMs (reinstall could delete a working binary, tag-pinned actions,
  .sha256 adding no authenticity, warnings on stdout) and five LOWs were all fixed. Provenance is now
  checked with `gh attestation verify`. The fixes were not re-reviewed, as no HIGH was found.
- Open: the workflow has never run on GitHub (manylinux steps, the Windows `container: ""`).
  The repo must be public, or assets downloadable, for installs to use them.

## P4.6 local inspection (2b3d3aa)

- Change: a new `inspect_local` propose action, with `local_inspection.py` (290 lines) and a terminal-only `/mode inspect` grant.
  The specs digest moves 8b272f41 → 0aec9172 (4936 → 4952 bytes). 8b272f41 was never released, so no migration row is needed.
  The R37/R36/PR33 rows migrate onto the new binding, as asserted natively.
  The 003f0a41 fingerprint is unchanged.
- Evidence: 85 tests. Full suite 1610 passed / 74 skipped; native 965 passed, with test_upgrade_r37 from source. Arch, ruff and compile clean.
- Review: two rounds.
  - Round 1 found one HIGH (content could close the untrusted marker) and three MEDIUM (deny-list gaps plus home/drive roots, check-then-open race, hardlinks).
  - Round 2 found no HIGH and one MEDIUM: more key and secret suffixes needed denying.
  - All findings fixed, along with the LOW ones (grant expiry and session binding, redaction, offset cap, roots must have .git).
- Open:
  - The deny-list is best-effort.
  - Inspected page content is stored in proposal receipts, because action_history needs it.
  - The grant digest is not a MAC.
  - The symlink-escape test runs only on Linux CI.

## P5.1 cluster key delivery (99bf1d1)

- Before: sbatch was called without `--export`, so the login environment, including any
  exported key, went into every job and into SLURM's environment record. After: `--export=NONE`, and each
  credential is read from its own checked key file at step time.
- Evidence: 22 tests (2 POSIX-only, run on Linux CI). Full suite 1630 passed / 76 skipped;
  native 1012 passed; arch, ruff and compile clean. Binding-safe.
- Review: the first round found one HIGH (inside a job every provider received the NaviGator
  key) and four MEDIUMs (interactive allocations broke setup, no hint for an ignored env var,
  SLURM_EXPORT_ENV, lost proxy/CA settings). All fixed; the re-review found none left.
- Open:
  - Egin's host children would inherit AMAZONIA_EGIN_MODEL_KEY and the bridge token, which
    are not in Egin's CREDENTIALS scrub list. This is LOW today: external tool style means no
    bash, and the only MCP connection is URL-only. Patch it in the next pinned binary and add guard tests.
  - Whether HiPerGator $HOME or /blue works for the key file is still open (P5.6).

## P5.2 Remote prebuilt Egin (e152e97)

- Change:
  - Home verifies the pinned Linux binary and transfers it over SSH.
  - The bootstrap allocation re-verifies it and installs it, never falling back to cargo there.
  - The outcome is shown in `hosts`.
  - With no pin, the bootstrap is byte-identical to before.
- Evidence: 20 tests. Full suite 1650 passed / 76 skipped; native 1058 passed; arch, ruff and compile clean.
- Review: no HIGH. Four MEDIUMs, all fixed:
  - a failed install was hidden behind a successful bootstrap
  - cargo could run inside a time-limited allocation
  - a staging error blocked the bootstrap
  - `--prebuilt` deleted any path it was given
- Open:
  - Nothing has run on a real cluster.
  - A real-size SSH transfer is untested.
  - `cli.py` and `remote.py` are at 398 lines.

## P5.3 answer directive (a82b7eb)

- Change: a new `answer_project` Home action, carried over the existing remote `project_directive` (`directive=answer`).
  It applies to projects only, because campaigns cannot ask the researcher a question.
  The answer is recorded in `researcher_answers` and as a `researcher_answered` event.
- Fingerprint: an answer does not change the grant fingerprint, the grant scope, or the
  campaign contract and acceptance (tested). Fingerprint 003f0a41 is unchanged. The
  specs digest moved 0aec9172 → 49b2fc4c; both are unreleased, so no migration row is needed.
- Evidence: 38 tests. Full suite 1690 passed / 77 skipped; native 1026 passed.
- Review:
  - Round 1 found one HIGH (the approval screen cut answers at 1200 of 4000 chars) and three MEDIUMs (non-idempotent retry, model-drafted text labelled as the researcher's, older-Remote check skipped by default). All fixed.
  - Round 2 found no HIGH or MEDIUM.
- Open (LOW):
  - Superseding an answer publishes no event.
  - The launch happens while the project lock is held.
  - Older Remotes are detected by matching refusal text.
  - The real R37 Remote test runs only with `AMAZONIA_R37_SOURCE`.

## P5.4 login-node status and answer (871e1d1)

- Change: new `amazonia remote-status` and `amazonia remote-answer` commands in remote_login.py. They work over plain SSH or the
  Open OnDemand shell. An answer goes through the P5.3 path and is labelled with its channel.
- Evidence: 32 tests. Full suite 1721 passed / 78 skipped; native 1048 passed. Binding-safe.
- Review:
  - Round 1 found one HIGH: same-uid job code could self-approve with `--yes` and stdin, and be recorded as the researcher.
  - Round 1 also found three MEDIUMs: terminal-escape injection, `--state` skipping the revision check, and tracebacks.
  - All four are fixed. Round 2 found no HIGH or MEDIUM.
- Open:
  - A job that deliberately clears the job variables and creates its own pty can still answer. This is documented as
    defence in depth; the same uid can write the store anyway.
  - The echoed answer is not passed through `safe()`.
  - The real /dev/tty path has not run on Linux.

## P5.5 cluster sandbox policy (66ccfe1)

- Change:
  - New `cluster_sandbox.py` (374 lines) and a new "Cluster sandbox policy" section in DEPLOYMENT.md.
  - Before: on a Remote, `run_experiment` and approved tests could reach Docker or the `AMAZONIA_TEST_SANDBOX` env wrapper.
  - After: they refuse unless an operator-probed Apptainer wrapper is configured.
- Evidence: 41 tests. Full suite 1761 passed / 79 skipped; native 1134 passed. Binding-safe.
- Review:
  - Round 1 found two HIGHs (site default bind paths such as /blue reached the container; image swap between check and exec) and four MEDIUMs. All fixed.
  - Round 2 found no HIGH and three MEDIUMs (env test wrapper taking precedence on a Remote, a narrow probe, full image copy per run). All fixed.
- Open:
  - Real Apptainer has not run. Whether `--network none` and `--no-mount` work for users on HiPerGator is unconfirmed (P5.6).
  - Each run re-hashes the image, which costs time.
  - Stale cache entries are cleaned up by hand.
  - Same-uid processes can write the config; this is documented.

## P5.7 evolution worker isolation (abd996b)

- Before: `_evolve` ran with `--state <store>`, and model-generated candidates could write any Home record.
- After: the worker gets a private work dir with home, appdata, XDG and temp redirected. The parent imports a validated result.
  Isolation needs a declared separate-uid or container wrapper, or an explicit same-uid risk opt-in, which is recorded.
  The declared mode is checked against what the worker reports; this is an attestation plus a basic check, not a proof.
- Evidence: 29 tests. Full suite 1787 passed / 80 skipped; native 1124 passed. Binding-safe.
- Review: three rounds.
  - Round 1: two HIGHs. HOME exposed `~/.amazonia`, and runs that were `worker_running` before the upgrade were orphaned.
  - Round 2: no HIGH; one MEDIUM, that the isolation mode was only declared.
  - All fixed.
- Open:
  - There is no reconcile command for evolution runs; the steps are manual and documented in DEPLOYMENT.md.
  - The model key stays in the worker environment, because ShinkaEvolve reads it by name.
  - Option (b), running candidates in a Docker or cluster sandbox, is not done.
  - evolution.py is at 400 lines.
  - ShinkaEvolve is not installed here, so the path through the evaluator shim has not run end to end.

## P5.8 turn-queue clear (ef1220a; docs in 7a36567)

- Commit history note: the first P5.8 commit chain stopped on an architecture-check failure (an import cycle between turn_queue and turn_queue_clear). As a result:
  - The DEPLOYMENT.md change landed alone in 7a36567, under the message "Record P5.8".
  - The code landed in ef1220a together with the cycle fix (queue_checkpoint.py).
  - History was not rewritten.
- Before: a blocked row could not be cleared, and `enqueue` refused while it existed.
- After: `amazonia turn-queue clear` copies the row into append-only `turn_queue_history`, verifies the copy, then frees the session.
  - Six reasons on a no-effect allow-list can be cleared directly.
  - Every other blocked reason needs `--reconciled`, a settled Egin checkpoint (its digest is recorded) and a typed confirmation bound to the exact row.
  - session_attention lists the clear suggestion after `/work`.
- Evidence: full suite 1813 passed / 80 skipped; native 1146 passed. Architecture check passes after ef1220a. The change is terminal-only and binding-safe.
- Review: no HIGH. The two MEDIUMs are fixed: the reconciled claim is now tied to a settled checkpoint, and the DEPLOYMENT.md wording is corrected.
- Open: queue history stays in place when a chat is archived.

## P6.2 release notes

- docs/R38.md (228 lines) gives measured results only, taken from this log. README.md is updated for modes, setup and the R38 link.

## P6.1 deploy

- The branch is interleaved: P4.1–P4.3 landed before phase 3. One PR per phase would need a history rewrite, which is not authorized.
- Instead the branch is cut into four chronological stacked branches, merged into main in order:
  - pr1: phases 0–2 plus P4.1–P4.3
  - pr2: phase 3, which carries the P3.2+P3.3+P3.5 release gate together
  - pr3: P4.4–P4.6
  - pr4: phase 5 plus release notes
- PR #45 (pr1) is open.

## P6.1 and P6.3 (2026-12-27)

- PRs #45, #46, #47 and #48 merged into main. PR #48 needed two Linux-only fixes found by CI:
  - 0fad8c9: the test's fake Apptainer wrapper was not executable.
  - fb983d3: `evolution_worker.read_small` raised `IsADirectoryError` for a directory on POSIX; it now refuses it with `Blocked`.
- Tag `v0.1.0a1-r38` on 3fb14e0. The egin-binaries workflow ran 52058823695 and uploaded attested Windows and Linux binaries.
- The wheel and sdist (amazonia_research-0.1.0a1) are attached to the release.
- `scripts/pin_egin_binaries.py v0.1.0a1-r38` verified the attestations and wrote the PINS table:
  - Windows: e33044290e789940b686e72c0bee6cf8efcba8a77932ea70dc57e566bd7199f0
  - Linux: 03cf8a07a6f13d11bdde82dc2bf985ebaed7a99a0d9fd2e487af5855ed9235ec
- Full suite with the pins: 1813 passed, 80 skipped. Architecture check passes.

## P6.4 local upgrade (2026-12-27)

- Backup: robocopy of `~/.amazonia` to `~/.amazonia-backup-20261227-085935`. 53,043 files and 1.05 GB copied, no failures.
- `amazonia install` succeeded. `setup status` shows the NaviGator Nemotron route, the Obsidian vault, GitHub and Entire.
- `model-check --allow-external`: verified with 1 tool call in 2.41 s. Reported max_input_tokens is 262,144; the new-session ceiling is 131,072.
- Chat smoke test (session r38-smoke): the banner showed a 131,072-token limit, Supervised mode and the Workspace autonomy hint. The model replied "READY".
- Existing chats, as predicted from the read-only copy:
  - 6 migratable: they migrate on open.
  - 1 not started.
  - 3 in_flight_uncertain: s-ece711…, s-7d38de…, s-f2d747…
  - 2 not_migratable: `default` and `recovery`.
  - Archiving is the owner's choice and was not done. The commands are `amazonia trace <id>`, then `amazonia sessions --archive <id> --yes`.
- Open, cosmetic: with stdout piped on Windows, the separator in the banner's Model line prints as a replacement character (code page). An interactive terminal is unaffected.
