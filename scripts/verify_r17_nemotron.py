"""Run a bounded R17 plan read with Nemotron after reopening a disposable Home."""
import argparse
import json
from pathlib import Path

from amazonia.actions import Actions
from amazonia.core_tools import _context_tools
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.project_plan import save_plan
from amazonia.storage import Blocked, Store, write_json

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(save_plan.__code__.co_filename).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    repo = output / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "-c", "user.name=R17 fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-m", "Seed synthetic project")
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    home = Home(output / "state", output / "vault")
    home.store.put("runtime", "egin", installed.get("runtime", "egin"))
    actions = Actions(home)
    registration = actions.propose("register_project", {"project": "cedar", "directory": str(repo)}, "fixture")
    actions.execute(registration["id"], "fixture", registration["fingerprint"])
    tasks = [
        {"id": "thistle", "objective": "Register repository", "proposal": registration["id"]},
        {"id": "larch", "objective": "Design input checks", "depends_on": ["thistle"]},
        {"id": "aspen", "objective": "Review verification results", "depends_on": ["larch"]},
    ]
    save_plan(actions, "cedar", {"tasks": tasks[:1]}, expected=0)
    save_plan(actions, "cedar", {"tasks": tasks}, expected=1)
    home.ssh_sessions.close()

    home = Home(output / "state", output / "vault")
    read = _context_tools(home, "r17-review")[0]
    calls = []

    @replay_safe_read
    def read_context(scope: str, project: str, query: str) -> dict:
        """Read a synthetic project plan with scope brief and query plan."""
        calls.append([scope, project, query])
        if (scope, project, query) != ("brief", "cedar", "plan"):
            raise ValueError("The synthetic run only exposes the cedar plan")
        return read(scope, project, query)

    agent = EginSession(home.store, "r17-review", ROUTE,
                        "Inspect the operator-owned plan using the read-only tool.", [read_context])
    prompt = ('Call read_context with exactly {"scope":"brief","project":"cedar","query":"plan"}. '
              "Then return only a JSON object with revision (integer), ready (array of task IDs), "
              "and blocked_by (array of direct prerequisite task IDs blocking the review task).")
    status = "returned"
    try:
        response = agent.turn(prompt, timeout=90, max_steps=2)["text"]
    except (Blocked, OSError) as error:
        status = type(error).__name__
        response = ""
    expected = {"revision": 2, "ready": ["larch"], "blocked_by": ["larch"]}
    try:
        actual = json.loads(response)
    except ValueError:
        actual = None
    passed = actual == expected and calls == [["brief", "cedar", "plan"]]
    state = home.store.get("egin_sessions", "r17-review", {})
    write_json(output / "receipt.json", {"model": ROUTE, "calls": calls, "expected": expected,
                                        "answer": response, "status": status, "passed": passed,
                                        "stats": state.get("stats", {})})
    print("R17 persisted plan verification:", "pass" if passed else "fail")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
