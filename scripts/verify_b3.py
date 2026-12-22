"""Check matched B3 run inputs, budgets, routes and saved results without inference."""
import json
from pathlib import Path

from amazonia.storage import checksum, write_json

ROOT = Path.home() / "AMAZONIA-bench"
NAMES = ("spaceship", "spooky", "leaf", "pizza", "nomad")
R12 = ("spaceship-pilot-001", "spooky-pilot-001", "leaf-pilot-001",
       "pizza-pilot-001", "nomad-pilot-001")


def verify(root=ROOT):
    runs = root / "runs"
    rows = []
    for i, name in enumerate(NAMES):
        inputs = None
        for arm, run_name in (("r12", R12[i]), ("r5", "b3-r5-" + name),
                              ("minimal", "b3-minimal-" + name)):
            path = runs / run_name
            result = json.loads((path / "result.json").read_text(encoding="utf-8"))
            config = result["config"]
            checkpoint = json.loads((path / "checkpoint.json").read_text(encoding="utf-8"))
            if checkpoint["result_sha256"] != checksum(path / "result.json"):
                raise ValueError("Result receipt changed: " + run_name)
            if (config["route"] != "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
                    or config["image"] != "sha256:5fa7ab30f5eded67898d774e77ab0916c4a0f37146abdcaa29d996357f222adc"):
                raise ValueError("Model route or sandbox image changed: " + run_name)
            limits = config.get("limits", config)
            if ((limits.get("model_steps") != 6 or limits.get("worker_seconds") != 120
                 or limits.get("cpu") != 2 or limits.get("memory_gib") != 2
                 or limits.get("network") != "none")
                    or result["model_stats"].get("model_calls", 0) > 6):
                raise ValueError("Budget changed: " + run_name)
            public = config.get("public", config.get("public_hashes"))
            private = config.get("private_sha256", config.get("private_hashes"))
            current_inputs = (public, private)
            if inputs is None:
                inputs = current_inputs
            elif inputs != current_inputs:
                raise ValueError("Task input hashes differ: " + run_name)
            report = result.get("report") or {}
            rows.append({"task": name, "arm": arm, "run": run_name,
                         "valid": bool(report.get("valid_submission")),
                         "score": report.get("score"),
                         "above_median": bool(report.get("above_median")),
                         "prompt_tokens": result["model_stats"].get("prompt_tokens"),
                         "completion_tokens": result["model_stats"].get("completion_tokens"),
                         "model_calls": result["model_stats"].get("model_calls")})
    summary = {"rows": rows, "valid_by_arm": {arm: sum(r["valid"] for r in rows if r["arm"] == arm)
                                             for arm in ("r5", "r12", "minimal")}}
    write_json(root / "B3-summary.json", summary)
    print(json.dumps(summary["valid_by_arm"]))


if __name__ == "__main__":
    verify()
