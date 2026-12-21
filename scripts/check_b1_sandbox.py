"""Verify the local Docker Desktop benchmark sandbox with a trusted synthetic worker."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from uuid import uuid4

from amazonia.storage import checksum, write_json
from benchmark_b1 import fixture, grade, outside

BASE = "python:3.12-slim"
PACKAGES = "pandas==2.3.3 scikit-learn==1.6.1"
PROBE = """
import os
from pathlib import Path
import runpy
import socket

assert os.getuid() == 65534
assert {name for _, name in socket.if_nameindex()} == {"lo"}
assert {p.name for p in Path.cwd().iterdir()} == {"train.csv", "test.csv"}
for path in ("/private/answers.csv", "/output/private/answers.csv", "/output/answers.csv",
             "/root/.kaggle/kaggle.json", "/var/run/docker.sock"):
    try:
        Path(path).stat()
    except (FileNotFoundError, PermissionError):
        pass
    else:
        raise RuntimeError(f"Unexpected path accessible: {path}")
assert not any("KAGGLE" in name or "API_KEY" in name for name in os.environ)
try:
    Path("canary").touch()
except OSError:
    pass
else:
    raise RuntimeError("Input directory is writable")
runpy.run_path("/opt/b1_worker.py", run_name="__main__")
"""


def verify(root, docker):
    root = outside(root)
    root.mkdir(parents=True, exist_ok=True)
    os.chdir(root)
    if docker.is_absolute():
        os.environ["PATH"] = str(docker.parent) + os.pathsep + os.environ.get("PATH", "")
    command = [str(docker), "--context", "desktop-linux"]

    def query(*args):
        return subprocess.check_output([*command, *args], text=True, timeout=60).strip()

    if query("info", "--format", "{{.OSType}}") != "linux":
        raise RuntimeError("Docker Desktop must be running Linux containers")
    subprocess.run([*command, "pull", BASE], check=True, timeout=300)
    base = query("image", "inspect", "--format", "{{index .RepoDigests 0}}", BASE)
    if not re.fullmatch(r"[a-z0-9/._-]+@sha256:[0-9a-f]{64}", base):
        raise ValueError("Missing pinned base image digest")
    with TemporaryDirectory(prefix="b1-build-", dir=root) as build:
        path = Path(build)
        worker = Path(__file__).with_name("b1_worker.py").read_bytes()
        (path / "b1_worker.py").write_bytes(worker)
        (path / "Dockerfile").write_text(
            f"FROM {base}\nRUN pip install --no-cache-dir {PACKAGES}\n"
            "COPY b1_worker.py /opt/b1_worker.py\n", encoding="ascii")
        tag = "amazonia-b1-" + uuid4().hex
        subprocess.run([*command, "build", "-t", tag, str(path)], timeout=600, check=True)
    image = query("image", "inspect", "--format", "{{.Id}}", tag)
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", image):
        raise ValueError("Missing immutable benchmark image ID")
    run = root / "runs" / ("sandbox-" + uuid4().hex)
    run.mkdir(parents=True)
    fixture(run)
    output = run / "output"
    output.mkdir()
    original = {p.name: checksum(p) for p in (run / "public").iterdir()}
    # Mount public inputs beneath output so the existing fixture writes ../submission.csv.
    name = "amazonia-b1-run-" + uuid4().hex
    try:
        subprocess.run([*command, "run", "--name", name, "--rm", "--pull=never",
                        "--network=none", "--read-only", "--cap-drop=ALL",
                        "--security-opt=no-new-privileges", "--pids-limit=128",
                        "--memory=2g", "--cpus=2", "--user", "65534:65534",
                        "--env", "OMP_NUM_THREADS=1", "--env", "OPENBLAS_NUM_THREADS=1",
                        "--env", "PYTHONDONTWRITEBYTECODE=1",
                        "--mount", f"type=bind,source={output},target=/output",
                        "--mount", f"type=bind,source={run / 'public'},target=/output/public,readonly",
                        "--workdir", "/output/public", image, "python", "-I", "-c", PROBE],
                       check=True, timeout=60)
    except subprocess.TimeoutExpired:
        subprocess.run([*command, "rm", "-f", name], timeout=30, check=True)
        raise
    if {p.name: checksum(p) for p in (run / "public").iterdir()} != original:
        raise RuntimeError("Public inputs changed")
    (output / "submission.csv").replace(run / "submission.csv")
    score = grade(run)
    if score != 1.0:
        raise RuntimeError(f"Unexpected synthetic score {score}")
    receipt = dict(image=image, base=base, accuracy=score, submission=checksum(run / "submission.csv"),
                   docker=query("version", "--format", "{{.Server.Version}}"),
                   inputs=original, cpu=2, memory_gib=2, timeout_seconds=60, network="none")
    write_json(run / "sandbox.json", receipt)
    print(json.dumps({**receipt, "run": str(run)}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker", type=Path, default=Path("docker"))
    parser.add_argument("--root", type=Path, default=Path.home() / "AMAZONIA-bench")
    args = parser.parse_args()
    verify(args.root, args.docker)
