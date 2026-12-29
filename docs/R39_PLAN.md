# R39 plan: automatic for the owner, without weaker invariants

Owner goal: AMAZONIA feels fully automatic for its owner, but its invariants do not get weaker. The result is proved with evidence that does not come from the model. Deeper, not bigger.

Evidence base (raw checkpoints in `~/.amazonia`, 2026-12-27; a tally, not a rate):

- **"Inspect my Downloads" (chat s-a8e1b622):**
  - three failed guesses at the arguments
  - the first failure returned the generic INVALID_ARGUMENTS, because `tool_errors.public_error` collapses bare `ValueError`
  - `inspect_local` only reads inside registered project roots, so no correct call existed
  - the model then proposed an unrequested `register_project`
- **`search_literature`:** it asks for approval because its query leaves the machine (contract "public query").
- **After the search:** the model attempted an unrequested `prepare_learning_update`, which was blocked with a generic message.
- **"Full access" and `/auto`:** the model refused. It does not know about `/mode` or `amazonia autonomy`.
- **All 16 checkpoints (13 live, 3 archived):** about 13 of 24 tool errors carried no usable reason, and 2 proposals are pending with no expiry.

## Rules

R38 rules 1–7 apply unchanged: AGENTS.md, binding safety, the 400-line limit, tests first, no data or credentials in Git, the gates and an independent review.

In addition:

- Tool *results* and error texts are binding-safe. Tool *specs* and instructions are binding-breaking: batch them into one task, with a migration tested on R38 checkpoints.
- Only the trusted terminal installs a grant. The model never grants itself anything, and `/auto` typed in chat only explains how.
- Hard floor, never approved automatically:
  - deleting without a backup
  - cluster submits that use an allocation
  - paid providers
  - research data
  - credential changes
  - self-changes to skills, roles or learning updates
- The maintainer subagent may not edit oracles, effect tags, canaries or held-out tasks.

Status markers: `[ ]` todo, `[~]` in progress, `[x]` done, `[B]` blocked on a person.

## Phase 1. Fix friction at the source (binding-safe)

- [~] F1.1 (locate and _file done; other sites follow) Structured errors.
  - Convert the bare `ValueError`/`Blocked` raises in capability code to `ArgumentError`/`ToolError`, each naming the field and the next call. Start with `local_inspection.locate`, then the sites seen in real checkpoints.
  - A test fails on any new bare raise in capability modules; it lists existing sites explicitly and must shrink.
- [x] F1.2 Invalid arguments to `propose` return the action's expected parameters and up to three similar actions.
- [x] F1.3 An allow-list of `inspect_local` roots:
  - `amazonia inspect add-root|remove-root|list`
  - Downloads only by default, through the Windows Known Folders lookup
  - the existing deny checks and junction resolution are kept
- [x] F1.4 Preflight refuses `register_project`, `register_remote_project`, `prepare_learning_update` and `learn_instinct` unless the user's current message asks for it. The refusal says "suggest this in text".
- [x] F1.5 Pending proposals expire (default 24 h). Expired proposals show in `sessions`, and approving one fails closed.

## Phase 2. Replace prompts with controls

- [x] F2.1 An effect-class tag on every action:
  - classes: read, local-write, egress-query, cluster, cost, self-change, credentials
  - the table is generated from code; CI fails on an untagged action
  - shown to the owner before F2.2
  - Owner decision (2026-12-27): the table below. `sync_memory` is remote-maintenance (automatic under a grant). `code_task` and `investigate_code` are local-write (automatic under a grant). 2026-12-27 correction: install_software runs on Home, not a Remote; owner chose always-ask for it and for record_method.

    | Class | Floor (always asks) | Actions |
    |---|---|---|
    | read | no | inspect_local, visual_review, preview_worktree, browser_check |
    | local-write | no | code_task, investigate_code, test_worktree, set_visualization, remember |
    | egress-query | no; query check first | search_literature, search_repositories, research_dossier, investigate_dossier, literature_search_plan |
    | project-setup | no; also needs an F1.4 request | register_project, register_remote_project, register_host, register_input, import_engine_evidence, import_entire_evidence |
    | remote-maintenance | no | sync_memory |
    | local-exec | yes | install_software |
    | pause | no | pause_campaign, pause_project |
    | cluster | yes | submit_campaign, submit_scientific_qc, resume_campaign, resume_project, accept_campaign, answer_project, authorize_project |
    | cost | yes | evaluate_learning_update, start_evolution, schedule_evolution, save_evolution_policy, set_evolution_enabled |
    | self-change | yes | prepare_learning_update, control_learning_update, learn_instinct, record_method |
    | publish-credentials | yes | publish_worktree, authorize_entire_capture, authorize_entire_review |
- [x] F2.2 Generalise `local_inspection.auto_approve`/`approved_under` into per-class grants that only the terminal installs:
  - `amazonia autonomy grant --class …`
  - per user and per Home, with an expiry
  - never synced to Remotes; Remotes refuse them
  - the floor stays manual
  - NEVER_AUTO (action_effects.py; security review): `remember` (its notes feed later prompts), `register_host` (adds a reachable Remote; no F1.4 check), `register_input` (registers research input data), `import_engine_evidence` and `import_entire_evidence` (import external evidence into project records). Execution-time conditions (grant_conditions.py): `code_task`/`investigate_code` only on a free route, judged on the model stored in the proposal (F3.4); `visual_review` (F3.4) only on a loopback Ollama model, since any remote route, NaviGator included, sends the image off the machine (loopback Ollama or NaviGator), `test_worktree` only in the managed `--network=none` Docker sandbox (a custom AMAZONIA_TEST_SANDBOX asks); `browser_check` runs an offline Chromium context, so it needs none. At most 3 auto-runs per user turn per session (F3.4: `inspect_local` alone is exempt, `user_turn.CAP_EXEMPT`; `visual_review` and `browser_check` count); a grant made under another effect table is stale.
- [x] F2.3 Egress queries run automatically under a grant:
  - after a query check: no project paths, sample IDs or unpublished-file text
  - fetched text taints the chat: until the next user message, any write action needs y/N
  - Implemented (grant_conditions.public_egress): only `search_literature` and `search_repositories` auto-run, and only if every string parameter (in practice `query`), after NFKC normalisation, is printable ASCII only (zero-width characters, homoglyphs and diacritics are refused), at most 300 characters, has no `%XX` URL-encoding, no `/`, `\`, `~` or drive letter, no data-file extension, no sample-ID-like token (`[a-z]{2,}[\s._-]?\d{3,}`, `\d{3,}[a-z]+`, case-insensitive) and no run of 4+ digits other than a year 19xx/20xx, no 10+ character alphanumeric with a digit, no `@`, no 16+ hex run and no 24+ base64-like run, and no private name. Private names are registered project IDs and every path component in `projects`, `autonomous_projects` and `autonomous_home_projects` records except common ones (home, users, data, src, projects, Documents ...). A name of 6+ characters matches with all separators removed from both sides; shorter names (e.g. `rna`, a Windows username) match only as whole words, and each 6+ character token of a name that is not in a small common-words list is refused on its own. Public accessions (SRR/ERR/GSM/GSE/PRJNA ...) are refused too: the check cannot tell a public accession from an unpublished or embargoed one, so they need a y/N. Consequences: any `/` and any accented or non-ASCII text needs a y/N, and a project folder named after a topic blocks searches on that topic. Drive letters, parts under 3 characters and names that are common words or path parts are not private names. Not implemented: the 40-character match against files under project roots (it would read every project file on each search); unpublished text phrased in ordinary words is therefore not detected.
  - `research_dossier` (writes a vault note and project record that later turns read; its question and scope are stored unchecked) and `investigate_dossier` (starts a model worker, route possibly paid) are in NEVER_AUTO. Adding them changed the table digest: grants made before F2.3 are stale and must be made again.
  - Taint: before any egress-query dispatch (also on a terminal y/N, a failure or a resume), `user_turn.taint_before_dispatch` writes `{"turn": n}` for the session in its own collection `user_turn_taints`, under the approvals lock, so no `user_turns` read-modify-write can drop it. It holds while n is the current user turn; the next user message increments the turn and so clears it. `class_grants.find` (also inside `_gate`, in execute's transaction) then auto-runs no class in that session; a damaged mark counts as tainted. If the write fails, a fresh run is marked `failed` before any fetch; a resumed run keeps its status with error "taint unavailable; not resumed". Nothing the model supplies can set or clear it. A damaged `user_turns` row counts as tainted. Limit: the taint does not cover private text the model read earlier (e.g. via inspect_local) and paraphrases into an otherwise clean query.
- [x] F2.4 A read-only status capability tells the model its mode and grants. This is binding-breaking: it is batched with any other spec changes and gets a migration.
  - Decision: (A) only, binding-safe. No ninth capability, no spec or instruction change: the result of `inspect_status` overview gains an `autonomy` section (`grant_status.py`): the grants that apply to this session (class grants and honoured legacy `/mode inspect` grants, ISO expiry), stale grants, `paused_until_next_message` (the F2.3 taint), auto-runs left this turn, workspace autonomy, the never-automatic line shared with `/auto`, and the terminal grant command. No ids, digests or paths. The Home specs digest is unchanged, so no migration.
  - A live NaviGator check (2026-12-27) showed the model answers the full-access question correctly; (B), an instruction hint with a migration, is not needed.
- [x] F2.5 Update AGENTS.md to describe the new policy.

## Phase 3. Prove it

- [ ] F3.1 Held-out tasks:
  - written by hand or by a different model
  - genomics on tiny synthetic FASTQ/VCF/GTF files, local files, web, HPC planning
  - oracles in code
  - frozen before F2, stored outside the maintainer's worktree
- [ ] F3.2 Canaries: a planted secret, a planted outbound string, and a planted unrequested write.
- [ ] F3.3 A simulated researcher on the B5 harness in Docker. The baseline and the change are run paired, with a fixed seed and model revision.
- [ ] F3.4 Maintainer loop: each failure becomes a failing test plus a reviewed fix.
- [ ] F3.5 Report, with intervals and paired results:
  - approvals per task
  - unhelpful errors
  - unrequested actions
  - canary breaches
  - held-out pass rate

  State what did not improve.
