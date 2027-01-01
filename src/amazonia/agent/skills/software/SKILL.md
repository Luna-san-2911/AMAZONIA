---
name: software
description: Assess, install and recover scientific software and isolated environments with pinned, approved recipes.
---

# Software

Before changes call `inspect_status(scope="host")` and
`software_context(scope="inventory", host="<registered-target-host>")` for
the HPC target (omit `host` only for Home inventory). Review approved modules, validated
tools, cached pinned images, site permissions, network, disk and time. PATH
presence is not verification. Prefer verified modules and approved cached
images, then isolated recipes.

Assess official source and revision, license, platform, scientific fit,
versions and I/O contract. Distinguish inspiration, copied code and
dependencies. Check examples and negative tests when applicable. Use
`software_context(scope="environments")` for candidate groups; record every
tool's verified Python range, pins and tests. Preserve locks. Solve transitive
dependencies and verify ABI on the real target. Keep compatible tools
together; isolate conflicts. Never mix Conda environments or use mutable
`latest` tags.

Use a fresh prefix; preserve validated and failed environments. For approved
installation, call `software_context(scope="recipe", recipe=<pinned-recipe>,
host="<registered-target-host>")` to validate the exact recipe and generate
its compute-node command before one bounded approval. Workstation installs use
`install_software`; HPC installs use a bounded `submit_campaign`. Network
access, builds and GPU checks need explicit authorization and a site-permitted
environment. Publishing needs separate approval.

Check ploidy and genotype encodings before either PLINK version; use PLINK 2
only when analysis requires it. Verify license, versions, ABI, imports, CLI and
representative CPU/GPU behavior.
Keep the manifest or image hash and register a technical receipt only after
smoke tests pass. Reconcile interrupted work before retrying an approved
alternative. Technical validation is not scientific QC. Never use sudo,
bypass site policy, run unreviewed install scripts, auto-execute downloaded
code unrestricted, silently update a protected pipeline, expose Docker socket,
or treat containers as security authorization. Open
`references/environments.md` and `references/home-python.md` for solver,
container, source-build and bootstrap procedures.
