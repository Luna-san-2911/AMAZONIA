# AMAZONIA integrated audit and production gates

Scope: Home/Remote control plane, scientific campaigns, evidence, Pi, Entire,
Evolution, security and distributed state. This document is a source audit and
simulated-test record, **not** evidence of live deployment certification.

## Confirmed code-level safeguards

| Area | Enforced behavior |
| --- | --- |
| Scientific validity | A pinned independent Python QC evaluator, approved threshold criteria and artifact SHA256 receipts are verified on a scheduled compute allocation. Text-only acceptance is blocked. |
| SLURM acceptance | Independently passing QC is not accepted until its registered Slurm allocation reports COMPLETED with exit 0:0. Human signoff is additional. |
| One-time campaign consent | QC plan is fingerprinted with the original research campaign proposal; CPU/GPU minutes for the planned QC job are reserved within the finite approved campaign budget. |
| Compute-only data I/O | Scientific QC and large-file SHA256 run within compute allocations, not the login-node RPC. |
| Controller ownership | A bounded wait handles jobs starting before sbatch receipts persist. Unknown or PREEMPTED scheduler states never become invented success. Owner reconciliation requires accounted terminal jobs. |
| Host concurrency | Campaign scientific steps, QC and source-data hashing use one shared admission lock. Unknown auxiliary jobs consume capacity conservatively. |
| Home/Remote revision | SSH responses and remote operations require exact installed Git revision and state-schema compatibility; no silent updates to an active installation. |
| Evolution | Reviewed objectives, evaluation contracts and resource budgets are immutable by policy ID; future scheduling can be paused separately. No candidate is automatically promoted or merged. |
| Entire | Pi capture is opt-in for each task. Worktree hooks must be enabled and a reviewed extension hash pinned; only explicitly authorized project Trails can be read by Core. No fabricated agent checkpoints. |
| Git confidentiality | Pi/Entire worktree metadata, private development session paths and common genomic data formats are blocked from ordinary PR publication. |
| Agent observability | Numeric/status-only local event ledger, bounded activity reader, and separate audit-failure warnings. No prompts or biological data in operational event payloads. |

## Explicit limitations and unresolved external prerequisites

- A green CI run is **not** proof of absent bugs, safe execution of arbitrary generated shell code, or scientifically correct interpretations.
- Real SLURM integration, controller kill/requeue, multi-node lock semantics and quota/QOS/partition handling must be tested from the actual intended cluster.
- An audited OS-enforced Pi sandbox is still required. Environment variables and Pi tool lists are **not** an isolation boundary.
- ShinkaEvolve needs a separate enforced spending ceiling, protected holdout evaluator and network/credential isolation; its internal cost setting is not a hard account limit.
- Entire’s CLI may capture **supported local Pi coding sessions** and associate them with Git commits/Trails when enabled. It does not automatically instrument ShinkaEvolve internals, every Core/Scout reasoning turn or Slurm jobs. Use the privacy-limited local ledger for those. Authenticated Entire setup and actual checkpoint appearance must be verified locally.
- Independent scientific QC evaluates the criteria in the *approved* validator, and cannot prove the chosen criteria are biologically adequate. Researchers must review standards, thresholds and controls before campaign approval.
- Cross-cluster artifact transfer, deployment migration and unmanaged external programs remain blocked where state cannot be reconciled. Existing alpha data require explicit migration before upgrading to a schema-bound runtime.
- Some arbitrary raw command steps are user-approved and require appropriate host permissions; they are not equivalent to fully sandboxed model-generated coding tasks.

## Deployment acceptance checklist

1. Clone exact reviewed main SHA into a fresh **Home** virtual environment and run CI-equivalent tests.
2. Validate the authorized user's SSH alias and known_hosts, account/QOS, allowed partition/GPU GRES and cluster network policies.
3. Confirm atomic mkdir, rename and fsync semantics **between compute nodes on the actual filesystem**; test lock ownership, process kills and restored job accounting.
4. Install reviewed external Pi and Evolution sandboxes, hard budgets, software versions and credential scopes.
5. Enable Entire in a local authorized Git worktree, verify `entire status`, and test one approved Pi session and its genuine checkpoint. Verify redaction and repository destinations.
6. Run a disposable synthetic Slurm campaign, kill controller at varied stages, verify successor attempts, upper resource bounds, paused/resumed state and no duplicated submission.
7. Exercise source-input SHA256, independent QC success/failure/tampering and a second dependent campaign consuming only accepted artifacts.
8. Compare a representative actual genomic analysis with an independently validated scientific pipeline and manually inspect the QC contract.
9. Verify Home/Remote revision/schema receipts, Obsidian synchronization, offline host behavior, and restoration from persisted failures.
10. Only after these pass, promote from alpha toward production. Do not silently override QC or force-recover ambiguous jobs.

## Release decision

The current reviewed source can be considered preproduction only after its
exact-commit GitHub Actions run is successful. That is distinct from authorization to run
unattended scientific campaigns on institutional HPC. Production readiness
requires the external acceptance checks above.
