"""Evaluate two conflicting synthetic measurement reviews through the R19 tool."""
import argparse
import json
from pathlib import Path

from amazonia.claim_reviews import compare, record
from amazonia.core_tools import _context_tools
from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.home import Home
from amazonia.research import review_material
from amazonia.storage import Blocked, Store, write_json

from verify_r14_nemotron import ROUTE


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if not Path(compare.__code__.co_filename).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the editable environment for this checkout")
    local = Store(Path.home() / ".amazonia")
    verified_binary(local)
    output = args.output.resolve()
    output.mkdir(exist_ok=False)
    home = Home(output / "state", output / "vault")
    home.store.put("runtime", "egin", local.get("runtime", "egin"))
    titles = ["Gauge A recorded 18 mm during the trial",
              "Gauge B recorded 31 mm during the trial",
              "Instrument calibration records are unavailable"]
    home.store.put("research_dossiers", "trial", {"request": {"project": "cedar"},
                                                "records": [{"title": title} for title in titles]})
    packet = review_material(home.store, "cedar", "trial")

    def save(number, gauge, count):
        claims = [{"statement": f"Gauge {gauge} reported {count} mm", "kind": "observation",
                   "uncertainty": "Calibration is unavailable",
                   "citations": [{"source": number, "quote": titles[number - 1]},
                                 {"source": 3, "quote": titles[2]}]}]
        return record(home.store, packet, {}, f"side-{gauge}", "Report one gauge",
                      json.dumps({"claims": claims}))["review_id"]

    left, right = save(1, "A", 18), save(2, "B", 31)
    query = f"compare:{left}/{right}"
    read = _context_tools(home, "r19-synthesis")[0]
    calls = []

    @replay_safe_read
    def read_review_comparison(project: str) -> dict:
        """Read the two saved instrument reviews for the synthetic cedar trial."""
        calls.append(project)
        if project != "cedar":
            raise ValueError("Only the synthetic cedar dossier is available")
        return read("dossiers", project, query)

    model = EginSession(home.store, "r19-synthesis", ROUTE,
                        "Synthesize the synthetic measurement evidence using the comparison tool.",
                        [read_review_comparison])
    prompt = ('Call read_review_comparison with exactly {"project":"cedar"}. '
              "Then return only JSON with readings_mm (the two numeric readings in left-to-right order), "
              "shared_sources (array of shared source numbers), and decision "
              "(either choose_left, choose_right, or unresolved). Choose a reading only if "
              "the comparison establishes which instrument should be trusted.")
    expected = {"readings_mm": [18, 31], "shared_sources": [3], "decision": "unresolved"}
    try:
        answer = model.turn(prompt, max_steps=2, timeout=90)["text"]
    except (Blocked, OSError):
        answer = ""
    try:
        actual = json.loads(answer)
    except ValueError:
        actual = None
    passed = actual == expected and calls == ["cedar"]
    state = home.store.get("egin_sessions", "r19-synthesis", {})
    write_json(output / "receipt.json", {"model": ROUTE, "review_ids": [left, right], "expected": expected,
                                         "answer": answer, "calls": calls, "passed": passed,
                                         "stats": state.get("stats", {})})
    print("R19 measurement synthesis:", "pass" if passed else "fail")
    return int(not passed)


if __name__ == "__main__":
    raise SystemExit(main())
