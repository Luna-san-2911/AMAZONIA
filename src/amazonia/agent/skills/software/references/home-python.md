# Home bootstrap

Run `python scripts/bootstrap.py` from a repository checkout. Even an unsupported launcher Python (such as 3.15) can start the dependency-free bootstrap, which selects a separate compatible Home interpreter. Check the target first because bootstrap may update an existing matching managed prefix. The bootstrap detects installed versions and prefers compatible
Home runtimes: 3.12, then 3.11; 3.13/3.14 require a binary-wheel preflight.
Create a fresh dedicated `.amazonia-home*` environment. Never modify, downgrade
or delete an existing `.venv` or Home environment, or alter the user's global
Python.

On Windows, `python scripts/bootstrap.py --install-python` may install 3.12
through the Python Install Manager. It never invokes admin escalation or
silently installs runtimes without that flag. An explicit `--python 3.11`
forces that version and must not switch after failed preflight.

Pip resolution uses `--only-binary=:all:`, then `pip check` and core imports.
This prevents implicit source compilation. Failure may mean a wheel/network
problem rather than that every Python version is incompatible. Diagnose it,
try another supported interpreter and preserve failed prefixes for
reconciliation. Never compile C++ or run arbitrary setup scripts merely to
force a solve.

The Home process uses its own interpreter for orchestration. Scientific workflow
steps continue to select separate, validated Python, Conda or
Apptainer/Singularity environments. Never mutate Home to satisfy scientific
software dependencies.
