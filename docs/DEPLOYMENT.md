# Deployment checklist — NOT production-certified

**Home**: Python 3.11/3.12, Git, provider credentials, Deep Agents and
LangGraph SQLite dependencies, local user-only state and an Obsidian-compatible
vault. Install with `pip install -e ".[agents,test]"` and run
`amazonia chat`. Use `AMAZONIA_MODEL` or `--model`.

**Remote**: provision an SSH config alias and trusted known_hosts. Register a
pinned AMAZONIA Git commit, approved project roots, account/QOS, partition
ceilings and accessible state directory. Bootstrap uses lightweight login-node
SSH solely to submit an approved compute-node installation job. The compute
allocation runs Git checkout, Python venv install and system discovery.

Before ANY real cluster launch:

1. Obtain institutional approval for compute-only execution and identify
   usable partitions, accounts, QOS, GPU GRES and walltimes.
2. Prove shared-storage atomic mkdir, replace, directory fsync and lock
   visibility from separate compute nodes, and investigate purge/quota limits.
3. Verify `squeue`, `sacct`, `sbatch`, account permissions and a simple
   success/failure/time-out test job; do not assume the scheduler simulator
   reflects the host's exact state semantics.
4. Secure private Git repository installation via approved compute-node
   credentials or offline wheels; do not embed credentials in scripts.
5. Establish a vetted, externally enforced `AMAZONIA_PI_SANDBOX` wrapper that
   isolates credentials, filesystem mounts, network and resources. This
   repository does not implement an OS security boundary.
6. Validate the afterany successor chain, SLURM job ID reconciliation and
   owner-lock recovery under real kills, eviction and account outages.
7. Confirm independent scientific QC and provenance on real research data,
   including long-running campaigns and cross-campaign dependencies.
8. Pin and audit optional external tool versions before enabling Evolution,
   Entire ingestion or scientific illustration generation.

The project deliberately fails closed on unsupported host profiles, ambiguous
submission outcomes, stale owner locks, unknown artifacts and unverified
scientific acceptance. No scripts should be run on HiPerGator merely because
GitHub CI is green.

**Entire**: GitHub synchronization may mirror PRs, but it does not create
native coding-session checkpoints from connector-based GitHub writes. Use
an authenticated local Entire-enabled Pi installation when available.

**Evolution**: ShinkaEvolve's `max_api_costs` is not a hard financial cap;
external quota enforcement is mandatory. No unattended production upgrades
or merges are authorized by this repository.

## Approved recurring Evolution on Home

An Evolution policy is first proposed and approved through `amazonia chat`,
then bound to a pinned `initial.py` seed and `evaluate.py` evaluator with
`schedule_evolution`. Each run requires a separately validated
`AMAZONIA_EVOLUTION_SANDBOX` executable that enforces real CPU/memory/network,
credential and **hard API billing** limits. Merely setting an environment
variable does not certify a sandbox. ShinkaEvolve's internal cost limit is
not a hard cap. Candidates are unverified and never auto-merged.

The deterministic internal trigger is:

```bash
/absolute/home/venv/bin/amazonia _evolution_tick --state /absolute/home/.amazonia
```

A user-authorized OS scheduler (Linux systemd user timer, macOS launchd or
Windows Task Scheduler) can invoke this on Home. Scheduling is opt-in, not
installed automatically. It cannot execute while Home is powered off.
A failed or interrupted activation remains in `needs_reconciliation` and
must not be automatically retried. This separation preserves bounded spend.

## Development and GitHub review

The first integrated branch is `amazonia/distributed-foundation`, reviewed
through a draft GitHub PR. CI tests Python 3.11, 3.12 and 3.13, a separately
installed Deep Agents runtime, mock SLURM failure injection and the
published wheel's packaged skills. These tests **do not** establish live
cluster compatibility or independent scientific validation. Entire can
observe mirrored GitHub changes if synchronization is enabled, but native
coding checkpoints require authenticated Entire-enabled coding sessions.


## Host-wide concurrency and references

Set `policy.max_active_steps` to an explicit positive integer after confirming
Slurm submission limits, user concurrency and resource requirements. If absent,
AMAZONIA conservatively permits only **one active scientific step across all
campaigns on a host**, even when an individual campaign allows parallelism.
Controller allocations and prequeued successors still count separately toward
Slurm quotas; this is not a substitute for confirmed site policy. Shared-state
locking must be validated across distinct compute nodes.

Raw reference sequences, read-only VCFs, GFFs and other existing source files
can be registered using an approved `register_input` action. AMAZONIA first
persists the registration request, then schedules a compute-node-only SHA256
pass. The result is an immutable source artifact receipt. Every consuming
campaign rechecks the input hash, and a changed file blocks consumption rather
than silently using a different version. Avoid registering live files that
other processes are writing.

## Independent scientific QC and one-time approval

A scientific campaign may include a `qc_plan` in the one initial
`submit_campaign` authorization. Its validator Python path must be under an
approved root but outside the campaign workspace; include its SHA256,
dedicated CPU resources and every finite scientific threshold. The plan is
immutable per campaign ID. Its resource allocation is reserved from the
original CPU/GPU-minute budget.

At technical completion the remote controller submits the independent QC
allocation without a second approval. The validator receives a JSON manifest
listing versioned campaign artifact identifiers, verified paths and hashes,
and must write an independent JSON report with an `artifacts` hash mapping
and numeric `metrics`. The runtime recomputes metric thresholds and checks
the evaluator and artifacts before/after execution, all on a compute node.
QC must report success, and Slurm must confirm COMPLETED exit 0:0.

The trusted Home approval UI displays the actual QC metric values,
comparison thresholds, evaluator hash and report hash before separately
requesting scientific acceptance. It is not enough to write a statement that
QC passed. A campaign with no approved QC plan cannot be scientifically
accepted until a distinct explicit QC plan is registered and completed.

View the audit and final requirements in [Integrated audit](AUDIT.md).

## Entire and agent debugging

`entire enable` and `entire status` are the real local CLI setup commands
for supported agent integrations. A GitHub mirror is not an agent-session
instrumentation system. To capture Pi sessions, first review the Entire
extension produced in the authorized worktree, pin its SHA256 and enable
`capture_entire=true` in a separately approved task. AMAZONIA refuses
capture when the CLI reports Entire disabled. Authorize Core's read-only Trail
inspection **per project** using `authorize_entire_review`; its global
activity feed is not exposed to Core.

Core, Scout, remote workers and ShinkaEvolve are not natively captured in
Entire merely because the CLI is installed. Their compact status, timing and
failure information goes to AMAZONIA's local telemetry events, available
through a bounded `agent_activity` tool. If the event ledger is corrupt, an
approved action's authoritative success receipt must not be rewritten as
failure; an audit warning is preserved instead.

For scientific confidentiality, verify Entire checkpoint destination,
retention policy, automatic push and transcript contents before uploading
sessions to a remote service.
