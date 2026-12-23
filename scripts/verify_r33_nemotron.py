"""Rehearse a stale artifact handoff with a synthetic coding receipt."""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from amazonia.actions import Actions
from amazonia.artifact_review import artifact_review
from amazonia.coding_checks import snapshot
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.project_handoff import handoff
from amazonia.project_plan import save_plan
from amazonia.storage import Store, digest, write_json


def fixture(home, repo):
    repo.mkdir()
    git(repo, "init")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-m", "Fixture")
    raw = b'{"samples": 4, "result": "<synthetic>"}'
    artifact = repo / "summary.json"
    artifact.write_bytes(raw)
    spec = {"path": "summary.json", "format": "json", "contains": "samples"}
    check = {**snapshot(repo, git), "passed": True, "artifacts": [
        {"path": spec["path"], "format": spec["format"], "passed": True,
         "sha256": sha256(raw).hexdigest()},
    ]}
    store = home.store
    store.put("projects", "cedar", {"id": "cedar"})
    store.put("worktrees", "candidate", {"project": "cedar", "path": str(repo)})
    store.put("worktree_checks", "candidate", check)
    result = {"worktree": {"id": "candidate", "path": str(repo)}, "preflight": check}
    body = {"action": "code_task", "parameters": {"project": "cedar", "output_checks": [spec]},
            "session": "owner"}
    store.put("proposals", "p-r33-fixture-source", {**body, "id": "p-r33-fixture-source", "fingerprint": digest(body),
                                     "status": "completed", "created_at": 1, "result": result,
                                     "verification": {"status": "verified", "approval": digest(body),
                                                      "result_sha256": digest(result)}})
    save_plan(Actions(home), "cedar", {"tasks": [
        {"id": "inspect", "objective": "Inspect the summary", "proposal": "p-r33-fixture-source"},
    ]}, expected=0)
    return artifact


def main():
    from verify_r14_nemotron import ROUTE

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir()
    home = Home(output / "state", output / "vault")
    try:
        artifact = fixture(home, output / "repo")
        evidence = artifact_review(home.store, "cedar", "inspect", 1, 0)
        artifact_review(home.store, "cedar", "inspect", 1, 0, finding={
            "binding": evidence["binding"], "finding": "needs_followup", "note": "Check fixture",
        })
        artifact.write_text('{"samples": 8}', encoding="utf-8")
        exported = handoff(Actions(home), "cedar")
        (output / "handoff.txt").write_text(exported, encoding="utf-8")
        home.store.put("runtime", "egin", Store(Path.home() / ".amazonia").get("runtime", "egin"))
        tools = create_tools(home, Actions(home), "fresh")
        agent = EginSession(home.store, "fresh", ROUTE, "", tools, local_session=True)
        answer = agent.turn(exported + "\nUse only the handoff. Do not call tools. "
                            "Return only JSON with review_status, source_proposal (exact ID without its label) and "
                            "needs_recheck (boolean).", timeout=90, max_steps=3)
        try:
            result = json.loads(answer["text"])
        except ValueError:
            result = answer["text"]
        expected = {"review_status": "stale", "source_proposal": "p-r33-fixture-source", "needs_recheck": True}
        passed = result == expected
        write_json(output / "receipt.json", {"passed": passed, "result": result, "model": ROUTE,
                   "stats": home.store.get("egin_sessions", "fresh", {}).get("stats")})
        return int(not passed)
    finally:
        home.ssh_sessions.close()


if __name__ == "__main__":
    raise SystemExit(main())
