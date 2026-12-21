"""Exercise approved parallel work, capacity recovery and replay on synthetic data."""
import argparse
from contextlib import ExitStack
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory
from time import monotonic

from amazonia.actions import Actions
from amazonia.egin_runtime import verified_binary
from amazonia.home import Home
from amazonia.investigations import MAX_WORKERS, reasoning_slot
from amazonia.storage import Store


def exercise(home, model):
    store = home.store
    markers = {name: token_hex(5) for name in ("left", "right")}
    store.put("research_dossiers", "fixture", {
        "request": {"project": "demo", "question": "Compare synthetic labels"},
        "records": [{"title": "Synthetic routing exercise"}]})
    tasks = [{"id": name, "seconds": 30,
              "objective": f"Routing exercise. Return exactly this label and nothing else: {label}"}
             for name, label in markers.items()]
    tasks.append({"id": "join", "role": "reviewer", "depends_on": list(markers), "seconds": 35,
                  "objective": "Use the supplied labels directly without any tool calls. "
                  "Output the left label followed by / followed by the right label. No spaces, quotes or explanations."})
    actions = Actions(home)
    proposal = actions.propose("investigate_dossier", {
        "project": "demo", "dossier_id": "fixture", "batch_id": "routing", "model": model,
        "tasks": tasks, "parallel": 2}, "synthetic")
    key = proposal["id"]
    with ExitStack() as occupied:
        for _ in range(MAX_WORKERS):
            occupied.enter_context(reasoning_slot(store))
        paused = actions.execute(key, "synthetic", proposal["fingerprint"])
    checks = {"paused": paused["status"] == "paused",
              "no_attempt": not store.items("investigation_attempts"),
              "waiting": paused["findings"]["join"].get("blocked_by") == list(markers)}
    if not all(checks.values()):
        return checks
    result = actions.resume_investigation(key, "synthetic")
    rows = result["findings"]
    checks["completed"] = result["status"] == "completed"
    for name, label in markers.items():
        checks[name] = rows[name].get("findings", "").strip() == label
    checks["join"] = rows["join"].get("findings", "").strip() == "/".join(markers.values())
    if not checks["join"]:
        events = store.get("egin_sessions", rows["join"].get("checkpoint", "missing"), {}).get("events", [])
        print("prerequisite calls", sum(e.get("type") == "tool_call" for e in events),
              "invalid arguments", sum("INVALID_ARGUMENTS" in str(e.get("output")) for e in events),
              "labels present", [value in rows["join"].get("findings", "") for value in markers.values()])
    checks["three_attempts"] = len(store.items("investigation_attempts")) == 3
    before = store.items("egin_sessions")
    replay = actions.resume_investigation(key, "synthetic")
    checks["same_receipt"] = replay == result
    checks["same_sessions"] = before == store.items("egin_sessions")
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    started = monotonic()
    with TemporaryDirectory() as directory:
        root = Path(directory)
        home = Home(root / "state", root / "vault")
        home.store.put("runtime", "egin", installed.get("runtime", "egin"))
        checks = exercise(home, args.model)
    for name, passed in checks.items():
        print(name, "pass" if passed else "fail")
    print(f"{sum(checks.values())}/{len(checks)} checks in {monotonic()-started:.2f}s")
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
