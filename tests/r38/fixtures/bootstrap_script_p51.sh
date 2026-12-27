#!/bin/bash
set -euo pipefail
umask 077
export HOME="${HOME:-$(cd ~ && pwd)}"
export PATH="${PATH:-/usr/local/bin:/usr/bin:/bin}"
if [ -n "${TMPDIR:-}" ]; then export TMPDIR; fi
export SLURM_EXPORT_ENV=ALL
root=/remote/amazonia
checkout=/remote/amazonia/revisions/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
mkdir -p "$root/revisions" "$root/state"
mkdir "$root/.bootstrap-lock"
trap 'rmdir "$root/.bootstrap-lock"' EXIT
test -f /remote/amazonia/packages/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/amazonia_research-0.1.0a1-py3-none-any.whl
test ! -L /remote/amazonia/packages/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/amazonia_research-0.1.0a1-py3-none-any.whl
printf "%s  %s\n" bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb /remote/amazonia/packages/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/amazonia_research-0.1.0a1-py3-none-any.whl | sha256sum -c -
if [ -e "$checkout" ]; then
  echo "Preexisting Remote revision; reconcile before installing" >&2
  exit 2
fi
python3 -c 'import sys; assert (3,11) <= sys.version_info[:2] < (3,15), "Remote requires Python 3.11-3.14"'
mkdir "$checkout"
python3 -m venv "$checkout/.venv"
export PIP_NO_INDEX=1 PYTHONNOUSERSITE=1
"$checkout/.venv/bin/python" -m pip install --no-index --no-deps /remote/amazonia/packages/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/amazonia_research-0.1.0a1-py3-none-any.whl
"$checkout/.venv/bin/python" -m pip check
printf %s '{"id":"cluster","policy":{"partitions":{"cpu":{"accounts":["account"],"cpus":2,"memory_mb":4000,"minutes":30,"qos":["normal"]}}},"python":"/remote/amazonia/revisions/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/.venv/bin/python","revision":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","roots":["/science/blueberry"]}' | /remote/amazonia/revisions/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/.venv/bin/python -m amazonia.cli _configure --state /remote/amazonia/state
/remote/amazonia/revisions/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa/.venv/bin/python -m amazonia.cli _discover --state /remote/amazonia/state
