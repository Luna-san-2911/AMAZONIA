"""Compare CLI process start and Python allocation peaks with the same interpreter."""
import argparse
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter


def measure(root, repeats):
    source = root.resolve(strict=True) / "src"
    if not (source / "amazonia" / "cli.py").is_file():
        raise ValueError("Expected an AMAZONIA checkout")
    env = {**os.environ, "PYTHONPATH": str(source), "PYTHONDONTWRITEBYTECODE": "1"}
    elapsed = []
    for _ in range(repeats):
        started = perf_counter()
        subprocess.run([sys.executable, "-m", "amazonia.cli", "--help"], check=True, timeout=30,
                       env=env, cwd=root, stdout=subprocess.DEVNULL)
        elapsed.append((perf_counter() - started) * 1000)
    # Measure allocations separately so tracing overhead cannot distort the timing.
    probe = """import contextlib, io, tracemalloc, sys
tracemalloc.start()
from amazonia.cli import main
sys.argv = ['amazonia', '--help']
try:
    with contextlib.redirect_stdout(io.StringIO()):
        main()
except SystemExit as exc:
    if exc.code:
        raise
print(tracemalloc.get_traced_memory()[1])
"""
    peak = int(subprocess.check_output([sys.executable, "-c", probe], env=env, cwd=root, timeout=30))
    return {"repeats": repeats, "median_ms": round(median(elapsed), 2), "python_peak_bytes": peak}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--repeats", type=int, choices=range(1, 26), default=5)
    args = parser.parse_args()
    print(json.dumps(measure(args.root, args.repeats)))
