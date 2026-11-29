<div align="center">

# 🌿 AMAZONIA

**A local-first research ecosystem for genomics, scientific software and HPC.**

[Architecture](docs/ARCHITECTURE.md) · [Deployment](docs/DEPLOYMENT.md) · [Memory & evolution](docs/MEMORY_AND_EVOLUTION.md) · [Audit](docs/AUDIT.md)

</div>

> **Preproduction alpha.** Simulated SLURM tests are not real-cluster certification. Managed Pi restricts code tools; offline tests need Docker. Paid evolution requires a verified budget-enforcing wrapper.

## What can AMAZONIA do?

- Discuss scientific questions and evaluate methods with evidence.
- Plan genome assembly, variant analysis, pangenomics and reproducible workflows.
- Coordinate approved HPC campaigns, track resources, recover bounded failures and validate outputs.
- Delegate coding to Pi, maintain research memory in Obsidian and explore protected benchmarks with ShinkaEvolve.

## Installation

AMAZONIA Home uses **Python 3.12**. Install Git first, then copy the block
for your operating system. The environment stays inside the repository;
scientific software can use other Python versions separately.

### Windows · PowerShell

```powershell
py install 3.12
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
py -3.12 -m venv .amazonia-home
.\.amazonia-home\Scripts\python.exe -m pip install -e ".[agents]"
.\.amazonia-home\Scripts\amazonia.exe install
.\.amazonia-home\Scripts\amazonia.exe setup
.\.amazonia-home\Scripts\amazonia.exe check
.\.amazonia-home\Scripts\amazonia.exe chat
```

### Linux · Ubuntu 24.04 (Bash)

```bash
sudo apt update
sudo apt install -y git python3.12 python3.12-venv
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
python3.12 -m venv .amazonia-home
./.amazonia-home/bin/python -m pip install -e '.[agents]'
./.amazonia-home/bin/amazonia install
./.amazonia-home/bin/amazonia setup
./.amazonia-home/bin/amazonia check
./.amazonia-home/bin/amazonia chat
```

Install Git and a running Linux Docker engine (Docker Desktop on Windows)
for offline code tests. If `py install 3.12` is unavailable, install Python
3.12 from [python.org](https://www.python.org/downloads/). Existing checkout?
Skip the clone. `install` prepares Pi, isolated ShinkaEvolve and a local
Obsidian-compatible vault. **`setup` is now one guided process** for the
AI provider/API key, local Obsidian vault and optional Obsidian Sync, GitHub
and Entire account logins. If an account CLI is missing, the wizard
**asks permission to install it** in your user-owned AMAZONIA runtime, then
verifies the installation before login. GitHub CLI and Entire use pinned,
SHA-256-verified official release archives; Obsidian Headless uses a pinned
npm package inside AMAZONIA's managed Node.js environment. No administrator
access or global npm installation is required for supported Windows/Linux
systems. Other platforms can install these tools manually. The login flows
are the official `ob login`, `gh auth login` and `entire login`.
No account password is collected by AMAZONIA. Obsidian Sync and Entire
repository capture are **not** enabled automatically. Declined or failed
optional installations remain pending without blocking the rest of setup.

You can also configure or inspect connections individually:

```text
amazonia setup model
amazonia setup obsidian
amazonia setup github
amazonia setup entire
amazonia setup vault
amazonia setup status
```

Local notes do not need an Obsidian account. During `setup`, an
already-saved provider API key is clearly reported and reused unless you
explicitly replace it; the key value is never displayed. For the vault,
enter a real directory path, press Enter to keep the current folder, or
type `default` to restore `~/AMAZONIA_Vault`. Answering `y` or `n`
cannot accidentally create a folder by that name; an earlier `y` folder
is preserved, not deleted. Sync requires a subscription and must be enabled
separately after backing up the vault. SSH is separate:
`amazonia setup ssh` or `/ssh-setup` in chat.
If Docker is unavailable during installation, run `setup sandbox` after starting it.
Paid evolution additionally needs an operator-verified isolation and hard-budget
wrapper; see [Memory & evolution](docs/MEMORY_AND_EVOLUTION.md).

### Ollama models

During `setup`, choose `ollama-cloud` (API key) or `ollama-local` (no API key).
To change models later, use `amazonia models --provider ollama-cloud` and
`amazonia use-model ollama-cloud:MODEL_NAME` (with the environment's
`amazonia` executable if you have not activated it).

Advanced Conda, container and multi-Python workflows are documented in
[Software management](docs/SOFTWARE.md).

## SSH setup — HPC clusters

Configure each HPC cluster **after Home installation**. You need its real login
hostname, your username, and an SSH private key whose **public key is authorized**
by the cluster. If you don't have a key, generate one locally with
`ssh-keygen -t ed25519` and register its **public** half using the
cluster's instructions. Never upload or commit the private key.

**First, verify the cluster's official host-key fingerprint**, then connect
once with OpenSSH to save that trusted host in `~/.ssh/known_hosts`
(AMAZONIA checks this file). Replace the placeholders below with your details.

**Windows · PowerShell**
```powershell
ssh -i "$HOME\.ssh\id_ed25519" YOUR_USERNAME@LOGIN_HOSTNAME
.\.amazonia-home\Scripts\amazonia.exe chat
```

**Linux · Bash**
```bash
ssh -i ~/.ssh/id_ed25519 YOUR_USERNAME@LOGIN_HOSTNAME
./.amazonia-home/bin/amazonia chat
```

Exit the initial SSH login before starting chat. Use your own key path if it
differs. For a nondefault port, add `-p PORT` to the SSH command.

**Inside AMAZONIA chat**, type:

```text
/ssh-setup
```

Enter a distinct cluster alias, **real login hostname** (not an OpenSSH
alias), username, port (usually `22`), absolute path to the private
key, and authentication type:

- `key` — SSH key only.
- `duo` — SSH key first, then a Duo Push approval on your phone when
  the SSH server requests it. If the cluster offers another challenge, follow
  its prompt. AMAZONIA waits for the server to confirm the login.

The setup saves the profile and connects in the same chat. For later sessions:

```text
/ssh-list
/ssh-connect YOUR_ALIAS
/ssh-disconnect YOUR_ALIAS
```

Connections are reused while valid. When an MFA session expires, use
`/ssh-connect YOUR_ALIAS` again and approve the new request; AMAZONIA
never bypasses Duo. For **profile-only** setup outside chat, run
`amazonia setup ssh` via the environment's executable, then connect
from chat with `/ssh-connect YOUR_ALIAS`.

After connecting, ask AMAZONIA to register the cluster as a Remote. Review
the pinned Git revision, approved storage roots and verified SLURM account,
partition and QOS before approving deployment. Home stages a SHA256-verified
wheel and submits a bounded bootstrap job; simulated tests are not real-HPC
certification.

Genomics tools are not bundled indiscriminately. Prefer verified site modules,
then pinned Apptainer/Singularity images or isolated Conda environments.
Docker is optional on permitted workstations. Discover and validate versions
before work; approve missing-tool installation as a bounded campaign.

## Scientific tools and environments

Optional starter environments (from the repository root):

```bash
conda env create -f environments/genomics.yml
conda env create -f environments/plotting.yml
```

Or ask in chat: "Install the basic genomics toolkit on my workstation" or
"Find and install the software required for this analysis on my cluster."
AMAZONIA can propose a version-constrained Conda recipe or digest-pinned
Apptainer/Singularity image, verify technical tests and record a reusable
installation receipt. Existing modules are preferred when suitable. For Python
conflicts or custom container recipes, Code uses the
**Software Installation and Management** skill. Installation does not change
Home's Python environment. See [software management](docs/SOFTWARE.md).

## Prevent expensive HPC failures

AMAZONIA can run optional sandbox tests during Pi coding and schedule a tiny,
budgeted **compute-node preflight** before an expensive SLURM command. When
`preflight_tests` and `preflight_resources` are declared in the approved
campaign, the production job is blocked until a matching preflight receipt
and successful Slurm accounting are verified. Exact approved missing-tool
alternatives may be tried before production within budget and retry limits.

Managed Pi can edit approved code without a host shell. Start Docker and run
`amazonia setup sandbox` for isolated Python tests if Docker was unavailable at install.
Full shell-based Pi and paid evolution still require independently validated wrappers.
A Git worktree is not a security boundary. Cluster deployment is not certified
by GitHub CI alone. See [deployment](docs/DEPLOYMENT.md).

## Scientific safeguards

Technical completion is not scientific acceptance. Immutable inputs,
resource contracts, independent QC and explicit researcher approval protect
scientific results. See [Deployment](docs/DEPLOYMENT.md) before live HPC use.
A managed offline test container is provided; this is not a universal HPC or paid-evolution sandbox.

## Built with and inspired by

[Deep Agents](https://github.com/langchain-ai/deepagents),
[LangGraph](https://github.com/langchain-ai/langgraph),
[Pi](https://github.com/earendil-works/pi),
[ShinkaEvolve](https://github.com/SakanaAI/ShinkaEvolve),
[ASCEND](https://github.com/jpliu168/ASCEND),
[ResearchAgent](https://github.com/MingboHong/ResearchAgent),
[PaperVizAgent](https://github.com/google-research/papervizagent),
[ScholarPeer](https://arxiv.org/abs/2601.22638),
[Entire](https://github.com/entireio/cli),
[LangSmith](https://www.langchain.com/langsmith) and
[Obsidian](https://obsidian.md/). See [third-party notices](docs/THIRD_PARTY_NOTICES.md).
