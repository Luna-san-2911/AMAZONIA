"""Regenerate r38_worker_records.json with the fixture-generating version (tag v0.1.0a1-r38).

Run from the repository root with the fixture-generating source first on the path, e.g.:
    git archive v0.1.0a1-r38 src | tar -x -C <tmp>
    PYTHONPATH=<tmp>/src python tests/r39/fixtures/generate_r38_worker_records.py
Offline: a scripted EginSession replaces the model; no provider is called. Paths and the
Git base are replaced by <STATE>, <REPO> and <BASE> so tests can rebind them.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from amazonia import project_worker as worker
from amazonia.git_worktrees import register_project
from amazonia.storage import Store

OUT = Path(__file__).with_name("r38_worker_records.json")


class Crash(BaseException):
    """Stands in for a killed process: escapes run_worker's handlers like a real crash."""


def main():
    if "worker_continuation" in sys.modules or (Path(worker.__file__).parent / "worker_continuation.py").exists():
        sys.exit("Run with the R38 source first on PYTHONPATH (see the module docstring)")
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        repo, state = tmp / "repo", tmp / "state"
        repo.mkdir()
        (repo / "README.md").write_text("fixture\n")
        for args in (["init", "-q"], ["add", "README.md"],
                     ["-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid", "commit", "-q", "-m", "base"]):
            subprocess.run(["git", "-C", str(repo), *args], check=True)
        store = Store(state)
        register_project(store, "repo-1", str(repo))
        crash = {"on": False}

        class Session:
            def __init__(self, store, session, selection, instructions, functions):
                self.tools = {f.__name__: f for f in functions}

            def turn(self, prompt, *, timeout, max_steps=30):
                if crash["on"]:
                    raise Crash()
                name = prompt.split()[0].lower() + ".txt"
                self.tools["write_code"](name, prompt.split("\n")[0] + "\n")
                return {"text": "wrote " + name, "turn_events": [], "stats": {}}

        worker.EginSession = Session
        worker.approved_default = lambda root, model: "ollama-local:fixture"
        worker.verified_binary = lambda store: None
        out = {"source": "v0.1.0a1-r38"}
        result = worker.run_worker(store, project="repo-1", task_id="fix-1", objective="Alpha first step", write=True)
        key = result["worktree"]["id"]
        out["completed"] = {"worker_runs": store.get("worker_runs", key), "worktrees": store.get("worktrees", key)}
        crash["on"] = True
        try:
            worker.run_worker(store, project="repo-1", task_id="fix-2", objective="Alpha first step", write=True)
        except Crash:
            pass
        key2 = [row["id"] for row in store.items("worktrees") if row["id"] != key][0]
        out["model_turn"] = {"worker_runs": store.get("worker_runs", key2), "worktrees": store.get("worktrees", key2)}
        base = out["completed"]["worktrees"]["base"]
        swaps = [(str(state), "<STATE>"), (str(repo.resolve()), "<REPO>"), (base, "<BASE>")]

        def scrub(value):
            if isinstance(value, dict):
                return {k: scrub(v) for k, v in value.items()}
            if isinstance(value, list):
                return [scrub(v) for v in value]
            if isinstance(value, str):
                for old, new in swaps:
                    value = value.replace(old, new)
            return value
        OUT.write_text(json.dumps(scrub(out), indent=1, sort_keys=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
