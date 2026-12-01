# Three Memory Domains and Evolution Review

AMAZONIA deliberately keeps three types of memory separate.

| Domain | Authority | Purpose | Automatic external upload |
|---|---|---|---|
| Scientific | Home Obsidian vault | biological hypotheses, literature, decisions, artifacts | No |
| Development | GitHub and optional Entire | coding sessions, change intent, reviewer findings, history | Off by default |
| Behavioral | Host-local telemetry ledger | numeric status, failures and performance evidence | No |

## Persistent project continuity (local-first)

Home keeps three separate memory domains: scientific/project knowledge in a
local Obsidian-compatible Markdown vault, coding evidence in Git/optional Entire,
and operational metrics in a local, tamper-evident ledger.

AMAZONIA maintains an **evidence-linked project index** after an approved action
has completed and its outcome has been durably recorded. The companion view
`Projects/<project>/_AMAZONIA/Status.md` contains bounded status, event references
and validated recovery candidates. This is a *derived status view*, not the
authority for live HPC jobs or scientific QC. Changes to human-owned notes are
never overwritten. A manually modified generated view is protected and
requires reconciliation; indexing errors never trigger repetition of an
already-completed external operation.

A scoped model tool call to `read_context(scope="focus", project="...")` may select the current conversational project. AMAZONIA commits that choice only after a successful matched tool result and a completed graph checkpoint; no regex-based intent classifier is used. The session focus is separate from memory receipts and cannot grant permissions.

When a chat question explicitly names one known project, AMAZONIA injects
at most **1,400 characters** of evidence-linked project context. Otherwise
it offers a **short, one-time index of project IDs** (no project details),
so the LLM can decide what to retrieve using `read_context(scope="brief")`
or `read_context(scope="notes")`. This replaces English/regex keyword
routing for phrases such as "resume" or "again". Context is not repeated
until its digest changes; acknowledgements follow successful model
checkpointing. Detailed Obsidian searches remain explicitly requested.

A failed action is not automatically proof of an error. Unknown SSH outcomes
are marked **unconfirmed**. A reusable recovery candidate requires at least
two separately recorded failures in the same scoped task and a later
independently verified successful test. Even then, no scientific diagnosis
or generalizable root cause is assumed.

For remote HPC work, the only shared context is a **project-specific snapshot**
of at most **900 characters** included in the human-reviewed, fingerprinted
campaign contract. No Obsidian vault is copied to a cluster. Remote workers
publish bounded, scoped observations. The approved `sync_memory` action
fetches only named projects (at most 24 updates per batch), stores local notes,
and acknowledges each update; interrupted imports are replay-safe. Sync can be
called again to fetch another batch. No automatic external uploads or
third-party memory service are enabled.

**Obsidian**: the seven official skills from obsidianmd/obsidian-skills are pinned
to upstream commit `9c9560a870fd490b0e1a847f2c8401a50e2d931d` and vendored
under their MIT license, with supporting references. Reading a skill does not
authorize executing Obsidian CLI, Headless sync or other downloaded programs.
The Home vault remains authoritative; remote HPC campaigns use only scoped
memory observations with acknowledgement.

**Entire**: review of existing Trails is read-only by default via
`entire trail show`, `entire trail finding` and `entire status` when an
authenticated CLI is configured. Entire is the development review interface,
*not* an optimization engine. For native Pi capture, the researcher must
approve `capture_entire=true` for that task, install the Entire CLI and enable
its Pi hooks in the authorized worktree, then independently verify its generated
`.pi/extensions/entire/index.ts`. Configure the expected SHA256 through
`AMAZONIA_ENTIRE_EXTENSION_SHA256`. AMAZONIA loads that one extension explicitly
while leaving unrelated extensions disabled. The coding sandbox must permit
only approved operations and session paths. Pi session capture itself
does not prove a checkpoint or Trail exists. User must review potential
confidential research content, outgoing sessions and Git checkpoints before
upload; Entire's redaction is best-effort.

**Behavioral**: status and numeric metrics remain in the local
SHA256-linked ledger. LangSmith/Agent Lake are optional evidence sources for
diagnosing recurring behavioral failures, not a mandatory always-on agent.
Never send private biological data, prompts, credentials or identifiers
to external monitoring automatically. Agent Lake and Engine are not currently
authenticated APIs in this integration.

**Evolution** chooses mechanisms based on the task:
- Correct a defined bug with bounded Pi and regression tests.
- For a reproducible measurable performance benchmark with approved budget,
  allow isolated ShinkaEvolve candidate search.
- For repeated agent failures, consult local telemetry first, then optional
  Engine diagnostics if explicitly connected and authorized.
- For any proposed change to protected science, policies or benchmarks,
  demand independent review rather than optimizing it away.

All changes go through a reviewed GitHub PR, optionally surfaced as an
Entire Trail. Neither Entire findings nor Engine reports can authorize
merges, change scientific contracts or auto-promote evolved candidates.

External integrations and privacy settings are opt-in. Native Entire capture
requires real CLI credentials and sandbox verification, not just mirroring
the GitHub repository to entire.com.

## Scientific methods and Scout freshness

Home stores approved scientific methods in
`Projects/<project>/Methods/<method>-<revision>.md`, together with small
private Store records. Each captures exact species/ploidy/data applicability,
reviewed procedure, limitations, source dossier, review interval, and optional
independently passing Pi-test receipt. Records without verified technical
execution remain candidates. A tested record may be reused by Pi only when
Core supplies an exact applicability scope and locked current revision,
and the underlying literature review has not expired.

Scout reviews a bounded, read-only packet from an existing approved dossier.
Scout cannot initiate arbitrary web searches or update the vault; Core
requests a new, explicitly approved search when evidence is missing, stale,
or materially changed. These checks are **on demand** when needed, not a
background literature-monitoring service. Bibliographic metadata and test
results do not replace scientific QC or researcher acceptance.

Scientific notes and method history stay local in Home/Obsidian; they are not
automatically copied to the Git repo, Entire, or remote clusters. Entire is
still opt-in for native Pi development troubleshooting only.

## Monitoring and policy integrity

Entire CLI supports agent session capture for **supported coding harnesses**
and Trail review. The local AMAZONIA activity ledger records scoped runtime,
Scout and Evolution status without storing user prompts. The model may inspect
only explicitly approved project Trails; global Entire activity is not
automatically exposed.

Evolution policy IDs are immutable: editing the objective, target, cost or
evaluation limits requires a newly approved policy. `set_evolution_enabled`
pauses or resumes future scheduled work without modifying that contract or
implicitly cancelling an already running evaluation.

Optional telemetry writes must not turn successful external effects into
replayable failures. An independent warning notes diagnostic persistence gaps.


## Evolution external enforcement boundary

An AMAZONIA environment variable or executable wrapper path **does not**
establish a hard API spending limit or a sandbox. The Home launcher now
requires an Ed25519-signed contract from an **independently trusted external
enforcement auditor**, bound to the exact approved policy digest, model,
immutable seed/evaluator SHA256 digests, wrapper SHA256, evaluation ceiling,
dollar ceiling, signer identity and a 24-hour-or-shorter validity window.
The signed capabilities must attest provider-side metering, egress restricted
to that meter, credential isolation, and filesystem/process isolation.
The public trust key is stored in Home's private
`evolution_gate_trust/operator` record and the signed contract in
`evolution_gate_attestations/<policy_id>`. No model-facing action can enroll
these records. Any missing or mismatched evidence blocks the launcher
**before it loads credentials or spends model credits**. Internal Shinka
workers also require the persisted run ID, signed gate receipt, and exact
reserved campaign allowance; the old isolation environment variable alone
cannot enable a run.

This is a **verification hook**, not an in-process metering proxy or a
claim that a provider exposes a hard billing limit. The external auditor,
credential-scoped model gateway, and certified OS sandbox must exist
independently before unattended evolution can be enabled. In their absence
AMAZONIA fails closed, without touching the Shinka candidate pipeline or
automatically promoting code. Do not create self-signed attestation records
and describe them as independent certification.
