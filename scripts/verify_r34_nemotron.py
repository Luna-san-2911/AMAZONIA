"""Rehearse the R34 bug playbook with a real model and protected Docker checks."""
import argparse
from pathlib import Path

from amazonia.actions import Actions
from amazonia.egin_runtime import verified_binary
from amazonia.git_worktrees import git, register_project
from amazonia.home import Home
from amazonia.managed_code import provision_tests
from amazonia.project_plan import plan_view, save_plan
from amazonia.storage import Store, write_json

from verify_r14_nemotron import ROUTE


def audit(home, repo, output, verifier, proposal_id, result, model):
    store = home.store
    actions = Actions(home)
    key = result["worktree"]["id"]
    work = Path(result["worktree"]["path"])
    patch = git(work, "diff", "HEAD", "--", "percentage.py")
    current = plan_view(actions, "fixture")["tasks"][0]["status"]
    assert result["reproduction"]["reproduced"] and result["preflight"]["passed"]
    assert current == "complete" and patch and (work / "verify.py").read_text(encoding="utf-8") == verifier.decode("utf-8")
    assert not git(repo, "status", "--porcelain")
    with (work / "percentage.py").open("a", encoding="utf-8") as handle:
        handle.write("\n# Candidate modified after review\n")
    assert plan_view(actions, "fixture")["tasks"][0]["status"] == "unverified"
    state = store.get("egin_sessions", key, {})
    write_json(output / "receipt.json", {"model": model, "passed": True, "stats": state.get("stats"),
               "proposal": proposal_id, "source_unchanged": True, "candidate_invalidated": True,
               "reproduction": result["reproduction"], "preflight": result["preflight"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir()
    repo = output / "repo"
    repo.mkdir()
    source = repo / "percentage.py"
    source.write_text("def clamp(value):\n    return min(value, 100)\n", encoding="utf-8")
    verifier = (b"from percentage import clamp\n"
                b"assert clamp(-2) == 0, 'negative clamp regression'\n"
                b"assert clamp(47) == 47\nassert clamp(103) == 100\n")
    (repo / "verify.py").write_bytes(verifier)
    git(repo, "init")
    git(repo, "add", ".")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Synthetic clamp defect")
    home = Home(output / "state", output / "vault")
    try:
        local = Store(Path.home() / ".amazonia")
        verified_binary(local)
        store = home.store
        store.put("runtime", "egin", local.get("runtime", "egin"))
        if not provision_tests(store):
            raise RuntimeError("Docker Linux engine is required")
        register_project(store, "fixture", str(repo))
        actions = Actions(home)
        acceptance = "Clamp negative values to zero and preserve interior and upper-bound behavior"
        proposal = actions.propose("code_task", {
            "project": "fixture", "task_id": "clamp", "model": ROUTE, "write": True,
            "objective": (acceptance + ". Only edit percentage.py. Read it once, then make the edit. "
                          "After a successful edit, stop calling tools and summarize. "
                          "The harness will run verify.py independently."),
            "preflight_tests": [["python", "verify.py"]], "verification_paths": ["verify.py"],
            "reproduction_test": {"test": 1, "exit_code": 1, "failure_contains": "negative clamp regression"},
            "timeout": 180, "preflight_timeout": 45, "capture_entire": False,
        }, "owner")
        assert "# Bug reproduction" in proposal["parameters"]["guidance_snapshot"]
        save_plan(actions, "fixture", {"tasks": [{
            "id": "repair", "objective": acceptance, "proposal": proposal["id"],
            "engineering": {"acceptance": acceptance, "questions": [], "glossary": {},
                            "decisions": ["Keep the public clamp signature"],
                            "failing_example": "clamp(-2) returns -2"},
        }]}, expected=0)
        result = actions.execute(proposal["id"], "owner", proposal["fingerprint"])
        audit(home, repo, output, verifier, proposal["id"], result, ROUTE)
    finally:
        home.ssh_sessions.close()


if __name__ == "__main__":
    main()
