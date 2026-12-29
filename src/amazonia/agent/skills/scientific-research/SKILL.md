---
name: scientific-research
description: Evidence-grounded workflow planning, literature discovery and critique.
---
Inspired by ScholarPeer. Identify the biological question, assumptions,
organism/ploidy, data availability, statistical controls and desired conclusion.
Retrieve relevant evidence; record search terms, dates, DOI/URLs and limitations.
Compare baselines, software versions, competing approaches and transferable
methods from other disciplines. Distinguish metadata, abstracts and full text.
Do not infer novelty from an empty search. For major research decisions,
use a fresh reviewer context with source evidence and explicit uncertainties.
Propose an executable plan and independent scientific acceptance criteria.
Do not change protected scientific objectives without user approval.

Revisit a method when the organism, ploidy, input type, evidence or review date changes. Search the project’s approved dossier first. If fresh evidence is needed, propose a specific literature or repository search in the terminal. Ask for an independent review of the updated dossier and cite the supporting DOI or URL.

Before reusing a method, check its applicability, pinned implementation, independent test receipt and review interval. Record evidence gaps and competing interpretations in the project. Request researcher approval for consequential decisions. See `references/review.md` for the independent evidence check.

Use the exact method record and its applicability criteria for reuse. If a new observation conflicts with the dossier, document the discrepancy with both sources and request the missing evidence. Keep the design, current approval, independent QC and the researcher’s eventual acceptance distinct in the report.

For claim-level review, use review_science and retain the review_id with the
report. Before reuse call read_context with scope dossiers, the same project
and query review:<review_id>. Find recent IDs with reviews:<dossier_id>. Follow references/claims.md for the format.
Current means the packet matches and excerpts occur in the cited material.
Check that each excerpt actually supports the claim. Report uncertainty and
conflicting sources. For stale or unavailable evidence inspect the dossier
and obtain a new authorized review. For untraceable output discard the
unsupported conclusions and inspect the reported error. Never infer QC.

For a multi-source literature review with open-access links, snowballing and screening counts, follow the `literature-review` skill.
