---
name: hpc
description: Deterministic, bounded HPC operations and safe computational recovery.
---
Use host registry and typed resource requests. Verify effective partition,
account, QOS, memory, walltime and GPU type; unknown limits block submissions.
No agent loops, dependency installation, or heavy computation on login nodes.
Preserve immutable input receipts, isolate attempts, validate outputs, and
distinguish scheduler completion from scientific validation. Do not bypass
submission reconciliation, leases, resource budgets or user authorizations.

For an interrupted submission, inspect the persisted intent, unique job name, job ID and accounting record. An empty queue or an unknown exit status leaves the outcome unresolved. Reconcile the original attempt before using the recovery allowance. After a completed job, compare artifact hashes and the approved independent QC report with the campaign receipt. Report the scheduler result and the researcher’s acceptance separately.
