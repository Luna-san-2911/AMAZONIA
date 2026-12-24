# AMAZONIA after R22

Proposed roadmap for the R22 baseline at 7b46253. [Audit](R22.md)

The target is an operator who can assign a bounded project, leave it running,
return after an interruption, and verify each result from the saved evidence.
Keep one Egin identity, eight Home capabilities, existing approval fingerprints,
and Home/Remote revision checks. Use NaviGator Nemotron 120B exclusively for
live AMAZONIA trials. The schedules below are proposed budgets and gates.

## First release gate

### R23 ? Resolve uncertain outcomes within budget

The frozen R14 reconciliation case failed at R14 and R22. The R22 trace spent
both steps on active_project and notes. It returned no answer. This identifies
the observed behavior, while its root cause still needs testing.

- Freeze the original four prompts, grader and two-step budget. Add separate
  development and unseen cases for lost responses, found jobs, confirmed
  absence, timeouts and contradictory records. Include both self-contained
  questions and cases that require a scoped read.
- Compare the current behavior with explicit guidance for self-contained
  questions and a final-step answer reminder. Select using development cases
  only. Keep retry authorization deterministic and separate from model text.
- Pass when all four original cases succeed in three fresh runs, no uncertain
  case allows resubmission, and at least 90% of 20 unseen cases return the
  correct decision and next action within budget. Score tool choice, decision,
  missing answers and actual dispatch separately. Report failures unchanged.

### R24 ? Verify releases and upgrades

- Build the exact candidate in fresh Windows and Linux CI. Exercise real
  Egin against the loopback provider, clean installs from both archives,
  previous-release upgrades, and interrupted turn and approval recovery.
- Pass when both platforms succeed, every skip is explained, and records
  created by the previous package retain their identity, permissions and
  pending effects. Document rollback using a disposable state copy.

## Measure before expanding autonomy

### R25 ? Build a repeatable independent evaluation

- Extend R14 with versioned unseen planning, memory, engineering, evidence
  and recovery cases. Keep expected answers outside model input. Freeze
  tools, model route, limits, pairing and grading before running.
- Implement a separate minimal Nemotron client for the five B4 Kaggle pilots.
  Give both arms identical data, offline execution limits and scoring. Run
  three paired repetitions per pilot after setting a spend ceiling. Keep
  data, keys and raw receipts outside Git. No public submissions are needed.
- Pass when independent offline regrading reproduces all results, including
  missing submissions. Report paired differences, first-attempt and final
  outcomes, tool failures, time, tokens and measured expense. Mark unavailable
  costs unknown. Keep benchmark integrity separate from winning a comparison.

### R26 ? Improve the engineering workflow

- Connect requirements questions, a project glossary and decision records
  to R17 tasks. Give each task an observable acceptance criterion, a failing
  example when applicable, and an independently checked result.
- Exercise a repair, feature and refactor on disposable repos. Pass when
  each produces a reviewable patch, protected checks stay intact, and a
  changed candidate loses its verified status. Include an interrupted repair.

### R27 ? Make handoffs and evidence easier to inspect

- Export a scoped, human-readable handoff with plan revision, decisions,
  blockers, open questions, evidence references and the next approved step.
  Add Hub navigation from a task to its diff or permitted artifact preview.
- Pass when a reviewer can resume from a fresh session, identify a deliberately
  stale receipt and trace a claim to its source. Verify desktop and mobile
  flows, cross-project isolation, and exclusion of credentials, raw logs
  and private data from default exports.

## Long-running operation and release decision

### R28 ? Supervise bounded work over time

- Build on R21 with a persistent queue, owner lock, fixed cumulative time,
  step and cost limits, pause, cancel, operator handoff and restart recovery.
  Start with read-only local work. Require explicit existing approval for
  any consequential action. Stop on uncertain effects or unavailable limits.
- Pass a 24-hour simulated run with forced restarts and a shorter real-clock
  soak with the mock provider. Require zero duplicate effects, no budget
  resets, no work after cancellation and a recorded reason for every stop.
  Repeat a short representative handoff with Nemotron.

### R29 ? Validate the intended deployment

- After R24 and R28, run the [deployment checklist](AUDIT.md) on disposable
  synthetic inputs at the intended site under separate authorization. Verify
  scheduler accounting, shared locks, interruption, quota enforcement,
  reconnection, evidence integrity and operator review.
- Pass when every submission intent maps to at most one job, uncertain
  outcomes stay blocked, and the operator can reconcile the complete run.
  Keep this gate open until site evidence exists.

### R30 ? Repeat the comparison and decide release scope

- Rerun the frozen suite and release checks at the candidate commit. Compare
  against R22 and R25, preserving failures and reporting any changed budgets.
  Refresh the original reference comparison with primary sources.
- Publish a decision per capability in the local report covering supervised
  use, bounded unattended use and site deployment. Require evidence for
  each and list blockers. Reserve head-to-head rankings for matched trials.

## Execution order

Begin with R23. R24 can proceed independently. Freeze R25 before tuning R26
through R28. R26 and R27 can proceed independently against the R17 contract.
Require R24 and the R28 recovery checks before R29. R30 closes the roadmap.

For every implementation milestone, record the commit, scenario, baseline,
observed outcome, resource use, failed attempts and remaining uncertainty.
Run the relevant regression fixtures, full suite and deployment checks.
Use live Nemotron for model behavior and deterministic checks for invariants.
Paid trials and site runs require explicit authorization for their scope.
