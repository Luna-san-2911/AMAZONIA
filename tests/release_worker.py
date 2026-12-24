"""Isolated subprocess bound to one installed release wheel."""
import json
import os
from pathlib import Path
import sys

package, phase, endpoint = sys.argv[1:]
sys.path.insert(0, package)
from amazonia import egin_runtime as runtime
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, Store, write_json
from amazonia.turn_continuation import resume

assert Path(runtime.__file__).is_relative_to(package)
if endpoint == "nemotron":
    model = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
else:
    model = "ollama-local:test"
    runtime.LOCAL_URL = endpoint

root = Path.cwd() / "home"
home = Home(root / "state", root / "vault")
store = home.store
home.active_model = model
actions = Actions(home)
session = "r24-review"
fixture = Path.cwd() / "fixture.json"
permission = {"enabled": True, "project": "fixture"}


def seed():
    local = Store(Path(os.environ["AMAZONIA_EGIN_TEST_STATE"]))
    runtime.verified_binary(local)
    store.put("runtime", "egin", local.get("runtime", "egin"))
    store.put("runtime", "vault", {"path": str(home.vault.root)})
    store.put("entire_review_permissions", "fixture", permission)
    rejected, pending, interrupted = [
        actions.propose("remember", {"project": "fixture", "text": text}, session)
        for text in ("Rejected", "Pending", "Interrupted")]
    actions.reject(rejected["id"], session)
    # Exit just after the durable approval and before dispatch.
    def stop(record):
        write_json(fixture, {"pending": pending, "interrupted": record,
                             "query": {"scope": "result", "proposal_id": rejected["id"]}})
        raise SystemExit(0)

    actions._finish = stop
    actions.execute(interrupted["id"], session, interrupted["fingerprint"])
    raise AssertionError("Missing approval interruption")


def check_records(data):
    assert store.get("entire_review_permissions", "fixture") == permission
    pending, interrupted = data["pending"], data["interrupted"]
    assert actions.pending(session) == [pending]
    assert interrupted["status"] == "executing"
    assert actions.get(interrupted["id"], session) == interrupted
    try:
        actions.execute(interrupted["id"], session, interrupted["fingerprint"])
    except Blocked as exc:
        assert "pending proposal" in str(exc)
    else:
        raise AssertionError("Uncertain effect replayed")


def main():
    if phase == "seed":
        seed()
    data = json.loads(fixture.read_text())
    check_records(data)
    if phase == "pause":
        with open_interactive(store, session, model) as key:
            agent = runtime.EginSession(store, key, model, "", create_tools(home, actions, session),
                                        local_session=True)
            prompt = ("Call action_history with exactly " + json.dumps(data["query"])
                      + ". After reading the result, reply with only its status field.")
            try:
                agent.turn(prompt, max_steps=1, timeout=90)
            except runtime.TurnBudgetExhausted:
                pass
            before = store.get("egin_sessions", key)
            assert before["status"] == "running" and not before["inflight"] and before["remaining"] == 0
            write_json(fixture, dict(data, key=key, before=before))
        return
    key = data["key"]
    assert store.get("egin_sessions", key) == data["before"]
    if phase == "rollback":
        with open_interactive(store, session, model) as restored:
            assert restored == key
        return
    result = resume(home, session, steps=1, seconds=90)
    after = store.get("egin_sessions", key)
    print(json.dumps({"model": model, "result": result, "stats": after["stats"]}))
    assert result["status"] == "completed" and result["text"].strip() == "rejected"
    assert after["id"] == data["before"]["id"]
    assert [e["tool"] for e in after["events"] if e["type"] == "tool_call"] == ["amazonia__action_history"]
    assert sum(e["type"] == "user" for e in after["events"]) == 1
    check_records(data)
    actions.reject(data["pending"]["id"], session)


try:
    main()
finally:
    home.ssh_sessions.close()
