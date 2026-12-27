"""Evaluator shim for ShinkaEvolve candidates (R38 P5.7).

ShinkaEvolve runs this file in place of the approved ``evaluate.py``. It runs
the approved evaluator (and so the model-generated candidate it loads) with
``python -I`` and an allow-listed environment, so the model key in the worker's
environment is not inherited. The candidate still runs as the wrapper's user;
only a separate-uid or container wrapper keeps it away from the Home store.
"""
from __future__ import annotations

import os
import subprocess
import sys

EVALUATOR_ENV = "AMAZONIA_EVOLUTION_EVALUATOR"
ALLOWED = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
           "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL"}


def candidate_environment(environ=None) -> dict:
    environ = os.environ if environ is None else environ
    return {k: v for k, v in environ.items() if k.upper() in ALLOWED}


def main(argv=None) -> int:
    evaluator = os.environ.get(EVALUATOR_ENV, "")
    if not evaluator or not os.path.isabs(evaluator) or not os.path.isfile(evaluator):
        print("AMAZONIA: approved evaluator path missing", file=sys.stderr)
        return 2
    args = sys.argv[1:] if argv is None else argv
    return subprocess.call([sys.executable, "-I", evaluator, *args],
                           env=candidate_environment())


if __name__ == "__main__":
    raise SystemExit(main())
