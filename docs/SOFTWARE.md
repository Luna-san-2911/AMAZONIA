# Software installation and management

Home remains lightweight. Optional starter recipes are in `environments/`.
They are examples, not a universal dependency set. Prefer existing software
and exact site modules; choose Conda, Apptainer/Singularity or Docker only
when appropriate. Never modify a validated environment in place.

Core has `software_inventory` and `software_plan` tools. Local installation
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

Pi receives the software-installation-and-management skill when appropriate.
It can diagnose Python/ABI/CUDA conflicts, correct code or recipes and test in
its approved sandbox. It cannot bypass site rules or submit duplicate jobs.
Use a new complete runtime for each alternative, rather than stacking
incompatible environments. Commands should use PATH-resolved interpreters
and programs, not hardcoded interpreter paths that bypass the environment.

Existing installations and failed work are preserved. Container images are
immutable: build a new version in a permitted environment, validate and pin
the digest, then pull it. Full arbitrary software discovery/installation
and container builds are not automatically authorized by a missing command.
