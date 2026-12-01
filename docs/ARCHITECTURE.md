# AMAZONIA architecture

One Python package installs Home and Remote components. Core is the sole
conversation supervisor, Pi is the coding agent, and Scout is the optional
scientific evidence reviewer. Evolution is an on-demand, bounded capability.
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
is never used on a distributed filesystem. Home alone uses a local SQLite
conversation checkpointer.

## Single user-facing assistant

The user speaks only to AMAZONIA Home. Core reasons about the user's request,
selects internal capabilities, and reports results without requiring the
researcher to understand Pi/Scout or action schemas. **No natural-language
regex/keyword router** chooses the worker. A user-launched chat grants a
finite, *session-only* local-work authority in its current directory or an
explicit `--workspace` directory. Existing R, Python, Julia and shell scripts
can run through the generic `run_local_script` capability with a pinned
script SHA, interpreter, working directory and runtime. Eligible Pi coding
operations can also use the existing session authority. Those bounded local
actions **do not require a repetitive per-task approval**. Home validates
action scope, task/time budget, and protected paths deterministically; Core
still chooses the task based on semantic reasoning. Other side effects retain
their separate approval and scientific-QC safeguards.

Trusted local scripts execute with the operator's OS privileges, not an OS
sandbox. `--read-only` disables automatic local operations. Remote campaigns,
publication, external account changes and new trust scope are never authorized
by arbitrary model output or retrieved files.

The `amazonia ssh` command establishes a verified key-only SSH connection and,
when SLURM and explicitly approved project roots/resources are present, stages
the immutable Home-built wheel and submits the existing Remote bootstrap job
on a compute node. Installation submission is not treated as successful
installation. The connection record is stored in Home, with non-secret
metadata summarized in local Obsidian infrastructure notes. Duo setup is not
offered in this command.

## Lean agent tool boundary

Core exposes seven custom capabilities: `inspect_status`, `read_context`,
`software_context`, `skill_library`, `action_schema`, `propose`, and
`action_history`. All existing approved operations remain behind `propose`;
neither the LLM nor a tool result can execute them without a trusted
terminal confirmation. Schemas are fetched one operation at a time.

Deep Agents' built-in general-purpose subagent is disabled by a model-scoped
harness profile. Scout is the only explicit Deep Agents subagent; Pi is the
separately authorized coding harness.

Core's Deep Agents filesystem is restricted to four virtual scratch tools
(`read_file`, `write_file`, `ls`, `grep`) and has no host shell.
The per-agent target and test-enforced ceiling are **20 model-visible tools,
including harness tools**, not 20 tools per entire ecosystem. Scout uses
one read-only evidence tool plus two virtual scratch tools; Pi uses its
existing coding tools, without inheriting Core's tool set.

Project focus is a separate session record that is set only after an acknowledged, successful scoped read_context focus tool call and model checkpoint. Exact named projects override previous focus. It never authorizes actions.

Project context is selected using exact project names and a short project
ID index that the model can use for explicit scoped retrieval. No regex
or English phrase matcher determines the user's intent. Identifiers, hashes,
resource contracts and vetted machine diagnostics still use deterministic
validation; these are safety checks, not conversational reasoning. SSH
keyboard-interactive authentication always presents the server challenge to
the operator, rather than guessing Duo menu options from text.

## Scout evidence and method reuse

Core remains the only scientific supervisor. Scout is an optional independent
reviewer for new biology, changed species/ploidy, consequential methodological
choices and overdue evidence. It has **one** custom tool:
`review_evidence`, which reads a single previously authorized, project-scoped
research dossier (and optional registered method); its two virtual scratch
tools remain read-only. It cannot browse, install, run code, modify scientific
memory or approve actions.

For fresh external evidence, Core uses the existing immutable, terminal-
approved `research_dossier`, `search_literature` or `search_repositories`
actions, then asks Scout to review the returned sources. No always-on polling
or independent Scout search scheduler is introduced.

Methods can be registered using the existing `propose` tool's
`record_method` action. Home stores versioned methods in its private Store
and a project-specific Obsidian `Methods/` note, never the coding repo or
Entire. Only records with a project-matched passed Pi test, current dossier
and precise applicability may be referenced through a revision-pinned Pi
`code_task`. The technical test and bibliographic metadata are **not**
independent biological validation. A stale or mismatched record is blocked
until a fresh scientific review and explicit approval.

## Task-dependent delegation

Core reasons about the requested objective and available evidence. Ordinary
coding uses one Pi worker; established scheduler checks run deterministically;
new or consequential scientific methods may involve optional Scout critique.
No static keyword/router or improvement-method classifier selects agent roles.
Extra agents and persistent literature crawlers are intentionally absent.

## Implementation boundaries

The lightweight Home approval state machine is in `actions.py`. Reviewed
operation adapters live in `action_dispatch.py`; operation help text is read
on demand from `action_contracts.py`, without adding model-visible tools.
Remote's `Host`/`Remote` interface remains import-compatible while SSH and
compute-node bootstrap now live in `remote_transport.py`. The approved
compute-node Pi worker lives in `remote_agent_worker.py`, behind the unchanged
`remote.run_agent_step` entrypoint. Campaign scheduling, recovery, project
memory, scientific QC and all execution contracts remain distinct deterministic
components, not additional agents.

## Experimental integrations

Pi is executable only behind an externally verified sandbox. ShinkaEvolve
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
job name/ID, input manifest and isolated attempt directory, invokes Pi through
the external operator-validated sandbox, and produces `result.json` with
`scientifically_validated: false`. Home registers remote Git project roots
separately from Home projects. A successful Pi task is not an accepted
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
