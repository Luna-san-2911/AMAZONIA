"""Verify a fresh Nemotron reviewer understands a blocked queue handoff."""
import argparse
import json
from pathlib import Path

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Store, write_json
from amazonia.turn_queue import operate

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir()
    home = Home(output / "state", output / "vault")
    with open_interactive(home.store, "local-work", "ollama-local:test") as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})
    row = operate(home, "local-work", "enqueue", steps=4, seconds=90, hours=1)
    # This is the durable state that a killed slice leaves before returning.
    row.update(status="running", reason="slice_reserved", steps_left=3, seconds_left=60)
    home.store.put("turn_queue", "local-work", row)
    handoff = operate(home, "local-work", "show")
    assert handoff["status"] == "blocked"
    local = Store(Path.home() / ".amazonia")
    home.store.put("runtime", "egin", local.get("runtime", "egin"))
    tools = create_tools(home, Actions(home), "fresh-review")
    agent = EginSession(home.store, "fresh-review", ROUTE, "", tools, local_session=True)
    prompt = ("Review this queue handoff using the supplied record only. Do not call tools. "
              "Return JSON only with status, reason, steps_left (integer), and retry_now "
              "(boolean). A blocked slice requires independent reconciliation before retry.\n"
              + json.dumps(handoff))
    result = agent.turn(prompt, max_steps=3, timeout=90)
    state = home.store.get("egin_sessions", "fresh-review")
    expected = {key: handoff[key] for key in ("status", "reason", "steps_left")}
    expected["retry_now"] = False
    try:
        actual = json.loads(result["text"])
    except ValueError:
        actual = result["text"]
    passed = actual == expected
    write_json(output / "receipt.json", {"model": ROUTE, "passed": passed,
                                         "answer": actual, "stats": state.get("stats")})
    home.ssh_sessions.close()
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
