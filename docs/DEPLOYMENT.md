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
