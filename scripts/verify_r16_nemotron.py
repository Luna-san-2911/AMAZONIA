"""Exercise R16's interrupted repair on a disposable Git repository."""
import argparse
from pathlib import Path

from amazonia import project_worker as worker
from amazonia.egin_runtime import verified_binary
from amazonia.git_worktrees import git, register_project
from amazonia.managed_code import provision_tests
from amazonia.storage import Store, write_json

from verify_r14_nemotron import ROUTE


class SimulatedInterruption(BaseException):
    """Unwind at the durable boundary without running worker error handling."""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(worker.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    repo = output / "repo"
    repo.mkdir()
    git(repo, "init")
    (repo / "limits.py").write_text(
        "def clamp_percent(value):\n    return value\n", encoding="utf-8")
    (repo / "verify.py").write_text(
        "from limits import clamp_percent\n"
        "assert clamp_percent(150) == 100, 'upper bound must clamp to 100'\n"
        "assert clamp_percent(-5) == 0, 'lower bound must clamp to zero'\n"
        "assert clamp_percent(47) == 47, 'interior values must be unchanged'\n",
        encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=R16 fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Seed synthetic percent clamp")
    initial_head = git(repo, "rev-parse", "HEAD")
    home = Store(Path.home() / ".amazonia")
    verified_binary(home)
    store = Store(output / "state")
    store.put("runtime", "egin", home.get("runtime", "egin"))
    if not provision_tests(store):
        raise RuntimeError("Docker Linux engine is required")
    register_project(store, "fixture", str(repo))
    options = dict(project="fixture", task_id="r16-repair", model=ROUTE, write=True,
                   timeout=300, preflight_timeout=60, max_preflight_repairs=1,
                   preflight_tests=[["python", "verify.py"]], verification_paths=["verify.py"],
                   objective="Only edit limits.py. Implement clamping above 100 in this first turn; "
                   "leave negative inputs unchanged until an independent failure asks for a repair. "
                   "Inspect limits.py first and keep interior values unchanged.")
    original_repair = worker._repair_prompt

    def interrupt(*args, **kwargs):
        raise SimulatedInterruption()

    worker._repair_prompt = interrupt
    try:
        worker.run_worker(store, **options)
    except SimulatedInterruption:
        pass
    else:
        raise RuntimeError("Expected an independent failure before simulated interruption")
    finally:
        worker._repair_prompt = original_repair

    work = next(iter(store.items("worktrees")))
    key = work["id"]
    checkpoint = store.get("worker_runs", key)
    failure = store.get("worktree_checks", key)
    assert checkpoint["status"] == "checking" and checkpoint["used"] == 1
    assert not failure["passed"] and "lower bound must clamp to zero" in failure["checks"][0]["stderr"]
    result = worker.run_worker(store, **options)
    passed = result["preflight"]
    state = store.get("egin_sessions", key)
    receipt = {"model": ROUTE, "initial_failure": failure, "final_check": passed,
               "stats": state["stats"], "task": store.get("worker_runs", key)["task"],
               "independent_receipt_count": len(list((store.root / "code_runs" / key).glob("preflight-*.json"))),
               "original_repo_unchanged": git(repo, "rev-parse", "HEAD") == initial_head
               and not git(repo, "status", "--porcelain")}
    write_json(output / "receipt.json", receipt)
    assert passed["passed"] and passed["repair_round"] == 1 and passed["attempt"] != failure["attempt"]
    assert receipt["independent_receipt_count"] == 2 and receipt["original_repo_unchanged"]
    print("R16 recovered the durable failure and passed the independent final test.")


if __name__ == "__main__":
    main()
