# Deployment checklist — NOT production-certified

## Current scope: remote HPC only

AMAZONIA’s Home computer hosts the conversational Egin runtime, isolated reviews and private
research memory; scientific pipeline execution is currently deployed only
to registered HPC Remotes. `amazonia ssh` collects the SSH host, user,
existing key path and (immediately after SSH verification) asks for the
**HPC-side AMAZONIA Remote installation directory**, distinct from the
existing research-data project root. It then collects the approved SLURM
partition and resource ceiling. The server host key must already be trusted
in the user's OpenSSH `known_hosts`. After one explicit installation review,
the installer stages a pinned release wheel and submits the existing Remote
bootstrap on a **compute node**, never on the login node. No manual second
installation command is needed after successful wizard submission.
For sites where non-interactive SSH omits the SLURM module from `PATH`,
the wizard accepts a verified absolute SLURM executable directory; it checks
`sinfo`, `sbatch`, `squeue` and `sacct` on the host, then prepends that
directory to noninteractive Remote command environments. The operator's
authenticated shell environment is otherwise preserved. No PTY or speculative
login-shell initialization is used. The stored directory belongs to the
SSH profile, not the LLM's prompt or the project memory instructions.
The state `bootstrap_submitted` is not equivalent to verified readiness.

The wizard checks for Python 3.11–3.14 with `venv` and `ensurepip` before
submission and pins the interpreter it finds. Use `amazonia ssh --python
/absolute/path/to/python` for a site-provided or user-installed interpreter.
On SLURM, the pinned path must also be available from the compute allocation.

Run `amazonia ssh --check <alias>` from an interactive terminal to authenticate
and check the saved Remote without submitting an installer or starting a model.
Inside `amazonia chat`, use `/ssh-list` to find the saved alias and
`/ssh-connect <alias>` to authenticate and check Remote readiness. Each chat
process owns its own SSH connection. Run `/ssh-connect <alias>` again to refresh
readiness or reconnect after a disconnect. Home verifies the pinned Remote RPC
and its discovery profile before reporting the installation ready. If the
check reports an installer job, inspect that job before attempting a reinstall.
If TCP times out before authentication, verify that Home is on the network or
VPN that reaches the saved SSH host and port.

Run `amazonia projects --refresh` from an interactive terminal to authenticate
saved SSH profiles and refresh authorized project owners. Unreachable projects
retain cached status with a `refresh_error`, and the command exits nonzero if
any refresh or knowledge transfer needs attention.

For direct tmux hosts, the installation review identifies whether CPU and RAM
are kernel-enforced or admission estimates. The systemd mode uses a transient
user scope with cgroup v2 and verifies the limits before executing each job.
Advisory mode uses the requested reservations to admit work. Use systemd mode
or a site scheduler when the deployment requires hard resource ceilings.

The SSH wizard currently supports **SSH keys only**, not Duo or interactive
password challenges. It stores connection metadata privately and records a
non-secret connection note in Obsidian. It never saves the private key contents
or credentials to scientific memory. The obsolete `setup ssh` and
`setup vault` shortcuts are not part of the CLI; change the vault through
`amazonia setup`.

No Home script runner, trusted-local-workspace permission system or automatic
local execution is included. Existing bounded campaign authorization and
independent scientific QC remain unchanged.

## Local account setup and readiness

AMAZONIA uses **one guided setup** instead of a separate general check command:

- `amazonia setup` displays the **current Obsidian vault path** before asking
  whether to change it. If a new path is confirmed, the previous folder is
  preserved. Previously acknowledged scientific notes block an unreviewed
  vault migration.
- It configures the selected model and can offer to install and connect the
  pinned GitHub CLI, Obsidian Headless and Entire CLI with separate consent.
  Each optional account setup continues even if another fails; AMAZONIA
  never receives account passwords.
- The final setup stage automatically verifies dependency imports, package
  compatibility, selected model credentials, local Git, the installed Egin runtime and the Obsidian vault.
  ShinkaEvolve is an optional status check. Missing essential components
  make setup exit nonzero. SSH and isolated offline tests are reported
  separately because they may be optional for local-only workflows.
- Setup performs a **bounded, read-only** provider connectivity probe using
  the selected model's provider. OpenAI and Anthropic model-list checks can
  authenticate, but Ollama Cloud's public catalog only establishes
  connectivity—it **does not** validate the user's API key. A transient
  provider/network failure is a warning, not proof of invalid credentials.
  **No model inference or potentially billable request is sent during setup.**
- The context step shows the route's context limit and input budget for a new session.
  Every route uses the shipped 32,768 tokens, except NaviGator Nemotron
  (`nemotron-3-super-120b-a12b` at the NaviGator base URL). For that route only, the step
  reads the context length from the route's own `/v1/models`: `max_input_tokens` (LiteLLM
  gateways; NaviGator reports `max_input_tokens: 262144` and no `max_model_len`) or
  `max_model_len` (vLLM), the smaller if a row has both. The request refuses redirects,
  sends the key only to that HTTPS base URL, and uses an 8-second timeout for each socket
  operation. This is the only part of the context step that contacts the provider, and
  only for NaviGator Nemotron; it uses the route's key and calls no model. The value and
  the field it came from are stored, without the key, as `model_contexts` in Home state.
  Both setup and `amazonia model-check --allow-external` refresh it and report the value,
  the field and the outcome: raised to 131,072, kept at 32,768, or probe failed with the
  previous record kept. Re-running `amazonia setup` is the free refresh; `model-check`
  also runs its synthetic model check, which is a model call that may be charged. A failed
  request or a list without a usable value keeps the previous record; only a valid
  reported number replaces it, so a smaller one lowers it. The ceiling stays at 131,072
  even though NaviGator reports 262,144: that is the size the P2.2 traces support, and
  it leaves a safety margin below what the gateway advertises.
- The record affects new sessions only. When a session's checkpoint is created it pins
  its ceiling (`context_ceiling`): 131,072 (`context_limit = context_focus = 131072`) if
  the record reported at least that much, otherwise 32,768. Every later turn of that
  session uses the pin, whatever the record says. A checkpoint without a pin, such as an
  existing NaviGator Nemotron chat from R37 or earlier, keeps 32,768 and its binding, so
  it is not stranded; start a new session with `amazonia chat --new-session` to use
  131,072. A new 131,072 session has a different Egin binding from a 32,768 one on the
  same route. A valid pin is honoured even if a later release changes or drops the route's
  ceiling; a pin that is not a plausible integer blocks the session as a corrupt
  checkpoint instead of silently changing its binding. A session pinned at 131,072 cannot
  be opened by an earlier release (its binding differs), so downgrading needs a new
  session. No other route's settings or binding change. A local `runtime/context_limits`
  entry can still only lower the limit. The Home prompt and specs changes of this release
  are migrated as described under "Upgrade from R37".
- Output cap (R38 P3.4): a new NaviGator Nemotron session also pins `output_limit` =
  8,192 and sends it to Egin as `max_tokens`, with or without a `model_contexts` record
  (P2.2: 8,192 would have cut none of 2,941 normal calls; three runaway outputs of
  63k–243k tokens took 27% of model time). A checkpoint without that pin, including a
  P3.1 checkpoint created before this change, sends no `max_tokens` and keeps its binding;
  a pin that is not a plausible integer blocks the session. No other route gets a cap,
  `reasoning_effort` or sampling settings; those are added only for a model profile that
  needs them. `agent.toml` sets no `deadline`, so Egin's low-effort retry of a slow call
  stays off.
- Cut outputs. Egin does not keep the provider's `finish_reason`, so AMAZONIA treats a
  model output whose reported completion tokens reach the cap as cut off. Detection
  depends on the provider reporting usage (NaviGator does, with reasoning counted in
  completion tokens); without it a cut is not seen. What happens to a cut output:
  - Egin refuses a tool call whose arguments are not valid JSON before anything is
    dispatched. It runs blank arguments as `{}`, and a provider may re-close cut
    arguments into valid JSON, so a cut call can still run. AMAZONIA then records the
    tool names (never arguments) as `cut_tool_calls_dispatched` on the turn's task. The
    turn is `unverified`, or `blocked` when the tool is not a replay-safe read: its
    effect may not be what was intended, so check `/work` and the result.
  - A cut final reply is flagged (`reply_truncated`) and the turn stays `unverified`,
    never `completed`. Both outrank `awaiting_approval`; a pending proposal is still
    listed.
  - The next step tells the model once, in a note marked for Egin (never the system
    prompt, so the binding is unchanged), that its output reached the 8,192-token limit
    and to split large content.
  - The notices for cut outputs and for a reply after a failed execution appear in Home
    chat only. The step log and `amazonia trace` record them for every session
    (`output_truncated`, `cut_tool_calls_dispatched`).
- Egin's own model-list lookup (`model_info`: the You.com router list for a bare model ID,
  the Vercel AI Gateway list for gateway/OpenAI IDs) never runs in AMAZONIA: the
  external-mode patch skips it in the turn loop, and `agent.toml` keeps `vision`,
  `review` and `helper` off, which closes the other paths. Tests assert both, and a native
  test runs a step through a recording proxy that sees no request.
- Egin's HTTP client has no connect timeout of its own. Adding one would change the
  binary and so the binding of every session on every route, so it is deferred. Egin
  itself retries a failed model call (including a failed connect) for up to 600 s. A hung
  connection is bounded by the turn deadline: each `egin step` process gets the turn's
  remaining time (600 s by default for a Home turn) and is killed when it runs out. The
  step then ends as `process_timeout` with the checkpoint safe, and the turn continues
  with `/resume-turn`.
- The input budget counts 3 bytes per token at 32,768 tokens and 1.75 bytes per token
  for a raised ceiling, after the reply reserve (4,096 tokens, or the session's output
  cap when larger), the tool definitions (about 4,900 bytes for Home) and 1,024 bytes of
  slack. For Home chat on NaviGator Nemotron with the 8,192 cap that is 67,768 bytes at
  32,768 tokens (80,056 without the cap; a 60 KB request still fits) and 209,080 bytes at
  131,072 tokens (216,248 without the cap). At 32k, compaction starts at about 17,600 tokens of
  ordinary text (4 bytes per token), about 14,900 with the cap. Numeric data averaging at least 1.75 bytes per token (P2.2
  measured about 1.8) then fills a capped 131k budget and the tool definitions with at
  most about 122,300 tokens, below the 122,880 left after the reserve. Per-message
  formatting tokens are not counted separately. The budget is not part of the binding.
- Existing cloud keys can be reused from the operating system's credential
  vault and are shown only as **configured**, not as authenticated. Local
  Markdown memory needs no Obsidian account. Obsidian Sync and existing Entire Trail review remain opt-in.
  Local Egin checkpoint capture requires separate authorization for each Git project.

Home note storage uses descriptor-relative operations on Linux local ext4, XFS,
Btrfs, tmpfs and overlay filesystems. It pins directory and leaf identities and
rejects mount crossings. Windows and filesystems outside this list lack
scoped note support. When Linux filesystem or mount inspection fails, note
operations stop with a protection error. Keep the vault root's outer ancestors
operator-controlled and keep memory scope directories in place while writes
run. Independent edits can overlap the store lock. Use `notes.reconcile`
to recover an interrupted transaction whose recorded versions still match.

Managed GitHub and Entire CLI downloads are pinned and checksum verified.
Failed or interrupted binary promotions restore an executable backup when
one is verified. Broken managed npm installs can be reconstructed from the
version-scoped managed directory only; vault files remain untouched. If
diagnostics show an unavailable checkout revision, verify local Git state
before assuming that `pip install -e` installed the latest commit.


**Home**: Python 3.11/3.12, Git, current stable Rust/Cargo for the pinned
Egin build, provider credentials, local user-only state and an Obsidian-compatible
vault. Install with `pip install -e ".[agents,test]"`, run `amazonia install`
and `amazonia setup`, then `amazonia chat`. Node.js is needed only for the
optional Obsidian Headless client. Native Windows builds need the stable
MSVC Rust toolchain and Microsoft C++ Build Tools. Egin's optional OAuth
sign-in and token persistence are disabled on Windows rather than writing
credentials with weakened permissions; provider keys and the authenticated
local MCP bridge do not use that facility. Use `AMAZONIA_MODEL` or `--model`.

A new `amazonia install` first tries a prebuilt Egin executable pinned in
`amazonia.egin_prebuilt.PINS` for the Egin revision and platform (x86_64 Linux or
Windows). The download must be HTTPS from GitHub release hosting and its sha256 must match
the pin exactly; otherwise (no pin, unknown platform, download failure, mismatch, or a
binary that does not run) the download is deleted and the Cargo build above is used. The
prebuilt binary is downloaded and run under a staged name first, so a failed replacement
leaves the current binary in place. Progress and warnings go to stderr.
**An already verified Egin binary is never replaced by `amazonia install`.** Every Egin
checkpoint is bound to the binary's sha256 and Rust builds are not reproducible, so a
prebuilt binary has a different digest from a local Cargo build, and the Home migration
(`home_migration.DEFINITIONS`) covers only prompt and spec changes under the same binary.
`amazonia install-egin --reinstall` (or a repair after the binary went missing or changed)
installs a new binary and prints a warning with the old and new digests: chats bound to the
old binary then report `unknown_definition` in `amazonia sessions`; archive them with
`amazonia sessions --archive`, or open them with the old binary.

**Remote**: first configure a trusted SSH config alias and known_hosts in
Home. Register a pinned AMAZONIA Git revision, approved project roots,
account/QOS, partition ceilings and a user-owned state directory. Home builds
the release wheel and stages it with the hash-pinned `packaging` wheel over SSH.
The approved installer verifies the checksums, creates a virtual environment,
installs the staged wheels offline, and runs `pip check` before configuring the
site and discovering resources.
Neither the login node nor compute nodes need a private GitHub token or
repository clone. The local workstation remains the permanent headquarters.

The Home registry distinguishes `stage_intent`, `stage_uncertain`,
`bootstrap_intent`, `bootstrap_uncertain`, `bootstrap_submitted` and
`ready`. A staged package can be resent idempotently with the exact hash.
An uncertain Slurm installation submission **must** be reconciled; AMAZONIA
never resubmits it just because the SSH response went missing. Existing
installations or incomplete virtual environments are preserved for inspection,
not silently deleted or overwritten. A verified Remote response must match
Home's headquarters identity, pinned Git revision and storage schema.

Before ANY real cluster launch:

1. Obtain institutional approval for compute-only execution and identify
   usable partitions, accounts, QOS, GPU GRES and walltimes.
2. Prove shared-storage atomic mkdir, replace, directory fsync and lock
   visibility from separate compute nodes, and investigate purge/quota limits.
3. Verify `squeue`, `sacct`, `sbatch`, account permissions and a simple
   success/failure/time-out test job; do not assume the scheduler simulator
   reflects the host's exact state semantics.
4. Verify local Git access to the private AMAZONIA repository, build the
   exact reviewed wheel on Home, and confirm SSH staging of that wheel with
   its SHA256. No GitHub token should be copied to the cluster.
5. Establish a vetted, externally enforced `AMAZONIA_TEST_SANDBOX` wrapper that
   isolates credentials, filesystem mounts, network and resources. This
   repository does not implement an OS security boundary.
6. Validate the afterany successor chain, SLURM job ID reconciliation and
   owner-lock recovery under real kills, eviction and account outages.
7. Confirm independent scientific QC and provenance on real research data,
   including long-running campaigns and cross-campaign dependencies.
8. Pin and audit optional external tool versions before enabling Evolution,
   Entire ingestion or scientific illustration generation.

### Model key on compute nodes (R38 P5.1)

Release note: inside a generated batch job, a model key in an environment variable is no
longer used. Create the key file below before running cluster jobs. The error names any
ignored variable.

Every SLURM submission (jobs and the Remote bootstrap) uses `sbatch --export=NONE`, so
the job does not inherit the submitting shell's variables. AMAZONIA does not put the key
in sbatch arguments or the job script, so neither the job environment nor the copy of it
SLURM may record should hold the key. SLURM's accounting and site prolog behaviour have
not been verified on HiPerGator (P5.6). The job script sets only:

- `HOME` and `PATH`, if SLURM left them unset, and `TMPDIR`, if SLURM set it;
- `AMAZONIA_IN_JOB=1`, which marks the batch step path;
- `AMAZONIA_MODEL_KEY_FILE` (a path) and the proxy and CA settings `HTTPS_PROXY`,
  `HTTP_PROXY`, `NO_PROXY` (either case), `SSL_CERT_FILE`, `SSL_CERT_DIR` and
  `REQUESTS_CA_BUNDLE`, each only when set in the Remote's own shell. A proxy URL with
  `user:password@` is refused;
- `AMAZONIA_INPUTS` where the step needs it;
- then `SLURM_EXPORT_ENV=ALL`, so `srun` steps inside the job inherit this environment.

Script variable names containing KEY, TOKEN, SECRET, PASSWORD or CREDENTIAL are refused.
This is a check on names only. It does not inspect values.

On the batch step path (`AMAZONIA_IN_JOB=1` inside a SLURM job), each Egin turn reads the
key from a key file and passes it to the Egin child only in its process environment
(`AMAZONIA_EGIN_MODEL_KEY`). The key is not on argv, in the job script, in checkpoints or
in step logs. Environment variables and the OS keyring are ignored there. Setup and
probe commands in a job treat a missing or unsafe key file as "no key". `SLURM_JOB_ID`
alone does not select this path.

Create the files yourself on the cluster, over your own SSH login. AMAZONIA does not copy
keys to the cluster:

```bash
mkdir -p ~/.amazonia && chmod 700 ~/.amazonia
umask 077; cat > ~/.amazonia/model-key     # paste the NaviGator key, Enter, Ctrl-D
chmod 600 ~/.amazonia/model-key
```

- `model-key` holds the NaviGator key only. Every other credential uses its own file in
  the same directory, `model-key.<credential name>`, for example
  `model-key.OLLAMA_API_KEY`, or `model-key.AMAZONIA_BYOK_<hash>_API_KEY` for another BYOK
  gateway. The missing-file error prints the exact name. One provider never receives
  another provider's key.
- For another directory, export `AMAZONIA_MODEL_KEY_FILE=/absolute/path/model-key` in
  the shell that runs the Remote. A leading `~` is expanded once, the same way for the
  script and the reader. The path, never the key, is written into each job script.
- Each file must be a regular file (not a symlink), owned by you, with no group or other
  permission bits, holding one key on one line (at most 4 KiB). The check reads mode
  bits only: POSIX ACLs and filesystem-specific permissions are not checked. A refused
  file stops the step before any model call, with the fix (`chmod 600 …`,
  `chmod 700 <dir>`, or the `umask 077; cat > …` command). Fix it and resume.
- To rotate a key, overwrite the file. The next turn uses the new key.

HiPerGator assumptions, pending admin answers (P5.6):
- `$HOME` is visible from compute nodes with POSIX modes honoured. If it is not, or the
  admins prefer `/blue`, use `/blue/<group>/<user>/.amazonia/model-key` with a 0700
  directory. Check that `/blue` group ACLs do not widen access (`getfacl`).
- Jobs start with `--export=NONE`, so `module load` and the login shell's profile are
  not inherited. The Remote uses the absolute venv Python, so no module is needed.
- The bootstrap may still use the bare `python3`: older Host records are not migrated,
  and the bootstrap job sets a `PATH` fallback.

The project deliberately fails closed on unsupported host profiles, ambiguous
submission outcomes, stale owner locks, unknown artifacts and unverified
scientific acceptance. No scripts should be run on HiPerGator merely because
GitHub CI is green.

**Entire**: GitHub synchronization may mirror PRs, but it does not create
native coding-session checkpoints from connector-based GitHub writes. Use
authorized read-only Entire Trails when available.

**Evolution**: ShinkaEvolve's `max_api_costs` is not a hard financial cap;
external quota enforcement is mandatory. No unattended production upgrades
or merges are authorized by this repository.

## Approved recurring Evolution on Home

An Evolution policy is first proposed and approved through `amazonia chat`,
then bound to a pinned `initial.py` seed and `evaluate.py` evaluator with
`schedule_evolution`. Each run requires a separately validated
`AMAZONIA_EVOLUTION_SANDBOX` executable that enforces real CPU/memory/network,
credential and **hard API billing** limits. Merely setting an environment
variable does not certify a sandbox. ShinkaEvolve's internal cost limit is
not a hard cap. Candidates are unverified and never auto-merged.

**Real isolation requires the wrapper.** Home gives the worker no store path,
but a worker or candidate running as the Home user can still open the store by
its real path. The wrapper must run the worker as a separate user, or in a
container without the Home store mounted. Declare this in the environment
that launches Evolution:

```bash
export AMAZONIA_EVOLUTION_ISOLATION=separate_uid   # or: container
```

Launch is refused without it. `AMAZONIA_EVOLUTION_ISOLATION=accept_same_uid_risk`
runs anyway with the wrapper as the Home user; the run record then carries
`"declared_isolation": "accept_same_uid_risk", "same_uid_risk": true`.

The declaration is an attestation with a basic check, not a proof. The worker
writes its `os.getuid()` (or `null` where there is none, as on Windows) and
whether `/.dockerenv` or `/run/.containerenv` exists into `claim.json`. Home
records `isolation_check`: `passed` when `separate_uid` reports a uid other
than Home's or `container` reports a marker; `failed` when it does not;
`unknown` when no uid is available; `not_applicable` for
`accept_same_uid_risk`. Only `passed` and `not_applicable` end in
`candidates_unverified`. Any other result ends in `isolation_unverified`:
promotion is refused, the work directory is kept and the policy stays blocked
until the run is reconciled. A worker that lies about its uid or creates a
marker file passes this check.

The wrapper is invoked as `<wrapper> <task-root> <python> -I -m amazonia.cli
_evolve --work <dir>`. `<dir>` is a fresh private directory outside the store
holding only the lease. The worker claims the lease there once, runs
ShinkaEvolve and writes `result.json`; Home reads the claim and the result
without following links, with size caps, checks the exact schema and imports
them under the reservation it already holds. The worker environment holds
PATH, SYSTEMROOT, WINDIR, LANG and LC_ALL, HOME/USERPROFILE/APPDATA/
LOCALAPPDATA/XDG_*/TMP/TEMP/TMPDIR pointing into `<dir>`, and the approved
model key. Candidates are evaluated through `amazonia/evolution_eval.py`,
which starts the approved `evaluate.py` with `python -I` and an allow-listed
environment, so the key is not inherited. A same-user candidate can still read
its parent process. After a failed run the directory is kept and named in the
run record (`worker_dir`) for reconciliation, and the budget stays reserved.
Any run that is not `candidates_unverified` (including a previous release's
`worker_running`) blocks new launches and scheduled ticks for its policy.

Upgrade notes (R38 P5.7):

- `_evolve` now takes only `--work <dir>`. `--state`, `--policy`,
  `--task-root`, `--model`, `--seed`, `--evaluator`, `--run-id` and `--gate`
  are gone. A wrapper that parses or rewrites the old arguments must be
  updated and re-attested.
- Set `AMAZONIA_EVOLUTION_ISOLATION` (above) before the next launch.
- The evolution model must carry a provider prefix (`ollama-cloud:`,
  `ollama-local:`, `openai:`, `anthropic:`). Unprefixed models used to run
  with the full parent environment; they are now refused before any budget is
  reserved.
- Manual reconcile of a run in `needs_reconciliation` or `isolation_unverified`
  (there is no reconcile command): (1) inspect the directory named in the
  run's `worker_dir` (`lease.json`, `claim.json`, `result.json`, the
  wrapper's logs) and the provider's billing to see what was spent; (2) settle
  the run record in the Home store by hand with the outcome you found; a policy
  stays blocked until no run of it is unsettled, and its budget reservation is
  never released, so a new run needs a newly approved policy; (3) delete the
  `worker_dir` directory.
- The ShinkaEvolve environment needs this release of `amazonia`; an older one
  rejects `--work`, the run ends in `needs_reconciliation`, and nothing is
  spent.

The deterministic internal trigger is:

```bash
/absolute/home/venv/bin/amazonia _evolution_tick --state /absolute/home/.amazonia
```

A user-authorized OS scheduler (Linux systemd user timer, macOS launchd or
Windows Task Scheduler) can invoke this on Home. Scheduling is opt-in, not
installed automatically. It cannot execute while Home is powered off.
A failed or interrupted activation remains in `needs_reconciliation` and
must not be automatically retried. This separation preserves bounded spend.

## T3 Code, ACP and long runs (R40)

### Add AMAZONIA to T3 Code

AMAZONIA speaks the Agent Client Protocol over stdio, so any ACP client can drive a Home chat. In T3 Code open Settings, Providers, Add provider, choose "Local ACP command" and enter:

```text
<venv>/bin/amazonia acp --env-file <file>
```

`<venv>` is the virtual environment AMAZONIA was installed into (for example `~/.venvs/amazonia`). Each ACP session is one Home chat session and takes the chat's lock, so close a terminal chat on the same session first. The agent answers `initialize`, `session/new`, `session/prompt` and `session/cancel`; `session/load` is not offered, so a new T3 thread starts a new session (earlier ones stay in `amazonia sessions`).

T3 starts the command without your shell environment, so provider credentials come from the env file:

- One `export NAME=value` line per variable (`NAME=value` also works; blank lines and `#` comments are skipped; matching single or double quotes around the value are removed).
- Only these names are accepted: `AMAZONIA_MODEL`, `AMAZONIA_LITERATURE_EMAIL`, `AMAZONIA_S2_API_KEY`, `AMAZONIA_NCBI_API_KEY`, `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `OLLAMA_API_KEY` and `AMAZONIA_BYOK_<NAME>_API_KEY`. Any other line is dropped and counted, never printed.
- The file must be a regular file (not a symlink), owned by you, mode 0600 (`chmod 600 <file>`), UTF-8 and under 64 KB. Anything else is refused with the reason.
- The file is read once at start. Values are never echoed or logged.

Check the set-up without T3: `amazonia acp --env-file <file>` waits for JSON-RPC on stdin; a line `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":1}}` is answered with the agent's capabilities.

### Approvals from T3

A proposal for a non-floor action that no class grant could auto-run asks you in T3 (`session/request_permission`); the answer must carry the shown fingerprint. Floor classes (cluster, cost, self-change, publish-credentials, local-exec) and the actions in `NEVER_AUTO` (including `literature_search_plan`) are never approvable from T3. T3 shows the exact record, and you approve it in a terminal:

```sh
amazonia approve --list        # pending proposals of every session
amazonia approve <id>          # show the record and fingerprint, then y/N
```

`amazonia approve` uses the same record display, fingerprint check and execution as the chat prompt and records `approved_via: terminal-cli`. It never runs the model. The process that owns the session runs the model's follow-up turn exactly once (a claim marker on the proposal prevents a second one): an ACP prompt that shows "Waiting for terminal approval" stays open and polls every 2 s for up to `AMAZONIA_ACP_APPROVAL_WAIT` seconds (default 1800, at most 86400; `session/cancel` stops the wait), then streams the follow-up in the same prompt; when the wait ends first, the proposal stays pending and the next prompt picks up the approval. A chat picks it up before reading the next input. If the owning process exits between claiming and running the follow-up, the receipt stays in `action_history`; ask the model to read it. Grants stay as before: `amazonia autonomy grant --class <classes>` in a terminal only.

### Automatic continuation

A turn that spends its slice budget (30 model steps) normally stops and waits for `/resume`. To let it go on by itself, set limits in a terminal:

```sh
amazonia autonomy continue --slices 6 --hours 4 --all-sessions   # limits (slices 1-50, hours 0.1-24)
amazonia autonomy continue --revoke                              # remove the default limits
amazonia autonomy show                                           # shows grants and limits
```

The default applies to ACP and `amazonia run` sessions; in a chat, `/continue N [hours]` sets a limit for that chat. Neither the model nor chat can raise the terminal default. Continuation stops on: done, a proposal waiting for approval, the slice or hour limit, the declared step cap, a refused tool or an uncertain effect (`Blocked`, reconcile first), your interrupt, or a route that is neither free nor covered.

A free local route (`ollama-local:*`) needs only the limits. A paid route also needs a covered-route declaration you make in the terminal:

```sh
amazonia covered-route declare <selection> --max-steps <slices x 30> --max-hours <H>
amazonia covered-route show
```

For example, 6 slices over 4 hours on `ollama-cloud:gemma4:31b` is `amazonia covered-route declare ollama-cloud:gemma4:31b --max-steps 180 --max-hours 4`. The cap counts model steps, not slices, because a slice is what costs money: one slice can take up to 30 steps, so a slices-only cap would not bound spend, and continuation charges every slice its full 30 steps. If the limits would exceed the declared steps, continuation stops with the exact `declare` command to run. AMAZONIA never makes a declaration for you.

### Headless runs

```sh
amazonia run --session <id> --events jsonl [--model M] [--continue N] [--hours H] "prompt"
echo "prompt" | amazonia run --session <id> --events jsonl -
```

One user turn, events as one JSON object per line on stdout (the event types are in the grammar below). It never approves anything. `--continue N` allows up to N slices for this run, within a route the limits allow; each spent slice is a `slice_ended` event and the user turn ends with exactly one `turn_finished`. Exit codes: 0 done, 1 error, 3 slice budget spent (checkpoint kept; run again or continue), 4 waiting for approval (use `amazonia approve`).

When Egin returns a final HTTP 4xx or 5xx refusal, `amazonia run` exits with code 1. Egin retries 429 and 5xx internally. If the turn deadline expires first, the harness reports a timeout and preserves the checkpoint. Stderr and the `error` event report the HTTP status, a short reason when the response has a safe structured error, and guidance for the operator. The JSONL event includes `http_status`. The harness only retries HTTP 408, 429 and 5xx, within the turn budget. When a refusal ends a turn with no committed step or capability dispatch, send the request again once the provider is available. If an earlier step committed, the checkpoint stays available for `amazonia resume-turn`. An interrupted effect still requires reconciliation.

Terminal chat, ACP and `amazonia run` use the same sanitized provider refusal message during automatic continuation. Its `error` event keeps the HTTP status, and each frontend finishes the logical turn once even when continuation stops at a slice limit, cancellation, route change or refusal. Generic tool refusals remain on the tool-blocked path. An Egin/Home deadline with no final provider response remains `process_timeout`, with no inferred HTTP status.

#### Event grammar

The grammar is data in `src/amazonia/events.py` (`SCHEMA`, `OPTIONAL`, `RULES`); this table is `events.render_grammar()` and a test fails when it differs. `EventBus` advances the grammar independently of display delivery, counts sink failures, records every violation in `bus.violations`, and raises `GrammarError` inside `events.strict()`, which the tests switch on. Explicit continuation starts compaction validation from the saved checkpoint for that session. An operational failure during a resumed slice closes that slice and the logical turn while retaining the checkpoint; the failed dispatch is never retried automatically.

<!-- events-grammar:begin -->
| Event | Required fields | Optional fields |
|---|---|---|
| `turn_started` | none | `text` |
| `model_waiting` | none | none |
| `assistant_text` | `text` | none |
| `tool_started` | `name`, `arguments` | none |
| `tool_finished` | `name`, `ok`, `error_code`, `excerpt` | none |
| `step_committed` | `usage` | none |
| `context` | `usage` | none |
| `compacted` | none | `compactions` |
| `proposal` | `id`, `action`, `effect_class`, `fingerprint`, `awaiting` | none |
| `approval_result` | `id`, `status` | none |
| `slice_ended` | `reason` | none |
| `turn_finished` | `text`, `stop` | `warnings` |
| `error` | `message` | `http_status` |

Every event also carries `type`, `session`, `seq`, `at`. Order rules:

- **opens**: A unit starts with `turn_started` (a user turn or an auto-continue slice) or `approval_result` (an approval, with or without a follow-up turn); nothing else may arrive while no unit is open.
- **one-finish**: A turn ends with exactly one `turn_finished`; it is the last event of the turn, and no event follows it until the next opener.
- **slices**: `turn_started` may not arrive inside an open turn, except as the next slice right after `slice_ended`; that slice's `turn_started` has no `text`, and a `turn_started` without `text` is only valid there. After `slice_ended` only `turn_started` (the next slice), `error` or `turn_finished` may follow.
- **steps**: `step_committed` follows a `model_waiting` of its own step. `context` follows a `step_committed` (or the `compacted` it caused). `compacted` follows `turn_started`, `approval_result` or `step_committed`.
- **compactions**: When `context.usage.compactions` rises, a `compacted` event with that count has been sent before it.
- **fields**: An event carries its required fields and at most the optional ones listed.
<!-- events-grammar:end -->

### Literature search

`literature_search_plan` runs one bounded, terminal-approved search across OpenAlex, Semantic Scholar, PubMed, Europe PMC, arXiv and Crossref and writes a dossier and a vault note. Optional operator settings, read from the environment or the env file only (the model cannot set them):

| Variable | Effect |
|---|---|
| `AMAZONIA_LITERATURE_EMAIL` | Contact address sent to OpenAlex and Crossref (`mailto`) and NCBI (`tool`, `email`), and the condition for Unpaywall open-access lookups. Without it those services still work and Unpaywall is skipped. |
| `AMAZONIA_S2_API_KEY` | Semantic Scholar key, sent as a header. Without it that source uses the shared anonymous pool and is the one most likely to be rate limited (`incomplete`). |
| `AMAZONIA_NCBI_API_KEY` | NCBI E-utilities key: PubMed requests are spaced about 0.11 s apart instead of 0.34 s. |

An `incomplete` dossier (a source failed or the deadline passed) is not final: approve the identical plan again and a new revision (`<id>-r2`, linked by `supersedes`) is stored; the old record stays readable. A complete dossier is never searched again.

### Measure tool-call reliability

```sh
PYTHONPATH=src python scripts/r40_reliability.py [--json]
```

Replays synthetic malformed calls against the eight Home capability schemas and the worker schemas, with and without argument repair, and prints the invalid-argument rate (no model, network or capability is called).

### Known limits for T3 and long runs

`amazonia acp` does not offer `session/load`, so a reopened T3 thread starts a new session; earlier ones stay in `amazonia sessions`. A change to the effect table makes older grants stale and they are not honoured: run `amazonia autonomy show`, then grant again with `amazonia autonomy grant --class ...` in a terminal.

## Everyday operator tasks

These commands and views read or change local Home state. None of them approves an action.

### Watch work

- `/work` in chat shows the checkpoint, task phase, recent proposals and SSH status; `/work <id>` rechecks one receipt. `/monitor` shows saved campaigns, model usage and action outcomes.
- `amazonia hub` prints a private loopback URL. Keep it private. Overview, Project plans, Workspace (investigations), Runs and Evidence read local records only: they make no SSH, scheduler or model request, so a disconnected page is stale. Text queued in the Hub reaches a chat only through `/hub-inbox`, and approvals stay in the terminal.
- In Project plans, a completed coding task offers a diff of tracked and staged files (untracked files need terminal review) and previews of its approved text and JSON outputs. A saved finding, Reviewed or Flag for follow-up, is not an approval and becomes stale when the plan or candidate changes.
- An executed action, passing tests and scientific acceptance are separate outcomes. A submission receipt proves dispatch only.

### Grants, inspection folders and default tests

Only a terminal changes these settings. The model cannot.

- `amazonia autonomy grant --class read,local-write --session SESSION --days 7` lets those effect classes run without a y/N; `--all-sessions` covers every chat. A grant lasts 30 days by default and at most 90. `amazonia autonomy show` lists grants and `amazonia autonomy revoke --class ...` removes them. [Actions](ACTIONS.md) shows each action's class and which ones always ask.
- After a public search runs in a session, nothing else runs under a grant until your next message, and one message allows at most three automatic runs.
- `amazonia inspect add-root PATH`, `remove-root PATH` and `list` choose folders outside registered projects that local inspection may read.
- `amazonia project set-tests PROJECT -- python -m pytest -q` sets the default test command of a registered project; `show-tests` and `clear-tests` read and remove it.
- A pending proposal expires after 24 hours: it can then be rejected but not approved. Set `proposal_expiry_hours` in `home-config.json` in the Home state directory to change this.

### Project plans and handoffs

An operator saves a plan of 1 to 12 tasks for a registered or tracked project. Write it as JSON:

```json
{"tasks": [
  {"id": "design", "objective": "Design the input checks"},
  {"id": "review", "objective": "Review the verified design", "depends_on": ["design"]}
]}
```

`amazonia project-plan cedar --apply plan.json --expect 0` saves it, and `amazonia project-plan cedar` reads it. `--expect` is the revision you are replacing, 0 for a new plan; if it changed, read the plan again. Add a proposal ID as a task's `proposal` once work is proposed; one proposal serves one task. A task is complete only while its linked receipt is verified, so changed evidence reopens it and the tasks that depend on it.

A task may carry `engineering` with `acceptance`, `questions`, `glossary`, `decisions` and an optional `failing_example`. It must then link a pending `code_task` that writes, names the acceptance text in its objective, and has `preflight_tests` and protected `verification_paths`. Changing these requirements needs a new proposal.

`amazonia project-plan cedar --handoff` prints revision, task states, blockers and receipt references for another person or session. Objectives, paths, patches and logs are left out; `--include-notes` adds decision, question and review notes, so read them for private content first.

### Stopped turns and the turn queue

`amazonia resume-turn SESSION --steps 4 --seconds 90` gives a suspended chat one slice (at most 60 steps and 600 seconds). `amazonia turn-queue enqueue SESSION --steps 4 --seconds 120 --hours 1` queues bounded slices; `tick` runs one, `schedule SESSION --polls 10 --interval 5` runs a finite number (at most 120 polls, 1 to 60 seconds apart), and `show`, `pause`, `continue` and `cancel` manage the row. Both use replay-safe reads only and cannot approve or run an action. A local model on loopback is free; any other route needs `amazonia covered-route declare`, whose caps apply to each queued session separately, with no total. Time and steps are reserved before a slice runs. An interrupted slice blocks the row until you reconcile it. No background service is installed: a trusted local scheduler may call `tick` or `schedule`.

### Campaigns and Remote questions

`amazonia supervise-campaign CAMPAIGN --polls 60` watches one approved campaign, one poll a minute (at most 1,440). It can recover a lost job ID and replace a confirmed failed controller at most twice, within the approved budget. Unknown accounting never permits a replacement, and a lost reply to a change must be reconciled first.

On the cluster login node, `amazonia remote-status` lists projects and open questions, and `amazonia remote-answer PROJECT QUESTION` answers one. Run them from the Remote's own installation. An answer is typed at a terminal; it cannot be scripted or given inside a job.

### Parallel investigations

A batch has one to five tasks, at most five workers and 900 worker-seconds in total. `waiting_for_slot` means that no Home slot was free: use `/resume-investigation <proposal-id>`. `waiting_for_dependencies` and `prerequisite_failed` name their blockers in `blocked_by`. A resume never renews a task's time. `amazonia cancel-investigation <proposal-id> --session SESSION` stops at the next safe boundary; a command already running may finish. Nothing merges by itself.

### Coding limits and checks

| Limit | Supervised | Workspace autonomy |
|---|---|---|
| Experiments per turn | 8 | 32 |
| Seconds per experiment | 40 | 120 |
| Exploration budget in seconds | 0 to 300 | 0 to 1200 |
| Repair rounds | 0 to 3 | 0 to 6 |
| Stops as `stalled` after identical failures | no | yes |

`regression_paths` permits new `tests/test_*.py` files that an approved command names; existing tests stay protected. `output_checks` tests a `json` or `text` output with `sha256`, `contains`, `equals` or `sum_from` (a JSON number compared with the sum of a protected JSON array). An objective about a web page is verified only when an approved test prints this line after its own assertions pass:

```text
AMAZONIA_BROWSER {"rendered":true,"interaction_passed":true,"functional_passed":true}
```

### Browser, image and PDF checks

`browser_check` needs `python -m pip install -e ".[browser]"` and a Chromium that can run sandboxed. On Windows it finds Chrome or Edge; elsewhere install Playwright's Chromium or set `AMAZONIA_BROWSER_EXE` to an absolute path. It opens approved static files (HTML entry first, 8 MB in total) offline at 1280 and 390 pixels, clicks one element ID and expects exact new text. It cannot log in or run a server. Changed files or screenshots make the receipt stale.

`amazonia inspect-artifact FILE --preview` reads an image or PDF (up to 8 MB) on this computer after `python -m pip install -e ".[artifacts]"`. Sending a picture to a model is the separate `visual_review` action.

### Smaller context for a local model

To lower a model's window, add its exact selection to `runtime/context_limits.json` in the Home state directory and keep existing entries:

```json
{"ollama-local:qwen3.5:4b": {"tokens": 8192, "reply_tokens": 1536}}
```

`tokens` runs from 2,048 to the route's limit, and `reply_tokens` from 256 to half of `tokens`. It changes only what AMAZONIA sends, not the provider's own setting.

## Development and GitHub review

The package checks below compare the wheel and source archive with the checkout. `check_distribution.py` rejects missing, extra, duplicate and changed payload files and prints the SHA-256 of each archive; save those hashes with the CI run. A matching hash does not certify where the checkout came from. `check_clean_install.py` installs each archive into its own temporary environment and runs `pip check`, the installed CLI and `check_installed.py`, which reads the skill catalog and references, the Hub assets and a proposal reopened from local storage.

Changes to Python, the packaged agent (including skills and instructions), installation scripts and workflows trigger regression and distribution checks. Main-targeted pull requests, version tags and manual dispatch also run the native Linux and Windows installer jobs. Both use a local mock provider and the patched executable. The Linux job checks the offline test sandbox and optional ShinkaEvolve install. The Windows job checks the MSVC build and optional managed clients.

Run the equivalent package checks from the checkout:

```sh
python -m pip install -e '.[agents,test]' build
python -m build
python scripts/check_distribution.py dist
python scripts/check_clean_install.py dist
amazonia install
AMAZONIA_EGIN_TEST_STATE="$HOME/.amazonia" python -m pytest -q
```

Before pushing, run every CI gate with one command; CI and the test suite run the same list:

```sh
python scripts/ci_gates.py
```

It runs `compileall`, the architecture check, the CI ruff selection, the historical-comment check (`scripts/history_check.py`, which allows no matches), the check that the current Home specs digest is written only in `tests/fixtures/home_specs_digest.json`, and `scripts/update_specs_digest.py --check`. It stops at the first failure and names the fix. After a deliberate change to the Home capabilities, record the new digest with `python scripts/update_specs_digest.py`.

### Recover an interrupted Home install

`amazonia install` first replaces the stored installation check with a pending one, so a stopped run never leaves an earlier success as the latest observation. It writes the installation record and a passing check only after the pinned runtime, the dependency check and Home initialization succeed. If the run was interrupted, read the last failure, confirm the installer has stopped, reconcile any outstanding locks with the procedure in this guide, then run `amazonia install` again against the same state. Keep the vault and existing approvals. Never resubmit uncertain Remote work as part of installer recovery.

### Release CI evidence

Release certification needs one fresh, manually dispatched Python CI run on the exact candidate commit. Export its metadata to a file outside Git and check it:

```sh
gh run view <run-id> --json workflowName,event,headSha,status,conclusion,jobs > <evidence.json>
python -I scripts/check_release_ci.py <full-commit-sha> <evidence.json>
```

The checker rejects mismatched commits, incomplete runs, the wrong workflow or event, missing jobs, and failed or skipped required steps. It checks the exported metadata only. The operator still verifies the run's provenance, reads the job logs including the pytest skip reasons, and records the run URL, head SHA, archive digests and skip explanations.

### Prebuilt Egin binaries (two-step release)

The pin table cannot contain hashes before the binaries exist, so a release pins them in a
second commit:

1. Push the version tag. `.github/workflows/egin-binaries.yml` builds the patched Egin with
   the installer's Cargo path (`cargo build --locked --release`, Rust pinned in the
   workflow) on Windows and in a `manylinux_2_28` container (glibc 2.28, as on RHEL 8;
   `ubuntu-22.04` would need glibc 2.35). The Linux job fails if the binary links
   `libssl`/`libcrypto` and prints the highest glibc symbol it needs; a binary that still
   does not run on a node is rejected by the installer, which then builds with Cargo. The
   job attests build provenance for each binary, prints its sha256 and uploads
   `egin-<rev12>-<triple>[.exe]` with a `.sha256` file as release assets. The `.sha256`
   file only detects corruption in transit; it is not evidence of origin. The upload fails
   rather than replace an asset that already exists under the same name.
2. Run `python scripts/pin_egin_binaries.py <tag>`. It downloads the assets with `gh`,
   verifies each attestation with `gh attestation verify --repo`, compares the digest with
   the `.sha256` file and rewrites the `PINS` block in `src/amazonia/egin_prebuilt.py`.
   Commit the table and release it in the next version; `--check` reports whether the
   table is current. The repository must be public (or the assets otherwise downloadable
   without credentials) for installs to download them; otherwise they fall back to Cargo.

Existing installs keep their binary (see above); only new installs and explicit
reinstalls use the prebuilt one.

In PowerShell set `$env:AMAZONIA_EGIN_TEST_STATE = "$HOME/.amazonia"` before running pytest. Simulated scheduler tests exercise accounting, interrupted submissions and independent QC. The site acceptance checklist covers infrastructure-specific behavior. [Acceptance procedure](#site-acceptance-checklist)

### Upgrade from R37 (Home chats)

R38 changes the Home tool specs and the Home system prompt, both part of every Home chat's
Egin binding. The Egin binary, worker, investigation and benchmark sessions are unchanged.

1. Before upgrading, finish or reconcile running turns. After upgrading, run
   `amazonia sessions`: each chat has a `migration` field and its queue row's status
   (`queue`), and nothing is changed. Each chat also has `attention`, its stranded or stuck
   states, and `next`, one command to run; a `/` command is typed in the chat that `in`
   opens. Flagged: a checkpoint this release cannot run; an unfinished SSH check, coding
   task or investigation; a proposal to reconcile; a blocked queue row, or one left
   `running` while no slice holds its queue lock; an older release's checkpoint lock, which
   is never removed automatically. A chat open in a terminal is running and its in-flight
   step is not flagged. A chat whose last step may have had an effect under a previous
   definition gets `amazonia trace <session>` (read-only): reconcile it with `/work` in the
   previous release before `--archive`. A blocked queue row gets `/resume` only after a
   limit, route or clock stop; any other reason gets `/work`. A summary line on stderr
   counts the flagged chats; `--stuck` lists only those. The listing writes nothing.
   Of the `next` commands, `amazonia trace`, `--archived` and `/work` only read;
   `amazonia install` installs and verifies the pinned runtime; `--archive ... --yes` and `--restore ... --yes` move records; `/resume` runs the step;
   `amazonia turn-queue show` marks a `running` row `blocked` (interrupted), refusing while
   a slice holds the queue lock, and runs nothing; `amazonia chat --new-session` starts a
   chat. `amazonia turn-queue clear <session>` (terminal only) moves a completed, cancelled
   or blocked row into `turn_queue_history` (copy first, then removal; a re-run finishes an
   interrupted clear) so the chat can be enqueued again; it refuses a running, queued or
   paused row and a busy queue lock, and never touches the checkpoint or a proposal. For a row
   whose slice may have had an effect, `clear --reconciled` is listed after `/work`; it needs
   a settled Egin state (running, nothing in flight; its digest is recorded) and a typed
   confirmation at a terminal, given before the lock and bound to that exact row. Queue
   history stays in place when the session is archived or restored.
   - `migratable`: a settled or paused (not in-flight) chat saved by R37, R36 or a settled
     PR #33 chat. Its next turn, `/resume` or queued slice adopts the new prompt; the
     old binding and system message stay in `previous_definition`, the history is kept.
     Old NaviGator Nemotron chats keep 32,768 tokens and no output cap; only new chats get
     the raised limits.
   - `current` / `migrated`: runs as is.
   - `in_flight`: its last step died before any recorded effect intent. It is never
     migrated; archive it, or open it with the previous release to recover the step.
   - `in_flight_uncertain`: its last step may have had an effect (an effect intent was
     recorded, or the release recorded none). Reconcile it in the previous release, which can
     run it, before you archive it; in this release `/work` only shows the step and its
     receipts.
   - `in_flight_current` / `in_flight_uncertain_current`: a chat of this release whose step
     died in flight. `/resume` recovers it (check an uncertain one with `/work` first); the
     previous release refuses it. It is archived only when named, never by
     `--all-unmigratable`; once archived, its entry is marked `current` and its warning and the
     new chat's hint say: restore it, then `/work` and `/resume` in this release.
   - `not_migratable` (a known definition in a status that does not migrate, such as a
     paused PR #33 chat or a stopped turn), `unknown_definition` (another release, binary
     or route settings) and `unreadable`: cannot run under this release. `/resume` does not
     offer such a turn; it lists it with the archive hint.
   - `unverifiable`: the Egin binary is not verified; run `amazonia install` first.
     Setting `AMAZONIA_EGIN_BIN`/`AMAZONIA_EGIN_SHA256` to another binary makes every saved
     chat `unknown_definition`, because the binary digest is part of every binding: do not
     archive in that state. `--all-unmigratable` refuses while either variable is set, and
     when every judged chat is `unknown_definition`; name a chat to archive it anyway.
   - `archive_pending`: an archive was interrupted; run the same `--archive ... --yes` again.
   - `restore_pending`: a restore was interrupted; run the same `--restore <id> --yes` again.
   - `definition_unavailable`: the packaged previous Home definitions are missing or changed;
     reinstall AMAZONIA. A queued slice on such a chat stops as `blocked` with its reservation
     returned.
2. `amazonia sessions --archive <session>` or `--archive --all-unmigratable` reports what
   would move; add `--yes` to move it. `--all-unmigratable` skips `in_flight_uncertain` chats
   unless `--include-uncertain` is given; naming such a chat archives it. Only the records
   keyed by the chat's name move into `archived_sessions/<id>`: the interactive record, queue
   row, Hub steering message, project focus and the memory and learning receipts, each as its
   exact bytes (base64) with its SHA-256, so an unreadable record moves and comes back
   unchanged. The entry also records the IDs of the proposals under the name, and the time, the reason, the old checkpoint ID and, for an in-flight chat, the
   interrupted step ID and the tool calls that started and never finished (tool name and
   start time only).
   - The Egin records (checkpoint, effect intents, step log) and tool receipts stay in place
     under the old checkpoint ID as evidence; `amazonia trace <session>` still reads them.
   - Proposals stay in place, so a new chat with that name still lists unresolved approvals.
     One the entry links, or one created before the new chat's record (or without a valid
     time), is shown as "from archived chat <archive id>" in the pending list, `/work`,
     `/resume` and the banner. A bare `yes` never approves it (use `approve <id>`), `/resume`
     never resumes it, and after it runs only its receipt is shown: the new chat's model gets
     no follow-up turn for it. The new chat's banner and `/resume` also name an archived chat
     whose last step may have had an effect. `ssh_verification` stays too: it is a
     replayable, store-only check of a saved SSH profile that the new chat may continue.
   - Every step holds the chat's session, queue, checkpoint and Hub inbox locks. The entry is
     written first (`pending`); while it is pending the chat, the Hub inbox and the queue refuse
     with "finish it with amazonia sessions --archive <session> --yes" (the Hub checks again
     under its inbox lock), and a re-run picks up the same entry, refreshes the copy of any
     record that changed and finishes. Each record is removed only after its copy in the
     entry is read back and verified; the interactive record moves last. A crash at any
     write, in any archive or restore round, finishes on a re-run of the same command, under
     these conditions: the re-run judges the chat again (an interrupted `--force` archive
     needs the chat idle, else it is refused unchanged), and if a new chat was opened
     under the name meanwhile (after a restore crashed before writing the interactive
     record), archive that chat with `--force` first, then re-run the restore. In a bulk archive an open
     chat, and any other per-chat error, skips that one chat; an archive of a named chat
     raises instead. A second run changes nothing.
3. The name then starts a fresh chat with a new checkpoint ID (an ID that has an archive
   marker or Egin records is never reused), so the old and the new chat never share
   receipts, intents or step logs. The interrupted turn is listed only in the archive
   (`amazonia sessions --archived`). `--restore <id> --yes` puts the name-keyed records back
   if the name is free: it refuses when any record under the name is not the archived copy,
   and says how to free it. A newer chat under the name, even one that could run, is
   archived first with `amazonia sessions --archive <session> --force --yes` (a named, idle
   chat only: no step in flight, no open turn, not open in a terminal, no unfinished restore
   of its own; `--all-unmigratable` never forces). Then run the restore. The new chat's banner
   and `/resume` name both commands when the archived chat's last step may have had an effect.
   Once a name has an archive entry, a later chat's new coding task IDs (worktrees and worker
   runs) include its checkpoint ID, so it never resumes the archived chat's coding work; the
   first chat under the name, and every never-archived name, keep their task IDs.
   It marks the entry and the marker `restoring`, writes the interactive record first, so
   from then on the chat, the Hub and the queue refuse with "run amazonia sessions --restore
   <id> --yes again", then the other records, then marks both `restored`. A crash before the
   interactive record is written leaves nothing under the name for a new chat to inherit.
4. Downgrading needs the old checkout and wheel: a migrated chat has the R38 binding and
   R37 refuses it. Restore an archived chat with R38 first, then open it with the old
   release to reconcile it.

The R37, R36 and PR #33 records used by the tests were written by those releases' own code:
`tests/fixtures/r38_p35_generate.py` run on `git archive` of 61a2ebf, 746ccda and def6b7b.
CI also installs a real R37 wheel, writes a settled and a paused chat with native Egin, and
runs one migrated step for each after the upgrade (`tests/test_upgrade_r37.py`). Locally,
without a wheel build, set `AMAZONIA_R37_SOURCE` to the `src` folder of
`git archive 61a2ebf src` and `AMAZONIA_EGIN_TEST_STATE`.

### Verify an upgrade from PR #33

The Linux integration job builds both package revisions and installs them in sequence into one clean test environment. The prior wheel generates checkpoints, project focus, vault notes and receipts through its original code. Both chat turns use the pinned Egin executable and a loopback mock provider. The test preserves reviewed learning, pending and unresolved proposals, installation records and approvals. It also verifies that an in-flight step remains blocked.

The migration fixture supports Windows and POSIX virtual environments. On Windows,
set the two environment variables in PowerShell and place one wheel in each of the
`old` and `new` folders. Use a fresh test environment and synthetic state.
The following commands reproduce the Linux CI check with the native runtime installed.


```sh
upgrade_dir="$(mktemp -d)"
git worktree add --detach "$upgrade_dir/pr33" def6b7b511e1f3c1280301c17c5b7a88088c0b5b
python -m build --wheel --outdir "$upgrade_dir/old" "$upgrade_dir/pr33"
python -m build --wheel --outdir "$upgrade_dir/new"
AMAZONIA_UPGRADE_WHEELS="$upgrade_dir" AMAZONIA_EGIN_TEST_STATE="$HOME/.amazonia" \
  python -m pytest -q tests/test_upgrade.py tests/test_deployment_lifecycle.py
git worktree remove "$upgrade_dir/pr33"
```

The simulated deployment uses fake SSH and SLURM, a synthetic validator, and temporary files. It checks bootstrap receipts, project authorization, interrupted submissions, QC, acceptance and replay-safe memory sync. With the native test state set, it also resumes the Home conversation after synchronization.

### Evaluate skill and policy decisions with a local model

Run from a Windows or POSIX development checkout with a verified Egin install and an already installed, locally served Ollama model. The script uses the loopback endpoint.

```sh
python scripts/evaluate_local.py qwen2.5:7b --state "$HOME/.amazonia"
```

The command scores each synthetic decision in a fresh Egin session. It reports the model tag, Egin revision, pass count, and elapsed time per scenario. Repeat `--case` to select the same cases for a model comparison. Keep the model tag and fixtures fixed when comparing harness changes. The native mock-provider tests exercise restart recovery, approval, tool dispatch, and observed task outcomes with deterministic responses. The local model score measures decisions on synthetic cases with access to the packaged verification skill.

## Host-wide concurrency and references

Set `policy.max_active_steps` to an explicit positive integer after confirming
Slurm submission limits, user concurrency and resource requirements. If absent,
AMAZONIA conservatively permits only **one active scientific step across all
campaigns on a host**, even when an individual campaign allows parallelism.
Controller allocations and prequeued successors still count separately toward
Slurm quotas; this is not a substitute for confirmed site policy. Shared-state
locking must be validated across distinct compute nodes.

Raw reference sequences, read-only VCFs, GFFs and other existing source files
can be registered using an approved `register_input` action. AMAZONIA first
persists the registration request, then schedules a compute-node-only SHA256
pass. The result is an immutable source artifact receipt. Every consuming
campaign rechecks the input hash, and a changed file blocks consumption rather
than silently using a different version. Avoid registering live files that
other processes are writing.

## Independent scientific QC and one-time approval

A scientific campaign may include a `qc_plan` in the one initial
`submit_campaign` authorization. Its validator Python path must be under an
approved root but outside the campaign workspace; include its SHA256,
dedicated CPU resources and every finite scientific threshold. The plan is
immutable per campaign ID. Its resource allocation is reserved from the
original CPU/GPU-minute budget.

At technical completion the remote controller submits the independent QC
allocation without a second approval. The validator receives a JSON manifest
listing versioned campaign artifact identifiers, verified paths and hashes,
and must write an independent JSON report with an `artifacts` hash mapping
and numeric `metrics`. The runtime recomputes metric thresholds and checks
the evaluator and artifacts before/after execution, all on a compute node.
QC must report success, and Slurm must confirm COMPLETED exit 0:0.

The trusted Home approval UI displays the actual QC metric values,
comparison thresholds, evaluator hash and report hash before separately
requesting scientific acceptance. It is not enough to write a statement that
QC passed. A campaign with no approved QC plan cannot be scientifically
accepted until a distinct explicit QC plan is registered and completed.

The [site acceptance checklist](#site-acceptance-checklist) lists the final requirements.

## Entire and agent debugging

Egin checkpoints live in the private state Store (`egin_sessions`).
Each completed, stopped or failed native step also appends a bounded record (the
newest 2000 per session) to `egin_step_log`, beside the checkpoint: time, Egin's
model-call time, prompt, cached, completion and reasoning token deltas, tool names and
error codes from closed sets (other names and codes become `other`; a tool error with no
structured code is `unparsed`, or `opaque` for a bare "Capability failed: X"), context
preparation sizes, the HTTP status of a model call Egin gave up on and a system-message digest.
The context record gives message and byte counts before and after, whether AMAZONIA compacted
and how many exchanges it dropped (`exchanges_dropped`), and the reasoning removed from replies
before the last user request (`reasoning_stripped` rows, `reasoning_bytes_removed`, and
`bytes_stripped` for the whole cut). The reasoning text itself stays in the checkpoint's
`assistant` events. For a tool without parameters that ignored stray arguments it keeps
the number of keys and at most eight identifier-like key names (`ignored_arguments`; the names are
model-supplied text), which trace counts. It holds no
message text, tool argument values, outputs or paths. `amazonia trace <session> [--json]
[--last N]` prints it read-only. Sessions without a log are reconstructed from the
checkpoint with Egin's per-call model and tool times, but no step wall times. Egin
retries 429 and 5xx inside a model call for up to 600 s without reporting a count, so
those retries show as n/a. During an outage, a step whose deadline is shorter than that
600 s retry window ends as `process_timeout` with no status; otherwise it ends as
`native_error` with the final status. 429 and 5xx step counts are n/a unless such a
final status was actually seen. A step interrupted before its record (a killed process) appears only as
the checkpoint's in-flight recovery.
Coding traces are kept under `code_runs`; no native Entire capture is
implemented, and a request to enable it is rejected. Existing Entire
Trails can still be reviewed read-only after project-specific authorization.

The separate local activity ledger contains bounded status, timing and
failure metrics, not raw model prompts. Preserve scientific confidentiality:
do not automatically export transcripts, credentials or biological data.
If a step is interrupted before its checkpoint commits, reconcile it before
retrying; do not replay possibly completed external effects.

## One local installation: Home installs and owns HPC Remote

On the workstation, from a reviewed and trusted Git checkout:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e ".[agents]"
export AMAZONIA_MODEL="openai:YOUR_CONFIGURED_MODEL"
amazonia chat
```

Run `amazonia ssh` to onboard your host. Review the pinned revision and host
resource policy, then approve the installer. Home builds the wheel from that
exact immutable revision and stages it over SSH before submitting the install.
Provisioning and discovery may finish after the installer is submitted. Use
`amazonia ssh --check <alias>` or `/ssh-connect <alias>` in chat to check the deployment.

Example installation policy (illustrative **only**, not a claim that
HiPerGator has these exact account/QOS settings):

```json
{
  "host": {
    "id": "hpc-site",
    "ssh_alias": "my-reviewed-ssh-config-alias",
    "root": "/approved/user/storage/amazonia-remote",
    "revision": "FULL_40_CHARACTER_REVIEWED_COMMIT_SHA"
  },
  "roots": ["/approved/user/storage/science"],
  "resources": {
    "partition": "my-approved-cpu-partition",
    "cpus": 1, "memory_mb": 2048, "minutes": 30,
    "gpus": 0, "account": "my-confirmed-account",
    "qos": "my-confirmed-qos"
  },
  "policy": {
    "max_active_steps": 1,
    "partitions": {
      "my-approved-cpu-partition": {
        "cpus": 8, "memory_mb": 32000, "minutes": 120,
        "gpus": 0, "accounts": ["my-confirmed-account"],
        "qos": ["my-confirmed-qos"]
      }
    }
  }
}
```

The listed values are examples; do not copy them into production unchanged.
The Remote profile's runtime core does not require the model harness,
Obsidian, ShinkaEvolve or Entire for ordinary deterministic campaign execution.
Optional coding steps require the pinned Egin binary and provider configuration.

**Prebuilt Egin in the bootstrap.** When `PINS` has an entry for the Egin revision and
`x86_64-unknown-linux-gnu` and the Remote reports `uname -m` = `x86_64`, Home downloads
the asset, checks it against the pin and sends it over the existing SSH alias to
`<root>/packages/<revision>/egin-<rev12>-x86_64-unknown-linux-gnu`. Nodes need no internet
access. The bootstrap allocation runs `install-egin --prebuilt PATH --no-build`, which
accepts only that location, re-hashes the file against the pin in the Remote's own wheel,
runs `--version`, keeps an already verified binary and never runs Cargo. The file is
deleted afterwards. Neither the model key nor the bridge token is involved. The outcome
is recorded on the Remote and reconciled into the Home host row. `amazonia hosts` shows
`egin: installed` with the sha256, or `egin: missing` with the reason (sha mismatch, no
pin for the platform, a binary that fails `--version` because of an old glibc) and the
next step. A failed staging or install never fails the bootstrap. Without a pin, or on
another architecture, nothing is sent and the bootstrap is unchanged.

When `hosts` shows `egin: missing`, install Egin once in an authorized compute allocation with
`amazonia install-egin --state /path/to/remote/state`, using that Remote's
installed Python environment. Confirm Rust/Cargo, Git and download access
or register an independently reviewed patched binary with its SHA256.
Do not build or run model workers on login nodes. Tests require an isolated runtime. A Home machine that is disconnected cannot
guarantee cross-cluster ordering; the Remote's already approved finite
SLURM campaign may continue independently.

**Environment limitation:** a compute node must provide Python 3.11+ with
`venv` and `pip`, a working Slurm allocation, appropriate storage write
permissions, and whichever filesystem semantics are approved for state
locking. Cluster package mirrors are unnecessary for the base runtime.
Before scientific deployment, complete the explicit operational tests in the
[site acceptance checklist](#site-acceptance-checklist).

## Local sandbox preflight before cluster work

A `code_task` may include `preflight_tests` (up to 12 explicit argv
commands), `preflight_timeout` and `max_preflight_repairs` (0–3).
The Egin worker edits only approved ordinary text/code in its isolated
worktree. The deterministic runtime independently runs exact approved tests
in the verified offline Docker image or an operator-pinned test wrapper.
Failure prevents successful task completion; receipts and traces are kept.
The entire edit, test and repair sequence shares the approved walltime.

For a bug with an existing regression check, include the check in
`preflight_tests` and use `reproduction_test` to select its 1-based position
and expected failure code, for example `{"test": 1, "exit_code": 1}`.
AMAZONIA checks the clean worktree before editing and stops if the test does
not fail as expected. The same command must pass in final verification. The
result links the baseline and final receipts and identifies the worktree to
preview for review.

When a coding action includes preflight tests, conventional test files,
runner configuration, explicitly referenced files, and any approved
`verification_paths` are protected against worker edits. Test receipts include
a digest of those inputs. Use `verification_paths` for fixtures and custom
harnesses that the command uses indirectly.

Git isolation alone is not OS execution isolation. Verify filesystem,
credentials, network and process boundaries of any external wrapper.
Do not submit jobs or access research data through these tests.
An isolated test receipt does not establish scientific correctness,
authorize campaign submission or replace a declared compute-node preflight.

## Mandatory compute-node preflight when declared

A production command step may include `preflight_tests` (1-12 explicit argv
commands) and `preflight_resources` (a small separately scheduled Slurm
allocation). This is a real compute-node job: it checks modules and package
versions in the target environment without running the full scientific
analysis. The immutable campaign approval includes both the tests and their
resources. The controller checks host-wide capacity and reserves sufficient
CPU/GPU minutes for both preflight and the production step before launch.
The worker checks the scheduler identity, records passing test evidence and
writes a fingerprint-bound receipt. The controller requires successful Slurm
accounting and the correct receipt before scheduling production. Unknown
accounting, failed tests, changed environments and missing receipts fail closed.

An explicitly preapproved missing-software alternative may be tested in a new
preflight allocation when within the retry and resource budgets. Otherwise
the task is preserved for diagnosis, not repeatedly resubmitted. Successful
scientific results still require independent QC and researcher acceptance.

This gate is **mandatory for steps that declare preflight tests**, but the
current research-alpha contract still permits steps without any preflight.
Completing an HPC campaign unattended requires site-specific verification of
filesystem locks, scheduler semantics, available tool modules and runtime
compatibility. No universal sandbox can reproduce every cluster's GPU,
network and shared filesystem setup. Do not use login nodes for large tests.

The coding task may also approve `max_preflight_repairs` (0-3, default 1).
After an independent sandbox test failure, the Egin worker receives bounded failure
feedback, corrects the same worktree, and AMAZONIA reruns the tests without
extending the task timeout or demanding a new approval. Every test round and
Egin turn trace is retained. If corrections or time are exhausted, completion
is blocked and evidence is preserved.

## Verify the operator-installed coding sandbox

Use `amazonia sandbox-check` after setting `AMAZONIA_TEST_SANDBOX` to an
absolute executable wrapper. It invokes that wrapper with an ephemeral work
folder, verifies writing inside the folder, then tests whether code can read
or modify a private canary outside the folder. A transparent pass-through
shell fails this check. A passing report records the wrapper SHA256 and the
limited filesystem probe results. It explicitly does **not** verify API
network egress, credential mounts or CPU/memory limits. Those remain separate
site/operator validations. Set `AMAZONIA_TEST_SANDBOX_SHA256` to the independently verified wrapper
digest before using it. Without a configured wrapper, tests require the
verified offline Docker runtime; there is no direct host fallback.

## Cluster sandbox policy

On a cluster Remote, `run_experiment` and model-chosen diagnostic commands are off by
default. Approved tests there run only through the operator wrapper described below:
never through Docker, and `AMAZONIA_TEST_SANDBOX` is ignored on a Remote.
Local Home behaviour, the Docker sandbox and offline autonomy are unchanged.

An operator enables experiments from their own login-node terminal (plain SSH or the
Open OnDemand shell). Use the Remote's installed `amazonia`:

    amazonia cluster-sandbox set --wrapper /usr/bin/apptainer \
        --image /path/to/python.sif --image-sha256 <sha256 of the image>
    amazonia cluster-sandbox show
    amazonia cluster-sandbox clear

- `--wrapper` is the absolute path of `apptainer` or `singularity`. It must be owned by
  root. To accept a wrapper you own, add `--allow-user-wrapper`; this is recorded in the
  setting and shown by `show`. This is common when Apptainer comes from a site
  module or a user install rather than a root-owned system package.
- `--image` is an absolute `.sif` path. `--image-sha256` is required.
- `set` refuses inside a batch job (`SLURM_JOB_ID` or `AMAZONIA_IN_JOB` set). It needs a
  controlling terminal and a typed `enable`. No Home action or Remote RPC can write the
  setting.
- `set` first runs an isolation probe through the wrapper. It refuses unless all of the
  following hold:
  - these are absent inside the container: the Remote state directory, its
    installation root, the model key file and its directory, every authorized project
    root, and each path given with `--probe-absent PATH`;
  - `$HOME` is absent, or is an empty directory (an Apptainer mount point);
  - `/proc/net/dev` lists only `lo`.

  `--probe-absent` is repeatable and is meant for other sensitive host paths, such as
  a group share or a scratch directory with data. The paths are stored with the probe
  result. The probe result is stored with the setting. Use time refuses without a passing probe
  for the same wrapper, image digest and flags, so after any change to these, run
  `set` again.

Every experiment runs as
`<wrapper> exec --containall --cleanenv --no-home --no-mount bind-paths,hostfs,cwd --writable-tmpfs --net --network none --bind <tmp copy>:/workspace --pwd /workspace <tmp image copy> <argv>`
with only `PATH`, `LANG` and `HOME` set. Before each run, AMAZONIA checks the wrapper,
the image and every ancestor directory:

- each is a regular file or directory, not a symlink, and resolves to itself;
- none is group- or world-writable. The one exception is a root-owned sticky directory
  such as `/tmp`, where other users can add entries but cannot rename or remove ours.

AMAZONIA keeps one verified copy of the image per sha256 in `<state>/sandbox-images`
(mode 0700). It re-hashes that copy before every run and runs only that copy. A missing
or damaged copy is rebuilt from the source image, but only if the source still matches
the pin. When free space there is below the image size, AMAZONIA refuses before copying.

Recovery:

- "off on this cluster Remote": no setting exists; run `set`.
- "no passing isolation probe": the wrapper, the image digest or AMAZONIA's flags
  changed; run `set` again.
- "group- or world-writable", "symlink", "not owned by root": fix the file or its
  directories, or choose a different install path. For a wrapper you own, use
  `--allow-user-wrapper`.
- "sha256 does not match": the image changed. Verify the new image and run `set` with
  its digest.
- Probe failure that lists a visible path or a network interface other than `lo`: the
  site's Apptainer configuration overrides these flags, for example through
  `bind path` entries or by disallowing `--network none` for users. Ask the site
  administrators; do not weaken the probe.
- "bytes free": free space in the Remote state's file system, or clear stale copies in
  `<state>/sandbox-images`.
- "':' or ','" in the temporary path: set `TMPDIR` to a plain path.

This is not a boundary against the installation's own uid. Any process running as that
user, a job included, can edit the Remote store directly. The checks make a stale or
tampered setting fail closed; they do not stop a same-uid writer.

HiPerGator assumptions are still open (P5.6): which Apptainer build and site bind paths
apply, whether `--network none` is permitted for users, and whether the state and key
file live under `$HOME` or `/blue`. Nothing here has run on a real cluster yet.

## Site acceptance checklist

Simulated and loopback tests do not replace the checks below. Production use on institutional HPC needs them, together with the exact-commit CI run in [Release CI evidence](#release-ci-evidence).

Known limits:

- Real SLURM behavior (controller kill and requeue, multi-node lock semantics, quota, QOS and partition handling) has not been exercised on the intended cluster and must be tested there.
- A job is accepted only when the scheduler reports `COMPLETED` with exit code `0:0`. `PREEMPTED`, unknown and other states never count as success.
- Local inspection (`inspect_local`) refuses names that look like credentials, but that list is best effort. Inspected content is kept in the proposal receipt.
- Independent scientific QC compares the metrics reported by the approved validator with the approved thresholds. It cannot show that either is biologically adequate, so researchers review both before campaign approval.

Checklist:

1. Install the reviewed revision on Home and confirm the native release checks. Provision the local code-test isolation.
2. Verify the SSH host key and access, installation and project directories, SLURM binaries, account, partition, QOS, resource limits and compute-node network policy.
3. On disposable inputs, verify the staged wheel, the exact Remote revision and state schema. Confirm shared-filesystem lock, atomic rename and fsync behavior across compute nodes.
4. Run a bounded synthetic campaign. Interrupt submission and controller execution. Confirm scheduler accounting, successor recovery, resource ceilings and a single job per submission intent. Reconcile the result with the offline accounting check below.
5. Verify immutable inputs and outputs, independent QC failure and success, researcher acceptance and downstream consumption of accepted artifacts.
6. Disconnect and reconnect Home. Confirm that conversation scope stays separate. Verify optional integration permissions and destinations if enabled.
7. Obtain separate approval for any real research data or paid provider testing. Validate the intended scientific workflow and review the QC criteria on the site before expanding use.

### Offline accounting check

Prepare a local JSON file outside Git with `expected_intents` (a nonempty list of intent IDs) and `observations`. Each observation has `intent`, `status` and `job`. Use `terminal` or `active` with a job ID. Use `absent` only for definitive absence under the site's accounting semantics, and `uncertain` otherwise; both take a null job. Normalize scheduler step rows to their root allocation first, and keep the original scheduler output separately.

Run `python -I scripts/check_site_accounting.py <inventory.json>`. It exits 0 when every intent reconciles, 2 when any intent is missing, active or uncertain, has contradictory observations, several jobs, or a reused job ID, and 1 for malformed input. A terminal mapping alone says nothing about scientific success, and the checker validates only internal consistency. The site operator establishes provenance and inventory completeness.

## R24 release recovery

Use a full checkout with the agents, test and build dependencies. Set
`AMAZONIA_EGIN_TEST_STATE` to a Home with a verified native Egin binary.
Run `AMAZONIA_R24_GATE=mock python -m pytest -q -rs tests/test_release_upgrade.py`
(in PowerShell set `$env:AMAZONIA_R24_GATE = "mock"` first). Clear the
variable afterward. Only use `nemotron` for an explicitly authorized live run.
No provider credentials are needed for the default CI loopback run.

The test builds R23 at `544c8f5d3c4285573dc27b3e3ac2f05a34c311ef` and
the checkout into separate wheel targets with common dependencies. Each
worker verifies its import location. Clean standalone installs from wheel
and sdist are separate distribution checks. In Python CI, dispatch the
candidate branch and verify the run SHA matches the candidate. Require both
distribution jobs, Linux integrations, Windows installation and fast tests.
Review the skip reasons printed by pytest. The fast job lacks native state
and the pre-install Windows tests run before Egin exists. Require the
dedicated recovery step to pass on each OS. A skipped step is insufficient.

### Rehearse rollback on disposable state

1. Stop all writers. In a synthetic Home, save a paused turn with no
   in-flight call and record the checkpoint, permissions and proposal IDs.
   Copy the complete state and vault together to an unused backup directory.
2. Upgrade only the working copy. Resume once, compare the tool history
   and verify pending fingerprints. An executing effect with unknown
   outcome must remain blocked until independently reconciled.
3. Stop the candidate. Rename its working directory for inspection, then
   restore the untouched backup at the original absolute path so the vault
   binding still resolves. Open it with the original wheel and pinned Egin.
   Check the same checkpoint, permission and both approval records before
   any further action. On mismatch, keep both copies and stop. Restoring
   local records cannot undo external effects.

The Windows rehearsal passed with loopback and Navigator Nemotron
3 Super 120B. In the first live run the resumed answer was `rejected` with
one history lookup, two model calls, 4,156 prompt tokens, 170 completion
tokens and 1,745 ms reported by Egin. The architecture check then
flagged oversized investigation and turn functions. After extracting task
scheduling, validation and checkpoint ownership, both trials passed again.
The second live run returned the same answer with one tool call, two model
calls, 4,171 prompt tokens, 181 completion tokens and 8,699 ms reported by
Egin. These timings exclude packaging and test setup. The local pytest cache was unwritable, so use `-p no:cacheprovider`
if needed. This exercises a safe step boundary and an interruption before
dispatch. It does not demonstrate recovery after an external job submission.
