---
name: literature-review
description: Multi-source literature review from question to cited report, with one terminal-approved search plan.
---
Use for "what is known about X", related work, or evidence for a method. A search is not a verdict: absence of results is not novelty.

1. **Frame.** State the question; use PICO (population, intervention, comparator, outcome) or PECO (exposure) when it fits. Write 3-6 inclusion and exclusion criteria (organism, design, years, language) before searching.
2. **Plan.** Propose `literature_search_plan` with project, question and a plan: 2-6 focused queries, the sources that fit the field (openalex, semantic_scholar, pubmed, europepmc, arxiv, crossref), `snowball_rounds` 1 by default. The owner approves it in the terminal; it never auto-runs. See references/plan.md for the fields and an example.
3. **Collect.** Read the dossier with read_context (scope dossiers, the dossier ID). Note its status (`incomplete` means a source failed or the deadline passed) and the counts: identified per source, after de-duplication, snowball added.
4. **Screen.** Judge titles and abstracts against the criteria; record included, excluded and why, with counts. Read open-access full text (oa_url) for the included set before any claim. Preprints are not peer reviewed; say so.
5. **Synthesize.** Build an evidence table: study, design, organism or data, finding, limits, DOI or PMID.
6. **Check claims.** Run review_science on each consequential claim against the dossier; keep the review_id.
7. **Report.** Cite DOI/PMID/arXiv for every claim, give the counts, list limitations and conflicting evidence, and end with: absence of results is not novelty.

Verify: screened = included + excluded; every cited identifier appears in the dossier records; each claim has a review_science result or is marked unchecked.

Recover: a source rate-limited or failed is listed in errors; report it as a gap. A complete dossier is never re-run (the same plan returns it); an `incomplete` one can be retried by proposing the identical plan again, which the owner approves again: it stores a new revision (`<id>-r2`, with `supersedes`) and leaves the old one readable. Use the newest id. Empty or thin results: broaden terms once (synonyms, fewer filters) in a new plan, then report what was and was not found. Never fill gaps from memory.
