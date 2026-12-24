"""Live isolated review of synthetic bibliographic evidence through the Home tools."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import verified_binary
from amazonia.home import Home
from amazonia.storage import Blocked, Store


def exercise(home, model):
    home.active_model = model
    store = home.store
    packet = {"request": {"project": "demo", "question": "Compare recorded totals"},
              "records": [{"title": "Station A recorded 18 arrivals"},
                          {"title": "Station B recorded 12 arrivals"}]}
    store.put("research_dossiers", "sample", packet)
    tools = {f.__name__: f for f in create_tools(home, Actions(home), "fixture")}
    result = tools["review_science"]("demo", "sample",
        "Give one observation per station with its numeric count, citing its entire title. "
        "Add one gap about why counts differ. Do not infer causation.")
    checks = {"trace": result["trace_status"] == "current", "no_approval": result["scientifically_validated"] is False}
    if not checks["trace"]:
        print(result.get("reason", "Review unavailable"))
        return checks
    rows = result["claims"]
    for number, count in enumerate(("18", "12"), 1):
        checks[f"station_{number}"] = any(
            row["kind"] == "observation" and count in row["statement"]
            and any(c["source"] == number and c["quote"] == packet["records"][number-1]["title"]
                    for c in row["citations"]) for row in rows)
    checks["gap"] = any(row["kind"] == "gap" for row in rows)
    checks["uncertainty"] = all(row["uncertainty"] for row in rows)
    query = "review:" + result["review_id"]
    read = tools["read_context"]
    checks["lookup"] = read("dossiers", "demo", query)["claims"] == rows
    try:
        read("dossiers", "other", query)
        checks["scope"] = False
    except Blocked:
        checks["scope"] = True
    packet["records"].reverse()
    store.put("research_dossiers", "sample", packet)
    checks["stale"] = read("dossiers", "demo", query)["trace_status"] == "stale"
    checks["preserved"] = read("dossiers", "demo", query)["claims"] == rows
    packet["records"] = [{"title": "April register lists 27 arrivals at Gate C"},
                         {"title": "April register lists 35 arrivals at Gate C"}]
    store.put("research_dossiers", "conflict", packet)
    conflict = tools["review_science"]("demo", "conflict",
        "Compare the two April totals. Report a single observation citing both entire titles, "
        "with both numbers in the statement. Report an additional gap explaining what is unresolved.")
    checks["conflict_trace"] = conflict["trace_status"] == "current"
    checks["both_sources"] = any(
        row["kind"] == "observation" and all(n in row["statement"] for n in ("27", "35"))
        and {ref["source"] for ref in row["citations"]} == {1, 2}
        for row in conflict["claims"])
    checks["unresolved"] = any(row["kind"] == "gap" for row in conflict["claims"])
    index = read("dossiers", "demo", "reviews:conflict")
    checks["discoverable"] = bool(index) and index[0]["review_id"] == conflict.get("review_id")
    return checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model")
    parser.add_argument("--allow-external", action="store_true", required=True)
    args = parser.parse_args()
    installed = Store(Path.home() / ".amazonia")
    verified_binary(installed)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        home = Home(root / "state", root / "vault")
        home.store.put("runtime", "egin", installed.get("runtime", "egin"))
        checks = exercise(home, args.model)
    for key, value in checks.items():
        print(key, "pass" if value else "fail")
    print(f"{sum(checks.values())}/{len(checks)} checks")
    return int(not all(checks.values()))


if __name__ == "__main__":
    raise SystemExit(main())
