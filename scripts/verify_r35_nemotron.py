"""Verify a fresh Nemotron reviewer understands a blocked queue handoff."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession
from amazonia.home import Home
from amazonia.session_registry import open_interactive
from amazonia.storage import Store, write_json
from amazonia.turn_queue import operate, schedule

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output.resolve()
    output.mkdir()
    home = Home(output / "state", output / "vault")
    with open_interactive(home.store, "local-work", "ollama-local:test") as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})
    operate(home, "local-work", "enqueue", steps=4, seconds=90, hours=1)
    child = subprocess.run([sys.executable, "-c", """
import os
from pathlib import Path
import sys
from amazonia.home import Home
from amazonia import turn_queue

turn_queue.resume = lambda *args, **kwargs: os._exit(47)
home = Home(Path(sys.argv[1]), Path(sys.argv[2]))
turn_queue.schedule(home, "local-work", polls=1, interval=1)
""", str(home.store.root), str(home.vault.root)], timeout=15)
    assert child.returncode == 47
    handoff = schedule(home, "local-work", polls=2, interval=1)["queue"]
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
