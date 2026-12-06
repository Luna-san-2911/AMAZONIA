# AMAZONIA architecture

## Single-agent, native-Egin architecture (current)

AMAZONIA is one agent identity. "Core", "Code", and "Scout" are legacy
compatibility labels for scoped instructions and stored learning records,
**not permanent specialist agents**. Interactive sessions, an authorized HPC
project owner, a temporary coding task and an optional independent scientific
evidence review may use separate Egin checkpoints for isolation while retaining
the same AMAZONIA identity. The five-project authorization limit applies only
to persistent HPC owners, not independent terminal sessions.

Egin already supplies the agent-folder structure, transport, checkpoints,
compaction, elision and MCP connection. AMAZONIA reuses these and its existing
eight typed external capabilities. We deliberately retain the pinned Egin
external-only execution mode: Egin's native unrestricted shell/filesystem and
built-in memory/subagent tools are *not* safe substitutes for approved Git
worktree, SSH or SLURM boundaries. They remain disabled until an individually
reviewed, sandbox-enforced native capability can replace an existing wrapper.
There is no second orchestrator, additional model-facing tool or new permission
framework.

Progressive discovery is measured by **total context and calls per successful
task**, not the number of tool names. The current read_context(notes) capability
searches a named project's notes; leaving project blank searches the
shared Knowledge folder only. Source-labeled excerpts support a second
path:<vault-relative>.md read when more evidence is necessary. A blank
project query returns a bounded current status and the two most recent
nonduplicate observations, never a vault-wide dump. Skills,
methods and status remain available through existing bounded discovery
paths. Native Egin compaction and elision are retained instead of installing
another context compactor. Stable behavior guidance is delivered once per
successful session checkpoint until it changes; unacknowledged guidance is
resent after a failed turn.

Graphify is **optional** and not a runtime requirement. When an approved code
workspace already has a local deterministic graph index, it may be consulted
as untrusted reference data; normal file/path search remains the baseline.
Ponytail's "inspect, reuse, simplify, independently test" engineering discipline
is part of the existing coding instructions. No LangChain, MCPFS, or
SkillSpector dependency has been added.

One Python package installs Home and Remote components. AMAZONIA is the sole
conversational identity; its temporary scoped reasoning contexts share one Egin
harness. Evolution is an on-demand, bounded capability.
Remote compute-node controllers may continue finite approved campaigns while
Home is offline. There is **no always-running login-node LLM agent**.

## Scientific campaign lifecycle

1. Assemble a typed immutable scientific objective, step DAG, bounded resource
   contract, approved input receipts and independent QC requirements.
2. A trusted terminal presents the exact proposal to the researcher and records
   authorization outside the model's tool set.
3. Home sends the campaign to Remote using version-checked SSH RPC. Ambiguous
   submission outcomes are never blindly replayed.
4. The remote host uses an approved partition/account/QOS and a fresh observed
   node inventory, without inferring effective user limits from hardware.
5. The controller schedules only approved commands and persists each intent.
   A bounded dependent controller successor can resume after a confirmed
   terminated predecessor. Owner locks are reclaimed only with matching
   registry and terminal Slurm accounting evidence.
6. Scheduler completion means **technical** completion. A distinct verified
   scientific acceptance receipt is required before dependent campaigns can
   consume outputs.
7. Immutable artifact IDs, SHA256 digests, workspace reservations and project
   dependencies guard against accidental cross-campaign file damage.
8. Remote submits scoped knowledge updates; Home imports them into Obsidian and
   acknowledges before deleting delivered updates.

The state store uses atomic JSON replacement and mkdir locks. Sites MUST verify
these atomicity semantics across their particular shared storage; SQLite WAL
is never used on a distributed filesystem. Egin executes bounded stateless steps;
AMAZONIA persists session checkpoints atomically in its existing Store.

## Cluster-only operating scope

Home is the sole user-facing assistant. AMAZONIA reasons about scientific goals
and uses isolated task contexts for code or independent evidence review when needed;
it does not route requests using natural-language keyword or regex rules. Scientific
execution currently takes place on registered HPC Remote installations.
There is **no Home local-script runner, auto-execution trust workspace,
or additional permission framework**.

Use `amazonia ssh` to authenticate with an existing SSH key, verify the
server against the operator's trusted `known_hosts`, and register/install a
pinned Remote through a reviewed SLURM compute allocation. This onboarding
command is key-only; Duo support is deferred. Host connection metadata is
stored locally and summarized privately in Obsidian, not in Git/Entire.
Submitting an installation job is not evidence that installation succeeded.

Cluster campaign approval remains at the campaign level: approved steps,
bounded retries and validated recovery can proceed within the existing
resource and scientific contracts. New scope, changed resource ceilings,
ambiguous submission outcomes and scientific acceptance retain their
existing review and verification boundaries.

## Lean agent tool boundary

Core exposes eight custom capabilities: `inspect_status`, `read_context`,
`software_context`, `skill_library`, `action_schema`, `propose`,
`action_history` and `review_science`. All existing approved operations remain
behind `propose`; the trusted terminal, not the model, confirms execution.

The pinned Egin build has a narrowly scoped external-tools-only mode. Its
built-in shell, filesystem, web, helper and memory tools are not exposed;
fabricated calls are rejected at dispatch. A per-turn authenticated loopback
MCP bridge exposes only explicitly typed callbacks. The independent reviewer
can read one approved evidence packet. A coding worker can list and read
ordinary code files inside its registered isolated Git worktree, and write
only if authorized. Generated code is never executed directly by Egin.
Tests run independently through the approved isolated test runtime.

There is a single active coding owner per project, with separate session
checkpoints and worktree locks. Distinct projects may progress independently
through approved execution paths. The current terminal does not itself
provide an always-running autonomous project watcher.

Project focus is a separate session record that is set only after an acknowledged, successful scoped read_context focus tool call and model checkpoint. Exact named projects override previous focus. It never authorizes actions.

Project context is selected using exact project names and a short project
ID index that the model can use for explicit scoped retrieval. No regex
or English phrase matcher determines the user's intent. Identifiers, hashes,
resource contracts and vetted machine diagnostics still use deterministic
validation; these are safety checks, not conversational reasoning. SSH
keyboard-interactive authentication always presents the server challenge to
the operator, rather than guessing Duo menu options from text.

## Independent evidence review and method reuse

AMAZONIA remains the sole scientific supervisor. An ephemeral Egin review
context is available for new biology, changed species/ploidy, consequential
methodological choices and overdue evidence. It has **one** custom tool:
`review_evidence`, which reads a single previously authorized, project-scoped
research dossier (and optional registered method). It cannot browse, install, run code, modify scientific
memory or approve actions.

For fresh external evidence, AMAZONIA uses the existing immutable, terminal-
approved `research_dossier`, `search_literature` or `search_repositories`
actions, then requests an isolated review of the returned sources. No always-on
review scheduler is introduced.

Methods can be registered using the existing `propose` tool's
`record_method` action. Home stores versioned methods in its private Store
and a project-specific Obsidian `Methods/` note, never the coding repo or
Entire. Only records with a project-matched passed independent coding test, current dossier
and precise applicability may be referenced through a revision-pinned
`code_task`. The technical test and bibliographic metadata are **not**
independent biological validation. A stale or mismatched record is blocked
until a fresh scientific review and explicit approval.

## Task-dependent delegation

AMAZONIA reasons about the requested objective and available evidence. A scoped
temporary Egin session performs coding; established scheduler checks run
deterministically; consequential scientific methods may receive independent
critique in another temporary Egin context.
No static keyword/router or improvement-method classifier selects agent roles.
Extra agents and persistent literature crawlers are intentionally absent.

## Implementation boundaries

The lightweight Home approval state machine is in `actions.py`. Reviewed
operation adapters live in `action_dispatch.py`; operation help text is read
on demand from `action_contracts.py`, without adding model-visible tools.
Remote's `Host`/`Remote` interface remains import-compatible while SSH and
compute-node bootstrap now live in `remote_transport.py`. The approved
compute-node worker entrypoint lives in `remote_agent_worker.py`, behind the unchanged
`remote.run_agent_step` entrypoint. Campaign scheduling, recovery, project
memory, scientific QC and all execution contracts remain distinct deterministic
components, not additional agents.

## Experimental integrations

Egin integration lives in `egin_runtime.py`, typed capability dispatch in
`egin_bridge.py`, installation in `egin_install.py`, Core capabilities in
`core_tools.py`, and bounded project coding in `project_worker.py`.
Independent tests require a verified offline Docker image or operator-pinned
isolating wrapper. ShinkaEvolve
requires an independently enforced spend/resource ceiling and protected
evaluator. A signed, independently certified launch attestation now binds the
dollar ceiling, model, protected inputs and executable wrapper; a pathname
or environment flag is not proof of hard billing enforcement.
Without a certified external gateway and sandbox, evolution remains blocked.
Entire and LangSmith Engine exports are untrusted evidence, not
native authenticated integrations; automatic promotion/merge is disabled.
No external provider availability is assumed.

## Invariants

- Never change approved science contracts, budgets or thresholds silently.
- Never delete raw data or unregistered intermediate artifacts automatically.
- Never infer success from missing squeue output or unknown sacct history.
- Never treat an LLM action proposal as approval.
- Never accept quantitative results generated by illustration models.

## Approved compute-node reasoning workers

A campaign step of kind `code` runs the internal `_agent_step` entrypoint
within an authorized SLURM allocation. It verifies the campaign fingerprint,
job name/ID, input manifest and isolated attempt directory, invokes the scoped Egin project worker, and produces `result.json` with
`scientifically_validated: false`. Home registers remote Git project roots
separately from Home projects. A successful coding task is not an accepted
scientific artifact or a merged pull request.

## Cross-host dependencies

Home refuses direct dependencies between campaigns on different clusters
until explicit independently verified artifact replication is implemented.
A remote cluster cannot rely on Home's private filesystem when Home is offline.
Do not silently substitute a similarly named file on a different host.

## Operational evidence

AMAZONIA stores minimal numeric/status events in a local SHA256-linked ledger.
It does not store raw prompts, experimental data or credentials there.
The hash chain checks for accidental corruption and inconsistent writes;
it does not authenticate against a malicious actor able to rewrite both the
ledger and its head. External Agent Lake and LangSmith Engine integration
remain optional; imported reports are untrusted evidence.


## Source inputs and research evidence

Existing reference genomes and source datasets are registered as immutable,
hash-verified artifacts through a separately approved CPU hashing job. No
multi-gigabyte checksum or source-data read executes in a login-node RPC.
Campaigns refer to registered input IDs and verify them again before use.
A raw input cannot be registered inside a campaign output workspace.

Scout may collect limited public evidence metadata into project-scoped
research dossiers: exact search terms, source URLs/DOIs, observation date,
search errors, methodological gaps and a novelty status of *undetermined*.
Literature results are untrusted until primary sources are independently
reviewed; no claim is novel merely because one search returned nothing.

The user-facing terminal shows readable scientific approval summaries with
budgets, resources, dependencies, input IDs and commands. The complete
immutable contract is retained and inspectable with `details <proposal-id>`;
the model cannot approve it.

## Scientific acceptance, consistency and versioning

Scientific QC is **a separate deterministic measured stage** after DAG
technical completion. A QC plan is bound to the approved campaign fingerprint
and defines the pinned validator and exact thresholds. Its finite compute
allocation counts toward the campaign's approved resource budget. The
controller schedules the QC allocation; only passing numeric metrics,
exact versioned artifacts, a successful Slurm QC job and a later explicit
researcher approval allow downstream reuse. Login-node RPCs never rehash
genome-scale output files.

The remote state schema is versioned independently of package version and
must match the pinned Git revision installed for a Host. Home checks this
at every RPC and the remote checks it on every dispatch. Upgrades are not
silent and require explicit state migration/reconciliation.

Host-wide capacity includes step allocations, independent QC and source-data
registration. Controller/successor allocations remain separately charged
and require cluster-approved total job limits.

## Adaptive learning and orchestration

Reuse the existing project-memory receipts as the observation boundary. Core
drafts an instinct proposal during a normal turn or its continuation after a
trusted action; approval records one scoped, versioned advisory behavior.
`learning.py` retrieves bounded references and produces Obsidian views using
the existing managed-view conflict checks. Core's focus resolver is shared with
project memory; code-task guidance is frozen into the approved proposal; code
campaigns receive separate bounded, fingerprinted guidance for each code step (legacy contracts omit this field); Scout receives only relevant
role/project guidance for its evidence review. No remote daemon, extra agent
framework, or global learning from private project evidence.

`learning_assets.py` uses the existing registered Git worktree and publication
boundary. Only existing skill Markdown or one of three advisory role profiles
may be replaced by the dedicated learning-update path. Protected system
instructions, capability schemas, budgets and scientific acceptance remain in
code. Evaluation freezes candidate/baseline and human-reviewed answer keys;
only the real Egin harness runs the synthetic cases, with a no-effect reference
callback. Local activation is reversible and never mutates package source.
Publication requires the exact evaluated single-file diff and explicit terminal
approval. There is no unattended project watcher or automatic model-driven
promotion in this implementation.


## Project-wide authorization and remote-first autonomy (PR #29)

A researcher approves one immutable `ProjectGrant` with a deterministic
trusted-terminal `y/N` command: exact biological method/revision/scope,
workspace, immutable input artifacts, permissible scientific executables,
registered Git code projects, scheduled controller/step resource ceilings,
finite CPU/GPU budgets, inference turn limits, and optional independent QC
validator/thresholds. Subsequent finite campaigns require no extra task
authorization if they fit every field. Changes to organism/ploidy, scientific
method or QC criteria require the researcher's review and a new grant. No
LLM-controlled function can modify the original grant, accept scientific QC,
change host permissions or push code upstream.

The Remote owner is a compute-node SLURM job with a scheduler-validated
partition/account/QOS and a finite walltime, not an unapproved login-node
`tmux` agent. Its independent Egin session persists in the existing atomic
JSON Store. A deterministic scheduler observer emits an event only after
verified scheduler/QC changes, and wakes Egin only for unhandled events.
A finite `afterany` successor is prepared early; duplicate/uncertain
submissions and interrupted inference remain unresolved until verified
reconciliation. Registered Remotes and Home enforce a five-owner ceiling.
A long allocation (up to 30 days) is **not guaranteed**: cluster policy must
permit it, and the approved budget must cover the requested allocations.

Project research and code steps remain executable only through the existing
campaign scheduler, output reservations and independent QC. Autonomous coding
steps require a pre-authorized Git project plus pinned sandbox tests; they
inherit the existing Egin worktree boundary and cannot publish changes
themselves. Project completion requires researcher-accepted independent
scientific QC receipts, even if technical work finished long ago.

Learning is an event-triggered local capability: candidate coding instincts
must cite independently verified project evidence and pass independent
preapproved regression/held-out examples before activation. The remote
project's locally stored version remains rollbackable. Whole-ecosystem
observations include computational budget use, measured QC outcomes,
reasoning calls and candidate successes; there is no LLM polling or
unbounded self-rewriting. Hard provider-dollar caps require a separately
enforcing billing gateway.

### Entire (development provenance, not permission)

`entire-agent-amazonia` implements the Entire external-agent protocol v1
for the real Egin session format. Only an operator-configured Git code
project can enable local capture. The adapter verifies Entire's clone-local
`manual` checkpoint policy before any agent hooks; a normal Git push will
not forward transcripts by default. Egin Store checkpoints remain canonical;
Entire stores Git-linked agent history and offers opt-in read-only
development search. Session transcripts can contain research data and
secrets; Entire's redaction is best-effort, so explicit human review is
necessary before **any** upload.

Home reads Obsidian-backed knowledge when it is running. Remote project
owners may continue while Home is offline; asynchronous notes use the
existing acknowledged remote outbox. Optional Obsidian Sync needs an
independently configured account per host; knowledge files never control
SLURM admission or replace signed permissions. No extra agent frameworks,
new database, resident Home scheduler or automated GitHub PR publisher
have been introduced.

On Home, an explicit `amazonia projects --refresh` or reviewed Core
project refresh batches remote status queries and the **existing**, acknowledged
knowledge transfers by host. Received progress is imported into the local
Obsidian vault without turning vault Markdown into execution authority.
The Home ecosystem scorecard aggregates checked campaign, QC and model-turn
outcomes across registered projects. Its optimization signals highlight
verified inefficiencies or pending human decisions, not speculative model
rankings or automatic scientific-method changes.


## Parallel interactive sessions (PR #30)

AMAZONIA supports **unlimited named interactive Egin conversations** (subject
to actual provider/system rate limits). Conversation counts are unrelated to
the **five concurrent autonomous Remote research project-worker slots**.
Run separate Zed terminals or shell windows with different named sessions:

```bash
amazonia chat --session blueberry
amazonia chat --session coffee
amazonia chat --session assembly
amazonia chat --new-session        # generate a safe unique ID
amazonia sessions                 # local session registry, no model calls
amazonia sessions --session coffee
```

The default ID is `default` for backward compatibility. Launching a second
terminal with the **same** session ID fails immediately while the first owns
it; use `--session other` or `--new-session`. Platform-native file locks
(`flock` on Unix, `msvcrt` on Windows) are held for the entire interactive
lifetime and automatically released when the process dies, so an interrupted
terminal can be restarted safely without stealing in-flight Egin calls.
Separate sessions have different Egin checkpoints, project focus, proposal
approvals and worktree namespaces. Existing pre-PR30 checkpoints are retained
under their original IDs; new ones are distinguished from Remote and coding
worker sessions by a stable `chat-` prefix.

Each interactive conversation can approve coding tasks, but the trusted
runtime includes the **conversation ID** in each task's immutable, signed Git
worktree identity. A `fix` task started in the coffee conversation cannot
accidentally share the worktree used by an unrelated `fix` task from
blueberry, even if they target the same repository. Within one session,
repeating the same logical task intentionally returns to its recorded
worktree. All repository Git mutations remain guarded by the existing
per-project lock, not a global chat lock. Existing approved coding-task
receipts are unchanged; no pending effect is replayed on upgrade.

No second LLM harness, global session slot manager, cross-project leader,
resident Home daemon, automatically published PR, or intrusive workflow
was added. Remote SLURM ownership and scientific authorizations remain as
introduced in PR #29.
