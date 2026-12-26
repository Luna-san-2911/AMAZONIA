# AMAZONIA architecture

## Agent definition

```text
src/amazonia/agent/
├── agent.toml                Egin's external-tools-only settings
├── instructions.md           universal research and authorization guidance
├── profiles/<family>.md      Home guidance per model family (generic.md by default)
├── bounded_turn.md           short-turn note for families that need it
├── connections/amazonia.toml authenticated loopback MCP connection
├── evals/*.toml              synthetic Egin scenario checks
└── skills/
    └── <name>/
        ├── SKILL.md
        └── references/       optional supporting material
```

Home chat's system prompt is `instructions.md`, the shared reporting rules (`task_runtime.REPORTING_GUIDANCE`) and one model-family profile, chosen from the model name alone (`model_profiles`; the route URL never matters). A listed family uses its own file in `agent/profiles/` and any other model uses `generic.md`. The prompt is identical on every turn and part of the Egin binding, so editing a profile or the reporting rules changes the binding of existing Home checkpoints. A user message carries only session state that can change between turns (a saved SSH check), and a Home turn of at most three steps on a family that needs it gets `bounded_turn.md` (`egin_checkpoint.start_turn` adds per-turn text only for Home chat). An `EginSession` built with non-empty instructions gets `instructions.md` followed by those instructions, with no profile and no per-turn text; the benchmark scripts build theirs that way with their own `task_instructions`, so profile edits do not change what they send.

A turn's final reply is flagged when the last execution outcome seen in that turn failed. An outcome is a returned dict with an integer or null top-level `exit_code` or `returncode` (null counts unless its `status` is idle, starting or running), an action receipt that is failed, needs reconciliation, or completed with `passed` false or a non-zero exit code, an error raised by a capability that returned such a dict earlier in the turn, or, for a Home approval follow-up, the approved action's own receipt. Results that are not outcomes leave the last one in place. The flag is kept in the task record and the step log, `amazonia trace` shows it, and Home chat prints a one-line notice; the reply text is never changed.

Every Egin context receives the same packaged definition. The launcher supplies the selected provider/model and an ephemeral authenticated bridge URL at each turn. It materializes the effective TOML and instructions in a private temporary directory, where Egin also gets an empty workspace. The bridge token and model credential are process environment values. Operator configuration, Egin checkpoints, private SSH metadata, vault and research artifacts live outside the package.

At upstream Egin commit `72cf605ab91258336009d7f9c59a16310ea58330`, `Agent::load` enumerates skill directories, but the built-in `skill` dispatch can also unlock tools. AMAZONIA's patch rejects all non-MCP dispatch in external mode. Staging the native skills there would advertise a disabled tool. The native build omits the unused hypervisor download and its three exclusive transitive crates. The read-only `skill_library` therefore lists descriptions and serves individual packaged skills, reviewed overlays and allowed Markdown references. It cannot execute bundled scripts. Each turn exposes only the named MCP callbacks supplied by its trusted caller. The bridge rejects arguments that do not match a callback's schema with an error naming the field, except that a callback without parameters (none of the eight Home capabilities) ignores a stray arguments object, null or blank string, runs as if called with `{}` and adds a fixed `arguments_ignored` note to a dict result; the Egin step log records only the number of ignored keys and at most the first eight identifier-like key names (the visual review's single-callback bridge has no step log, so its ignored arguments are not recorded).

## Execution

1. `install` verifies the pinned patched executable and prepares local state. `setup` selects the vault and provider and checks essential dependencies. `chat` acquires the named conversation's lifetime lock before reading its Egin checkpoint.
2. Home offers eight capabilities. `inspect_status`, `read_context`, `software_context` and `skill_library` retrieve bounded domain information. `action_schema` describes a supported action, `propose` records its exact parameters, `action_history` reads receipts, and `review_science` reviews an approved dossier in an isolated context. The review can read only evidence from its approved dossier. The schemas list the valid choices: `action_schema.action` enumerates the approved action names from the leaf module `action_names` (sorted, so the specs are identical in every process), an unknown name gets the same curated error (allowed names, did-you-mean, SSH hint) from `action_schema` and `propose`, and each scope-based capability's description states which fields each scope needs. These specs, descriptions included, are an Egin binding input, so changing them changes the binding of existing checkpoints; a capability without a docstring (for example under `python -OO`) is refused rather than given a different description. Native Egin tools cannot replace these checks.
3. The terminal displays the fingerprint and obtains approval. Actions persist execution intent before dispatch. Independent coding contexts can edit only the registered worktree and receive the approved skill snapshot. A separate runtime executes approved tests with an isolated wrapper or Docker.
4. Home stages a content-addressed wheel for the approved revision. SLURM runs installation, reasoning, scientific steps and independent QC in compute allocations. Remote controllers reconcile submitted job identities and accounting, enforce ceilings and stop on ambiguous outcomes. A project grant can cover multiple finite campaigns within its method, inputs and budgets. Researchers decide method changes and acceptance.
5. Remote publishes scoped updates to its durable outbox. Home imports each observation into the vault and indexes its provenance before acknowledging it. Retrying an interrupted transfer reuses the same observation receipt. Identical observations can link to the original evidence with distinct receipts. Project-specific decisions, superseded notes and verified technical recoveries retain their provenance. Search shared Knowledge for transfer candidates and recheck the source before reuse.

## Extending skills

Create `agent/skills/<name>/SKILL.md` with a matching directory name and single-line front matter. Use an identifier such as `assembly-qc` and describe when the procedure applies. Include a reproducible sequence, evidence required to verify completion, and supported recovery steps. Keep detailed tables or examples in `references/*.md`. A reviewed script can ship in `scripts/`; execution still requires an existing authorized path. Try the catalog, selected skill and reference from the installed wheel. No Python registration is required.

```markdown
---
name: result-audit
description: Check a completed analysis against its approved inputs and QC receipts.
---
Locate the signed campaign contract. Compare its pinned input and output hashes with the recorded receipts. Record missing evidence and leave acceptance pending until the researcher reviews independent QC.
```

Historical learning record keys `core`, `code` and `scout` address reference files in the project-memory, github-development and scientific-research skills. The moved references retain their bytes so evaluated overlays can still match their baselines. When a skill baseline changes, its prior local overlay and evaluation remain readable for review. A mismatched overlay stays inactive until a new candidate is evaluated. Existing proposals, candidate worktrees and approval fingerprints retain their original paths. Re-prepare an outstanding path-bound change against the current checkout before applying it there.

## Session and release compatibility

Egin advances one native checkpointed step at a time. AMAZONIA atomically stores the returned messages, events and counters. It records in-flight intent before invoking the process. A settled PR #33 chat with the same binary digest, provider settings and MCP schemas can adopt the new instructions on its next turn. Its prior system message and definition binding are retained in the checkpoint. An outstanding step or changed runtime binding requires reconciliation with its pinned version or a new named conversation. The binding includes the effective Egin settings. Their context limit is 32,768 tokens on every route except NaviGator Nemotron: a new checkpoint on that route pins 131,072 (`context_ceiling`) when the route's `/v1/models` reported a context length (`max_input_tokens` or `max_model_len`) of at least 131,072 at setup or `amazonia model-check` (`route_context`). Later turns use the pinned value, and a checkpoint without a pin keeps 32,768, so existing sessions keep their binding; only new NaviGator Nemotron sessions with the raised ceiling have a different binding. A new NaviGator Nemotron checkpoint also pins an output cap (`output_limit` = 8,192, sent as `max_tokens`) whatever the record says, so every new session on that route has a new binding; a checkpoint without that pin sends no cap and keeps its binding, and no other route changes. Egin keeps no `finish_reason`, so an output whose reported completion tokens reach the cap is treated as cut off (this needs reported usage). Egin refuses a tool call whose arguments are not valid JSON before dispatch, but runs blank arguments as `{}` and may receive arguments the provider re-closed, so a cut call can still run: AMAZONIA records its tool names, and the turn is `unverified`, or `blocked` for a tool that is not a replay-safe read. A cut final reply is flagged and left `unverified`, and the next step tells the model once, in an Egin-marked note outside the binding. The input budget reserves the cap for the reply. The Egin binary is unchanged in R38: its model-list lookup is already skipped in external mode, and a connect timeout is deferred because it would change every binding; the turn deadline bounds a hung connection (the step ends as `process_timeout` with a safe checkpoint). Migration of other binding changes is R38 task P3.5. An uncertain external effect must be reconciled from its receipt before retrying. Retain the old checkout, binary and backups for that purpose.

In interactive Home chat, `/resume` finds what can continue from local records only: an unfinished SSH check, then the model turn, then approved coding tasks at a safe checkpoint, then unsettled investigations. It uses the same predicates (`resume_rules`) as the functions that resume. A single SSH check or turn runs at once, also without a terminal, as before R38: neither has a recorded effect to repeat. With several candidates it asks which one (in a terminal only; otherwise it lists them and runs nothing). An approved coding task or investigation resumes only with `/resume <id>` or a y/N confirmation in a terminal that names the ID; when its last attempt is executing or needs reconciliation, the prompt warns that resuming may repeat an uncertain effect. A turn step that may have acted is never offered; it is listed with `/work`, together with stopped or blocked turns and proposals still executing or needing reconciliation. `/resume-turn`, `/resume-code <id>` and `/resume-investigation <id>` remain as aliases. `/resume-turn` can renew the budget of a settled checkpoint after the turn reaches its time or step limit. A returned native error or a reaped timeout is eligible for one bounded retry if the closed bridge confirms that the step either made no tool calls or used only callbacks explicitly marked read-only. Unknown in-flight steps still require reconciliation. [Overhaul baseline and test results](OVERHAUL.md)

Isolation and durability depend on the target filesystem and operating system. The local mock-provider suite exercises the real patched binary. The Home/Remote tests exercise synthetic scheduler and transport inputs. Site acceptance covers real SSH, allocations, accounting, shared locks and scientific QC. [Deployment checklist](AUDIT.md)

## Runtime module boundaries

The architecture check flags runtime Python modules over 400 lines for review.
Use the responsibility of the code to decide where to split it. Keep the
public entry points stable when a caller depends on them.

- `campaign_preflight` handles compatibility jobs, resource admission and
  receipt checks. The campaign runner owns DAG transitions.
- `project_owners` handles grant registration and controller ownership.
  `project_runtime` handles event-driven turns and directives.
- `workspace_tools` provides scoped inspection and editing. `managed_code`
  runs isolated tests and retains the existing imports for callers.
- `process.clean_environment` defines the shared environment allowlist.
