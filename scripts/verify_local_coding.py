"""Exercise an installed local model on a disposable coding regression.

Only the fixed verifier below runs. Candidate code is parsed as data, never
imported or executed. No credentials, remote host or operator repo are used.
"""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic
from unittest.mock import patch

from amazonia.actions import Actions
from amazonia.code import git, register_project
from amazonia.egin_runtime import EGIN_REVISION, verified_binary
from amazonia.home import Home
from amazonia.process import run
from amazonia.providers import parse_model
from amazonia.storage import Store

INITIAL = "MAX_PERCENT = 10\n"
VERIFIER = """import ast
from pathlib import Path
tree = ast.parse(Path('settings.py').read_text(encoding='utf-8'))
assignment, = tree.body
assert isinstance(assignment, ast.Assign)
target, = assignment.targets
assert isinstance(target, ast.Name) and target.id == 'MAX_PERCENT'
value = ast.literal_eval(assignment.value)
assert type(value) is int and value == 100, f'expected max percentage 100, got {value}'
"""
COMMAND = ["python", "-I", "verify.py"]


def run_fixture(root, runtime, model):
    project = root / "example"
    project.mkdir()
    (project / "settings.py").write_text(INITIAL, encoding="utf-8")
    (project / "verify.py").write_text(VERIFIER, encoding="utf-8")
    git(project, "init")
    git(project, "add", "--all")
    git(project, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Synthetic regression")
    home = Home(root / "state", root / "vault")
    binary, sha = verified_binary(Store(runtime))
    home.store.put("runtime", "egin", {"path": str(binary), "sha256": sha, "revision": EGIN_REVISION})
    register_project(home.store, "example", str(project))
    checks = []

    def verify(store, work, argv, *, timeout, limit):
        if store is not home.store or argv != COMMAND or (work / "verify.py").read_text(encoding="utf-8") != VERIFIER:
            raise RuntimeError("Unexpected test command or verifier")
        candidate = work / "settings.py"
        if candidate.is_symlink() or candidate.stat().st_size > 4096:
            raise RuntimeError("Unexpected candidate")
        snapshot = root / f"snapshot-{len(checks)}"
        snapshot.mkdir()
        (snapshot / "settings.py").write_bytes(candidate.read_bytes())
        (snapshot / "verify.py").write_text(VERIFIER, encoding="utf-8")
        outcome = run([sys.executable, "-I", "verify.py"], cwd=snapshot, timeout=timeout, limit=limit)
        checks.append(outcome.code)
        return outcome

    actions = Actions(home)
    proposal = actions.propose("code_task", {
        "project": "example", "task_id": "max-percent", "model": model, "write": True,
        "objective": ("Fix the failing max percentage regression in settings.py. Keep this file "
                      "a single Python assignment with a literal value, and leave verify.py as it is."),
        "timeout": 360, "preflight_timeout": 30, "max_preflight_repairs": 1,
        "preflight_tests": [COMMAND], "reproduction_test": {"test": 1, "exit_code": 1,
                                                          "failure_contains": "expected max percentage 100"},
    }, "fixture")
    started = monotonic()
    # Restrict these process-local test doubles to the disposable fixture.
    with patch("amazonia.project_worker.test_runtime_available", return_value=True), \
            patch("amazonia.managed_code.offline_test", verify), \
            patch("amazonia.sandbox.configured_wrapper", return_value=None):
        result = actions.execute(proposal["id"], "fixture", proposal["fingerprint"])
    receipt = actions.receipt(proposal["id"], "fixture")["result"]
    assert checks[0] == 1 and checks[-1] == 0 and 2 <= len(checks) <= 3
    assert result["reproduction"]["reproduced"] and result["preflight"]["passed"]
    assert result["preflight"]["worktree_unchanged_during_tests"]
    assert receipt["verification_status"] == "checks_passed"
    assert receipt["preflight"]["patch"]["replayed"]
    assert actions.receipt(proposal["id"], "fixture")["verification"]["status"] == "verified"
    assert git(project, "status", "--porcelain") == ""
    assert (project / "settings.py").read_text(encoding="utf-8") == INITIAL
    events = home.store.items("telemetry_events")
    return {"model": model, "patch_replayed": True, "exit_codes": checks, "result": receipt["verification_status"],
            "elapsed_seconds": round(monotonic() - started, 2),
            "turns": [e["metrics"] for e in events if e["kind"] == "egin_turn"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", help="Installed local Ollama model tag")
    parser.add_argument("--state", type=Path, default=Path.home() / ".amazonia")
    args = parser.parse_args()
    selection = "ollama-local:" + args.model
    _, model = parse_model(selection)
    tag = model.partition(":")[2].casefold()
    if not tag or tag == "cloud" or tag.endswith("-cloud") or "/" in model:
        parser.error("Use an installed local model name and tag")
    with TemporaryDirectory(prefix="amazonia-local-coding-") as directory:
        print(json.dumps(run_fixture(Path(directory), args.state, selection)))
