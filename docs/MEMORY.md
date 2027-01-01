# Home notes and memory

AMAZONIA keeps researcher-editable Markdown in the configured Home vault. Notes are advice for later Home conversations; they never grant permission, change a method, or certify scientific acceptance. Manual notes are created through `remember`, which remains a `local-write` action that always needs approval in the trusted terminal. A class grant never runs it.

## Folders and format

Shared notes live in `_AMAZONIA/Memory/`. Project notes live in `Projects/<project>/_AMAZONIA/Memory/`. Each `<name>.md` has a short YAML front matter record (`type`, `description`, `source`, `evidence`, `updated` and optional fields such as `why` and `text_length`) and a Markdown body. Types are `preference`, `correction`, `project`, and `reference`. The generated `MEMORY.md` index is a convenience view; edit the note file, not the index. The writer keeps one previous version in `archive/` when a note is updated or forgotten.

A note can be saved, updated with its exact current revision, forgotten, or restored with `undo`. Names are 1–60 characters and start with a lowercase ASCII letter or digit. The remaining characters can also include hyphens. The name `memory` and Windows device names are reserved. Descriptions are 1–140 characters, note text 1–1,200, `why` 0–400 and evidence 0–300. Each folder holds at most 64 notes. Credential-like content is refused. The scoped writer checks the current revision when updating an existing note and rejects duplicate text under another name. Read a note again before resolving a stale revision or a conflicting edit.

## Approval and reading

Automatic learning is on by default for Home on Linux when the selected route is a Gemma BYOK Chat Completions model and Egin has a verified transport receipt. The legacy prebuilt binary and unsupported routes keep manual memory. Set `AMAZONIA_EGIN_CANDIDATE_ROUTE=off` to disable learning, or set it to an exact selection to restrict learning to that route. The route uses the authenticated in-process callback and the current live Home turn; it is not an action, proposal, grant or approval. This route currently accepts only a researcher-supported preference or correction with offsets into the original user message. Receipt-backed candidates decline. Uncertain bridge or write results taint the current turn. A candidate cannot authorize a saved, restored or approval follow-up turn.

Chat turns can import active legacy notes without a new approval. Ask AMAZONIA to remember a specific short fact, preference, correction or reusable verified result. Review the normal `remember` proposal with exactly `{project, text}`. Use a short paraphrase and keep supporting excerpts and credentials out of tool arguments, which can enter the native chat history before Home validates the request. Confirm with `y` at the trusted chat terminal, or run `amazonia approve <id>` in a trusted terminal and confirm there. ACP and headless runs leave this action for the terminal. An approved scoped write displays one `Memory: saved ...` line. For a legacy fallback write, check the receipt for the observation path.

`read_context(scope="notes", project="<id>", query="memory:index")` lists bounded notes and revisions. Use a blank project for shared notes. Read one exact revision with `query="memory:<name>@<revision>"`. Use `query="memory:rank:palette heatmap"` to rank excerpts in the selected scope. The `memory:links:<note path>` query returns outgoing and backlink paths between active notes in that scope. For example, use `query="memory:links:Projects/cedar/_AMAZONIA/Memory/palette.md"` with `project="cedar"`. Use the index to find a linked note's name and revision, then read that exact revision. The bounded index is also supplied to Home chat when it changes.

`/memory` lists shared and focused-project notes. `/memory show <name>` displays the note, path and revision. `/memory forget <name>` and `/memory undo <name>` ask for a trusted-terminal y/N confirmation at the displayed revision. Use `shared/<name>` or `project/<name>` to resolve an ambiguous name. Edit the note Markdown directly and keep its front matter valid. If the file contains `text_length`, update it to match the edited body length in characters. If an edit conflicts with a pending change, reread and review the current revision.

## Outside-result guard contract

`user_turn.mark_outside_result(store, session, source)` is the learning-only marker for outside or mixed results before they enter model-visible prompt text or tool output; `source` must be one of the stable labels in `user_turn.OUTSIDE_SOURCE_LABELS`, never result content. If marking fails, stop delivery. Call it outside any `approvals` or `memory` transaction. The marker shares the `approvals` lock with turn resets and the candidate final gate, and it does not alter grant behavior. The authenticated candidate bridge marks malformed and ambiguous results before returning them. This marker does not authorize a write; the explicit protected route and live-turn guard remain required.

## Existing records and boundaries

The import converts active legacy `instincts` rows into scoped notes and can retry safely. Their original store rows are retained. An incomplete import is visible and retried on a later turn; do not delete the source rows to clear the warning. Retired action proposals remain readable and rejectable, but actions removed from this version cannot be approved. Old local skill guidance no longer affects the packaged skill text; historical rows remain stored. A learning-update worktree cannot be published by this version.

Scoped reads, writes and `/memory` require Linux ext4, XFS, Btrfs, tmpfs or overlay. When scoped storage reports its backend unavailable, a trusted-terminal approval of `remember` with `{project, text}` uses the legacy observation writer. A scope protection error or uncertain write stops the request. Legacy observation queries still use the existing vault reader.

## Project status and retained evidence

[Project status and receipts](ARCHITECTURE.md) are derived from approved, recorded actions. The project view is at `Projects/<project>/_AMAZONIA/Status.md`. A technical recovery requires at least two recorded failures and an independently verified success in the same scope. Check applicability before reuse.

For existing vault evidence, use `read_context(scope="notes")` with `catalog`, a literal query, or `path:<vault-relative path>`. Follow the returned catalog or search offsets to continue a bounded scan. A nonempty project scopes results to that project. A blank project searches shared Knowledge.

Home fetches only named authorized projects' observations, up to 24 per Remote knowledge request. Identical observations for the same project, source, campaign and outcome use a reference note and a separate delivery receipt. Replay keeps those receipts stable. Home records each import before acknowledging it to the Remote outbox.

Scientific methods stay revisioned and scoped. Check the exact revision, applicability and evidence freshness before reuse. Entire Trail review is read-only by default, and project checkpoint capture requires separate authorization. Home notes remain in the local notes folder.
