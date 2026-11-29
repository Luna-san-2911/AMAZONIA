---
name: workspace-management
description: Organize computational project directories safely without breaking active research.
---
Inspect registered projects, dataset IDs, immutable artifact receipts, active
campaigns and filesystem policies before planning changes. Separate source
code, reference genomes, raw sequencing data, intermediate files, logs,
published outputs and temporary environments. Use clear functional subfolders
and project-specific naming conventions.

Propose a dependency-aware migration plan with old/new paths, checksums,
consumers, expected free space and rollback strategy. Do not rename an active
input, break symlinks, remove raw data or purge unverified intermediate files.
Unregistered external processes cannot be detected reliably: ambiguous files
must be treated as in use. Make safe additive changes first; destructive
operations require a separate explicit approval and verified exclusive use.
