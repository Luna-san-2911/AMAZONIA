---
name: environment-management
description: Discover, diagnose and safely install Conda, Python, R or container environments.
---
First inspect the host profile: modules, Python/R versions, available conda,
mamba, micromamba, uv, Docker, Apptainer, Singularity, GPUs, storage quotas
and network permissions. Do not assume container support or run installation
on an HPC login node. Stage expensive installation via an approved compute
allocation. Avoid nested sbatch controllers.

Prefer reproducible lockfiles, isolated prefixes and version pinning. Before
modifying shared environments, inspect dependency conflicts, binary ABI and
CUDA compatibility. Use a fresh isolated prefix instead of overwriting a
scientifically validated environment. Verify package imports, CLI help,
version, miniature test data, CPU/GPU functionality where appropriate and
license terms. Register the validated environment with provenance and a
reproducible installation recipe. No sudo or bypass of institution policy.

Choose the runtime per task, not per agent. Prefer verified site modules or
existing tools, then cached version-pinned Apptainer/Singularity SIF images
on approved shared storage, then isolated Conda prefixes. Docker is appropriate
on permitted workstations, not assumed on HPC. Never use mutable latest tags.
Record executable version, module name/version or image digest, bind paths,
reference files, commands and smoke-test evidence. Reuse only validated assets;
PATH discovery alone does not certify a tool. Missing tools require a bounded
approved installation campaign, with outputs and tests, not silent installation.

Home startup is a special case: prefer the dependency-free
`scripts/bootstrap.py` installer. It may be launched from an unsupported
system Python (such as 3.15) but must select a separately installed, compatible
Home interpreter and a fresh dedicated `.amazonia-home*` prefix. Never modify,
downgrade or delete an existing `.venv`/Home environment or the user's global
Python. Check third-party binary wheel availability before pip installation.
A failed binary solve is a compatibility issue, not permission to compile C++
or run arbitrary setup scripts; try another supported interpreter and preserve
failed prefixes for reconciliation. Home Python is independent of Python
versions used by scientific software per workflow step.
