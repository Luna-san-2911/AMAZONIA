"""B1 trusted synthetic smoke run. No generated code, Kaggle downloads or model calls."""
import argparse
import csv
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from time import monotonic

from amazonia.storage import checksum, ident, local_lock, write_json

BASE = "00d482f05e3257458f44c4b7b6b6e5e231cb0b30"
MLE = "3f3a50b15ed3a7362562dd3153bae373dde8f4d5"
ROUTE = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
LIMITS = dict(cpu_threads=1, gpu=0, worker_seconds=60, inference_calls=0, tokens=0)
HERE = Path(__file__).resolve()


def outside(path):
    root = path.expanduser().resolve()
    if root.is_relative_to(HERE.parents[1]):
        raise ValueError("Benchmark storage must be outside the checkout")
    return root


def usage(route, calls, limits):
    """Aggregate provider-reported counts and measured request latency, including retries."""
    import math
    if route != ROUTE or len(calls) > limits["inference_calls"]:
        raise ValueError("Route or call budget violation")
    tokens = 0
    seconds = 0
    for call in calls:
        count, elapsed = call["total_tokens"], call["seconds"]
        if type(count) is not int or count < 0 or type(elapsed) not in (int, float) or not math.isfinite(elapsed) or elapsed < 0:
            raise ValueError("Invalid inference observation")
        tokens += count
        seconds += elapsed
    if tokens > limits["tokens"]:
        raise ValueError("Token budget exceeded")
    return dict(calls=len(calls), tokens=tokens, inference_seconds=seconds)


def fixture(run):
    rng = random.Random(120)
    public = run / "public"
    private = run / "private"
    public.mkdir()
    private.mkdir()
    for name, count in (("train", 80), ("test", 40)):
        rows = [(f"{name}-{i}", rng.randrange(-100, 101)) for i in range(count)]
        targets = [x >= 0 for _, x in rows]
        with (public / (name + ".csv")).open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["PassengerId", "signal"] + (["Transported"] if name == "train" else []))
            for row, target in zip(rows, targets):
                writer.writerow([*row, target] if name == "train" else row)
        if name == "test":
            with (private / "answers.csv").open("w", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["PassengerId", "Transported"])
                writer.writerows((row[0], value) for row, value in zip(rows, targets))


def grade(run):
    import pandas as pd
    from mlebench.utils import import_fn
    score = import_fn("mlebench.competitions.spaceship-titanic.grade:grade")
    truth = pd.read_csv(run / "private/answers.csv")
    pred = pd.read_csv(run / "submission.csv")
    if list(pred) != list(truth) or pred.isna().any().any() or pred.PassengerId.duplicated().any():
        raise ValueError("Invalid submission")
    return float(score(pred, truth))


def run_fixture(root, name, prepare_only=False):
    root = outside(root)
    import mlebench
    checkout = Path(mlebench.__file__).resolve().parents[1]
    def git(*args):
        return subprocess.check_output(["git", "-C", str(checkout), *args], text=True).strip()
    if git("rev-parse", "HEAD") != MLE or git("status", "--porcelain", "--untracked-files=no"):
        raise ValueError("Restore the pinned MLE-bench checkout")
    run = root / "runs" / ident(name)
    if run.resolve() != run:
        raise ValueError("Run directory must not redirect")
    root.mkdir(parents=True, exist_ok=True)
    config = dict(baseline=BASE, mlebench=MLE, route=ROUTE, limits=LIMITS, seed=120,
                  kind="synthetic", runner=checksum(HERE), worker=checksum(HERE.with_name("b1_worker.py")))
    with local_lock(root / "locks" / (name + ".lock"), "Run already active"):
        state = run / "checkpoint.json"
        inputs = ("public/train.csv", "public/test.csv", "private/answers.csv")
        if not run.exists():
            run.mkdir(parents=True)
            fixture(run)
            write_json(state, dict(status="prepared", config=config,
                                   inputs={n: checksum(run / n) for n in inputs}))
        saved = json.loads(state.read_text(encoding="utf8"))
        if saved["config"] != config or saved["inputs"] != {n: checksum(run / n) for n in inputs}:
            raise ValueError("Inputs or configuration changed")
        if saved["status"] == "completed":
            if checksum(run / "submission.csv") != saved["submission"] or grade(run) != saved["accuracy"]:
                raise ValueError("Result changed")
            return saved
        if saved["status"] != "prepared":
            raise RuntimeError("Reconcile interrupted worker before starting a new run")
        if prepare_only:
            return saved
        write_json(state, {**saved, "status": "running"})
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH") if k in os.environ}
        env.update(OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", MKL_NUM_THREADS="1", CUDA_VISIBLE_DEVICES="")
        start = monotonic()
        subprocess.run([sys.executable, "-I", HERE.with_name("b1_worker.py")],
                       cwd=run / "public", env=env, timeout=LIMITS["worker_seconds"], check=True)
        result = dict(saved, status="completed", worker_seconds=round(monotonic() - start, 4),
                      submission=checksum(run / "submission.csv"), accuracy=grade(run),
                      usage=usage(ROUTE, [], LIMITS))
        write_json(state, result)
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name")
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    args.root = outside(args.root)
    args.root.mkdir(parents=True, exist_ok=True)
    os.chdir(args.root)
    print(json.dumps(run_fixture(args.root, args.name, args.prepare_only), indent=2))
