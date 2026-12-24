"""Run a bounded Nemotron pilot on a prepared MLE-bench competition."""
import argparse
import json
from pathlib import Path
import runpy
from time import monotonic

from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EGIN_REVISION, EginSession, verified_binary
from amazonia.storage import Blocked, Store, checksum, ident, local_lock, write_json

b2 = runpy.run_path(str(Path(__file__).with_name("benchmark_b2.py")))
COMPETITIONS = ("spooky-author-identification", "leaf-classification",
                "random-acts-of-pizza", "nomad2018-predict-transparent-conductors")
MAX_STEPS = 6
MAX_EXECUTIONS = 3
WALL_SECONDS = 900


def limits():
    return {"model_steps": MAX_STEPS, "worker_attempts": MAX_EXECUTIONS, "wall_seconds": WALL_SECONDS}


def task_instructions():
    executions = {3: "three"}.get(MAX_EXECUTIONS, str(MAX_EXECUTIONS))
    return ("You are AMAZONIA's Egin. Solve this one MLE-bench competition "
            "using only public inputs. Inspect the description, train and test files and sample "
            "submission with read_public. Create a Python 3 solution using pandas, numpy and "
            "scikit-learn with write_solution, then call run_solution with an empty object {}. "
            "The container has no network, reads /public and writes /output/submission.csv. "
            f"Do not use hidden answers, external data or packages. At most {executions} executions. "
            "Report what you did concisely.")


def manifest(directory):
    paths = [p for p in directory.rglob("*") if p.is_file()]
    if not paths or any(p.is_symlink() for p in paths):
        raise ValueError("Missing or redirected prepared data")
    return {p.relative_to(directory).as_posix(): checksum(p) for p in paths}


def validate(public, submission, sample_name):
    import pandas as pd
    if submission.is_symlink() or not submission.is_file() or submission.stat().st_size > 20_000_000:
        raise ValueError("Missing or oversized submission")
    sample = pd.read_csv(public / sample_name)
    result = pd.read_csv(submission)
    if list(result) != list(sample) or len(result) != len(sample) or result.isna().any().any():
        raise ValueError("Submission schema or row count differs from the sample")
    for key in ("id", "request_id", "Date", "Comment"):
        if key in sample and result[key].tolist() != sample[key].tolist():
            raise ValueError("Submission row identifiers changed")


def pilot(root, competition, name, docker, *, session_factory=None, route=None, retain_attempts=False, baseline=None):
    root = b2["outside"](root)
    data = root / "data"
    public = data / competition / "prepared/public"
    private = data / competition / "prepared/private"
    public_hashes, private_hashes = manifest(public), manifest(private)
    readable = {p.name for p in public.iterdir() if p.is_file() and p.suffix in {".md", ".csv", ".json"}}
    if "description.md" not in readable:
        raise ValueError("No public task description")
    from mlebench.registry import Registry
    import subprocess
    checkout = root / "mle-bench"
    revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if revision != b2["MLE"]:
        raise ValueError("MLE-bench revision changed")
    comp = Registry(data).get_competition(competition)
    sample_name = comp.sample_submission.name
    binary, binary_sha = (verified_binary(Store(Path.home() / ".amazonia"))
                          if session_factory is None else (None, None))
    run = root / "runs" / ident(name)
    if run.exists():
        raise ValueError("Pilot name already exists; reconcile the prior attempt")
    config = {"competition": competition, "baseline": baseline or b2["BASE"], "mlebench": b2["MLE"],
              "route": route or b2["ROUTE"], "image": b2["IMAGE"], "binary_sha256": binary_sha,
              **limits(),
              "worker_seconds": 120, "cpu": 2, "memory_gib": 2, "network": "none",
              "public_hashes": public_hashes, "private_hashes": private_hashes}
    with local_lock(root / "locks" / (name + ".lock"), "Pilot already active"):
        run.mkdir(parents=True)
        output = run / "output"
        output.mkdir()
        write_json(run / "checkpoint.json", {"status": "running", "config": config})
        store = Store(run / "state")
        if binary is not None:
            store.put("runtime", "egin", {"path": str(binary), "sha256": binary_sha,
                                           "revision": EGIN_REVISION})
        attempts = []

        @replay_safe_read
        def read_public(filename: str, start_line: int = 1, limit: int = 25) -> str:
            """Read a page of a public text file. Hidden answers are unavailable."""
            if filename not in readable or not 1 <= start_line <= 10000 or not 1 <= limit <= 40:
                raise ValueError("Read one public file with bounded pagination")
            with (public / filename).open(encoding="utf-8") as handle:
                from itertools import islice
                return "".join(islice(handle, start_line - 1, start_line - 1 + limit))[:10000]

        def write_solution(content: str) -> str:
            """Save one Python solution that reads /public and writes /output/submission.csv."""
            if not 1 <= len(content.encode("utf-8")) <= 30000 or "\0" in content:
                raise ValueError("Solution exceeds the size limit")
            path = run / "solution.py"
            path.write_text(content, encoding="utf-8")
            return "Saved solution.py " + checksum(path)

        def run_solution() -> dict:
            """Run the saved solution once in the offline, resource-limited container."""
            if len(attempts) >= MAX_EXECUTIONS or not (run / "solution.py").is_file():
                raise ValueError("No candidate or execution budget exhausted")
            if (output / "submission.csv").exists():
                (output / "submission.csv").unlink()
            from uuid import uuid4
            started = monotonic()
            result = b2["docker_run"](docker, public, run / "solution.py", output,
                                      "amazonia-b2-" + uuid4().hex)
            result.update(seconds=round(monotonic() - started, 3),
                          solution_sha256=checksum(run / "solution.py"),
                          submission_exists=(output / "submission.csv").is_file())
            submission = output / "submission.csv"
            if retain_attempts and submission.is_file() and not submission.is_symlink():
                if submission.stat().st_size <= 20_000_000:
                    from shutil import copyfile
                    snapshot = run / f"attempt-{len(attempts) + 1}.csv"
                    copyfile(submission, snapshot)
                    result["submission_sha256"] = checksum(snapshot)
            attempts.append(result)
            write_json(run / "attempts.json", attempts)
            return result

        instructions = task_instructions()
        functions = [read_public, write_solution, run_solution]
        if retain_attempts:
            instructions = instructions.removeprefix("You are AMAZONIA's Egin. ")
        agent = (session_factory(store, instructions, functions) if session_factory else
                 EginSession(store, "pilot", route or b2["ROUTE"], instructions, functions))
        started = monotonic()
        try:
            reply = agent.turn("Solve " + competition + " and produce submission.csv.",
                               timeout=WALL_SECONDS, max_steps=MAX_STEPS)
            status = "model_completed" if reply.get("completed", True) else "model_stopped"
            summary = reply["text"][-2000:]
        except (Blocked, OSError, ValueError) as exc:
            status, summary = "model_stopped", type(exc).__name__ + ": " + str(exc)
        evaluator_execution = (run / "solution.py").is_file() and not attempts
        if evaluator_execution:
            run_solution()
        submission = output / "submission.csv"
        report = None
        if submission.is_file():
            try:
                validate(public, submission, sample_name)
                from mlebench.grade import grade_csv
                official = grade_csv(submission, comp)
                report = {"score": float(official.score), "valid_submission": bool(official.valid_submission),
                          "above_median": bool(official.above_median), "bronze_medal": bool(official.bronze_medal)}
            except (ValueError, KeyError) as exc:
                report = {"error": type(exc).__name__ + ": " + str(exc)}
        if manifest(public) != public_hashes or manifest(private) != private_hashes:
            raise RuntimeError("Prepared competition data changed during the pilot")
        state = store.get("egin_sessions", "pilot", {})
        safe_submission = (not submission.is_symlink() and submission.is_file()
                           and submission.stat().st_size <= 20_000_000)
        if retain_attempts and submission.exists() and not safe_submission:
            raise ValueError("Unsafe submission left by the worker")
        result = {"status": status, "summary": summary, "config": config,
                  "wall_seconds": round(monotonic()-started, 3), "attempts": attempts,
                  "model_stats": state.get("stats", getattr(agent, "stats", {})), "model_status": state.get("status"),
                  "report": report, "evaluator_execution": evaluator_execution,
                  "submission_sha256": checksum(submission) if safe_submission else None}
        write_json(run / "result.json", result)
        write_json(run / "checkpoint.json", {"status": "completed" if report and report.get("valid_submission") else "stopped",
                                                 "config": config, "result_sha256": checksum(run / "result.json")})
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("competition", choices=COMPETITIONS)
    parser.add_argument("name")
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    parser.add_argument("--docker", type=Path,
                        default=Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe"))
    args = parser.parse_args()
    print(json.dumps(pilot(args.root, args.competition, args.name, args.docker), indent=2))
