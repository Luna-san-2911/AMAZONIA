"""Ask the pinned Nemotron route to critique B4 claims using a read-only tool."""
import json
from pathlib import Path
from typing import Literal

from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EGIN_REVISION, EginSession, verified_binary
from amazonia.storage import Store, checksum, write_json

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
REPORT = Path(__file__).resolve().parents[1] / "docs/B4.md"
ROOT = Path.home() / "AMAZONIA-bench"


def review():
    report_hash = checksum(REPORT)
    binary, binary_sha = verified_binary(Store(Path.home() / ".amazonia"))
    store = Store(ROOT / "B4-review-state")
    if store.get("egin_sessions", "review2") is not None:
        raise RuntimeError("B4 review already exists; reconcile it before another paid call")
    store.put("runtime", "egin", {"path": str(binary), "sha256": binary_sha,
                                 "revision": EGIN_REVISION})

    @replay_safe_read
    def read_report(scope: Literal["all"]) -> str:
        """Read the B4 draft report for claim and methodology review."""
        if checksum(REPORT) != report_hash:
            raise RuntimeError("B4 report changed during review")
        return REPORT.read_text(encoding="utf-8")

    agent = EginSession(store, "review2", ROUTE,
                        "Review only the supplied benchmark report. Identify factual errors, unsupported "
                        "claims and missing limitations. Do not use other sources or tools. Be concise.",
                        [read_report])
    answer = agent.turn("Review this draft directly. Give at most five concrete issues with a "
                        "location in the report. If no issue is supported, say so.\n\n" +
                        REPORT.read_text(encoding="utf-8"),
                        timeout=120, max_steps=3)
    result = {"route": ROUTE, "report_sha256": report_hash, "text": answer["text"],
              "stats": answer["stats"]}
    write_json(ROOT / "B4-review.json", result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    review()
