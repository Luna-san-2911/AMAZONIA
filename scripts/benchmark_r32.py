"""Freeze pairs, run an offline arm, and independently regrade retained CSVs."""
import argparse
import functools
import json
import math
from pathlib import Path
import subprocess
from urllib.parse import urlsplit

from amazonia import egin_runtime
from amazonia.storage import Store, checksum, write_json

from benchmark_b2_pilot import COMPETITIONS, b2, manifest, pilot, validate
from r32_minimal import MinimalSession, complete

COMPETITIONS = ("spaceship-titanic", *COMPETITIONS)
ARMS = ("egin", "minimal")


def inputs(root, task):
    return root / "data" / task / "prepared"


def frozen(root):
    checkout = Path(__file__).resolve().parents[1]
    revision = subprocess.check_output(["git", "-C", checkout, "rev-parse", "HEAD"], text=True).strip()
    registry = subprocess.check_output(["git", "-C", root / "mle-bench", "rev-parse", "HEAD"],
                                       text=True).strip()
    if registry != b2["MLE"]:
        raise ValueError("MLE-bench revision changed")
    return {
        "revision": revision, "mlebench": registry,
        "runner_sha256": {name: checksum(Path(__file__).with_name(name)) for name in
                          ("benchmark_r32.py", "r32_minimal.py", "benchmark_b2_pilot.py",
                           "benchmark_b2.py")}, "image": b2["IMAGE"], "route": b2["ROUTE"],
        "limits": {"calls": 6, "attempts": 3, "seconds": 900, "worker_seconds": 120,
                   "cpus": 2, "memory_gib": 2, "network": "none", "cost": 0,
                   "minimal_max_output_tokens": 2048},
        "files": {task: {side: manifest(inputs(root, task) / side)
                         for side in ("public", "private")} for task in COMPETITIONS},
        "pairs": [{"task": task, "repetition": rep, "order": list(
                    ARMS if (rep + index) % 2 else ARMS[::-1])}
                  for index, task in enumerate(COMPETITIONS) for rep in range(1, 4)],
    }


def run_arm(root, task, arm, repetition, endpoint, docker, *, baseline=None):
    url = urlsplit(endpoint)
    if (url.scheme != "http" or url.hostname not in {"127.0.0.1", "::1"}
            or url.username or url.password or url.query or url.fragment or url.path != "/v1"):
        raise ValueError("R32 allows only a local mock provider under the $0 gate")
    route = "ollama-local:nemotron-fixture"

    def factory(store, instructions, functions):
        if arm == "minimal":
            request = functools.partial(complete, endpoint, "nemotron-fixture")
            return MinimalSession(request, instructions, functions)
        binary, sha = egin_runtime.verified_binary(Store(Path.home() / ".amazonia"))
        store.put("runtime", "egin", {"path": str(binary), "sha256": sha,
                                      "revision": egin_runtime.EGIN_REVISION})
        egin_runtime.LOCAL_URL = endpoint.removesuffix("/v1")
        return egin_runtime.EginSession(store, "pilot", route, instructions, functions)

    return pilot(root, task, f"r32-{task}-{repetition}-{arm}", docker,
                 session_factory=factory, route=route, retain_attempts=True, baseline=baseline)


def grade(root, task, path, sha):
    if sha is None:
        if path.exists():
            raise ValueError("Unreceipted submission")
        return {"status": "missing"}
    if path.is_symlink() or not path.is_file() or checksum(path) != sha:
        raise ValueError("Submission receipt does not match the retained file")
    from mlebench.grade import grade_csv
    from mlebench.registry import Registry
    competition = Registry(root / "data").get_competition(task)
    try:
        validate(inputs(root, task) / "public", path, competition.sample_submission.name)
        report = grade_csv(path, competition)
    except (ValueError, KeyError):
        return {"status": "invalid"}
    score = float(report.score)
    return ({"status": "valid", "score": score}
            if report.valid_submission and math.isfinite(score) else {"status": "invalid"})


def regrade(root, plan):
    results = []
    for pair in plan["pairs"]:
        task, rep = pair["task"], pair["repetition"]
        row = {"task": task, "repetition": rep, "arms": {}}
        for arm in ARMS:
            run = root / "runs" / f"r32-{task}-{rep}-{arm}"
            if not run.exists():
                row["arms"][arm] = {"status": "not_run"}
                continue
            checkpoint = json.loads((run / "checkpoint.json").read_text("utf-8"))
            path = run / "result.json"
            if not path.is_file() or checkpoint.get("result_sha256") != checksum(path):
                raise ValueError(f"Unresolved benchmark attempt {run.name}")
            receipt = json.loads(path.read_text("utf-8"))
            cfg = receipt["config"]
            if (cfg["competition"] != task or cfg["image"] != plan["image"]
                    or cfg["mlebench"] != plan["mlebench"]
                    or any(cfg[f"{side}_hashes"] != plan["files"][task][side]
                           for side in ("public", "private"))):
                raise ValueError("Run differs from the frozen pair")
            attempts = receipt["attempts"]
            limits = plan["limits"]
            if (cfg["model_steps"] != limits["calls"] or cfg["worker_attempts"] != limits["attempts"]
                    or cfg["wall_seconds"] != limits["seconds"]
                    or cfg["worker_seconds"] != limits["worker_seconds"]
                    or cfg["cpu"] != limits["cpus"] or cfg["memory_gib"] != limits["memory_gib"]
                    or cfg["network"] != limits["network"] or len(attempts) > limits["attempts"]):
                raise ValueError("Run limits differ from the frozen pair")
            first = grade(root, task, run / "attempt-1.csv",
                          attempts[0].get("submission_sha256") if attempts else None)
            final = grade(root, task, run / "output/submission.csv", receipt["submission_sha256"])
            row["arms"][arm] = {"first": first, "final": final, "stats": receipt["model_stats"],
                                "wall_seconds": receipt["wall_seconds"],
                                "worker_failures": sum(a["exit_code"] != 0 for a in attempts),
                                "expense": "unavailable"}
        finals = [row["arms"][arm].get("final", {}) for arm in ARMS]
        row["egin_minus_minimal"] = (finals[0]["score"] - finals[1]["score"]
                                     if all(f.get("status") == "valid" for f in finals) else None)
        results.append(row)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "run", "regrade"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--task", choices=COMPETITIONS)
    parser.add_argument("--arm", choices=ARMS)
    parser.add_argument("--repetition", type=int, choices=[1, 2, 3])
    parser.add_argument("--endpoint")
    parser.add_argument("--docker", type=Path, default=Path("docker"))
    args = parser.parse_args()
    root = b2["outside"](args.root)
    path = root / "r32-plan.json"
    current = frozen(root)
    if args.action == "freeze":
        with path.open("x", encoding="utf-8") as output:
            json.dump(current, output, indent=2)
        return
    if json.loads(path.read_text("utf-8")) != current:
        raise ValueError("Candidate, grader or data differs from frozen plan")
    if args.action == "run":
        if not all((args.task, args.arm, args.repetition, args.endpoint)):
            parser.error("Run requires task, arm, repetition and endpoint")
        pair = next(pair for pair in current["pairs"] if pair["task"] == args.task
                    and pair["repetition"] == args.repetition)
        if args.arm == pair["order"][1]:
            first = root / "runs" / f"r32-{args.task}-{args.repetition}-{pair['order'][0]}"
            if not (first / "result.json").is_file():
                raise ValueError("Run the first arm in the frozen order before its partner")
        run_arm(root, args.task, args.arm, args.repetition, args.endpoint, args.docker,
                baseline=current["revision"])
    else:
        write_json(root / "r32-regraded.json", regrade(root, current))


if __name__ == "__main__":
    main()
