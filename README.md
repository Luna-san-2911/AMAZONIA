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

## Generic BYOK (optional)

The existing OpenAI, Anthropic, Ollama Cloud and Ollama Local providers are unchanged. To use a third-party gateway, run `amazonia setup model`, select `byok`, enter its API base URL, authorize the destination, enter your key, and AMAZONIA automatically lists the gateway's available models. Select a number, enter any exact model ID/routing alias, or type `?` to show the next catalog page. Advertised `auto`/`auto-code` IDs appear first; AMAZONIA never invents a router or silently selects one. OpenRouter documents `openrouter/auto` and `openrouter/auto-code`; for other gateways, use their advertised or documented aliases. Standard BYOK uses Chat Completions automatically. A bare host is expanded to `/v1` and shown for confirmation; keep any explicit API path, such as OpenRouter's `https://openrouter.ai/api/v1`. For an Anthropic-only gateway, type `byok-anthropic` at the provider prompt and use its base before `/v1/messages`. The underlying transport is selected once; the gateway controls model routing. Use only trusted HTTPS endpoints (HTTP is permitted only on loopback). Do not put credentials in a URL or use an endpoint that redirects authenticated inference requests.

AMAZONIA saves the non-secret endpoint, interface and model in one pinned model selection; the API key stays in the OS credential vault, scoped to the exact endpoint/interface. An endpoint-specific environment variable named by the setup prompt is an alternative, not a shared OpenAI key. Never paste keys into chat or commands. `amazonia use-model <new-model-or-alias>` changes the alias while retaining that BYOK endpoint. Use `amazonia chat --new-session` after switching models or endpoints; existing checkpoints retain their binding. Setup and automatic catalog discovery use read-only model-list requests without research prompts or paid inference; unavailable catalogs do not prevent entering an exact ID manually. Model IDs are opaque: e.g. `openrouter/auto`, `openrouter/auto-code`, `~anthropic/claude-sonnet-latest`, or a provider-defined routing suffix. Actual inference requires streaming and function-call compatibility with Egin. Proprietary API formats and explicit Responses-only aliases are not covered by this option; the original OpenAI provider retains its native Responses behavior.

Home coding workers use the same adapter. Remote Egin workers need the same endpoint-specific credential configured on that host by the operator; Home never uploads API keys. Optional ShinkaEvolve still requires its separate certified provider and budget gateway, and does not accept generic BYOK.

## Use

| Command | Purpose |
| --- | --- |
| `amazonia chat --session blueberry` | Resume a named conversation with its own checkpoint and project focus |
| `amazonia chat --new-session` | Open another independent conversation |
| `amazonia chat --plain` | Show Markdown replies and activity without color or animation |
| `amazonia sessions` | List local conversations without calling a model |
| `amazonia ssh` | Register an SSH key, select the Remote installation directory and review the compute-node installation |
| `amazonia projects --refresh` | Authenticate saved SSH profiles, refresh authorized Remote owners, and import their knowledge receipts |

Ask “What evidence supported our last blueberry analysis?” to recall project notes, or “Check why my approved cluster run stopped” to investigate a campaign. Chat shows model waits and tool activity as they happen. Type `/help` for chat commands. The terminal shows the scope and fingerprint before executing a new proposal. A campaign or project grant covers its authorized jobs and bounded retries.

Use `/ssh-connect <alias>` to check SSH and the registered Remote installation. If a check is interrupted, reopen the same chat session and use `/resume` after addressing the reported blocker. `/verification` shows the last verified stage, Remote revision evidence, and whether that SSH transport is connected now. `/work` shows the saved project, actions, and checkpoint state without a model call. Use `/work <proposal-id>` for an action's receipt or `/resume-turn` for a checkpointed model turn.

Approved coding tasks can search, inspect and edit a scoped Git worktree. Set an `exploration_seconds` budget in the reviewed code task to let its worker choose diagnostic commands inside the verified local Docker sandbox. Final verification uses independent approved tests. [Overhaul baseline and continuation plan](docs/OVERHAUL.md)

Run `amazonia hub` and open the loopback URL it prints to see saved conversations, approvals, investigations and Remote state. To send a queued browser message, review it in chat with `/hub-inbox`. Use `/resume-investigation <id>` to pick up an approved read-only worker batch. For project notes, `rank:<terms>` requests ranked lexical retrieval with Obsidian source paths.

With the optional `artifacts` dependencies installed, `amazonia inspect-artifact <path> --preview` renders supported images and PDFs locally and reports reproducible visual evidence. Use `--page` and `--text` for a selected PDF page. For model-based visual interpretation, review the `visual_review` proposal to authorize the chosen endpoint to receive a reduced-resolution PNG of the exact approved file or page.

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

See [the R1 and R2 engineering review](docs/R1_R2.md) for verification receipts, coding recovery, Hub steering, structural checks and benchmark commands.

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

Onboarding verifies whether the Linux user can enforce CPU and memory limits
with cgroup v2. The installation review identifies either verified systemd
limits or advisory capacity reservations. A systemd-backed job verifies its
own scope limits before starting work.

tmux keeps the approved Remote controller and individual scientific steps
running across SSH disconnections. Each step has an immutable submission
intent, a unique AMAZONIA-owned tmux session, a persistent log and a verified
exit-code receipt. A missing session without a receipt is *unresolved*, not
successful and not permission to resubmit. There is no mandatory tmux walltime;
typed time estimates still bound preflight/scientific-QC checks and the existing
research/project reasoning budgets. Server restarts can interrupt sessions:
recovery then requires inspection and reconciliation, not automatic replay.
AMAZONIA does not create a second agent or expose raw tmux commands to Egin.
