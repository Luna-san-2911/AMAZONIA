# R40 plan: long work, live visibility, real literature review, parsimony

R40 makes AMAZONIA a harness that can carry one objective over hours, show every step
live in T3 Code (or any ACP client), review scientific literature across the main open
scholarly indexes, and spend fewer tokens on failed calls. No R39 invariant is weakened.

## Goals

1. **Visible.** Every model step, tool call, proposal, approval wait, compaction and
   slice boundary is an event. The terminal, a JSONL stream (`amazonia run`) and an ACP
   server (`amazonia acp`) all render the same events.
2. **Long-running.** One objective continues across bounded slices without the owner
   typing `/resume`, within limits the owner set in the terminal, and a task ledger says
   what was asked, what is done, what is pending and what failed.
3. **Never out of context.** Compaction is graded (clear old tool output, then capsule,
   then a last-resort archive of oversized results) and anchored on the task ledger. The
   context meter is visible. A long task no longer ends in "start a new chat session".
4. **Literature review.** Multi-source search (OpenAlex, Semantic Scholar, PubMed,
   Europe PMC incl. bioRxiv/medRxiv preprints, arXiv, Crossref), open-access links,
   citation snowballing, de-duplication, screening counts, and a `literature-review`
   skill, behind one fingerprinted, terminal-approved search plan.
5. **Parsimony.** Halve the tool-error rate measured in R38 (46%; 37% invalid arguments)
   on the mock replay set, keep the 8 Home capabilities and ~3.3 KB of specs, and order
   the prompt so stable bytes come first.

## Fixed decisions (owner did not answer; safe defaults, 2026-12-29)

- **D1 ACP approvals.** A proposal whose action is non-floor and not in `NEVER_AUTO`
  may be approved from an ACP `session/request_permission` answer. That is exactly the
  set a class grant could auto-run, so ACP adds no authority the owner could not already
  grant. The ACP prompt shows the exact record and fingerprint and the answer must
  carry that fingerprint. Floor classes and `NEVER_AUTO` actions always wait for the
  trusted terminal y/N; ACP shows them as "waiting for terminal approval" with the exact
  command (`amazonia approve <id>` in a terminal, see P2.3). Grants, taint and
  `AUTO_RUNS_PER_TURN` apply unchanged to every surface.
- **D2 Literature.** New action `literature_search_plan` (class `egress-query`, in
  `NEVER_AUTO`): a bounded plan (questions, queries, sources, snowball rounds, caps)
  runs as one batch only after a terminal y/N. The existing two plain searches keep
  their R39 behaviour, including the taint.
- **D3 Cost.** No covered-route declaration is made for the owner. Automatic
  continuation on a paid route requires the owner's existing `covered-route` declaration
  (same rule as `turn-queue`); on a free local route it needs only the chat-level limit.
  LLM-written compaction summaries are not in R40 (deterministic ledger only).
- **D4 Testing.** No paid model calls, cluster jobs or research data. Tests use the
  loopback mock provider, fake Egin runners and recorded HTTP fixtures.

## Constraints that shape the design

- `action_schema.action` is an enum of `ACTION_NAMES`, so adding an action changes the
  Home specs and the Egin binding. Editing `instructions.md`, a profile or a capability
  docstring changes the prompt/spec too. **Before any such change, R39's current Home
  definition is frozen** (`agent/previous/home_specs_<sha8>.json`, prompt sha256 per
  family, a `DEFINITIONS` row) and a test migrates a checkpoint recorded by R39.
  All binding changes of R40 go through that one row (task 4).
- Egin's own settings (`agent.toml`) are part of the binding; R40 does not change them.
- Display code never fails a turn (`notify_progress` swallows observer errors; keep it).
- Step logs stay content-free (`step_log.py`). Events may carry content because they
  go only to the operator's own surfaces, never to telemetry.

## Architecture

### P1. Events, headless run, ACP

- `events.py`: a closed set of event types, each a dict with `type`, `session`,
  `seq`, `at`:
  `turn_started`, `model_waiting`, `assistant_text`, `tool_started`
  (name, arguments), `tool_finished` (name, ok, short result excerpt), `step_committed`
  (step usage), `context` (limit_tokens, utilization_pct, compactions, pressure),
  `compacted`, `proposal` (id, action, class, fingerprint, `awaiting`:
  `auto|client|terminal`), `approval_result`, `slice_ended` (reason), `turn_finished`
  (text, stop reason), `error`. Sinks: terminal (current Rich display), JSONL writer,
  ACP mapper. A sink exception is swallowed and counted.
- `chat_engine.py`: the UI-agnostic core of `_chat_owned`: prepare prompt, run turn,
  collect pending proposals, apply approvals, run follow-up turns, emit events. `chat.py`
  becomes a thin terminal loop over it with unchanged behaviour and output.
- Event sources: `Capabilities` (tool start/finish/fail, arguments, result excerpt),
  `run_steps` after each `_commit` (new assistant text, step usage, context usage),
  `prepare_step` (compaction), the engine (proposals, slices, turn end).
- `amazonia run --session S [--model M] --events jsonl [PROMPT|-]`: one user turn,
  headless, events on stdout, never approves anything. Exit 0 done, 3 slice budget spent
  (checkpoint kept), 4 waiting for approval, 1 error.
- `amazonia acp`: ACP v1 agent over stdio JSON-RPC (`initialize`, `session/new`,
  `session/load` when available, `session/prompt`, `session/cancel`; notifications
  `session/update` with `agent_message_chunk`, `tool_call`, `tool_call_update`, `plan`
  from the ledger; `session/request_permission` per D1). `stopReason`: `end_turn`,
  `max_turn_requests` (slice limit reached), `cancelled`, `refusal` (blocked). Each ACP
  session maps to one Home chat session (lock via `open_interactive`). Field names are
  verified against agentclientprotocol.com v1 at implementation time (flagged: T3
  negotiates the version; implement v1 and reject others cleanly).
- T3 Code: Settings → Providers → Local ACP command →
  `~/.venvs/amazonia/bin/amazonia acp` with the key env file sourced (DEPLOYMENT.md).

### P2. Task ledger and automatic continuation

- `task_ledger.py`: a deterministic ledger per session derived from what Home already
  records: objective (user requests in order), receipts (approved actions and their
  status), pending proposals, recent failed tool codes, files/worktrees touched, last
  assistant plan text (excerpt), slices used, and the context meter. No model call, no
  new capability: the model reads it through the existing `inspect_status overview`
  result (R39 rule: modes are reported there) and it seeds the compaction capsule.
- `auto_continue.py`: when a turn ends with `TurnBudgetExhausted` (or the safe "stopped"
  checkpoint) and the chat's continuation limit allows, the engine starts the next slice
  itself with `turn(None, renew_exhausted=True)`, emits `slice_ended`/`turn_started`,
  and stops on: done, a proposal waiting for approval, the limit (slices, hours), an
  uncertain effect, the owner's interrupt, or a route that is neither free nor covered.
  Limit set in the terminal (`/continue N [hours]`, `amazonia run --continue N`); ACP
  sessions use the config default from the terminal (`amazonia autonomy continue ...`),
  never raised from chat or by the model.
- Approval outside chat: `amazonia approve <id>` (trusted terminal) approves a pending
  proposal of a session that an ACP/run process owns, using the same `_approve` record
  display and y/N, so floor-class waits in T3 have a terminal command to point to.

### P3. Graded compaction and context meter

- Tier 0 (unchanged): strip reasoning of finished turns.
- Tier 1 (new, at 70% of the input budget): replace tool results older than the last
  K exchanges with a one-line stub `[result archived: read_context history:<key>]`
  in one chunk, so the cached prefix changes rarely; the archive keeps the text.
- Tier 2 (existing capsule at 88% → 50%): capsule gains a `ledger` section (objective,
  done, pending, failures, next) from `task_ledger`, ahead of observations.
- Tier 3 (new last resort): when the latest chain alone exceeds the budget, archive the
  oversized results and keep stubs instead of raising "Start a new chat session".
- The `context` event and the banner show utilization, compactions and pressure.
- Checkpoints compacted by R39 still load (old capsule format is recognised).

### P4. Literature

- `literature.py`: providers with one normalised record shape (title, authors, year,
  venue, doi, pmid, pmcid, arxiv, openalex, s2 ids, abstract, oa_url, source list,
  found_by query/round, cited_by_count, is_preprint). Providers: OpenAlex (search,
  `referenced_works`, `cites:` filter, OA location), Semantic Scholar Graph (search,
  references, citations; optional key from env), NCBI E-utilities (esearch/esummary,
  optional key and tool/email from operator config only), Europe PMC (incl. `SRC:PPR`
  preprints), arXiv Atom API, Crossref; Unpaywall only if the operator configured a
  contact email. Rate limits, timeouts, size caps, per-source errors, de-duplication by
  DOI > PMID > arXiv id > normalised title+year, deterministic ranking. Fetch is
  injectable; tests replay recorded fixtures.
- Action `literature_search_plan` (D2): parameters fixed and bounded (≤12 queries,
  ≤6 sources, ≤2 snowball rounds, ≤400 records). Writes a dossier record and vault note
  with a PRISMA-style count table (identified per source, duplicates removed, screened,
  included) and the search log (query, source, date, count). Effect class, NEVER_AUTO
  entry, contract, preflight, dispatch, migration row in one change.
- Skill `literature-review`: question (PICO/PECO where applicable) → search plan
  proposal → screening (title/abstract, then full text where OA) → evidence table →
  claim-level check with `review_science` → report with DOIs, limitations and
  "absence of results is not novelty". Verification and expected failures included.
- `scientific-research` skill points to it.

### P5. Reliability and tokens

- Argument repair in the bridge, never in the specs: JSON-in-string objects, enum
  case/spacing, a single value for a list, known key aliases; each repair is reported
  back to the model in one fixed key; unrecoverable errors return the expected shape
  with one valid example drawn from `action_contracts`.
- Measure with `scripts/r38_metrics.py` on recorded mock sessions; target ≤20% tool
  errors and ≤10% invalid arguments on the replay set.
- Cache-friendly order: stable system prompt and specs first; per-turn memory brief
  stays at the end of the user message; Tier 1 clears in chunks. Measure cached-token
  ratio on the mock provider (which reports prefix reuse) before and after.

## Acceptance

- Full suite passes (except the two host-name tests in `tests/r39/test_r39_error_text.py`
  that fail only on this machine). New tests live in `tests/r40/`.
- A previous-release (R39) Home checkpoint migrates and continues; a checkpoint compacted
  by R39 compacts again under R40.
- A fake-runner session of 200 steps with large tool outputs completes across automatic
  slices without a Blocked context error, with ≥1 tier-1 and ≥1 tier-2 compaction and the
  ledger intact.
- `amazonia run --events jsonl` emits a schema-valid event for every step of a mock turn.
- A scripted ACP client completes initialize → new session → prompt → tool_call
  updates → permission request (non-floor) → end_turn, and sees a floor-class proposal
  as "waiting for terminal approval" without any way to approve it over ACP.
- `literature_search_plan` cannot auto-run under any grant, refuses out-of-bounds plans in
  preflight, and on recorded fixtures produces a de-duplicated dossier with counts.
- R39 effect-table test passes with the new action classified; old grants go stale.
- `docs/DEPLOYMENT.md` checks pass; README and DEPLOYMENT describe T3/ACP setup.

## Tasks

Wave 1 (parallel, disjoint files)
1. `r40/events`: events module, engine extraction, `amazonia run` (P1 minus ACP).
2. `r40/literature-core`: `literature.py` providers, snowball, de-dup, fixtures (P4 minus action/skill).
3. `r40/compaction`: task ledger, tiers 1 and 3, ledger in capsule, meter data (P3, P2 ledger).

Wave 2 (after wave 1 merges)
4. `r40/binding`: freeze R39 Home definition + migration test; add `literature_search_plan`
   end to end; `literature-review` skill; `scientific-research` pointer.
5. `r40/acp`: ACP server on the engine, D1 permission mapping, scripted-client tests.
6. `r40/continue`: automatic continuation, `/continue`, `amazonia approve`, autonomy
   default for ACP sessions, ledger in `inspect_status overview`.

Wave 3
7. `r40/reliability`: argument repair + measurement (P5).
8. `r40/cache`: prompt order and tier-1 chunking measured on the mock provider.
9. `r40/e2e-docs`: 200-step long-run test, ACP smoke, DEPLOYMENT/README/ARCHITECTURE.

Wave 4: supervisor review of the integrated branch; fix tasks as needed.

## Status

Waves 1 to 3 are merged on `r40/harness`: events and `amazonia run`, the literature core and
`literature_search_plan`, the task ledger and graded compaction, the R39 freeze, ACP,
automatic continuation, `amazonia approve`, argument repair and the cache-friendly prompt order.
Wave 4 adds the operator documentation ([R40.md](R40.md), DEPLOYMENT, ARCHITECTURE, README),
the retry of an `incomplete` literature dossier as a linked revision, approval pick-up by the
owning process, and native end-to-end tests. Known limitations are listed in R40.md.
