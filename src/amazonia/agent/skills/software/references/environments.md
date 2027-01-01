# Environment and solver groups

Inventory modules, Python/R versions, Conda/Mamba/Micromamba/uv, Docker,
Apptainer/Singularity, GPUs, storage quotas and network permissions. Do not
assume container support or run installation on an HPC login node. Stage
expensive work through an approved allocation. Avoid nested `sbatch`
controllers.

Choose the runtime for the task, not the agent. Prefer verified site modules
or existing tools, then cached digest-pinned images on approved shared
storage, then isolated Conda prefixes. Docker is appropriate only on permitted
workstations. Never use mutable `latest` tags or assume a container is a
security boundary.

Network access, source builds and GPU checks require explicit authorization
and a site-permitted environment; a permitted environment does not supply the
authorization. Never install on an HPC login node or launch expensive builds
there.

Before changing shared environments, inspect dependency conflicts, binary ABI,
CUDA compatibility, license terms, transitive dependencies and the target OS,
CPU and GPU. Prefer reproducible lockfiles, isolated prefixes and exact version
pins. Use a fresh isolated prefix instead of overwriting a scientifically
validated environment. If binaries cannot provide a tool, prepare a pinned source-build recipe, lock or Dockerfile in an approved isolated worktree; Home bootstrap must not force source builds.

For multiple tools, record each tool’s verified Python range (or none), exact pins and tests. Call `software_context(scope="environments")` for candidate groups. Preserve lock records. For incompatible Python or native requirements, solve
separate versioned groups and connect their immutable software environment IDs
through data files. A candidate grouping is not a confirmed solution: solve on
the actual target and smoke-test imports, CLI help, versions and representative
CPU/GPU functionality. Keep otherwise compatible tools together and isolate
genuinely incompatible requirements.

For Python conflicts, inspect the executable, package metadata, solver errors,
ABI and CUDA compatibility. Use `python -m pip`, not ambiguous `pip`; pin
package specifications and make a new recipe with an explicit compatible Python
version. Do not downgrade Home, blindly upgrade every package or mix multiple
Conda/pip environments in one step.

To change a container, edit a reviewed Dockerfile or Apptainer definition,
build only with explicit authorization in an approved site-permitted environment, publish and pin the digest
only if authorized, and pull the new image. Never change a SIF in place,
expose a Docker socket to an agent, use sudo or arbitrary setup scripts,
bypass institution policy or assume a sandbox is a security boundary.
On HPC use `--cleanenv` and controlled binds. Obtain separate publish approval; pin the digest and never mutate a SIF in place. Record executable version, module label or image digest, bind paths, reference files, command and smoke-test evidence.

Before production, test representative small-data input/output behavior and
negative cases, including malformed input and a deliberately rejected
configuration where applicable. Check ploidy and genotype encodings before
either PLINK version and use PLINK 2 only when required. Installation does not
establish suitability for polyploid or multiallelic research; confirm that the
selected PLINK workflow represents the study's dosage and allele structure.
