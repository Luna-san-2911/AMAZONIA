# 🌿 AMAZONIA

**A research assistant for genomics, coding, and HPC.**

AMAZONIA runs on your computer (the **Home**) as a single conversational assistant. It researches, plans, and coordinates scientific work **on remote HPC clusters**, including code execution through the existing Remote workflow. It keeps useful scientific notes locally so you can return to a project later.

> **Early alpha:** Tests are not a guarantee that it is ready for unattended scientific or HPC work. Review proposed actions, costs, and scientific results before accepting them.

## Install and start

You need **Git**, **Python 3.12**, and a current stable **Rust/Cargo** toolchain to build the pinned Egin executable. Clone the repository, then use the commands for your system.

**Windows (PowerShell)**

Install the stable MSVC Rust toolchain and Microsoft C++ Build Tools (Desktop development with C++) if not already available. Verify `rustc --version` and `cargo --version` before the Home installation. Native Egin uses AMAZONIA's authenticated local MCP bridge; optional Egin OAuth sign-in/token persistence is disabled on Windows, not model API-key authentication.

```powershell
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
py -3.12 -m venv .amazonia-home
.\.amazonia-home\Scripts\python.exe -m pip install -e ".[agents]"
.\.amazonia-home\Scripts\amazonia.exe install
.\.amazonia-home\Scripts\amazonia.exe setup
.\.amazonia-home\Scripts\amazonia.exe chat
```

**Linux (Bash)**

```bash
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
python3.12 -m venv .amazonia-home
./.amazonia-home/bin/python -m pip install -e '.[agents]'
./.amazonia-home/bin/amazonia install
./.amazonia-home/bin/amazonia setup
./.amazonia-home/bin/amazonia chat
```

On Ubuntu, install Python 3.12 and its `venv` package first. The `install` command prepares the agent components (including Egin and the isolated ShinkaEvolve environment) and a local memory vault. `setup` shows your current Obsidian vault path before offering to change it, configures your AI model, and offers optional GitHub, Obsidian Headless and Entire CLI connections. It also verifies runtime readiness and performs a read-only model connectivity probe without sending a billable inference request. You approve each external account connection.

Already installed? Update to the reviewed revision and create a fresh Python environment so retired agent dependencies are not carried forward. Run the install and setup commands again using your existing state and vault paths. Existing research records are preserved; Egin starts its own conversation checkpoints rather than importing old harness transcripts.

## What can I ask AMAZONIA?

For example:

- "Review this genome assembly workflow and identify risks."
- "Help me plan variant calling for my samples."
- "Investigate why my cluster analysis failed and recover it."
- "Implement the variant calling workflow on my HPC cluster."
- "Review the results and check whether they pass scientific QC."
- "Remember this decision for my blueberry project."

You talk only to AMAZONIA. Interactive and approved project contexts use the
same Egin runtime and one agent identity. It chooses among the existing scoped
capabilities; there is no keyword router, new permission system or separate
local-script runner. A bounded HPC campaign is approved as a whole; its authorized jobs and recoveries run within that contract. Actions outside its scope require separate review. Local research-script execution is deferred.

## One agent, progressive context, and dynamic project memory

AMAZONIA is one Egin-based agent, not a collection of permanent specialist
personas. Separate terminal sessions, independent reviews and approved HPC
project owners are isolated task contexts of the same agent. Egin manages
checkpointed conversations, compaction and elision. Its native unrestricted
file/shell tools remain disabled in AMAZONIA: the existing trusted worktree,
SSH/SLURM and scientific authorization boundaries must not be bypassed.

The Obsidian-compatible vault is AMAZONIA's reusable project memory. Its
project status records are updated from verified outcomes; repeated identical
observations are linked rather than copied. Independently verified *technical*
recoveries appear in Knowledge/Technical Recoveries.md, with original evidence
references so another project can investigate reuse without assuming the same
biological method is valid.

Use the existing context capability for progressive retrieval:

- Notes from one project: read_context(scope="notes", project="blueberry",
  query="VCF").
- Shared technical experience only: read_context(scope="notes", query="VCF").
- One full source: read_context(scope="notes", project="blueberry",
  query="path:Projects/blueberry/_AMAZONIA/Status.md").

Ordinary questions do not inject the entire vault, reissue unchanged behavioral
instructions or initiate background LLM calls. Asking for autonomous project
status refreshes authorized Remote owners and imports their bounded, replay-safe
memory updates. Researcher-authored notes remain protected; scientific-method
changes still require explicit researcher approval. Graphify may be used for
optional local code graph navigation, but is not required or installed.

## How Obsidian memory works

**AMAZONIA uses a local folder of Markdown notes as scientific memory.** You do **not** need an Obsidian account or the Obsidian app for AMAZONIA to save and read these notes. The Obsidian desktop app is an optional, convenient way for *you* to browse and edit them.

The default vault is `~/AMAZONIA_Vault` (on Windows, usually `C:\Users\YOUR_NAME\AMAZONIA_Vault`). You can choose a different folder during setup.

```text
AMAZONIA_Vault/
└── Projects/
    └── blueberry/
        ├── Observations/   # approved notes and imported HPC updates
        ├── Research/       # literature search dossiers and evidence gaps
        └── _AMAZONIA/
            └── Status.md  # generated project progress and evidence references
```

**Scientific method reuse:** An optional temporary independent Egin context
can review an approved literature dossier when a method is new, outside its
known organism/ploidy scope, or due for review. Once the researcher has approved a scoped method and the coding worker has
independently passing code tests, Core can reuse its pinned revision without
searching the same literature again. Method notes remain in Obsidian, not in
GitHub or Entire. New internet searches require explicit terminal approval;
there is no always-on literature monitor. Passing technical tests never
constitutes scientific validation.

**When is it used?**

- **Remember:** When you approve saving a useful project observation or decision, AMAZONIA creates a note under `Observations/`.
- **Research:** An approved research dossier writes papers found, search terms, and unresolved evidence gaps under `Research/`.
- **HPC:** Remote campaigns can produce scoped status observations. AMAZONIA imports them to Home only after an authorized memory-sync action.
- **Project status:** Completed approved actions update a compact project status page without extra AI calls.
- **Recall:** When you mention or resume a project, AMAZONIA includes only a short relevant summary (up to 1,400 characters), not the whole vault. It can search notes in more detail on request.
- **Lessons:** Repeated test failures followed by independently verified recoveries become evidence-linked lessons. Causes are never guessed.

**What it does not do:** It does not automatically write every conversation to Obsidian or treat all saved observations as scientifically verified. Chat history is stored separately in local SQLite. Git/Entire development history and operational telemetry are also separate. Project-note retrieval remains bounded and based on recorded evidence; it is not a complete automatic understanding of your entire vault. Only a project-specific brief (up to 900 characters) can be included in an approved remote campaign contract.

**What about Obsidian Sync?** Local notes work without it. If you want the vault on several computers, you may choose to configure Obsidian Sync separately. Logging in through the optional Obsidian Headless CLI does **not** start syncing, and AMAZONIA never enables it silently. Back up the vault before changing sync settings.

## Useful commands

Run these using your system's AMAZONIA executable (the same one used for `chat` above):

| Command | Purpose |
|---|---|
| `amazonia setup` | Configure accounts, Obsidian vault and runtime |
| `amazonia ssh` | Connect with an SSH key and submit the HPC Remote installation |
| `amazonia chat` | Talk to AMAZONIA about your scientific and cluster work |

Run `amazonia ssh` for a new cluster. Provide its SSH hostname, username and existing private-key path. AMAZONIA verifies the host against trusted `known_hosts`, **asks immediately where to install its HPC Remote (sucursal)** (default: a separate `.amazonia-remote` folder in your HPC home directory), then verifies SLURM and collects the existing research project directory, partition, and approved job limits. After one installation review, it stages the Remote and submits installation on a compute node. Research files remain separate from the AMAZONIA installation. If non-interactive SSH cannot find `sinfo`, enter the verified remote SLURM executable directory when prompted (for Farm: `/cvmfs/hpc.ucdavis.edu/sw/spack/environments/core/view/generic/slurm/bin`). AMAZONIA verifies and remembers this location for future Remote commands. Connection metadata is saved privately without key material. **Duo is not supported by this setup yet.**

## More detail (only when needed)

- [Working with HPC and deployment safeguards](docs/DEPLOYMENT.md)
- [Scientific memory, coding history, and evolution](docs/MEMORY_AND_EVOLUTION.md)
- [Software environments](docs/SOFTWARE.md)
- [Architecture](docs/ARCHITECTURE.md)

AMAZONIA builds on Egin, ShinkaEvolve, and optional Obsidian and Entire integrations. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).

## Adaptive learning (ECC-inspired)

AMAZONIA drafts learning proposals from existing verified project observations and
explicit researcher feedback, during ordinary Core interactions. Approved
instincts are scoped to a project and role (or explicitly generalized), with
evidence references, immutable revisions and retirement. No background observer,
new database, raw-transcript capture, or automatic upload is introduced.

Register a local AMAZONIA checkout as a Git project before evolving an existing
skill or one of the Core/code/Scout advisory profiles. Candidate edits stay in
isolated worktrees. A bounded, separately approved paired Egin evaluation checks
synthetic decisions against reviewed answer keys. Passing candidates can be
activated locally or rolled back, then previewed and published through the
existing draft-PR workflow. See [Memory and evolution](docs/MEMORY_AND_EVOLUTION.md).
After upgrading the tool schema, start a new chat session (e.g.
`amazonia chat --session adaptive-v1`); existing checkpoints remain intact.


## Persistent remote projects and Entire

A research project is authorized **once** by the trusted terminal (`y/N`)
using an immutable project-wide biological method, input IDs, host, filesystem,
model, command allowlist, computational ceilings and independent QC rules.
AMAZONIA may run bounded campaigns inside that authorization without returning
to you for each computational task. The Remote owner executes in a scheduled
SLURM compute allocation; a prepared successor can continue from recorded
checkpoints when permitted by the site's QOS. Up to five projects are active
across registered hosts. Scientific-method changes need your opinion.

`amazonia projects` reads local owner receipts. Use
`amazonia projects --refresh` when Home is on to reconcile with HPC Remotes.
The owner sleeps between scheduler changes without calling the LLM. Progress
flows through the existing acknowledged knowledge outbox; Obsidian Sync is a
separately authorized optional knowledge channel, never an execution channel.

For optional Entire session provenance on Git coding projects, install Entire,
register the Git repo, explicitly authorize local capture, then run
`entire enable --agent amazonia` in that repository. The
`entire-agent-amazonia` adapter uses Egin's native session checkpoint format
and configures a **manual checkpoint-push policy**; even an ordinary Git push
does not publish Entire transcripts. Review and publish them yourself if desired.

AMAZONIA keeps learning locally regardless of open PRs. **Only you initiate
publication of accumulated software improvements to GitHub.**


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
