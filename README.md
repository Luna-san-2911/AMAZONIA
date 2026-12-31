<p align="center">
  <img src="docs/assets/amazonia-logo.svg" alt="AMAZONIA logo: a cock-of-the-rock perched on vines above the wordmark" width="520">
</p>

<p align="center">
  <b>A local agent harness for research, code and HPC. Bring your own model.</b>
</p>

<p align="center">
  <a href="https://github.com/Luna-san-2911/AMAZONIA/actions/workflows/ci.yml"><img src="https://github.com/Luna-san-2911/AMAZONIA/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.11%E2%80%933.14-17476B" alt="Python 3.11–3.14">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux-57886F" alt="Windows and Linux">
  <img src="https://img.shields.io/badge/models-OpenAI%20%7C%20Anthropic%20%7C%20Ollama%20%7C%20BYOK-BB711A" alt="Models">
  <img src="https://img.shields.io/badge/status-alpha-A21B24" alt="Alpha">
</p>

## What it is

AMAZONIA is an **agent harness**: it wraps a language model you choose in tools, skills, memory, checkpoints and an approval layer. The harness is the same for every provider. Plug in **OpenAI, Anthropic, Ollama (local or cloud), or any OpenAI-compatible gateway** such as OpenRouter or a university endpoint.

| | |
|---|---|
| 🔬 **Research** | Reads scoped project evidence and Markdown notes, and plans bounded analyses with scientific QC. |
| 💻 **Code** | Edits a scoped Git worktree, experiments in an offline Docker sandbox, and passes an independent check before handing back. |
| 🖥️ **HPC** | Runs approved campaigns on SLURM or tmux over SSH, within resource limits, and reconciles instead of blindly retrying. |
| ✅ **You stay in control** | Side effects are fingerprinted proposals that you approve. Every action leaves a receipt. |

<p align="center">
  <img src="docs/assets/architecture.svg" alt="You ask and approve; the AMAZONIA harness runs your LLM with tools, skills and memory; code runs in an offline sandbox; approved jobs run on an HPC cluster" width="700">
</p>

## Install

Requires Python 3.12, Git and a stable Rust toolchain. The first install builds the pinned Egin executable. Docker is optional and enables the coding sandbox.

<details open>
<summary><b>Linux</b></summary>

```sh
git clone https://github.com/Luna-san-2911/AMAZONIA.git && cd AMAZONIA
python3.12 -m venv .amazonia-home && . .amazonia-home/bin/activate
python -m pip install -e '.[agents]'
amazonia install
```
</details>

<details>
<summary><b>Windows PowerShell</b> (also needs MSVC Build Tools: Desktop development with C++)</summary>

```powershell
git clone https://github.com/Luna-san-2911/AMAZONIA.git; cd AMAZONIA
py -3.12 -m venv .amazonia-home
.\.amazonia-home\Scripts\python.exe -m pip install -e ".[agents]"
.\.amazonia-home\Scripts\amazonia.exe install
```
</details>

## Set up

```sh
amazonia setup            # guided: model, vault, accounts, sandbox, autonomy, SSH, context
amazonia setup sandbox    # optional: verify the offline Docker sandbox
amazonia ssh              # optional: register an HPC cluster
amazonia autonomy grant   # optional: let the coding worker experiment freely in the sandbox
```

Guided setup selects the model and vault, then offers optional GitHub, Entire, offline sandbox, autonomy and HPC Remote setup (key-only SSH; Duo/password clusters are not supported), followed by context and verification. It asks about optional steps and skips them when you press Enter. It never starts Docker or contacts a cluster without your yes, and grants autonomy only when you type `autonomy`. It ends with a summary and next commands; run it again at any time.

**Stuck coding runs.** A coding worker that spends its turn budget keeps its worktree. In chat,
`/resume <proposal ID>` gives it one more bounded slice (up to the step budget and the approved
timeout). Or settle it from a terminal: `amazonia code-task accept <proposal ID>` takes the
worktree as it is (recorded as unverified; the same task ID continues from it), and
`amazonia code-task abandon <proposal ID>` marks the run failed and keeps the worktree. Both ask
y/N; chat and the model cannot do either.

**Modes.** Chats start *supervised*: side effects are proposals you approve. *Workspace autonomy*
lets an approved coding task experiment in the free offline Docker sandbox without asking (paid
model calls still cost). `/mode inspect` lets read-only local inspection of registered project
roots run without a y/N; the grant expires and is bound to the session.
Every route uses a 32,768-token context except NaviGator Nemotron: new sessions on it use 131,072
when its model list reports at least that much, as recorded by setup or model-check. For that
route only, the setup context step contacts the provider's `/v1/models` with the route's key
(no model call) ([details](docs/DEPLOYMENT.md#local-account-setup-and-readiness)).

| Provider | How |
|---|---|
| OpenAI · Anthropic | Pick it in `amazonia setup`, enter your key |
| Ollama local / cloud | Pick it, then `amazonia models` and `amazonia use-model <name>` |
| Any gateway (BYOK) | Pick `byok`, enter the base URL and key; models are listed automatically. [Details](docs/PROVIDERS.md) |

Keys stay in your OS credential vault, never in chat or the repo.

## Work with it

```sh
amazonia chat --session blueberry
```

> *"What evidence supported our last blueberry analysis?"*
> *"Fix the failing parser test in my pipeline repo."*
> *"Check why my approved cluster run stopped."*

| Command | Purpose |
|---|---|
| `amazonia chat --new-session` | Start an independent conversation |
| `amazonia sessions` | List conversations, their migration status and one `next` command without calling a model; `--stuck` shows only chats that need attention; `--archive` moves aside chats that cannot migrate |
| `amazonia trace <session>` | Per-step time, tokens, tool error codes, context and replies that followed a failed execution, read-only |
| `amazonia hub` | Browser view of chats, approvals, diffs and findings |
| `amazonia projects --refresh` | Refresh authorized Remote projects |
| `amazonia autonomy show` | Show what the agent may do without asking |
| `amazonia covered-route show` | Show paid routes you declared for unattended queue work (`declare`, `revoke`) |

In chat: `/help`, `/status` (route, mode, context, approvals and cluster owners from local records), `/mode` (show; `/mode autonomy` grants after you type the word autonomy, `/mode supervised` revokes, `/mode inspect [off]` grants or removes local inspection after you type inspect; interactive terminal only), `/work` (saved state, no model call), `/resume` (continue unfinished work: an SSH check, the model turn, an approved coding task or investigation; with several it lists them and asks which (in a terminal; otherwise it lists them and runs nothing); a coding task or investigation needs `/resume <id>` or a y/N confirmation; `/resume-turn`, `/resume-code <id>` and `/resume-investigation <id>` remain as aliases), `/ssh-connect <alias>`, `/verification`. Approve or reject proposals with `approve <id>` or `reject <id>`.

## New in R40

| Capability | Command |
|---|---|
| Use AMAZONIA from T3 Code (Settings, Providers, Local ACP command) | `amazonia acp --env-file <file>` |
| One headless turn with a JSONL event stream | `amazonia run --session S --events jsonl "prompt"` |
| Approve a pending proposal (including floor classes from T3) in a terminal | `amazonia approve --list`, `amazonia approve <id>` |
| Let a spent turn continue by itself within your limits | `amazonia autonomy continue --slices 6 --hours 4 --all-sessions` |
| Allow that on a paid route (steps, not slices, are capped) | `amazonia covered-route declare <selection> --max-steps 180 --max-hours 4` |
| Literature review across OpenAlex, Semantic Scholar, PubMed, Europe PMC, arXiv, Crossref | ask for a literature review; approve `literature_search_plan` in the terminal |
| Measure tool-call argument repair | `python scripts/r40_reliability.py` |

Setup details, the env file format and the optional `AMAZONIA_LITERATURE_EMAIL`, `AMAZONIA_S2_API_KEY` and `AMAZONIA_NCBI_API_KEY` are in the [deployment guide](docs/DEPLOYMENT.md#t3-code-acp-and-long-runs-r40). Known limits are in the [deployment guide](docs/DEPLOYMENT.md#known-limits-for-t3-and-long-runs).

## What needs your approval

| Runs on its own | Needs your approval |
|---|---|
| Reading project evidence, notes, skills and status | Cluster jobs and campaigns |
| Reading existing notes | Manual `remember` writes, which need terminal approval |
| Experiments in the offline sandbox (with autonomy) | Changes to methods, thresholds or protected inputs |
| Self-checking and repairing its own patch | Paid model calls and web searches |
| Bounded read-only queue work | Publishing code or transcripts |

<details>
<summary><b>Upgrade</b></summary>

Finish or reconcile running turns and jobs, then back up `~/.amazonia` and your vault.

```sh
git pull --ff-only origin main
python -m pip install --upgrade -e '.[agents]'
amazonia install && amazonia setup
```

Existing chats and cluster authorizations keep their pinned revisions. Settled and paused chats from the previous release adopt the new Home prompt on their next turn; run `amazonia sessions` to see which cannot (for example a turn interrupted mid-step) and `amazonia sessions --archive <session>` to set them aside. Downgrading needs the old checkout. Class grants become stale when the effect table changes; inspect and grant them again in a terminal. `remember` remains a manual terminal-approved note write. See [upgrade from R37](docs/DEPLOYMENT.md#upgrade-from-r37-home-chats) for checkpoint migration and staged upgrades, and the [deployment guide](docs/DEPLOYMENT.md) before changing a Remote.
</details>

<details>
<summary><b>Develop</b></summary>

```sh
python -m pip install -e '.[agents,test]' build
python -m pytest -q
```

Set `AMAZONIA_EGIN_TEST_STATE` to an installed Egin state directory for native tests. The agent definition is in `src/amazonia/agent/`. Add a skill as a directory with a `SKILL.md`.
</details>

## Learn more

[Architecture](docs/ARCHITECTURE.md) · [Deployment and HPC onboarding](docs/DEPLOYMENT.md) · [Model providers](docs/PROVIDERS.md) · [Remote backends](docs/REMOTE_BACKENDS.md) · [Home notes and memory](docs/MEMORY.md) · [Software environments](docs/SOFTWARE.md) · [Site acceptance checklist](docs/DEPLOYMENT.md#site-acceptance-checklist) · [Known limits](docs/DEPLOYMENT.md#known-limits-for-t3-and-long-runs) · [Third-party notices](docs/THIRD_PARTY_NOTICES.md)

<sub>Logo and figure colors inspired by <a href="https://github.com/Luna-san-2911/Peru_Colors">Peru Colors</a>, led by Gallito de las Rocas.</sub>
