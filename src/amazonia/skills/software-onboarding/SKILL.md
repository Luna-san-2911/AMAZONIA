---
name: software-onboarding
description: Assess, install, test and register research software or external agents safely.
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
recovery behavior, and reproducible command invocation. Register validated
capabilities and only then expose to Code as an authorized tool. Never
auto-execute downloaded code with unrestricted access or quietly update a
protected scientific pipeline.
