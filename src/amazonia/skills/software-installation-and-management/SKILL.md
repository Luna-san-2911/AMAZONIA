---
name: software-installation-and-management
description: Resolve scientific tools, install isolated environments, diagnose dependency conflicts and extend reproducible container recipes.
---
Use `inspect_status(scope="host")` and `software_context(scope="inventory")` first. Check site modules,
approved existing tools, and managed recipes before downloading anything.
An executable on PATH is not proof of version, license, ABI or functionality.
For new installations prefer a version-pinned Conda recipe or a digest-pinned
OCI image pulled to a cached Apptainer/Singularity SIF. The Home runtime
must never be mutated to satisfy scientific software dependencies.

Core can use `software_context(scope="recipe")` to validate a recipe and generate the exact
compute-node command, then request one bounded submit_campaign approval.
For workstation installation, propose install_software with the exact recipe.
Both routes retain a technical receipt only after smoke tests pass. Review
the approved sources, network permissions and disk/time budgets first.
A failed or interrupted installation is retained; do not overwrite it or
retry without reconciliation. Software validation is not scientific QC.

For a new tool, identify its official source, license, supported OS/CPU/GPU,
and version. Prefer pinned package specifications and small functional tests.
For Python conflicts, inspect the interpreter executable and version, package
metadata, solver errors, ABI and CUDA compatibility; use python -m pip rather
than ambiguous pip when diagnosing pip-based environments. Do not downgrade
Home Python, blindly upgrade everything, or mix incompatible Conda/pip
dependencies. Make a new recipe with an explicit compatible Python version;
resolve it in a fresh prefix. Preserve existing environments and lock records.
If a package is unavailable, use the project worker to prepare a pinned source-build recipe,
dependency lock or Dockerfile in an approved isolated Git worktree.

To add software to an image, modify its reviewed Dockerfile or Apptainer
definition, build a new image only in an approved site-permitted build
environment, publish/pin its digest if authorized, and pull the new image.
Never change a SIF in place, expose a Docker socket to an agent, use sudo, run
unreviewed install scripts, or assume a sandbox or container is a security
boundary. Docker builds, publication, network access and GPU tests need
appropriate explicit approval. Use --cleanenv/controlled bind mounts on HPC.
Pin and record the resulting image hash, tool versions and functional tests.

Optional starter toolkits: samtools, bcftools, HTSlib, BEDTools, PLINK;
R and ggplot2 in a separate plotting environment. Use PLINK 2 only when
the analysis requires it, and check ploidy and genotype encodings before
using either version. Do not equate installation with suitability for
polyploid or multiallelic research.

When several tools are used in a workflow, list each tool's verified Python
version requirement (e.g. >=3.9,<3.11 or none), exact pinned Conda packages
and smoke tests. Use `software_context(scope="environments")` for a minimum-number candidate
grouping. A candidate is NOT a confirmed solution: solve on the actual target
OS/architecture/CPU/GPU, inspect transitive dependencies, then smoke-test and
register. Assign each command step an immutable validated software_environment
ID so its own interpreter and binaries run independently; outputs and provenance
bridge steps, not shared site-packages. Keep otherwise compatible tools in one
environment and isolate genuinely incompatible requirements. Do not manually
mix multiple conda environments in the same step or mutate Home Python.

For Home installation, use the repository's dependency-free
`scripts/bootstrap.py` rather than pip-installing directly into the user's
active interpreter. A system Python 3.15 can run the bootstrap, but it must not
be assumed compatible with third-party Home dependencies; choose a supported
3.11/3.12 interpreter first, attempt 3.13/3.14 only after binary-wheel and
import tests pass, and preserve the source `.venv`. Do not treat
`requires-python` metadata as proof that all transitive dependencies work.
