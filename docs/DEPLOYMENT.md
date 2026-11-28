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
