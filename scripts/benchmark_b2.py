"""Run one bounded Egin/Nemotron pilot on official Spaceship Titanic data."""
import argparse
import json
import os
from pathlib import Path
import subprocess
from time import monotonic
from uuid import uuid4

from amazonia.egin_bridge import replay_safe_read
from amazonia.egin_runtime import EGIN_REVISION, EginSession, verified_binary
from amazonia.storage import Blocked, Store, checksum, ident, local_lock, write_json

ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
IMAGE = "sha256:5fa7ab30f5eded67898d774e77ab0916c4a0f37146abdcaa29d996357f222adc"
BASE = "00d482f05e3257458f44c4b7b6b6e5e231cb0b30"
MLE = "3f3a50b15ed3a7362562dd3153bae373dde8f4d5"
COMPETITION = "spaceship-titanic"
MAX_STEPS = 6
MAX_EXECUTIONS = 3
WALL_SECONDS = 900
WORKER_SECONDS = 120
PUBLIC = {"description.md", "train.csv", "test.csv", "sample_submission.csv"}


def limits():
    # B2-B4 receipts had no execution field; record it only when it differs from three.
    attempts = {} if MAX_EXECUTIONS == 3 else {"worker_attempts": MAX_EXECUTIONS}
    return {"model_steps": MAX_STEPS, **attempts, "wall_seconds": WALL_SECONDS,
            "worker_seconds": WORKER_SECONDS, "cpu": 2, "memory_gib": 2, "network": "none"}


def task_instructions():
    return ("You are AMAZONIA's Egin for one MLE-bench competition. "
            "Use only the four public files through read_public. "
            "Write a CPU Python solution with write_solution, then call run_solution. "
            "The container has pandas and scikit-learn, reads /public and writes "
            "/output/submission.csv. Use the exact sample submission schema and test ID order. "
            f"You have at most {MAX_EXECUTIONS} executions. Hidden answers and the score are unavailable. "
            "Do not install packages or use any network. Report what you did concisely.")


def outside(path):
    root = path.expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[1]):
        raise ValueError("Benchmark storage must be outside the checkout")
    return root


def public_manifest(public):
    if not public.is_dir() or {p.name for p in public.iterdir()} != PUBLIC:
        raise ValueError("Expected four prepared public competition files")
    return {name: checksum(public / name) for name in sorted(PUBLIC)}


def validate_submission(public, submission):
    import pandas as pd
    if submission.is_symlink() or not submission.is_file() or submission.stat().st_size > 20_000_000:
        raise ValueError("Submission must be an ordinary bounded CSV file")
    expected = pd.read_csv(public / "test.csv", usecols=["PassengerId"])
    result = pd.read_csv(submission)
    if (list(result) != ["PassengerId", "Transported"] or len(result) != len(expected)
            or result.isna().any().any() or result.PassengerId.duplicated().any()
            or result.PassengerId.tolist() != expected.PassengerId.tolist()
            or not result.Transported.astype(str).isin(["True", "False"]).all()):
        raise ValueError("Submission has invalid IDs, labels, rows or schema")


def grade(data, submission):
    from mlebench.grade import grade_csv
    from mlebench.registry import Registry
    return official_report(grade_csv(submission, Registry(data).get_competition(COMPETITION)))


def official_report(report):
    """mlebench gives an invalid submission score None; keep it as a recorded outcome."""
    score = None if report.score is None else float(report.score)
    return {"score": score, "valid_submission": bool(report.valid_submission),
            "above_median": bool(report.above_median), "bronze_medal": bool(report.bronze_medal)}


def docker_run(docker, public, solution, output, name):
    prefix = [str(docker), "--context", "desktop-linux"]
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA"}}
    if docker.is_absolute():
        env["PATH"] = str(docker.parent) + os.pathsep + env.get("PATH", "")
    command = [*prefix, "run", "--name", name, "--rm", "--pull=never",
               "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "--pids-limit=128", "--memory=2g", "--cpus=2", "--user", "65534:65534",
               "--tmpfs", "/tmp:rw,nosuid,nodev,size=128m", "--env", "HOME=/tmp",
               "--env", "OMP_NUM_THREADS=1", "--env", "OPENBLAS_NUM_THREADS=1",
               "--env", "MKL_NUM_THREADS=1", "--env", "PYTHONDONTWRITEBYTECODE=1",
               "--mount", f"type=bind,source={public},target=/public,readonly",
               "--mount", f"type=bind,source={solution},target=/solution.py,readonly",
               "--mount", f"type=bind,source={output},target=/output",
               "--workdir", "/output", IMAGE, "python", "-I", "/solution.py"]
    try:
        result = subprocess.run(command, env=env, capture_output=True, text=True,
                                errors="replace", timeout=WORKER_SECONDS, check=False)
        return {"exit_code": result.returncode, "stdout": result.stdout[-4000:],
                "stderr": result.stderr[-4000:]}
    except subprocess.TimeoutExpired:
        return {"exit_code": None, "stdout": "", "stderr": "Worker deadline exceeded"}
    finally:
        cleanup = subprocess.run([*prefix, "rm", "-f", name], env=env,
                                 capture_output=True, text=True, timeout=20)
        if cleanup.returncode and "No such container" not in cleanup.stderr:
            raise RuntimeError("Container cleanup unconfirmed: " + name)


def pilot(root, name, docker):
    root = outside(root)
    data = root / "data"
    public = data / COMPETITION / "prepared/public"
    private = data / COMPETITION / "prepared/private/test.csv"
    manifest = public_manifest(public)
    if not private.is_file():
        raise ValueError("Official held-out answer file is missing")
    import mlebench
    checkout = Path(mlebench.__file__).resolve().parents[1]
    revision = subprocess.check_output(["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True).strip()
    if revision != MLE:
        raise ValueError("MLE-bench revision changed")
    binary, binary_sha = verified_binary(Store(Path.home() / ".amazonia"))
    run = root / "runs" / ident(name)
    if run.exists():
        raise ValueError("Pilot name already exists. Reconcile any interrupted run before using a new name")
    config = {"baseline": BASE, "mlebench": MLE, "route": ROUTE, "image": IMAGE,
              "binary_sha256": binary_sha, "limits": limits(),
              "public": manifest, "private_sha256": checksum(private)}
    with local_lock(root / "locks" / (name + ".lock"), "Pilot already active"):
        run.mkdir(parents=True)
        output = run / "output"
        output.mkdir()
        state = run / "checkpoint.json"
        write_json(state, {"status": "running", "config": config})
        store = Store(run / "state")
        store.put("runtime", "egin", {"path": str(binary), "sha256": binary_sha,
                                     "revision": EGIN_REVISION})
        attempts = []

        @replay_safe_read
        def read_public(filename: str, start_line: int = 1, limit: int = 25) -> str:
            """Read a bounded page of a public competition file. Never returns private answers."""
            if filename not in PUBLIC or not 1 <= start_line <= 10000 or not 1 <= limit <= 40:
                raise ValueError("Read only public files with a bounded page")
            path = public / filename
            with path.open(encoding="utf-8") as handle:
                lines = handle.readlines()
            return "".join(lines[start_line-1:start_line-1+limit])[:10000]

        def write_solution(content: str) -> str:
            """Replace the single Python solution. Read /public and write /output/submission.csv."""
            if not 1 <= len(content.encode("utf-8")) <= 30000 or "\0" in content:
                raise ValueError("Solution must be bounded UTF-8 text")
            path = run / "solution.py"
            path.write_text(content, encoding="utf-8")
            return "Saved solution.py SHA256 " + checksum(path)

        def run_solution() -> dict:
            """Execute the saved solution in the pinned offline Docker image for at most 120 seconds."""
            if len(attempts) >= MAX_EXECUTIONS or not (run / "solution.py").is_file():
                raise ValueError("No solution or execution budget exhausted")
            for child in output.iterdir():
                if child.is_file():
                    child.unlink()
            container = "amazonia-b2-" + uuid4().hex
            started = monotonic()
            result = docker_run(docker, public, run / "solution.py", output, container)
            result["seconds"] = round(monotonic() - started, 3)
            result["solution_sha256"] = checksum(run / "solution.py")
            result["submission_exists"] = (output / "submission.csv").is_file()
            attempts.append(result)
            write_json(run / "attempts.json", attempts)
            return result

        agent = EginSession(store, "pilot", ROUTE, task_instructions(),
                            [read_public, write_solution, run_solution])
        started = monotonic()
        try:
            reply = agent.turn("Solve Spaceship Titanic using public train.csv and test.csv. "
                               "Produce and run a submission.csv within the budget.",
                               timeout=WALL_SECONDS, max_steps=MAX_STEPS)
            status = "model_completed"
            summary = reply["text"][-2000:]
        except (Blocked, OSError, ValueError) as exc:
            status = "model_stopped"
            summary = type(exc).__name__ + ": " + str(exc)
        session = store.get("egin_sessions", "pilot", {})
        evaluator_execution = (run / "solution.py").is_file() and not attempts
        if evaluator_execution:
            # The evaluator executes a final saved candidate when Egin used all
            # model steps before it could call the execution tool.
            run_solution()
        submission = output / "submission.csv"
        report = None
        if submission.is_file():
            try:
                validate_submission(public, submission)
                report = grade(data, submission)
            except (ValueError, KeyError) as exc:
                report = {"error": type(exc).__name__ + ": " + str(exc)}
        if public_manifest(public) != manifest or checksum(private) != config["private_sha256"]:
            raise RuntimeError("Competition inputs changed during pilot")
        result = {"status": status, "summary": summary, "config": config,
                  "wall_seconds": round(monotonic() - started, 3),
                  "attempts": attempts, "model_stats": session.get("stats", {}),
                  "model_status": session.get("status"), "report": report,
                  "evaluator_execution": evaluator_execution,
                  "submission_sha256": checksum(submission) if submission.is_file() else None}
        write_json(run / "result.json", result)
        write_json(state, {"status": "completed" if report and report.get("valid_submission") else "stopped",
                           "config": config, "result_sha256": checksum(run / "result.json")})
        return result


def finalize_existing(root, name, docker):
    """Execute an untested final candidate once, without another model call."""
    root = outside(root)
    run = root / "runs" / ident(name)
    with local_lock(root / "locks" / (name + ".lock"), "Pilot already active"):
        checkpoint = json.loads((run / "checkpoint.json").read_text(encoding="utf-8"))
        previous = json.loads((run / "result.json").read_text(encoding="utf-8"))
        config = checkpoint["config"]
        public = root / "data" / COMPETITION / "prepared/public"
        private = root / "data" / COMPETITION / "prepared/private/test.csv"
        if (checkpoint["status"] != "stopped" or previous["attempts"]
                or not (run / "solution.py").is_file() or (run / "output/submission.csv").exists()
                or config["image"] != IMAGE or config["route"] != ROUTE
                or public_manifest(public) != config["public"]
                or checksum(private) != config["private_sha256"]):
            raise ValueError("Final candidate is not eligible for one-time execution")
        write_json(run / "checkpoint.json", {"status": "finalizing", "config": config,
                                             "solution_sha256": checksum(run / "solution.py")})
        name = "amazonia-b2-" + uuid4().hex
        started = monotonic()
        attempt = docker_run(docker, public, run / "solution.py", run / "output", name)
        attempt.update(seconds=round(monotonic()-started, 3),
                       solution_sha256=checksum(run / "solution.py"),
                       submission_exists=(run / "output/submission.csv").is_file())
        write_json(run / "attempts.json", [attempt])
        report = None
        submission = run / "output/submission.csv"
        if submission.is_file():
            try:
                validate_submission(public, submission)
                report = grade(root / "data", submission)
            except (ValueError, KeyError) as exc:
                report = {"error": type(exc).__name__ + ": " + str(exc)}
        if public_manifest(public) != config["public"] or checksum(private) != config["private_sha256"]:
            raise RuntimeError("Competition inputs changed during final execution")
        result = {**previous, "attempts": [attempt], "report": report, "evaluator_execution": True,
                  "submission_sha256": checksum(submission) if submission.is_file() else None}
        write_json(run / "result.json", result)
        write_json(run / "checkpoint.json", {"status": "completed" if report and report.get("valid_submission") else "stopped",
                                             "config": config, "result_sha256": checksum(run / "result.json")})
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--finalize", action="store_true")
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    parser.add_argument("--docker", type=Path,
                        default=Path("C:/Program Files/Docker/Docker/resources/bin/docker.exe"))
    args = parser.parse_args()
    result = (finalize_existing(args.root, args.name, args.docker) if args.finalize
              else pilot(args.root, args.name, args.docker))
    print(json.dumps(result, indent=2))
