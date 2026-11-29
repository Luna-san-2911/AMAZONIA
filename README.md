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

**AMAZONIA Home supports multiple Python versions without changing system
Python.** Its dependency-free bootstrap selects an isolated interpreter and
checks third-party binary wheels before installing the AI agent. Scientific
tools use independent environments when they require other Python versions.

| Python version | Home installation |
|---|---|
| 3.11 / 3.12 | Preferred, tested runtimes (3.12 first) |
| 3.13 / 3.14 | Candidate runtimes; installed only after binary-wheel and import checks |
| 3.15 and newer | Not yet supported for Home dependencies; can run the bootstrap |
| 3.10 and older | Not supported for Home; scientific tools may still use these independently |

### Windows · PowerShell

From your cloned repository (even if the active .venv uses Python 3.15):

```powershell
cd C:\Users\lunar\AMAZONIA
git pull
python scripts/bootstrap.py --install-python
```

The installer detects compatible Python installations. If none is available,
--install-python explicitly authorizes Python Install Manager to install
Python 3.12. It creates .amazonia-home, separate from your existing .venv,
and validates binary wheels, package dependencies and core imports.
No activation or Microsoft C++ source build is needed.

To inspect the selection before installation:

```powershell
python scripts/bootstrap.py --dry-run
```

If Python Install Manager is unavailable, install Python 3.12 using
winget install -e --id Python.Python.3.12 and rerun the bootstrap.
Run AMAZONIA using the direct executable (activation is unnecessary):

```powershell
.\.amazonia-home\Scripts\amazonia.exe setup
.\.amazonia-home\Scripts\amazonia.exe check
.\.amazonia-home\Scripts\amazonia.exe chat
```

Always use the actual environment path printed by the installer. When a
preexisting prefix needs to be preserved, a new environment may be named
.amazonia-home-py311, in which case use that corresponding Scripts directory.

### Linux / macOS / WSL2 · Bash

```bash
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
python3 scripts/bootstrap.py
```

The installer prints the selected environment's executable, usually:

```bash
./.amazonia-home/bin/amazonia setup
./.amazonia-home/bin/amazonia check
./.amazonia-home/bin/amazonia chat
```

On HPC systems without a compatible interpreter, load an appropriate Python
module first or use the Conda option below. Do not install large scientific
packages in the Home runtime.

### Optional Conda installation

```bash
conda env create -f environment.yml
conda activate amazonia
amazonia setup
amazonia check
amazonia chat
```

The Conda recipe selects Python 3.11–3.12, not one exact patch version. The
bootstrap is preferable when several compatible interpreters are available.
Scientific pipelines can continue using different Python versions per step.

The offline amazonia check cannot verify provider authentication or live HPC
software. Pi coding needs a validated sandbox; run amazonia sandbox-check
only after configuring a trusted wrapper.

### Select an Ollama model (Cloud or local)

AMAZONIA also supports **Ollama Cloud** using an API key, or **local Ollama**
running on your computer without an API key. During `amazonia setup`,
choose `ollama-cloud` or `ollama-local`, then select a discovered model or
type its exact ID. Cloud credentials are stored in your OS credential vault
using Python's `keyring` package, not in your repository or Home config.
If the credential vault is unavailable, set `OLLAMA_API_KEY` in your
environment and rerun setup. Model catalog discovery may need network access,
but it does not execute paid inference requests.

```powershell
amazonia setup
amazonia models --provider ollama-cloud
amazonia use-model ollama-cloud:gemma4:31b
amazonia check
amazonia chat
```

For local Ollama, install and start Ollama first, then pull a model
(e.g. `ollama pull llama3.2`), run `amazonia models --provider ollama-local`,
and select it with `amazonia use-model ollama-local:llama3.2`.
Ollama models differ in tool-calling reliability; selection alone does not
guarantee that a model can carry out AMAZONIA's agent workflows.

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
