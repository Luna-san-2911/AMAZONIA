"""Verify B4 source receipts and record the final report digest without inference."""
import json
from pathlib import Path
import runpy

from amazonia.storage import checksum, write_json

ROOT = Path.home() / "AMAZONIA-bench"
REPORT = Path(__file__).resolve().parents[1] / "docs/B4.md"


def verify():
    runpy.run_path(str(Path(__file__).with_name("verify_b3.py")))["verify"](ROOT)
    summary = json.loads((ROOT / "B3-summary.json").read_text(encoding="utf-8"))
    review = json.loads((ROOT / "B4-review.json").read_text(encoding="utf-8"))
    if (len(summary["rows"]) != 15 or summary["valid_by_arm"] != {"r5": 3, "r12": 3, "minimal": 4}
            or review["route"] != "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
            or review["stats"].get("model_calls") != 2 or not review["text"].strip()):
        raise ValueError("B4 model review or benchmark summary is incomplete")
    for row in summary["rows"]:
        run = json.loads((ROOT / "runs" / row["run"] / "result.json").read_text(encoding="utf-8"))
        if run["model_status"] != "running" or run["model_stats"].get("model_calls") != 6:
            raise ValueError("Model-step outcome changed: " + row["run"])
    result = {"report_sha256": checksum(REPORT), "summary_sha256": checksum(ROOT / "B3-summary.json"),
              "review_sha256": checksum(ROOT / "B4-review.json"), "trials": 15,
              "valid_by_arm": summary["valid_by_arm"], "nemotron_review_calls": 2}
    write_json(ROOT / "B4-final.json", result)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    verify()
