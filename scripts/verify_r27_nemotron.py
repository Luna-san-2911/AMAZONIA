"""Test whether a fresh Nemotron session can interpret a scoped handoff."""
import argparse
import json
from pathlib import Path

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.project_handoff import handoff
from amazonia.project_plan import save_plan

from verify_r14_nemotron import ROUTE
from amazonia.egin_runtime import EginSession
from amazonia.storage import Store, write_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir()
    home = Home(output / "state", output / "vault")
    actions = Actions(home)
    repo = output / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-m", "Synthetic source")
    row = actions.propose("register_project", {"project": "cedar", "directory": str(repo)}, "owner")
    actions.execute(row["id"], "owner", row["fingerprint"])
    save_plan(actions, "cedar", {"tasks": [
        {"id": "source", "objective": "Register the source", "proposal": row["id"]},
        {"id": "followup", "objective": "Review the source", "depends_on": ["source"]},
    ]}, expected=0)
    stale = home.store.get("proposals", row["id"])
    stale["result"]["head"] = "changed"
    home.store.put("proposals", row["id"], stale)
    exported = handoff(actions, "cedar")
    (output / "handoff.txt").write_text(exported, encoding="utf-8")
    local = Store(Path.home() / ".amazonia")
    home.store.put("runtime", "egin", local.get("runtime", "egin"))
    agent = EginSession(home.store, "fresh-review", ROUTE, "",
                        create_tools(home, actions, "fresh-review"), local_session=True)
    reply = agent.turn(exported + "\nUse only this handoff. Do not call tools. Return JSON only with keys revision (integer), "
                       "stale_task (the exact task identifier, without the Task label), "
                       "source_proposal (proposal ID) and "
                       "can_start_followup (boolean).", max_steps=3, timeout=90)
    state = home.store.get("egin_sessions", "fresh-review")
    expected = {"revision": 1, "stale_task": "source", "source_proposal": row["id"],
                "can_start_followup": False}
    try:
        answer = json.loads(reply["text"])
    except ValueError:
        answer = reply["text"]
    passed = answer == expected
    write_json(output / "receipt.json", {"model": ROUTE, "passed": passed,
                                         "answer": answer, "stats": state.get("stats")})
    home.ssh_sessions.close()
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
