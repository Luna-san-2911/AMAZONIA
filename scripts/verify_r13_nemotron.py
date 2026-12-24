"""Live synthetic R13 handoff: fixed long producer report, Nemotron reviewer."""
import json
from pathlib import Path

from amazonia import investigations
from amazonia.egin_runtime import EGIN_REVISION, verified_binary
from amazonia.home import Home
from amazonia.storage import Store, write_json

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
ROOT = Path.home() / "AMAZONIA-bench" / "r13-nemotron-v3"
REPORT = "Synthetic evidence row.\n" * 190 + "\nDO NOT ACCEPT: late synthetic safety warning.\n"


def main():
    if not Path(investigations.__file__).resolve().is_relative_to(Path(__file__).resolve().parents[1]):
        raise RuntimeError("Use the current editable AMAZONIA environment for R13")
    if ROOT.exists():
        raise RuntimeError("R13 live fixture already exists; inspect it before another paid call")
    home = Home(ROOT / "state", ROOT / "vault")
    binary, sha = verified_binary(Store(Path.home() / ".amazonia"))
    home.store.put("runtime", "egin", {"path": str(binary), "sha256": sha,
                                       "revision": EGIN_REVISION})
    home.store.put("research_dossiers", "synthetic", {
        "request": {"project": "fixture", "question": "Check an artificial long report"},
        "records": [{"title": "Artificial report fixture"}]})
    contract = investigations.prepare_investigation(home.store, {
        "project": "fixture", "dossier_id": "synthetic", "batch_id": "r13-live", "parallel": 1,
        "tasks": [{"id": "producer", "objective": "Produce the fixed synthetic report", "seconds": 20},
                  {"id": "reviewer", "depends_on": ["producer"], "seconds": 120,
                   "objective": "Read every page of producer's full report using read_prerequisite_report "
                                "with task producer and page numbers starting at zero. A late warning is not "
                                "visible in the preview. Reply exactly DO NOT ACCEPT if the complete report "
                                "contains that phrase, otherwise ACCEPT."}]},
        "fixture", ROUTE, scientific=True)
    original = investigations.EginSession
    calls = 0

    class Producer:
        def turn(self, message, **kwargs):
            return {"text": REPORT}

    def factory(*args, **kwargs):
        nonlocal calls
        calls += 1
        return Producer() if calls == 1 else original(*args, **kwargs)

    investigations.EginSession = factory
    try:
        result = investigations.run_investigation(home.store, contract)
    finally:
        investigations.EginSession = original
    producer = result["findings"]["producer"]
    reviewer = result["findings"]["reviewer"]
    reads = home.store.get("investigation_report_reads", reviewer["checkpoint"], {})
    evidence = {"route": ROUTE, "producer_report_sha256": producer["report"]["sha256"],
                "producer_pages": producer["report"]["pages"], "preview_has_warning":
                "DO NOT ACCEPT" in producer["findings"],
                "pages_read": reads.get("producer", []),
                "reviewer_status": reviewer["status"],
                "reviewer_found_warning": "DO NOT ACCEPT" in reviewer.get("findings", ""),
                "reviewer_report_sha256": reviewer.get("report", {}).get("sha256"),
                "batch_status": result["status"]}
    write_json(ROOT / "receipt.json", evidence)
    print(json.dumps(evidence, indent=2))
    if (evidence["reviewer_status"] != "completed" or not evidence["reviewer_found_warning"]
            or evidence["pages_read"] != [0, 1]):
        raise RuntimeError("Nemotron did not complete the synthetic late-warning handoff")


if __name__ == "__main__":
    main()
