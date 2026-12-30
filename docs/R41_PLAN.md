# R41 plan: correct the repo, then verify everything

R41 has two phases. Phase 1 makes the repository agent-friendly: a change that looks right
from one file is right for the whole repo, because the repo has one place for each fact and
checks that name the fix. Phase 2 gives AMAZONIA a verification layer: it proves its own work
by running the real thing.

## Owner decisions (binding; from the R41 runbook, 2026-12-30)

- Phase 1 before phase 2; each phase ends with a PR to main, green CI and a merge.
- Historical comments are banned: comments and docstrings say what is true now and why.
- Budget for AMAZONIA model calls on NaviGator is unlimited: measure, evaluate and dogfood
  freely. Still no real cluster jobs and no research data.
- AMAZONIA writes its own skills. Ideas may come from other agents' skills and talks; their
  text may not be copied.
- Keys: `~/.config/amazonia/env` (Nemotron) and `~/.config/amazonia/navigator-gemma.env`
  (Gemma). Never printed, logged or committed. Both use the NaviGator endpoint, so their
  credential names collide until phase 2 scopes credentials per route.
- Terminal approvals: the coordinator answers non-floor approvals through a pseudo-terminal
  (`script -qec '<cmd>' /dev/null` with the answer piped). Floor classes are skipped or
  escalated to the owner.

## Roles and loop

The main session runs the loop; the Opus supervisor plans, briefs, reviews each branch
(diff and tests), merges accepted branches into `r41/harness` and decides the next wave;
Sonnet workers implement, at most three at a time, each owning a disjoint set of files.
Briefs live in `/data/workspace/r41-briefs/waveN.md`. FIX items and new findings go to
fresh workers in the next wave; the supervisor makes small fixes itself.

At the end of each phase AMAZONIA reviews the phase diff itself through
`amazonia run --events jsonl` on Nemotron (and Gemma once credentials are scoped); the
supervisor answers every finding in writing.

**Stop condition for a phase:** the supervisor says SATISFIED, CI is green (the same gates
run locally first), and the phase's measurements are no worse than the baseline (better
where the phase targets them). Then PR, CI, merge, and the next phase starts from main.

## Step 0: baseline

A fixed task set of 20–40 tasks (`scripts/r41_baseline.py` plus `tests/r41/baseline_tasks.json`)
runs on real Nemotron against the code of main ea090d4 in its own state directory (a fresh
Home with the Nemotron selection and a copy of the installed Egin runtime; never
`~/.amazonia`). It covers a status question, project reads, a literature search plan up to
its approval, a long multi-slice task under `amazonia autonomy continue` limits with a
covered-route declaration, and a code task in the Docker sandbox. Metrics in the R38
format (`scripts/r38_metrics.py`): tool-error rate, invalid-argument rate, repairs, cache
ratio, compactions, slices, wall time and tokens, written to
`docs/R41_BASELINE_METRICS.json`. The same script re-runs at the end of each phase on the
then-current code, so every comparison uses one task set and one method.

**Budget stop (2026-12-30).** The shared NaviGator team budget ran out during the baseline
runs (HTTP 422 `budget_exceeded` on both keys), so `docs/R41_BASELINE_METRICS.json` was not
written. Decision: `docs/R41_BASELINE_METRICS_PROVISIONAL.json` (run 1, 32 of the 34 tasks,
27 expectations met, main ea090d4 code) is the reference until model calls work again.
When they do, run the baseline as a **pair on the same day**: once from a worktree of
ea090d4 (with the current `scripts/r41_baseline.py` and task file copied in) and once on the
phase head. Comparing two runs from one day reduces the effect of the run-to-run variance
seen in the provisional runs. The comparison counts met expectations, tool errors and
repairs over all 34 tasks. Phase 1 continues without model calls. The dogfood review and
the measurement steps wait for the budget, and the phase does not close until they run.

## Phase 1 method: mistake classes

Evidence read: git history (688 commits; 63 fix, revert or follow-up commits), docs/R*.md,
docs/AUDIT.md, the R38 metrics, the R40 worker reports and reviews, and the guard tests
(`tests/r39/test_r39_bare_raises.py`, `test_r39_effects.py`, `tests/r38/test_r38_covered_routes.py`
import closure, `test_r38_setup_mode.py`, `test_r38_local_inspection.py`, `tests/r40/test_r40_ci_parity.py`).
A class counts once it happened twice. For each class the fix is the highest level that
works: (1) architecture, (2) types, (3) a CI check whose error names the fix, (4) a
behaviour test, (5) prose, only for judgment calls. Every new check is proven against a
real past mistake (the old commit or a replay of it); the results are in the proof index below.

| # | Class | Occurrences (evidence) | Level | Why not higher |
|---|---|---|---|---|
| C1 | Adding an action means editing ~10 places by hand | 05d8712 (literature_search_plan: names, effects, NEVER_AUTO, contracts, preflight, dispatch, R39_PLAN table, frozen specs, check_distribution, 7 digest tests); a82b7eb (answer_project: 5 action modules); 2b3d3aa (inspect_local: 5 action modules + core_tools) | 1: one folder per action under `src/amazonia/action_defs/`, a registry that derives names, classes, NEVER_AUTO, contracts, preflight and dispatch; the docs table is generated and checked | Already level 1 |
| C2 | Specs digest pinned in many tests | 0403add1 pinned in 8 test files; 49b2fc4c edited in 6 commits; W2-1 edited 7 tests for one action | 1: one fixture `tests/fixtures/home_specs_digest.json` + one update command; 3: CI check rejects a 64-hex specs digest literal anywhere else | Already level 1 for the value; the check stops regressions |
| C3 | A binding change ships without freezing the previous definition | P3.2 (43de8eb) changed the specs, migration came later in P3.5 (620783f); R38/R39 specs were never frozen until R40 W2-1 froze R39 retroactively | 3: CI check: when the current specs/prompt digests differ from the fixture and no `DEFINITIONS` row reproduces the fixture's definition, fail with "run scripts/freeze_definition.py" | 1 fails: which commit is "released" is a release decision the code cannot infer; 2 fails: digests are runtime values |
| C4 | Guard tests answered with workarounds instead of boundaries | `home.continuation_status` hook (W3-1) because core_tools may not import auto_continue; helper renamed to dodge a grep guard (W3-1); 8 `noqa: F401` re-exports kept for tests (chat.py, egin_runtime.py, local_inspection.py); lambda kept as a test patch point (egin_runtime.py) | 1: redraw boundaries: a read-only status layer that capabilities may import, separate from the code that declares or spends; tests import owners. 3: CI check bans re-export shims and test-only patch points | Guards stay; the boundary makes the workaround unnecessary |
| C5 | Historical comments (release/phase IDs, "previous release", dates) | 126 R/P/F-ID references in 47 src files, 357 in tests; 14 "previous release"/"measured on"/"owner decision" in src; new ones added in every R40 wave (e.g. f81e643 "Tier 1 (R40 P3)") | 3: CI check over comments and docstrings, ratcheted per file until the cleanup ends, then strict | Comments are not typed or structural; only a check can see them |
| C6 | Local runs miss CI gates | PR #59 failed on architecture_check (fixed in 88cb175); e8915b3 and 5e91e45 (Windows-only CI failures after local green) | 1: one script `scripts/ci_gates.py` that CI calls and the suite runs (replaces the hand-copied commands in test_r40_ci_parity) | Already level 1 |
| C7 | Lists kept in sync by hand | R39_PLAN effect table vs EFFECT_CLASS (test-enforced, edited in 05d8712); check_distribution's required files (edited in 620783f and 05d8712); trace CONTEXT whitelist missed `tier1_clears` (R40 wave 1, fixed in 880a17c) | 1: derive each list from its owner (registry, DEFINITIONS, the observer's field constant); 3 where derivation is impossible | Already level 1 where possible |
| C8 | Event-stream contract drift across surfaces | `compacted` not emitted for the first-step compaction (R40 W1); extra `turn_finished` before continuation (R40 W3, fixed W4-1); stale ACP waiting text after `amazonia approve` existed (W2 → W4) | 1: EventBus owns the turn lifecycle (one `turn_started`, one `turn_finished`, enforced at emit); 4: a sequence grammar test every surface runs | Surfaces still choose what to show; the grammar is the contract |
| C9 | Bare `raise ValueError` and friends where a typed error belongs | ratchet introduced in 6c51a8e; R40 workers converted or moved raises in 4 branches (EventError, ArgumentError, actions_prepare ratchet move) | 2+3: typed errors exist; the ratchet's failure message must name the typed error to use and the command to update the baseline | Already at 2 for new code; ratchet covers the legacy sites |

### Proof index

"Replayed" means today's check ran on the source of the named commit and failed there, or the old
code was put back and the kept test failed. The replays were run by hand on 2026-12-30 and are not
part of the suite. "Kept test" is the negative proof the suite runs; *excerpt* uses the old text or
data, *synthetic* uses a made-up case of the same shape.

| # | Enforced by | Replayed on the real mistake | Kept test (negative proof) | Gap |
|---|---|---|---|---|
| C1 | `action_registry` (loads and validates each folder), action-list scan | 05d8712 and ea090d4: 36 hand-kept lists found in each; a82b7eb: 24; 7a8a006: 0. The old `CONDITIONS` list put back in the current source fails too | `test_r41_one_folder_action.py::test_the_old_hand_kept_lists_are_refused` (excerpt), `test_r41_action_memory.py::test_a_project_action_without_a_memory_rule_is_refused` (excerpt of 05d8712) | The scan sees literals with two or more action names, not a chain of `if action == "x"`. An action that reaches a project only through a campaign or worktree ID can omit its memory rule. A new preflight still needs two cases in one central test, whose message names them |
| C2 | gates `digest-literals`, `specs-digest` | 05d8712: digest found in 7 test files; ea090d4: in 8 | `test_r41_repo_checks.py::test_digest_literal_check_fails_on_a_pinned_copy` (synthetic digest) | Only the current digest is searched, only in `tests/` and `scripts/` |
| C3 | gate `freeze-definition` | 43de8eb against its parent: "Missing frozen Home specs home_specs_fc5ab395.json"; passes with the freeze added in 620783f | `test_r41_boundaries.py::test_freeze_check_requires_old_specs_and_reproducing_row_after_fixture_update` (real old specs, simulated revision) | The base revision must be supplied; CI passes the pull request base. The replay covers the specs; the prompt half is synthetic |
| C4 | gate `shims`; `continuation_view` as the read-only layer | ea090d4: 8 re-export shims, among them the real `_usage_deltas` one | `test_r41_boundaries.py::test_reexport_gate_replays_usage_deltas_patch_point` (excerpt), `::test_status_reads_ledger_and_route_without_mutating_home` | Nothing rejects a new hook set on `home`, or a helper renamed to avoid a guard; the boundary only makes them unnecessary |
| C5 | gate `history` | f81e643: `context_compaction.py` goes from 8 to 9 matches; ea090d4: 444 matches in 149 files | `test_r41_repo_checks.py::test_history_check_fails_on_the_replayed_phase_comment` (excerpt) | A pattern list: history without a label, date or listed phrase needs a reviewer |
| C6 | `scripts/ci_gates.py`, called by CI and by the suite | parent of 88cb175: the architecture gate fails on `acp` (537 lines); 88cb175 passes | `test_r41_gate_rejections.py` (synthetic), `test_r40_ci_parity.py` | Failures that occur only on Windows (e8915b3, 5e91e45) still appear only in CI |
| C7 | registry with gate `actions-docs`; `context_window.OBSERVED`; `check_distribution` reads the folders and the migration table | `trace` with the field list before 880a17c fails; `docs/ACTIONS.md` without the 05d8712 row fails; the ea090d4 `check_distribution` leaves out 51 files that the current one compares | `test_r41_events_grammar.py::test_trace_reports_a_field_added_to_the_observer_constant_with_no_other_edit`, `test_r41_action_registry.py::test_docs_are_current_and_the_check_names_the_fix`, `test_r12.py::test_release_payload_needs_every_frozen_spec_the_migration_table_names` | `resume_rules.INVESTIGATIONS` stays a deliberate closed list |
| C8 | order grammar in `events.py`, checked by every `EventBus` | 2e7270d (first continuation wiring): 5 violations in the headless and ACP streams, none at ea090d4; 0342b97: the first-step `compacted` event is missing, 90c6eba passes | `test_r41_events_grammar.py::test_a_compaction_before_the_first_step_of_a_turn_is_announced`, `::test_an_extra_turn_finished_after_a_slice_fails_the_grammar` (old stream shape) | In production a violation is recorded, not raised. The stale ACP waiting text is wording, which the grammar does not check; it was not replayed |
| C9 | bare-raise ratchet | parent of f20f549: `action_defs.test_worktree` 0 to 1, total 1150; f20f549: none. This one happened in phase 1 and the ratchet caught it | `test_r41_boundaries.py::test_bare_raise_ratchet_names_typed_errors` (synthetic) | 1149 old sites remain; the count can only go down |

Classes seen once (not acted on in phase 1, watched): cost-unit confusion (slices vs model
steps, R40 W2-3), machine-specific test assumptions (`tests/r39/test_r39_error_text.py`).

### Required outcomes (from the runbook)

- One folder per action (C1), one specs-digest fixture with one update command (C2),
  boundaries that make guard workarounds unnecessary (C4), the historical-comment ban (C5),
  and a rule table in AGENTS.md pairing every rule with what enforces it; rules with nothing
  enforcing them move up a level or go.

### Status (2026-12-30)

The phase 1 code work is done: waves 1 to 3 are merged on `r41/harness`. Still open, and required
before the phase closes: the same-day pair of baseline runs, AMAZONIA's own review of the phase
diff (both wait for the NaviGator budget), then the PR, CI and the merge.

### Waves

1. W1-0 baseline; W1-1 action registry (C1, C7 for the effect table); W1-2 specs-digest
   fixture + historical-comment check with ratchet + one CI-gates script (C2, C5, C6).
2. Boundaries and re-export/patch-point ban (C4); freeze check (C3); derived lists for
   check_distribution and trace (C7); event lifecycle in EventBus (C8); bare-raise message (C9).
3. Comment cleanup to strict mode; AGENTS.md rule table; proofs for every check; then the
   supervisor's review, AMAZONIA's own review of the diff, the Step 0 re-run, PR, CI, merge.

## Phase 2 outline (briefed after phase 1 merges)

1. Credential scoping per route (endpoint + model, or a named alias) with migration of
   endpoint-scoped keys and stable or migrated approval fingerprints; the Gemma vision route
   with a real model-check.
2. Hypothesis sandbox action: Docker, no network, read-only base, operator-chosen image,
   time/memory/output caps, receipts; effect class decided and classified in the same change.
3. Browser via CDP: accessibility snapshot text (Nemotron) and screenshots (Gemma);
   allowlisted URLs or local assets; an egress class with the literature taint rule; no
   logins, form submissions or executable downloads.
4. `verify-<surface>` skills (Launch, Doctor, Drive, Evidence, Cleanup, `features/`), one for
   AMAZONIA itself and one for research projects; a generated skill counts only after one
   end-to-end run whose evidence survives cleanup.
5. A reviewer in a fresh context on a different model for every output type, with
   checklists and its own evidence; a failed review blocks "verified".
6. Owner corrections become enforced checks (highest level first) before any memory note.
7. Skill evals: rubric, runs in neutrally named folders on Nemotron, judged by Gemma,
   starting with literature-review, verification and the verify-* skills.
8. Supervisor review, AMAZONIA's own review, Step 0 re-run against the baseline, PR, merge.

## Final report

What each phase changed (mistake-class table and rule table), before/after metrics on real
Nemotron, eval scores, merged PR links, known limitations and the decisions only the owner
can make.
