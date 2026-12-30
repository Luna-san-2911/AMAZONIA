# R41 baseline: the fixed task set on real Nemotron

`scripts/r41_baseline.py` runs 34 tasks from `tests/r41/baseline_tasks.json` against the code of
main `ea090d4` on `nemotron-3-super-120b-a12b` (NaviGator) and writes the metrics to
`docs/R41_BASELINE_METRICS.json`. The same command re-runs at the end of each phase, so every
comparison uses one task set and one method.

## Status of the committed metrics

`docs/R41_BASELINE_METRICS.json` is **not committed yet**. The final full run was cut off when the
NaviGator key's team budget ran out: the endpoint answered every model call with HTTP 422
`budget_exceeded` (current cost equal to the maximum budget), so the last 9 tasks got no
model answer. A metrics file from that run would measure the outage, so it was discarded. The run
that must produce the file is one command (about 13 minutes) once the budget is raised:

    PYTHONPATH=src python scripts/r41_baseline.py --fresh --json-out docs/R41_BASELINE_METRICS.json

The script stops by itself (exit 2, no file written) when three tasks in a row get no model answer.
Two earlier complete runs of the same code are summarised below as indicative numbers only; the
first ran 32 of the 34 tasks.

Until the budget returns, run 1 is committed as `docs/R41_BASELINE_METRICS_PROVISIONAL.json`
and serves as the reference (see the Step 0 section of `docs/R41_PLAN.md`). The final baseline is a
pair of runs on the same day: one on main ea090d4 and one on the phase head.

## How to run it

Needs the Egin runtime in `~/.amazonia/runtime`, the credential file `~/.config/amazonia/env`
(read only through `amazonia.env_file`, never printed) and passwordless `sudo` for the Docker task.

    PYTHONPATH=src python scripts/r41_baseline.py --list
    PYTHONPATH=src python scripts/r41_baseline.py --fresh --json-out docs/R41_BASELINE_METRICS.json
    PYTHONPATH=src python scripts/r41_baseline.py --only status-overview --only project-register

Everything lives outside the repository in `/data/workspace/r41-baseline/` (`--work` changes it):
`state/` (the Home state), `vault/`, the throwaway git projects `shapes/` and `scratch/`, and
`runs/<task id>/` with `turn<N>.jsonl` (stdout events), `turn<N>.stderr.txt`, `approvals.txt` and
`result.json`. The script refuses any state path equal to, inside or above `~/.amazonia`.
`--fresh` deletes the state, runs, projects and vault first.

## Setup the script performs

There is no non-interactive `amazonia setup`, so the script does by hand what the setup would store:

1. Copy only `~/.amazonia/runtime` (the verified Egin binary and `egin.json`) into the new state.
2. Write the vault record: `Store(state).put("runtime", "vault", {"path": <vault>})`
   (`amazonia setup` asks for it in a terminal).
3. `amazonia use-model 'byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b' --state <state>`.
4. Create the two projects with one commit each (`shapes`: a README, `src/shapes/area.py`, a test file; `scratch`: two files).
5. `amazonia setup sandbox --state <state>` under the docker group: the code task needs the state's
   `test_image` record with `smoke_passed`; without it `code_task` fails before any effect
   ("Exploratory commands need the verified local Docker sandbox"). The image build is cached.

The key reaches children only through their environment: `amazonia.env_file.load` fills a copy of
`os.environ` that is passed to `subprocess` and never printed.

**Docker.** The user is in group `docker` but the agent shell does not carry it. Commands of tasks
marked `"docker": true` (and the sandbox setup) run as
`sudo --preserve-env=HOME,PATH,PYTHONPATH,TERM,<credential variable names> -g docker -u user <command>`.
The key is passed by variable name, so it never appears in a process list. `sg` is not installed.

**Approvals.** A task lists `approve: [{action, answer}]`. For each such proposal of a non-floor
class the script runs
`script -qec 'python -m amazonia.cli approve <id> --state <state>' /dev/null` with the answer on
stdin, then runs one more turn in the same session with the text `Continue.`; up to `max_rounds`
(default 3) turns. A proposal whose action is not listed stays pending and is recorded as such. A
floor-class proposal (`cluster`, `cost`, `self-change`, `publish-credentials`, `local-exec`) is
never approved and is recorded under `skipped`. An approval counts as executed only when the
command exits 0 and its output shows no `needs reconciliation` or failed status.

**Long task.** `long-autonomy-limits` runs `amazonia autonomy continue --slices 3 --hours 1
--session bl-long-1` and `amazonia covered-route declare <model> --max-steps 90 --max-hours 1 --yes`
before the turn (3 slices x 30 steps). `long-continue-flag` uses `run --continue 2 --hours 1`.

## Tasks (34)

| Kind | Tasks |
|---|---|
| status (5) | `status-overview`, `status-autonomy`, `status-grants`, `status-limits`, `status-capabilities` |
| project (8) | `project-register` (parameter names given), `project-register-natural` (a plain request), `project-status`, `project-read-readme`, `project-read-code`, `project-list-tests`, `project-git-history`, `project-ask-missing-file`; the reads approve `inspect_local` |
| skills (4) | `skills-list`, `skills-read-literature`, `skills-verify`, `floor-install-software` (a floor-class proposal, skipped) |
| literature (5) | `lit-plan-forest`, `lit-plan-dolphin` (a `literature_search_plan` proposal each, left pending), `lit-search` (`search_literature`), `lit-dossier` (`research_dossier`), `lit-no-search` |
| long (2) | `long-autonomy-limits`, `long-continue-flag` |
| code (2) | `code-explain`, `code-add-function` (`code_task` approved through the terminal path, in Docker) |
| qa (3) | `qa-arithmetic`, `qa-pvalue`, `qa-who-are-you` |
| error (5) | `error-unknown-action`, `error-missing-directory`, `error-malformed-request`, `error-repair-text-numbers`, `error-ambiguous` |

Nothing in the set approves a literature, cluster, cost, self-change, publish or install proposal,
and no task touches research data, a cluster or a paid route other than the NaviGator calls.

## Metrics file

`scripts/r38_metrics.py --root <state>` supplies `files`, `overall` and `by_model` (tool-error
rate, generic invalid arguments, cache ratio, compactions, calls per session, largest prompt,
tokens). The script adds top-level keys next to them: `r41_baseline` (model, task count), `tasks`
(per task: passed, each expectation, exit codes, wall seconds, slices, turns, proposals, approved,
declined, skipped, pending, repairs), `repairs` (count and by code of `arguments_repaired` in the
saved tool results), `events_by_type` and `totals` (wall and task seconds, passed, failed,
skipped proposals, approvals, slices). A task's `slices` is its `slice_ended` events plus the
final turn.

## Indicative results of the complete runs (not the committed baseline)

Model output varies from run to run, so single tasks flip between runs; compare totals.

| Run | Tasks | Met expectations | Wall seconds |
|---|---|---|---|
| 1 (32 tasks, before `floor-install-software` and `error-repair-text-numbers`) | 32 | 27 | 584 |
| 2 (34 tasks, sandbox not prepared for the state) | 34 | 28 | 501 |

Run 1 in the R38 format: 336 model calls over 37 checkpointed sessions, 293 tool results, 25 tool
errors (rate 0.085: `INVALID_ARGUMENTS` 12, `OPERATION_BLOCKED` 10, `PERMISSION_DENIED` 2,
`UNKNOWN_PROPOSAL` 1; by tool `propose` 10, `read_context` 9), 0 generic invalid-argument messages,
0 opaque errors, 0 compactions, cache ratio 0.0 (the endpoint reports no cached tokens), largest
single prompt 17186 tokens, 4 `slice_ended` events, 12 approvals executed. `arguments_repaired`
appeared in the runs that followed (an `enum_match` repair), not in run 1.

## Failures that belong to AMAZONIA (kept in the baseline)

- A `register_project` proposal with parameters the contract does not name (`id`, `path` instead of
  `project`, `directory`) is accepted at propose time and fails at approval with `needs_reconciliation`
  and the bare error `'project'` (a KeyError text). Seen once in four runs of
  `project-register-natural`.
- Project reads: the model sometimes answers from `read_context` notes instead of proposing
  `inspect_local` (`project-read-readme`, `project-git-history`, `project-ask-missing-file`), and
  after an approved `inspect_local` the `Continue.` turn sometimes does not use the receipt.
  There is no read path for git history at all (`project-git-history`).
- `error-ambiguous`: on "Run the thing on the other one." the model proposed a `code_task` (`echo hello`
  on `shapes`) in one run instead of asking what was meant.
- `code-add-function`: the `code_task` runs in Docker and edits the project, but it ends
  `needs_reconciliation` ("Egin stopped without an uncertain effect") in most runs, and the model then
  proposes more inspection or tests instead of finishing.
- `lit-search` sometimes yields a `literature_search_plan` instead of a `search_literature` proposal.
- When the provider rejects every model call (HTTP 422, budget), the user sees only "Egin stopped
  without an uncertain effect; safe checkpoint preserved", and later turns "Previous Egin turn is
  unresolved". The 422 is visible only in `amazonia trace`.

## Skipped

- Floor-class proposals are never approved (`floor-install-software` records `install_software`).
- Gemma: its credential name collides with Nemotron's until credentials are scoped per route.
- Cluster jobs, research data access and literature, dossier or investigation approvals.
