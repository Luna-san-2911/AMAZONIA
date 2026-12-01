# 🌿 AMAZONIA

**A research assistant for genomics, coding, and HPC.**

AMAZONIA runs on your computer (the **Home**). It helps you research a question, plan analyses, work on code, and coordinate approved jobs on remote clusters. It keeps useful scientific notes locally so you can return to a project later.

> **Early alpha:** Tests are not a guarantee that it is ready for unattended scientific or HPC work. Review proposed actions, costs, and scientific results before accepting them.

## Install and start

You need **Git** and **Python 3.12**. Clone the repository, then use the commands for your system.

**Windows (PowerShell)**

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

On Ubuntu, install Python 3.12 and its `venv` package first. The `install` command prepares the agent components (including Pi and ShinkaEvolve) and a local memory vault. `setup` shows your current Obsidian vault path before offering to change it, configures your AI model, and offers optional GitHub, Obsidian Headless and Entire CLI connections. It also verifies runtime readiness and performs a read-only model connectivity probe without sending a billable inference request. You approve each external account connection.

Already installed? Run `git pull origin main` and reinstall with the same `pip install -e ".[agents]"` command to update.

## What can I ask AMAZONIA?

For example:

- "Review this genome assembly workflow and identify risks."
- "Help me plan variant calling for my samples."
- "Run C:\\Users\\me\\research\\analysis.R on my computer."
- "Fix the error in this R script and test the changes."
- "Work on this Git repository and show me the proposed changes."
- "Check my cluster job and recover it within its approved limits."
- "Remember this decision for my blueberry project."

Speak directly to AMAZONIA; you don't need to know which internal agent does the work. **Core reasons about your request** and selects the appropriate capability—there is no keyword/regex intent router. In `amazonia chat`, the current directory is a **trusted local workspace** for that session; you can specify another with `--workspace PATH`. Local R, Python, Julia and shell scripts and eligible Pi coding tasks run within its fixed time/task limits **without repeated per-task approvals**. Other effects, including remote cluster submissions and software installation, still require separately reviewed authority. Local scripts run with your OS user permissions, **not** in an operating-system sandbox: keep untrusted scripts out of trusted workspaces. Use `amazonia chat --read-only` to disable automatic local execution.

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

**Scientific method reuse:** Scout can independently review an approved literature
dossier when a method is new, outside its known organism/ploidy scope, or due
for review. Once the researcher has approved a scoped method and Pi has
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
| `amazonia setup` | Configure accounts, choose the Obsidian vault and verify Home |
| `amazonia ssh` | Connect to an SSH host and install its approved HPC Remote |
| `amazonia chat` | Ask AMAZONIA to perform work within the current trusted directory |
| `amazonia chat --workspace PATH` | Use a chosen local project directory for session-scoped work |
| `amazonia chat --read-only` | Chat without automatic local code execution |

Run `amazonia ssh` once from your Home terminal. Provide the SSH hostname, username and path to an existing private key. AMAZONIA verifies the server using your **previously trusted `known_hosts`**, then asks for an existing remote project directory and approved SLURM partition/resource limits before submitting the pinned Remote installer on a compute node. This setup is **SSH key-only**; Duo support is deferred. An installation submitted to SLURM is not called ready until its completion is independently verified. The host configuration is saved locally and summarized in the private Obsidian vault, **never the private key itself**. Docker is optional for local isolated Pi code tests.

## More detail (only when needed)

- [Working with HPC and deployment safeguards](docs/DEPLOYMENT.md)
- [Scientific memory, coding history, and evolution](docs/MEMORY_AND_EVOLUTION.md)
- [Software environments](docs/SOFTWARE.md)
- [Architecture](docs/ARCHITECTURE.md)

AMAZONIA builds on Deep Agents, LangGraph, Pi, ShinkaEvolve, and optional Obsidian and Entire integrations. See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
