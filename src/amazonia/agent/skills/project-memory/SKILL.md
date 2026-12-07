---
name: project-memory
description: Resume a project, find evidence behind earlier decisions, or reconcile a remote observation with the Home vault.
---
1. Read the current project focus and short status. Search notes within that project. Open a specific source only when the excerpt leaves a material question.
2. Check the source, date, scope and evidence receipt. Label observations, hypotheses and interpretations explicitly. Reuse a method only within its approved scope and review interval.
3. Search shared Knowledge for independently verified technical recoveries. Check the original receipt and environment before applying the recovery elsewhere.
4. Record a new decision through the existing approved memory action. Preserve conflicting evidence and researcher edits. If an import reports a collision or changed note, retain the outbox entry and reconcile before acknowledging delivery.

See `references/recall.md` for the conversation recall procedure.

Use `read_context(scope="focus", project="<id>")` when the researcher picks a registered project. The focus change takes effect after a successful turn. Use a separate named conversation for work that needs an independent transcript. For a scoped note search, pass the project ID and a query. For a full matched source, use `query="path:<vault-relative path>"`. Leave the project blank only when searching shared technical knowledge.
