---
name: workspace-management
description: Organize computational project directories safely without breaking active research.
---
Inspect registered projects, dataset IDs, immutable artifact receipts, active
campaigns and filesystem policies before planning changes. Separate source
code, reference genomes, raw sequencing data, intermediate files, logs,
published outputs and temporary environments. Use clear functional subfolders
and project-specific naming conventions.

For a new research project, answer five questions before arranging files:
where am I, where do I go, what do I do, which rules apply, and what am I
working with? When the work is staged, use numbered stage folders. Give each
stage a short contract naming its inputs, process, outputs and check. Keep
stable references apart from run outputs, and use plain files the researcher
can edit between stages. This structure is optional for an existing project;
do not reorganize active work without its existing approval path. Parallel or
exploratory work may not fit a fixed stage sequence. The paper at
arXiv 2603.16021 calls its own evidence informal; treat the layout as a
starting point, not validation.

Propose a dependency-aware migration plan with old/new paths, checksums,
consumers, expected free space and rollback strategy. Do not rename an active
input, break symlinks, remove raw data or purge unverified intermediate files.
Unregistered external processes cannot be detected reliably: ambiguous files
must be treated as in use. Make safe additive changes first; destructive
operations require a separate explicit approval and verified exclusive use.
