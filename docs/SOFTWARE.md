# Software installation and management

Home remains lightweight. Optional starter recipes are in `environments/`.
They are examples, not a universal dependency set. Prefer existing software
and exact site modules; choose Conda, Apptainer/Singularity or Docker only
when appropriate. Never modify a validated environment in place.

Core uses `software_context(scope="inventory")` and `software_context(scope="recipe")`. Local installation
requires an approved `install_software` proposal. Remote installation is a
bounded scheduled campaign. Recipes accept version-constrained packages
from conda-forge/bioconda or an OCI image pinned by SHA256 digest. A resolved
manifest/image hash and passed smoke tests are stored locally; this is not
a scientific QC receipt. Review download sources, site policy, disk usage,
credentials and costs before approval. Package execution is not sandboxed
by the registry itself.

## Automatic dependency recovery

A command step may include an ordered `software_recovery` list in the
original campaign approval. Each alternative names exact missing commands
or imports and supplies a complete, tested replacement runtime:

- `{"missing":["samtools"],"modules":["samtools/1.21"],"tests":[["samtools","--version"]]}`
  (example module label; verify it at the site).
- `{"missing":["pysam"],"recipe":{"backend":"conda","packages":["python=3.10","pysam=0.22.1"],"tests":[["python","-c","import pysam"]],"timeout":1200}}`
  (example version constraints; verify solver compatibility).

Set `max_attempts` and approved CPU/GPU minutes to include retries. For
managed recipe recovery, `max_minutes` must allow the initial walltime plus
installation timeout (rounded up). The controller selects an unused
alternative only after a terminal failed job has explicit missing-dependency
evidence in the bounded log tail. It never converts a log string into a
package download or command. The retry starts in a fresh attempt directory;
the original argv, inputs, output requirements and QC remain unchanged.
OOM/timeouts preserve the selected runtime. Unknown errors, exhausted
budgets and unapproved sources require reconciliation/review.

The Egin project worker receives the software-installation-and-management skill when appropriate.
It can diagnose Python/ABI/CUDA conflicts, correct code or recipes and test in
its approved sandbox. It cannot bypass site rules or submit duplicate jobs.
Use a new complete runtime for each alternative, rather than stacking
incompatible environments. Commands should use PATH-resolved interpreters
and programs, not hardcoded interpreter paths that bypass the environment.

Existing installations and failed work are preserved. Container images are
immutable: build a new version in a permitted environment, validate and pin
the digest, then pull it. Full arbitrary software discovery/installation
and container builds are not automatically authorized by a missing command.

## Multiple tools requiring incompatible Python versions

AMAZONIA does not assume all software in a pipeline runs in one Python process.
Use `software_context(scope="environments")` with each tool's declared Python version
constraint and pinned packages. It finds a **candidate minimal grouping** and
returns separate versioned recipes when constraints conflict. For example,
a tool requiring `>=3.9,<3.11` and one requiring `>=3.12,<3.14` cannot
share an interpreter, but can run in separate steps connected by data files.
This grouping considers only declared requirements and exact package pins;
Conda solves, native-library/ABI/CUDA compatibility, licenses and smoke tests
must still be checked on the actual target architecture.

After an installation is validated and registered, a command step can include
`software_environment: "env-<recipe hash>"` in the original campaign contract.
Its execution is wrapped with that environment's recorded launcher and the
on-host resolved manifest or SIF hash is reverified. Each step may use a
different environment; the command and scientific outputs remain unchanged.
No user-wide Python or scientific baseline is changed. Missing, altered and
unregistered environments are blocked rather than silently substituted.

## Home interpreter selection versus scientific Python versions

Home is not installed into whichever Python happens to be active in the shell.
From a repository checkout run `python scripts/bootstrap.py`, even if the
shell's `python` is 3.15. The dependency-free bootstrap detects installed
versions and prefers a compatible Home runtime (3.12, then 3.11; 3.13/3.14
are eligible only after a binary-wheel preflight). It creates a dedicated
`.amazonia-home` environment, never alters the existing `.venv`, and
prints the direct CLI executable path. If no suitable interpreter is present,
on Windows use `python scripts/bootstrap.py --install-python` to install
3.12 via the Python Install Manager; it never invokes admin escalation or
silently installs runtimes without that flag. Explicit `--python 3.11`
forces a version and will not switch after a failed preflight.

Pip resolution uses `--only-binary=:all:` for third-party dependencies,
followed by `pip check` and core import tests. This prevents implicit MSVC
source compilation for packages such as zstandard on Windows/Python 3.15.
Failure does not imply every Python version is incompatible; it might also
mean network/package-index failure and requires diagnosis. The Home process
uses its own interpreter for orchestration while command steps continue to
select separate, validated Python/Conda/Apptainer environments.
