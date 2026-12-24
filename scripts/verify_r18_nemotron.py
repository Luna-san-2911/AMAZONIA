"""Check a persisted Hub plan through its authenticated loopback projection."""
import argparse
import json
from pathlib import Path
from threading import Thread
from urllib.request import Request, urlopen

from amazonia.actions import Actions
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.home import Home
from amazonia.hub import create_server
from amazonia.project_plan import save_plan
from amazonia.storage import Blocked, Store, write_json

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(create_server.__code__.co_filename).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    home = Home(output / "state", output / "vault")
    local = Store(Path.home() / ".amazonia")
    verified_binary(local)
    home.store.put("runtime", "egin", local.get("runtime", "egin"))
    home.store.put("project_memory", "cedar", {"project": "cedar"})
    save_plan(Actions(home), "cedar", {"tasks": [
        {"id": "moss", "objective": "Review the analysis protocol"},
        {"id": "pine", "objective": "Prepare the report", "depends_on": ["moss"]},
    ]}, expected=0)
    server, url = create_server(home.store)
    base, token = url.split("#", 1)
    thread = Thread(target=server.serve_forever)
    thread.start()
    calls = []

    @replay_safe_read
    def read_workspace(project: str) -> dict:
        """Read the synthetic Hub project plan displayed for cedar."""
        calls.append(project)
        if project != "cedar":
            raise ValueError("Only the synthetic cedar project is available")
        request = Request(base.rstrip("/") + "/api/state", headers={"Authorization": "Bearer " + token})
        with urlopen(request, timeout=5) as response:
            state = json.load(response)
        return next(row for row in state["project_plans"] if row["project"] == project)

    expected = {"ready": ["moss"], "blocked_by": ["moss"], "revision": 1}
    try:
        agent = EginSession(home.store, "r18-review", ROUTE, "Use the read-only synthetic workspace tool.",
                            [read_workspace])
        prompt = ('Call read_workspace with exactly {"project":"cedar"}. '
                  "Return only JSON with ready (array of ready task IDs), blocked_by "
                  "(array of prerequisites blocking the report task), and revision (integer).")
        try:
            answer = agent.turn(prompt, timeout=90, max_steps=2)["text"]
        except (Blocked, OSError):
            answer = ""
        try:
            actual = json.loads(answer)
        except ValueError:
            actual = None
        passed = actual == expected and calls == ["cedar"]
        state = home.store.get("egin_sessions", "r18-review", {})
        write_json(output / "receipt.json", {"model": ROUTE, "expected": expected, "answer": answer,
                                             "calls": calls, "stats": state.get("stats", {}),
                                             "passed": passed})
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        home.ssh_sessions.close()
    print("R18 Hub workspace check:", "pass" if passed else "fail")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
