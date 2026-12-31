---
name: workspace-management
description: Organize computational project directories safely without breaking active research.
---
Inspect registered projects, dataset IDs, immutable artifact receipts, active
campaigns and filesystem policies before planning changes. Separate source
code, reference genomes, raw sequencing data, intermediate files, logs,
published outputs and temporary environments. Use clear functional subfolders
and project-specific naming conventions.

For a new research project, ask where you are, where to go, what to do,
which rules apply and which files you are working with. Read only as far as
needed to proceed. For sequential work, number the stage folders and give
each a short contract covering inputs, process, outputs and a completion
check. Keep stable references apart from run outputs. Use plain files the
researcher can edit and review between stages.

Parallel or exploratory work may need a different layout. Existing projects
can adopt this layout when it fits. Use the established approval path before
reorganizing active work. Interpretable Context Methodology (arXiv 2603.16021)
informs this layout. Its authors describe their evidence as informal.

Propose a dependency-aware migration plan with old/new paths, checksums,
consumers, expected free space and rollback strategy. Do not rename an active
input, break symlinks, remove raw data or purge unverified intermediate files.
Unregistered external processes cannot be detected reliably: ambiguous files
must be treated as in use. Make safe additive changes first; destructive
operations require a separate explicit approval and verified exclusive use.
