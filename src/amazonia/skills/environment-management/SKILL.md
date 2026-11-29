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
