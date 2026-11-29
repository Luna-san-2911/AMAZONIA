# Three Memory Domains and Evolution Review

AMAZONIA deliberately keeps three types of memory separate.

| Domain | Authority | Purpose | Automatic external upload |
|---|---|---|---|
| Scientific | Home Obsidian vault | biological hypotheses, literature, decisions, artifacts | No |
| Development | GitHub and optional Entire | coding sessions, change intent, reviewer findings, history | Off by default |
| Behavioral | Host-local telemetry ledger | numeric status, failures and performance evidence | No |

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
