# AMAZONIA

AMAZONIA is a research assistant for genomics, scientific software and high-performance computing. One Egin agent runs on the researcher's workstation (Home). It can recall project evidence from a local Markdown vault, propose a bounded analysis, and coordinate approved work on a registered SLURM cluster or an explicitly approved tmux-based Linux server (Remote). The researcher approves scientific methods and reviews independent QC before accepting results.

## Install

Use a reviewed checkout, Python 3.12, Git and a stable Rust/Cargo toolchain. Windows also needs the MSVC toolchain and Microsoft C++ Build Tools with Desktop development with C++. The first installation builds the pinned Egin executable.

```sh
git clone https://github.com/Luna-san-2911/AMAZONIA.git
cd AMAZONIA
```

On Linux, run the following from the checkout.

```sh
python3.12 -m venv .amazonia-home
. .amazonia-home/bin/activate
python -m pip install -e '.[agents]'
amazonia install
amazonia setup
amazonia chat
```

On Windows, run the following in PowerShell.

```powershell
py -3.12 -m venv .amazonia-home
.\.amazonia-home\Scripts\python.exe -m pip install -e ".[agents]"
.\.amazonia-home\Scripts\amazonia.exe install
.\.amazonia-home\Scripts\amazonia.exe setup
.\.amazonia-home\Scripts\amazonia.exe chat
```

Setup lets you choose a vault and model. The local vault works without an Obsidian account. GitHub, Entire and Obsidian Headless are optional connections. For approved evolution experiments, install ShinkaEvolve separately with `amazonia install --with-evolution` from the editable checkout. Evolution also requires an independently certified budget and isolation gateway.

## Use

| Command | Purpose |
| --- | --- |
| `amazonia chat --session blueberry` | Resume a named conversation with its own checkpoint and project focus |
| `amazonia chat --new-session` | Open another independent conversation |
| `amazonia sessions` | List local conversations without calling a model |
| `amazonia ssh` | Register an SSH key, select the Remote installation directory and review the compute-node installation |
| `amazonia projects --refresh` | Reconcile authorized Remote owners and import their knowledge receipts |

Ask “What evidence supported our last blueberry analysis?” to recall project notes, or “Check why my approved cluster run stopped” to investigate a campaign. The terminal shows the scope and fingerprint before executing a new proposal. A campaign or project grant covers its authorized jobs and bounded retries.

## Upgrade

Finish or reconcile running turns and jobs first. Back up the state directory (default `~/.amazonia`) and vault (default `~/AMAZONIA_Vault`). From a clean checkout on `main`, run the following to update to the reviewed main revision. On Windows use the explicit executable paths above or activate the virtual environment first.

```sh
git pull --ff-only origin main
python -m pip install --upgrade -e '.[agents]'
amazonia install
amazonia setup
```

A default reinstall preserves configured optional integrations. Rerun `amazonia install --with-evolution` to upgrade that environment. Home stores Egin checkpoints separately from the Obsidian vault. Existing cluster authorizations remain pinned to their original revision. Consult the deployment guide before changing a Remote.

## Development and deployment

The agent definition lives in `src/amazonia/agent/`. Add a skill directory with a description and a `SKILL.md` procedure. Home discovers it through the existing read-only skill capability. Site-specific scheduler accounting, shared filesystem durability, compute-node isolation and scientific acceptance require validation at each cluster.

For development, install test dependencies and run the fast suite from the checkout.

```sh
python -m pip install -e '.[agents,test]' build
python -m pytest -q
```

With a verified Egin installation, set `AMAZONIA_EGIN_TEST_STATE` to its state directory to enable native tests. The deployment guide gives the wheel upgrade and opt-in local model evaluation commands.

- [Architecture, skill development and checkpoint compatibility](docs/ARCHITECTURE.md)
- [Installation, HPC onboarding and release verification](docs/DEPLOYMENT.md)
- [Memory, reviewed learning and optional evolution](docs/MEMORY_AND_EVOLUTION.md)
- [Scientific software environments](docs/SOFTWARE.md)
- [Deployment acceptance checklist](docs/AUDIT.md)
- [Third-party notices](docs/THIRD_PARTY_NOTICES.md)


### Remote execution backends

The amazonia ssh onboarding command deterministically verifies SSH host keys,
detects SLURM, and offers the tmux backend only when the remote server does not
advertise a usable SLURM environment. Direct execution requires a separate,
explicitly approved project root, CPU/RAM/GPU ceilings and a concurrency limit.
Managed HPC jobs continue to use SLURM; tmux is **not** a scheduler or a way to
bypass an institution's job policies.

tmux keeps the approved Remote controller and individual scientific steps
running across SSH disconnections. Each step has an immutable submission
intent, a unique AMAZONIA-owned tmux session, a persistent log and a verified
exit-code receipt. A missing session without a receipt is *unresolved*, not
successful and not permission to resubmit. There is no mandatory tmux walltime;
typed time estimates still bound preflight/scientific-QC checks and the existing
research/project reasoning budgets. Server restarts can interrupt sessions:
recovery then requires inspection and reconciliation, not automatic replay.
AMAZONIA does not create a second agent or expose raw tmux commands to Egin.
