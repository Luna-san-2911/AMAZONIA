"""Finalize one saved B2 candidate after reconciling a failed Docker launch."""
import argparse
import json
from pathlib import Path
import runpy
from time import monotonic
from uuid import uuid4

from amazonia.storage import checksum, ident, local_lock, write_json

here = Path(__file__).parent
b2 = runpy.run_path(str(here / "benchmark_b2.py"))
pilot = runpy.run_path(str(here / "benchmark_b2_pilot.py"))


def recover(root, name, prior_container, docker):
    root = b2["outside"](root)
    run = root / "runs" / ident(name)
    with local_lock(root / "locks" / (name + ".lock"), "Pilot already active"):
        checkpoint = json.loads((run / "checkpoint.json").read_text(encoding="utf-8"))
        config = checkpoint["config"]
        public = root / "data" / config["competition"] / "prepared/public"
        private = root / "data" / config["competition"] / "prepared/private"
        output = run / "output"
        if (checkpoint["status"] != "running" or (run / "attempts.json").exists()
                or not (run / "solution.py").is_file() or list(output.iterdir())
                or pilot["manifest"](public) != config["public_hashes"]
                or pilot["manifest"](private) != config["private_hashes"]):
            raise ValueError("Prior run is not eligible for recovery")
        import subprocess
        check = subprocess.run([str(docker), "--context", "desktop-linux", "ps", "-a",
                                "--filter", "name=" + prior_container, "--format", "{{.ID}}"],
                               capture_output=True, text=True, timeout=20, check=True)
        if check.stdout.strip():
            raise RuntimeError("Prior container still exists; inspect it before recovery")
        write_json(run / "reconciliation.json", {"prior_container": prior_container,
                   "container_absent": True, "output_empty": True, "solution_sha256": checksum(run / "solution.py")})
        write_json(run / "checkpoint.json", {"status": "finalizing", "config": config})
        started = monotonic()
        attempt = b2["docker_run"](docker, public, run / "solution.py", output,
                                   "amazonia-b2-" + uuid4().hex)
        attempt.update(seconds=round(monotonic()-started, 3),
                       solution_sha256=checksum(run / "solution.py"),
                       submission_exists=(output / "submission.csv").is_file())
        write_json(run / "attempts.json", [attempt])
        from mlebench.registry import Registry
        from mlebench.grade import grade_csv
        comp = Registry(root / "data").get_competition(config["competition"])
        submission = output / "submission.csv"
        report = None
        if submission.is_file():
            try:
                pilot["validate"](public, submission, comp.sample_submission.name)
                official = grade_csv(submission, comp)
                report = {"score": float(official.score), "valid_submission": bool(official.valid_submission),
                          "above_median": bool(official.above_median), "bronze_medal": bool(official.bronze_medal)}
            except (ValueError, KeyError) as exc:
                report = {"error": type(exc).__name__ + ": " + str(exc)}
        state = json.loads((run / "state/egin_sessions/pilot.json").read_text(encoding="utf-8"))
        if (pilot["manifest"](public) != config["public_hashes"]
                or pilot["manifest"](private) != config["private_hashes"]):
            raise RuntimeError("Prepared data changed during recovery")
        result = {"status": "model_stopped", "summary": "Egin step budget exhausted before execution",
                  "config": config, "attempts": [attempt], "model_stats": state.get("stats", {}),
                  "model_status": state.get("status"), "report": report,
                  "submission_sha256": checksum(submission) if submission.is_file() else None}
        write_json(run / "result.json", result)
        write_json(run / "checkpoint.json", {"status": "completed" if report and report.get("valid_submission") else "stopped",
                                                 "config": config, "result_sha256": checksum(run / "result.json")})
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("prior_container")
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    parser.add_argument("--docker", type=Path,
                        default=Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe"))
    args = parser.parse_args()
    print(json.dumps(recover(args.root, args.name, args.prior_container, args.docker), indent=2))
