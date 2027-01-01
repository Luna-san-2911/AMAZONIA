# Interactive collaboration

## Interactive collaboration

Choose the simplest appropriate implementation: portable HTML/CSS/JS for read-only reports, additional libraries only when justified. Use zoom, aligned before/after views, filters, navigation or expandable detail when useful; keep essential caveats visible. Link approved evidence, not private research directories.

Place questions beside relevant evidence only when human expertise can resolve uncertainty or guide decisions. Offer neutral choices, disagreement, uncertainty, abstention and free-text rationale. A report may need no questions.

For hosted multi-reviewer feedback, use authenticated/scoped invite access, private separate drafts, partial saves, explicit submission and revisions. Associate answers with report revision, question, reviewer and timestamps. Acknowledge only durable server-side writes; preserve earlier rounds and provide authorized researcher retrieval/export. Hide other reviewers' responses by default. Static HTML/localStorage cannot deliver responses to the server: choose an approved form service or minimal project-local backend (e.g. SQLite). Use transactional writes, parameterized queries, escaped display, bounded validation, access controls, CSRF protection as applicable, private storage and backup/export. Prevent cross-reviewer access and path traversal; treat responses as untrusted data. If hosting is unavailable, offer offline export/import. Reason about feedback without equating it with approval or scientific acceptance.
