---
name: hpc
description: Deterministic, approved SLURM and direct tmux research execution and safe recovery.
---
Use host registry and typed resource requests. Verify effective partition,
account, QOS, memory, walltime and GPU type; unknown limits block submissions.
No agent loops, dependency installation, or heavy computation on login nodes.
Preserve immutable input receipts, isolate attempts, validate outputs, and
distinguish scheduler completion from scientific validation. Do not bypass
submission reconciliation, leases, resource budgets or user authorizations.

For an interrupted submission, inspect the persisted intent, unique job name, job ID and accounting record. An empty queue or an unknown exit status leaves the outcome unresolved. Reconcile the original attempt before using the recovery allowance. After a completed job, compare artifact hashes and the approved independent QC report with the campaign receipt. Report the scheduler result and the researcher’s acceptance separately.

Use `inspect_status` to check the host profile and `software_context` to check prerequisites before proposing an allocation. Propose one `authorize_project` grant for ongoing work or one `submit_campaign` for a finite campaign. Use the granted method, inputs, workspace and resource budget for covered jobs and bounded recoveries. Ask for a revised approval when any of those limits change. Use `action_history` to recover the recorded outcome of an approved Home action.

Execution mode is selected during SSH onboarding, never by the model. SLURM
is mandatory where site scheduling is available or required; do not use tmux
to bypass policy. Direct tmux is allowed only on an explicitly authorized
Linux server with approved resource and concurrency ceilings. It is not an
allocator. Never run as root or outside the approved project root. A vanished
session is not completion: require the matching durable exit receipt. Only the
trusted backend submits, cancels and resumes managed work. See
`references/execution-modes.md` for mode-specific constraints and recovery.
