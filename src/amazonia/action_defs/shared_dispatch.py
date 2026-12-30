"""Handlers that serve several actions; each action folder imports the ones it uses."""

from __future__ import annotations

from pathlib import Path

def evidence_import(home, store, action, p):
    from ..provenance import import_evidence

    return import_evidence(
        store, Path(p["path"]), source="entire" if action.startswith("import_entire") else "langsmith-engine"
    )


def investigate(home, store, action, p):
    from ..investigations import run_investigation

    return run_investigation(store, p)
