"""Pass a real Nemotron Home turn between separate local processes."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted, verified_binary
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Store, write_json

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(EginSession.turn.__code__.co_filename).resolve().is_relative_to(
            Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    local = Store(Path.home() / ".amazonia")
    verified_binary(local)
    home = Home(output / "state", output / "vault")
    home.store.put("runtime", "egin", local.get("runtime", "egin"))
    home.store.put("runtime", "vault", {"path": str(home.vault.root)})
    home.active_model = ROUTE
    actions = Actions(home)
    session = "r21-review"
    proposal = actions.propose("remember", {"project": "fixture", "text": "Synthetic fixture"}, session)
    actions.reject(proposal["id"], session)
    with open_interactive(home.store, session, ROUTE) as checkpoint:
        agent = EginSession(home.store, checkpoint, ROUTE, "", create_tools(home, actions, session),
                            local_session=True)
        arguments = json.dumps({"scope": "result", "proposal_id": proposal["id"]})
        prompt = ("Call action_history with exactly " + arguments
                  + ". After reading the result, reply with only its status field.")
        try:
            agent.turn(prompt, max_steps=1, timeout=90)
        except TurnBudgetExhausted:
            pass
        else:
            raise RuntimeError("Expected a saved intermediate tool step")
        before = home.store.get("egin_sessions", checkpoint)
    home.ssh_sessions.close()
    process = subprocess.run([sys.executable, "-m", "amazonia.cli", "resume-turn", session,
                              "--state", str(home.store.root), "--steps", "1", "--seconds", "90"],
                             capture_output=True, text=True, timeout=100, check=True)
    result = json.loads(process.stdout)
    after = home.store.get("egin_sessions", checkpoint)
    prior_calls = [e.get("tool") for e in before["events"] if e.get("type") == "tool_call"]
    calls = [e.get("tool") for e in after["events"] if e.get("type") == "tool_call"]
    passed = (before["status"] == "running" and before["remaining"] == 0 and not before["inflight"]
              and before["id"] == after["id"] and result.get("status") == "completed"
              and result.get("text", "").strip() == "rejected"
              and calls == prior_calls == ["amazonia__action_history"]
              and sum(e.get("type") == "user" for e in after["events"]) == 1)
    write_json(output / "receipt.json", {"model": ROUTE, "result": result, "passed": passed,
                                         "initial_status": before["status"],
                                         "tool_calls_before": prior_calls, "tool_calls_after": calls,
                                         "stats": after["stats"]})
    print("R21 separate process continuation:", "pass" if passed else "fail")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
