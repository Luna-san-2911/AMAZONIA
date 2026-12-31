# Home notes and memory

AMAZONIA keeps researcher-editable Markdown in the configured Home vault. Notes are advice for later Home conversations; they never grant permission, change a method, or certify scientific acceptance. Manual notes are created through `remember`, which remains a `local-write` action that always needs approval in the trusted terminal. A class grant never runs it.

## Folders and format

Shared notes live in `_AMAZONIA/Memory/`. Project notes live in `Projects/<project>/_AMAZONIA/Memory/`. Each `<name>.md` has a short YAML front matter record (`type`, `description`, `source`, `evidence`, `updated`) and a Markdown body. Types are `preference`, `correction`, `project`, and `reference`. The generated `MEMORY.md` index is a convenience view; edit the note file, not the index. The writer keeps one previous version in `archive/` when a note is updated or forgotten.

A note can be saved, updated with its exact current revision, forgotten, or restored with `undo`. Names use lowercase letters, digits and hyphens, 1–60 characters; `memory` and Windows device names are reserved. Descriptions are 1–140 characters, note text 1–1,200, `why` 0–400 and evidence 0–300. Each folder holds at most 64 notes. Credential-like content is refused. Updates require the revision shown by a read; duplicate text under another name is refused. Read a note again before resolving a stale revision or a conflicting edit.

## Approval and reading

No new note is saved automatically from chat text or a model candidate. Only the idempotent import of active legacy rows runs without a new approval. Ask AMAZONIA to remember a specific short fact, preference, correction or reusable verified result. It prepares a normal `remember` proposal. Review its project and text, then approve it with `y` at the trusted terminal or `amazonia approve <id>`. A grant cannot approve or run this action. After success, the chat prints one `Memory: saved ...` line. If it stays pending, use the displayed proposal ID at the terminal; no note is written before approval.

`read_context(scope="notes", project="<id>", query="memory:index")` lists bounded notes and revisions. Use a blank project for shared notes. Read one exact revision with `query="memory:<name>@<revision>"`. Related ranked results use the exact query prefix `memory:rank:<terms>`; linked source context uses `memory:links:<note path>`. For example, `query="memory:rank:palette heatmap"` searches the selected scope, and `query="memory:links:Projects/cedar/_AMAZONIA/Memory/palette.md"` reads its active linked sources. Reopen a result by its exact name and revision before relying on it. The bounded index is also supplied to Home chat when it changes.

`/memory` lists notes, `/memory show <name>` reads one, `/memory forget <name>` and `/memory undo <name>` ask for a trusted-terminal y/N confirmation before changing a note. A researcher can edit Markdown directly; a later read observes those edits. If an edit conflicts with a pending write, reread and make a fresh proposal.

## Existing records and boundaries

On chat turns, active legacy learning rows are imported idempotently as ordinary notes. Their original store rows are retained. An incomplete import is visible and retried on a later turn; do not delete the source rows to clear the warning. Retired action proposals remain readable and rejectable, but actions removed from this version cannot be approved. Old local skill guidance no longer affects the packaged skill text; historical rows remain stored. A learning-update worktree cannot be published by this version.

Scoped note writes are supported on Linux ext4, XFS, Btrfs, tmpfs and other classified local Linux filesystems. On Windows or an unclassified backend, only the exact old `{project, text}` `remember` request may use the legacy note writer. Richer `remember` requests fail closed there. A protected or uncertain scoped write does not trigger the fallback.

## Project status and retained evidence

Project status is derived from approved, recorded actions; it is not authority for live jobs or scientific QC. Reusable technical recoveries require separately recorded failures and independently verified success, and still need applicability checks before reuse. Remote observations are imported with replay-safe receipts and bounded batches; only named authorized projects are refreshed. Methods stay revisioned and scoped. Entire Trail review is read-only by default and capture is separately authorized. Remote publishes bounded observations through its outbox; Home indexes provenance before acknowledging delivery. These mechanisms do not upload private note contents automatically.
