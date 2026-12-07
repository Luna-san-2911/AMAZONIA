---
name: software-onboarding
description: Assess a proposed research tool’s source, license and scientific applicability before approving an installation recipe.
---
Identify the software's official repository and pinned source revision.
Inspect README, documentation, LICENSE, system requirements and known
limitations. Search for alternative tools and benchmarks when useful.
Determine whether the software is appropriate for the requested biology,
data type and host. Distinguish architectural inspiration from copied code
and a direct dependency.

Plan a bounded isolated install, check dependency compatibility and run
small example data and negative tests before production. Check network and
credential needs, CPU/GPU resources, input/output contracts, version output,
recovery behavior, and reproducible command invocation. Record the evidence in the inventory. Use software-installation-and-management for the approved recipe and smoke test. Never
auto-execute downloaded code with unrestricted access or quietly update a
protected scientific pipeline.
