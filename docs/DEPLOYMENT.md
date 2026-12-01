# Deployment checklist — NOT production-certified

## Local account setup and readiness

The Home operator uses `amazonia setup` to configure the vault and accounts,
`amazonia ssh` for SSH-key-only connection and approved SLURM Remote
installation, and `amazonia chat` for all scientific and coding requests.
The separate `setup vault` and `setup ssh` shortcuts have been retired.
The cluster's host fingerprint must already match the user's verified
OpenSSH `known_hosts`; no automatic key enrollment or Duo flow is offered
by `amazonia ssh`. An SSH connection can be verified without an available
SLURM scheduler, but Remote installation then remains unavailable.
An installation with a SLURM job receipt is **submitted**, not yet certified
ready; later host status reconciles actual completion.

For trusted local code work, the researcher starts `amazonia chat` in the
relevant folder (or uses `--workspace /path/to/project`). This grants one
**session-only, workspace-scoped authority** for a maximum of 12 local actions,
1,800 seconds reserved time, and 600 seconds per task. Core reasons about the
request and may propose a generic `run_local_script` or eligible Pi `code_task`.
The trusted Home control plane executes those scoped operations without another
per-task approval and retains exact script SHA, argv and outcomes. No natural-
language phrase/regex selects tools or grants authority. Each session permission
expires when chat exits and cannot be extended by model/tool output.

Other effects (HPC, software installation, account changes, outside-workspace
code, publication and scientific acceptance) retain their separate approval
boundaries. `amazonia chat --read-only` disables automatic local execution.
Scripts execute with the Home OS user's permissions, **not in an isolated
sandbox**. The environment forwards only a minimal list of operational variables
and excludes provider/SSH credentials, but a trusted local script can still
access the user's files or make network requests under their OS permissions.
Never run untrusted local scripts. A script receipt is not scientific QC.


AMAZONIA uses **one guided setup** instead of a separate general check command:

- `amazonia setup` displays the **current Obsidian vault path** before asking
  whether to change it. If a new path is confirmed, the previous folder is
  preserved. Previously acknowledged scientific notes block an unreviewed
  vault migration.
- It configures the selected model and can offer to install and connect the
  pinned GitHub CLI, Obsidian Headless and Entire CLI with separate consent.
  Each optional account setup continues even if another fails; AMAZONIA
  never receives account passwords.
- The final setup stage automatically verifies dependency imports, package
  compatibility, selected model credentials, local Git, installed Pi and
  ShinkaEvolve runtimes, and the Obsidian vault. Missing essential components
  make setup exit nonzero. SSH and isolated offline tests are reported
  separately because they may be optional for local-only workflows.
- Setup performs a **bounded, read-only** provider connectivity probe using
  the selected model's provider. OpenAI and Anthropic model-list checks can
  authenticate, but Ollama Cloud's public catalog only establishes
  connectivity—it **does not** validate the user's API key. A transient
  provider/network failure is a warning, not proof of invalid credentials.
  **No model inference or potentially billable request is sent during setup.**
- Existing cloud keys can be reused from the operating system's credential
  vault and are shown only as **configured**, not as authenticated. Local
  Markdown memory needs no Obsidian account. Obsidian Sync and Entire session
  capture remain off until separately authorized.

Managed GitHub and Entire CLI downloads are pinned and checksum verified.
Failed or interrupted binary promotions restore an executable backup when
one is verified. Broken managed npm installs can be reconstructed from the
version-scoped managed directory only; vault files remain untouched. If
diagnostics show an unavailable checkout revision, verify local Git state
before assuming that `pip install -e` installed the latest commit.


**Home**: Python 3.11/3.12, Git, provider credentials, Deep Agents and
LangGraph SQLite dependencies, local user-only state and an Obsidian-compatible
vault. Install with `pip install -e ".[agents,test]"` and run
`amazonia chat`. Use `AMAZONIA_MODEL` or `--model`.

**Remote**: first configure a trusted SSH config alias and known_hosts in
Home. Register a pinned AMAZONIA Git revision, approved project roots,
account/QOS, partition ceilings and a user-owned state directory. Home builds
the release wheel and sends only the bounded SHA256-verified package over SSH
to the Remote's staging path. A one-time approved CPU SLURM allocation checks
the package hash, creates a virtual environment and installs it offline using
`pip --no-index --no-deps`, then configures the site and discovers resources.
Neither the login node nor compute nodes need a private GitHub token or
repository clone. The local workstation remains the permanent headquarters.

The Home registry distinguishes `stage_intent`, `stage_uncertain`,
`bootstrap_intent`, `bootstrap_uncertain`, `bootstrap_submitted` and
`ready`. A staged package can be resent idempotently with the exact hash.
An uncertain Slurm installation submission **must** be reconciled; AMAZONIA
never resubmits it just because the SSH response went missing. Existing
installations or incomplete virtual environments are preserved for inspection,
not silently deleted or overwritten. A verified Remote response must match
Home's headquarters identity, pinned Git revision and storage schema.

Before ANY real cluster launch:

1. Obtain institutional approval for compute-only execution and identify
   usable partitions, accounts, QOS, GPU GRES and walltimes.
2. Prove shared-storage atomic mkdir, replace, directory fsync and lock
   visibility from separate compute nodes, and investigate purge/quota limits.
3. Verify `squeue`, `sacct`, `sbatch`, account permissions and a simple
   success/failure/time-out test job; do not assume the scheduler simulator
   reflects the host's exact state semantics.
4. Verify local Git access to the private AMAZONIA repository, build the
   exact reviewed wheel on Home, and confirm SSH staging of that wheel with
   its SHA256. No GitHub token should be copied to the cluster.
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

## One local installation: Home installs and owns HPC Remote

On the workstation, from a reviewed and trusted Git checkout:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[agents]"
export AMAZONIA_MODEL="openai:YOUR_CONFIGURED_MODEL"
amazonia chat
```

Inside Home chat, request onboarding of the existing SSH alias for your
institution's cluster. The agent must present the complete `register_host`
proposal. Review the pinned revision and host resource policy, and approve
once. The Home process constructs the wheel from that exact immutable
revision and stages the package over SSH before submitting a Slurm
installation allocation. Provisioning and discovery may finish after
the SSH action returns; `status` reports whether the Remote is verified.

Example installation policy (illustrative **only**, not a claim that
HiPerGator has these exact account/QOS settings):

```json
{
  "host": {
    "id": "hpc-site",
    "ssh_alias": "my-reviewed-ssh-config-alias",
    "root": "/approved/user/storage/amazonia-remote",
    "revision": "FULL_40_CHARACTER_REVIEWED_COMMIT_SHA"
  },
  "roots": ["/approved/user/storage/science"],
  "resources": {
    "partition": "my-approved-cpu-partition",
    "cpus": 1, "memory_mb": 2048, "minutes": 30,
    "gpus": 0, "account": "my-confirmed-account",
    "qos": "my-confirmed-qos"
  },
  "policy": {
    "max_active_steps": 1,
    "partitions": {
      "my-approved-cpu-partition": {
        "cpus": 8, "memory_mb": 32000, "minutes": 120,
        "gpus": 0, "accounts": ["my-confirmed-account"],
        "qos": ["my-confirmed-qos"]
      }
    }
  }
}
```

The listed values are examples; do not copy them into production unchanged.
The Remote profile's runtime core does not require Deep Agents, Obsidian,
ShinkaEvolve or Entire to be installed cluster-wide. Optional Pi coding
workers additionally need a verified Pi CLI and OS-enforced sandbox in the
approved compute allocation. A Home machine that is disconnected cannot
guarantee cross-cluster ordering; the Remote's already approved finite
SLURM campaign may continue independently.

**Environment limitation:** a compute node must provide Python 3.11+ with
`venv` and `pip`, a working Slurm allocation, appropriate storage write
permissions, and whichever filesystem semantics are approved for state
locking. Cluster package mirrors are unnecessary for the base runtime.
Before scientific deployment, complete the explicit operational tests in
[AUDIT](AUDIT.md).

## Local sandbox preflight before cluster work

Pi is already bound to an operator-configured `AMAZONIA_PI_SANDBOX`; a Git
worktree alone is **not** OS isolation. A `code_task` may now include
`preflight_tests` (up to 12 explicit argv commands) and
`preflight_timeout` (seconds reserved within the same total timeout).
Pi may repair and rerun these tests while editing its isolated worktree.
When Pi finishes, Core independently executes the exact commands through the
same external sandbox and saves a versioned test receipt. Failure prevents
successful code-task completion; the worktree and evidence are preserved.

The sandbox wrapper must be installed and independently verified by the
operator, with filesystem, credentials, network and process isolation. These
preflight tests can detect syntax, local imports, unit tests, CLI arguments and
small fixture failures without touching real HPC. The approved test commands
must not submit jobs, access protected research data, install software on a
shared host, or depend on login-node privileges.

This is **not yet a mandatory scheduler submission gate**. Real cluster module
availability, GPU/ABI behavior, data scale, filesystem and SLURM parameters
still require a separate tiny compute-node compatibility test where needed.
An isolated test receipt does not establish scientific correctness and never
changes approved budgets or grants authority to submit a campaign.

## Mandatory compute-node preflight when declared

A production command step may include `preflight_tests` (1-12 explicit argv
commands) and `preflight_resources` (a small separately scheduled Slurm
allocation). This is a real compute-node job: it checks modules and package
versions in the target environment without running the full scientific
analysis. The immutable campaign approval includes both the tests and their
resources. The controller checks host-wide capacity and reserves sufficient
CPU/GPU minutes for both preflight and the production step before launch.
The worker checks the scheduler identity, records passing test evidence and
writes a fingerprint-bound receipt. The controller requires successful Slurm
accounting and the correct receipt before scheduling production. Unknown
accounting, failed tests, changed environments and missing receipts fail closed.

An explicitly preapproved missing-software alternative may be tested in a new
preflight allocation when within the retry and resource budgets. Otherwise
the task is preserved for diagnosis, not repeatedly resubmitted. Successful
scientific results still require independent QC and researcher acceptance.

This gate is **mandatory for steps that declare preflight tests**, but the
current research-alpha contract still permits steps without any preflight.
Completing an HPC campaign unattended requires site-specific verification of
filesystem locks, scheduler semantics, available tool modules and runtime
compatibility. No universal sandbox can reproduce every cluster's GPU,
network and shared filesystem setup. Do not use login nodes for large tests.

The coding task may also approve `max_preflight_repairs` (0-3, default 1).
After an independent sandbox test failure, Pi receives bounded failure
feedback, corrects the same worktree, and AMAZONIA reruns the tests without
extending the task timeout or demanding a new approval. Every test round and
Pi repair trace is retained. If corrections or time are exhausted, completion
is blocked and evidence is preserved.

## Verify the operator-installed coding sandbox

Use `amazonia sandbox-check` after setting `AMAZONIA_PI_SANDBOX` to an
absolute executable wrapper. It invokes that wrapper with an ephemeral work
folder, verifies writing inside the folder, then tests whether code can read
or modify a private canary outside the folder. A transparent pass-through
shell fails this check. A passing report records the wrapper SHA256 and the
limited filesystem probe results. It explicitly does **not** verify API
network egress, credential mounts or CPU/memory limits. Those remain separate
site/operator validations. The runtime never silently falls back to running
Pi directly if a wrapper is missing.
