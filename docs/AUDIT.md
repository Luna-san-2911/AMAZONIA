# AMAZONIA integrated audit and production gates

Scope: Home/Remote control plane, scientific campaigns, evidence, Egin, Entire,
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
| Entire | Existing authorized project Trails may be reviewed read-only. Explicitly authorized Git projects can capture Egin checkpoints locally with the Entire adapter. |
| Git confidentiality | Agent/Entire worktree metadata, private development session paths and common genomic data formats are blocked from ordinary PR publication. |
| Agent observability | Numeric/status-only local event ledger, bounded activity reader, and separate audit-failure warnings. No prompts or biological data in operational event payloads. |

## Explicit limitations and unresolved external prerequisites

- A green CI run is **not** proof of absent bugs, safe execution of arbitrary generated shell code, or scientifically correct interpretations.
- Real SLURM integration, controller kill/requeue, multi-node lock semantics and quota/QOS/partition handling must be tested from the actual intended cluster.
- Generated tests require audited OS isolation. Egin has no model-visible shell and rejects unlisted tool dispatch. The patched binary and the real provider/tool interface must pass exact-revision integration tests.
- ShinkaEvolve needs a separate enforced spending ceiling, protected holdout evaluator and network/credential isolation; its internal cost setting is not a hard account limit.
- Verify the optional Entire adapter and manual checkpoint-push policy on a disposable registered Git project before enabling capture.
- Independent scientific QC evaluates the criteria in the *approved* validator, and cannot prove the chosen criteria are biologically adequate. Researchers must review standards, thresholds and controls before campaign approval.
- Cross-cluster artifact transfer, deployment migration and unmanaged external programs remain blocked where state cannot be reconciled. Existing alpha data require explicit migration before upgrading to a schema-bound runtime.
- Some arbitrary raw command steps are user-approved and require appropriate host permissions; they are not equivalent to fully sandboxed model-generated coding tasks.

## Deployment acceptance checklist

1. Install the reviewed revision on Home and confirm native release checks. Provision any required local code-test isolation. Optional evolution also needs an independently certified budget and isolation gateway.
2. Verify the SSH host key and access, installation and project directories, SLURM binaries, account, partition, QOS, resource limits and compute-node network policy.
3. On disposable inputs, verify the staged wheel, exact Remote revision and state schema. Confirm shared-filesystem lock, atomic rename and fsync behavior across compute nodes.
4. Run a bounded synthetic campaign. Interrupt submission and controller execution. Confirm scheduler accounting, successor recovery, resource ceilings and a single job per submission intent.
5. Verify immutable inputs and outputs, independent QC failure and success, researcher acceptance and downstream consumption of accepted artifacts.
6. Disconnect and reconnect Home. Confirm replay-safe memory synchronization and separate conversation scope. Verify optional integration permissions and destinations if enabled.
7. Obtain separate approval for any real research data or paid provider testing. Validate the intended scientific workflow and review the QC criteria on the site before expanding use.

## Release decision

The current reviewed source can be considered preproduction only after its
exact-commit GitHub Actions run is successful. That is distinct from authorization to run
unattended scientific campaigns on institutional HPC. Production readiness
requires the external acceptance checks above.
