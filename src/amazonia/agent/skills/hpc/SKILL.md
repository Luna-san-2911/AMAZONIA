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

Execution mode is selected deterministically during SSH onboarding, never by
the model. SLURM is mandatory on managed HPC/login nodes where site scheduling
is available or required; never use tmux to bypass partition/QOS policy.
Direct tmux execution is permitted only on an explicitly authorized Linux
server where the operator approves CPU, memory, GPU, project root and
concurrency ceilings. tmux keeps a single approved process alive across SSH
disconnects; it is not an allocator or a task scheduler. Do not run as root,
modify unrelated tmux sessions, infer free resources from total capacity or
execute outside an approved project root.

SLURM walltime is enforced by the scheduler. In direct tmux mode, scientific
commands have no mandatory execution walltime, but typed resource estimates,
resource reservations, project approvals, finite reasoning/model budgets,
bounded preflight tests, and independent QC remain mandatory. A vanished tmux
session is NOT completion. Completion requires the durable, matching exit
receipt; missing or conflicting evidence is UNKNOWN and prohibits automatic
resubmission or lock recovery. Only the trusted backend submits, cancels,
checks resource policy and resumes managed work. Read host execution policy
and existing receipts before recommending workload placement; do not generate
raw tmux, screen or sbatch commands in place of an approved action.
