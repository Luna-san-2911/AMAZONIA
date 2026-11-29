<div align="center">

# 🌿 AMAZONIA

**A local-first research ecosystem for genomics, scientific software and HPC.**

[Architecture](docs/ARCHITECTURE.md) · [Deployment](docs/DEPLOYMENT.md) · [Memory & evolution](docs/MEMORY_AND_EVOLUTION.md) · [Audit](docs/AUDIT.md)

</div>

> **Preproduction alpha.** Simulated SLURM tests are not real-cluster certification. Pi and evolution require independently validated sandbox wrappers.

## What can AMAZONIA do?

- Discuss scientific questions and evaluate methods with evidence.
- Plan genome assembly, variant analysis, pangenomics and reproducible workflows.
- Coordinate approved HPC campaigns, track resources, recover bounded failures and validate outputs.
- Delegate coding to Pi, maintain research memory in Obsidian and explore protected benchmarks with ShinkaEvolve.

## Installation

AMAZONIA's Home runtime requires Python **3.11 or 3.12** and Git. Use a
lightweight virtual environment for the agent; optional genomics tools are
managed separately. **Linux (or WSL2 on Windows) is recommended** for HPC
workflows. Native Windows PowerShell installation is possible to attempt,
but the full SSH, Pi sandbox and SLURM workflow has not been validated there.

### Linux / macOS / WSL2 (Bash)

```bash
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[agents]'
amazonia setup
amazonia check
amazonia chat
```

If `.venv/bin/activate` is absent, confirm the `python3 -m venv .venv`
command succeeded and that you are in the `AMAZONIA` directory. Some
Linux/HPC installations lack `venv`/`ensurepip`; use a Python module with
`venv` support or the Conda alternative below. The directory name matters:
`python3 -m venv venv` creates `venv/bin/activate`, **not** `.venv/bin/activate`.

### Windows (PowerShell)

Install **Git for Windows** and **Python 3.11**. If the Python launcher
exists but reports "No runtime installed that matches 3.11", Python itself
has not been installed. Install it first, then create the virtual environment.

In PowerShell:

```powershell
py install 3.11
py -3.11 --version
```

If the first command is not supported by your Python launcher, use
`winget install -e --id Python.Python.3.11` instead, reopen PowerShell
and verify `py -3.11 --version`. You can inspect installed interpreters
using `py list` (Python Install Manager) or `py -0p` (older launcher).

With Git installed, clone the repository **once** (skip these first two
commands if already inside the AMAZONIA repository):

```powershell
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
py -3.11 -m venv .venv
Test-Path .\.venv\Scripts\Activate.ps1
```

The final command must print `True`. If it prints `False`, **do not**
run the activation command. Fix the failed Python/venv creation first.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[agents]"
```

If PowerShell blocks script execution, you can **skip activation entirely**,
without changing the execution policy:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[agents]"
.\.venv\Scripts\amazonia.exe --version
```

Windows setup currently expects the model API key in an environment variable
instead of writing a local credential file. For example, to configure OpenAI
without putting the API key into PowerShell command history:

```powershell
$key = Read-Host "OpenAI API key" -AsSecureString
$env:OPENAI_API_KEY = [System.Net.NetworkCredential]::new('', $key).Password
Remove-Variable key
amazonia setup
amazonia check
amazonia chat
```

For Anthropic, use `ANTHROPIC_API_KEY` instead. The variable only lasts
for the current PowerShell session. If you skipped activation, replace the
last three commands with `.\.venv\Scripts\amazonia.exe setup`,
`.\.venv\Scripts\amazonia.exe check` and
`.\.venv\Scripts\amazonia.exe chat`.

Native Windows installation is tested separately in CI, but **HPC, Pi sandbox
and Slurm deployment are not validated on native Windows**. For cluster
workflows, use Ubuntu in WSL2 and follow the Linux instructions above.

### Optional Conda installation

From the repository root, instead of creating a virtual environment:

```bash
conda env create -f environment.yml
conda activate amazonia
amazonia setup
amazonia check
amazonia chat
```

The first `check` may report missing credentials until you complete
`setup`. Checks are offline and do not authenticate with the model provider.
Pi coding requires a separate, trusted OS isolation wrapper; once configured,
run `amazonia sandbox-check` before enabling coding workflows.

**Container alternative:** `docker build -t amazonia-home .`. This packages the Home Python runtime; SSH, persistent state and vault mounts require explicit configuration. Native Home is recommended for SSH-based cluster onboarding.

## One Home, multiple Remote bases

Install Home once. In chat, request onboarding of an existing trusted SSH alias.
Review the pinned Git revision, approved roots and confirmed SLURM account,
partition and QOS. Home stages a SHA256-verified wheel and submits an approved
compute-node bootstrap. Remote readiness requires a verified handshake.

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

Pi needs a separately configured, operator-validated `AMAZONIA_PI_SANDBOX`.
A Git worktree is not a security boundary. Cluster deployment is not certified
by GitHub CI alone. See [deployment](docs/DEPLOYMENT.md).

## Scientific safeguards

Technical completion is not scientific acceptance. Immutable inputs,
resource contracts, independent QC and explicit researcher approval protect
scientific results. See [Deployment](docs/DEPLOYMENT.md) before live HPC use.
The Pi OS sandbox is not supplied by this repository.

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
