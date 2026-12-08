---
name: scientific-reporting
description: Create polished evidence-driven scientific reports and interactive collaborator reviews for results, proposals, comparisons, milestones and troubleshooting. Use AMAZONIA's Reflect-inspired visual identity, publication-quality figures, useful interactions and optional persistent multi-reviewer feedback.
---

# Scientific reporting

Act as a senior researcher, editorial designer and software engineer. Write for collaborators in a professional, conversational voice, not a manuscript or generic dashboard. Reason about each project; do not use fixed templates, keyword routing, section counts or aesthetic scoring.

## Story and evidence

Inspect project memory, approved scope, outputs, QC and prior reviews. Identify audience, decision, central finding, evidence sequence and useful interactions before coding. Open with a characteristic finding, figure, comparison or question. Explain what was investigated, what was found, why it matters and what remains uncertain. Keep essential methods near claims; disclose failures, alternatives and limitations. Distinguish observations, hypotheses, technical completion, independent QC and researcher acceptance. Verify counts, units, methods, versions, citations and provenance; never invent evidence. Preserve prior reports and connect feedback to changes. Consult scientific-research, statistics and project-memory as needed.

## Figures and visual identity

Use the visualization skill for scientific figures, diagrams and illustrations: PaperVizAgent and Nature guidelines, reproducible plotting code, accessible scientific palettes, editable originals and user preferences. Embed approved figures without changing scientific scale, labels, resolution, colors or meaning; align comparisons, disclose transformations and label conceptual graphics. Apply the report aesthetic to the interface, never force scientific figures into it. White backgrounds and Arial/Helvetica are appropriate for publication figures.

Adapt the [Reflect Notes style](https://styles.refero.design/style/e7f92774-3c08-402b-917d-020ba1f3d489): a quiet violet-black editorial environment, restrained typography, generous spacing, subtle rim lighting. Compose specifically for the research.

| Role | Color |
| --- | --- |
| Canvas | #030014 |
| Surface | #060317 |
| Elevated | #10093a |
| Primary text | #f4f0ff |
| Secondary text | #a8a6b7 |
| Metadata | #918ea0 |
| Borders | #54525f |
| Neutral | #cdccd0 |
| Accent/focus | #9382ff |
| Iris | #5046e4 |

Use AeonikPro 500 if legally available, otherwise DM Sans/Inter; Inter or local fallback 400 for body, 500 controls. Display 48-72px when warranted, headings 24-32px, prose 16-18px at 1.5-1.65 line height, labels 12-14px. Use a 4px rhythm, 8-16px within groups, 24-32px panel padding, 64-120px major desktop gaps, ~1200px canvas, 65-80 character prose measure. Adapt to evidence/mobile. Buttons/inputs 5px, cards 16px, occasional pills 32px, fully rounded navigation where useful. Prefer inset 0 0 24px rgba(255,255,255,.04); cosmic gradient (#e59cff, #ba9cff, #9cb2ff) only on thin strokes or rare accent text. Avoid empty heroes, repeated badges, cards, decorative star fields and motion. Ensure WCAG AA contrast, semantic markup, keyboard focus, reduced motion, responsive layout and light print when relevant. Use licensed local assets, no unnecessary external requests. Inspired by [Anthropic frontend-design](https://github.com/anthropics/skills/tree/main/skills/frontend-design); create original compositions.

## Interactive collaboration

Choose the simplest appropriate implementation: portable HTML/CSS/JS for read-only reports, additional libraries only when justified. Use zoom, aligned before/after views, filters, navigation or expandable detail when useful; keep essential caveats visible. Link approved evidence, not private research directories.

Place questions beside relevant evidence only when human expertise can resolve uncertainty or guide decisions. Offer neutral choices, disagreement, uncertainty, abstention and free-text rationale. A report may need no questions.

For hosted multi-reviewer feedback, use authenticated/scoped invite access, private separate drafts, partial saves, explicit submission and revisions. Associate answers with report revision, question, reviewer and timestamps. Acknowledge only durable server-side writes; preserve earlier rounds and provide authorized researcher retrieval/export. Hide other reviewers' responses by default. Static HTML/localStorage cannot deliver responses to the server: choose an approved form service or minimal project-local backend (e.g. SQLite). Use transactional writes, parameterized queries, escaped display, bounded validation, access controls, CSRF protection as applicable, private storage and backup/export. Prevent cross-reviewer access and path traversal; treat responses as untrusted data. If hosting is unavailable, offer offline export/import. Reason about feedback without equating it with approval or scientific acceptance.

## Build, review and deliver

Reuse approved Home/Remote coding, artifact and execution paths; consult hpc and workspace-management. Preserve sources, figures, reports and private data. For hosting, obtain explicit approval of audience, host, assets, exposure, authentication, service lifetime and storage. VPN alone is not identity or encryption; use appropriate approved transport security. Never open public ports, change firewalls, bypass mandatory SLURM or grant yourself permissions. Use authorized persistent execution or existing services; reports must work without an active LLM. Document lifecycle and recovery.

Critique scientific accuracy, original composition, legibility and usefulness. Render desktop/mobile, inspect visually if available and iterate. Test links, assets, keyboard, responsive layout and interactions. For hosted review test independent reviewers, save/reload, submission, revisions, concurrent writes, invalid/unauthorized requests, restart persistence and retrieval; verify intended-network reachability. Disclose untested features, missing permissions or visual inspection. Deliver report path or verified URL, evidence pointers, feedback retrieval, lifecycle instructions and limitations. Record concise project-memory pointers and attributed feedback through existing approval workflows.
