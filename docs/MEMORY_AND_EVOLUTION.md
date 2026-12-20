# Three Memory Domains and Evolution Review

AMAZONIA deliberately keeps three types of memory separate.

| Domain | Authority | Purpose | Automatic external upload |
|---|---|---|---|
| Scientific | Home Obsidian vault | biological hypotheses, literature, decisions, artifacts | No |
| Development | GitHub and optional Entire | coding sessions, change intent, reviewer findings, history | Off by default |
| Behavioral | Host-local telemetry ledger | numeric status, failures and performance evidence | No |

## Dynamic Obsidian knowledge and reuse

The Obsidian-compatible vault is AMAZONIA's persistent scientific knowledge
surface, not merely a human notebook. Runtime authorization, HPC accounting and
immutable scientific receipts remain authoritative in the private Store. The
vault contains original project observations plus safely rebuilt current views;
changing a Markdown file cannot authorize a scientific action.

A bounded lookup through the existing read_context tool supports:

- read_context(scope="notes", project="blueberry", query="catalog"): browse
  scoped source previews; follow the returned catalog offset and let Egin
  choose which source to inspect by meaning.
- read_context(scope="notes", project="blueberry", query="VCF"): literal, short,
  source-labeled excerpts from only that project's vault subtree.
- read_context(scope="notes", query="VCF"): a *shared* Knowledge search, not
  a search of other projects' private notes.
- read_context(scope="notes", project="blueberry",
  query="path:Projects/blueberry/_AMAZONIA/Status.md"): one source in detail.

A blank project query returns bounded current Status and up to two recent
nonduplicate source-labeled observations, rather than indiscriminately reading
all observations. Searches skip archived/superseded
notes. Explicit literal searches return matching snippets without tokenization
or relevance ranking. Follow the returned `search:<offset>:<literal>` or
`catalog:<offset>` query to continue a bounded scan. Egin judges which notes
apply. Researchers may
use Obsidian properties and links without requiring Obsidian desktop or a
second memory database.

**Consolidation:** Imported HPC/user observations remain independently
acknowledgeable. Identical content for the same project/campaign/outcome is
saved once; later matching update IDs receive a small reference note, and
each retains its own delivery receipt. The existing evidence-linked project
status is updated from approved receipts. When one technical task has at least
two recorded failures followed by independently verified success, AMAZONIA
rebuilds Knowledge/Technical Recoveries.md. This is a provenance index
for cross-project *consideration*, not proof of root cause, portable code or
scientific applicability. Before reusing code, compare the tested worktree,
version, operating environment, genome ploidy and scientific assumptions.
No raw prompts, genotype datasets or entire HPC logs enter the index.

**Dynamic lifecycle:** An observed change updates current managed views; exact
duplicates are consolidated and archived/superseded notes are excluded from
ordinary retrieval without deleting original evidence. Generated views never
overwrite researcher edits; conflicts require reconciliation. There is no
scheduled memory agent, automatic semantic assertion or unreviewed deletion.

**Remote reconnect:** Home.projects(refresh=True) already reconciles authorized
project status and calls the existing replay-safe, bounded knowledge/ack exchange,
grouped by host. Explicit read_context(autonomous_projects) uses that refresh;
normal conversation turns never poll HPC or model servers. Remote observations
arrive only from approved projects and are not copied back to the cluster.
User notes are not uploaded to third parties automatically.

**Learning:** Auto-learning of project-local, low-risk coding advice already
uses independently verified evidence and researcher-pinned evaluation cases.
Protected scientific methodologies, approval policy, budgets, and Git publishing
are not subject to autonomous learning. Existing Core/Code/Scout role labels in
older receipts remain accepted for compatibility; they do not represent
permanent agents. No new configurable token budget has been introduced.
Numeric Egin model/tool calls and provider-reported token deltas, when present,
are appended to the existing local telemetry ledger; absent values are not
estimated. Stable behavioral guidance is sent once per successful session
checkpoint and resent only if it changes.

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
publish bounded, scoped observations. The existing `sync_memory` action or an
explicit authorized-project status refresh fetches only named projects (at most
24 updates per batch), stores local notes and acknowledges each update;
interrupted imports are replay-safe. Refresh can fetch further batches. No automatic external uploads or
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
not an optimization engine. The optional Entire adapter can capture completed Egin checkpoints locally in explicitly authorized Git projects. Its checkpoint push policy is manual.
Review confidential content and Git checkpoints before any external upload.

**Behavioral**: status and numeric metrics remain in the local
SHA256-linked ledger. LangSmith/Agent Lake are optional evidence sources for
diagnosing recurring behavioral failures, not a mandatory always-on agent.
Never send private biological data, prompts, credentials or identifiers
to external monitoring automatically. Agent Lake and Engine are not currently
authenticated APIs in this integration.

**Evolution** chooses mechanisms based on the task:
- Correct a defined bug with a bounded Egin project worker and independent regression tests.
- For a reproducible measurable performance benchmark with approved budget,
  allow isolated ShinkaEvolve candidate search.
- For repeated agent failures, consult local telemetry first, then optional
  Engine diagnostics if explicitly connected and authorized.
- For any proposed change to protected science, policies or benchmarks,
  demand independent review rather than optimizing it away.

All changes go through a reviewed GitHub PR, optionally surfaced as an
Entire Trail. Neither Entire findings nor Engine reports can authorize
merges, change scientific contracts or auto-promote evolved candidates.

External integrations and privacy settings are opt-in. GitHub mirroring does
not provide native Egin session capture.

## Scientific methods and evidence freshness

Home stores approved scientific methods in
`Projects/<project>/Methods/<method>-<revision>.md`, together with small
private Store records. Each captures exact species/ploidy/data applicability,
reviewed procedure, limitations, source dossier, review interval, and optional
independent passing test receipt. Records without verified technical
execution remain candidates. A tested record may be reused by a project worker only when
AMAZONIA supplies an exact applicability scope and locked current revision,
and the underlying literature review has not expired.

The independent Egin context reviews a bounded, read-only packet from an approved dossier.
Home requests a new, explicitly approved search when evidence is missing, stale,
or materially changed. These checks are **on demand** when needed, not a
background literature-monitoring service. Bibliographic metadata and test
results do not replace scientific QC or researcher acceptance.

Scientific notes and method history stay local in Home/Obsidian; they are not
automatically copied to the Git repo, Entire, or remote clusters. Entire is
opt-in for read-only existing development evidence.

## Monitoring and policy integrity

Entire CLI supports Trail review in this integration. The local AMAZONIA activity ledger records scoped runtime,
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

## Adaptive learning: observe, draft, evaluate, improve

Inspired by [ECC continuous learning](https://github.com/affaan-m/ECC/tree/main/skills/continuous-learning-v2)
and [Awesome Harness Engineering](https://github.com/walkinglabs/awesome-harness-engineering).
AMAZONIA uses the existing project-memory events rather than capturing every
prompt/tool call into a second store. Candidate instincts are ordinary pending
proposals, not active instructions. Approval creates a bounded atomic
trigger/action, role, project, version and evidence digest. Source
`verified` requires current same-project verification or recovery references;
`feedback` is explicit researcher-approved guidance, not proof. Support
counts are not calibrated confidence probabilities. Global scope requires
explicitly generalized feedback; private project data is not automatically
promoted. The Obsidian Instincts.md files are managed projections.

Egin decides which reviewed instincts apply semantically. The existing
read_context instincts scope exposes scoped pages (8 rows; query=page:2, etc.)
and exact IDs (query=id:<id>). No word-overlap ranking or secondary model
is used. The guidance snapshot contains the complete eligible advisory set
when it fits; otherwise it explicitly directs the owner to the catalog.
Pass selected lesson IDs/revisions and actions in the approved coding objective
for workers without memory tools. Existing approved snapshots remain immutable.

### Operator flow

Ask AMAZONIA to inspect learning evidence for a known project, draft an instinct,
retire outdated guidance or improve an existing skill or role. The normal
fingerprint approval flow is used. No approval is needed merely to retrieve
already approved advisory context. A registered local AMAZONIA checkout must
match the installed packaged asset before preparing a candidate. Select a
current asset with `skill_library(scope=asset, reference=skill or role)`.
Register a general instinct only after reviewing what may be shared.

1. `learn_instinct` records or retires one revision.
2. `prepare_learning_update` writes one existing Markdown asset in an isolated
   worktree, leaving the installed package unchanged. The candidate and baseline
   are fixed before evaluation.
3. `evaluate_learning_update` requires 3–6 distinct short synthetic prompts and
   independently reviewed expected answers, including held-out and regression
   cases. The operator should supply cases independently of candidate authorship.
   The exact-answer gate requires all candidate cases to pass and at least one
   held-out improvement over baseline. This is a limited behavioral test, not a
   statistical reliability estimate or scientific QC. A maximum of two model
   steps per version/case, 24 overall, and a shared 30–600 second walltime are
   enforced. Model charges are not hard-capped by this evaluator.
4. `control_learning_update` activates a passing local overlay or rolls back to
   its predecessor. If the installed packaged asset changes independently, the packaged revision
   takes precedence and the learning status marks the stale overlay for reconciliation.
   No stale override is applied. Existing campaign and coding approvals keep their original snapshots.
5. `preview_worktree` and `publish_worktree` reuse exact-diff review and GitHub
   draft-PR publication. The specialized learning worktree is blocked from
   publication unless its one changed asset is the passing candidate, with
   no additional or unstaged changes. Never include private evidence or
   credentials in the replacement text or PR body.

The existing ShinkaEvolve capability remains for bounded program optimization.
There is no scheduled observer, unrestricted self-modification, automatic
publication, or autonomous cross-project lifecycle manager in this PR.


## Local evolution, Entire and manual GitHub publication

Project completion and verified recoveries may trigger bounded learning and
evaluation, without waiting for a GitHub pull request. Only project-scoped,
low-risk code-role guidance can activate automatically, and only with
preapproved independent regression/held-out evaluations, matched provenance,
and unchanged scientific authorization. Failed comparisons remain rejected.
Protected scientific methodologies, raw datasets, scheduling safety and
execution authority are **never** promoted by model-generated advice.

Egin remains the primary reasoning checkpoint. Entire adds opt-in
development-session history for Git coding workers and read-only local search
over relevant past coding decisions. \`entire enable --agent amazonia\` sets
\`manual\` checkpoint upload policy at the clone level. Default Git pushes do
not upload Entire's potentially sensitive checkpoint refs; review any
transcripts before explicit publication. Entire is not an execution
control plane, a biological knowledge authority or a prerequisite for
running a research campaign.

The researcher chooses when to publish evolved AMAZONIA code (weekly,
occasionally, or never). The existing reviewed publication path remains
available only on explicit request; the autonomous project runtime never
creates, pushes or merges GitHub PRs. A pending PR cannot block local
learning, scientific execution or project ownership. Obsidian remains
the scientific knowledge system; its remote observations are separately
acknowledged before outbox removal and do not trigger scheduler jobs.
