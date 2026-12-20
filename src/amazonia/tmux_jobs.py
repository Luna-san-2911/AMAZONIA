"""Small, stdlib-only detached execution helper (also usable before installation).

tmux keeps the supervisor alive across SSH disconnection. The private journal,
not the terminal's existence, is the authority for exit status. No scheduling,
walltime enforcement, root privileges or interaction with unrelated sessions.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def _id(name):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", name):
        raise ValueError("Invalid execution name")
    return str(int(hashlib.sha256(name.encode()).hexdigest()[:32], 16))


def _directory(root, jid):
    if not re.fullmatch(r"[0-9]{1,39}", jid):
        raise ValueError("Invalid direct execution ID")
    return Path(root).resolve() / "tmux_jobs" / jid


def _socket(root):
    return "amazonia-" + hashlib.sha256(str(Path(root).resolve()).encode()).hexdigest()[:24]


def _session(name):
    # tmux session names cannot contain periods or colons.
    return "az-" + _id(name)


def _tmux(root, *argv):
    return subprocess.run(["tmux", "-L", _socket(root), "-f", "/dev/null", *argv],
                          text=True, capture_output=True, timeout=20, check=False)


def _read(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _write(path, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        json.dump(value, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _record(root, jid):
    row = _read(_directory(root, jid) / "intent.json")
    if isinstance(row, dict) and row.get("job_id") == jid and isinstance(row.get("name"), str):
        try:
            if _id(row["name"]) == jid:
                return row
        except ValueError:
            pass
    return None


def inventory():
    if sys.platform != "linux" or not shutil.which("tmux"):
        raise RuntimeError("Direct execution requires Linux and tmux")
    cpus = len(os.sched_getaffinity(0))
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        if key in {"MemTotal", "MemAvailable"}:
            mem[key] = int(rest.split()[0]) // 1024
    gpus = []
    if shutil.which("nvidia-smi"):
        try:
            result = subprocess.run(["nvidia-smi", "--query-gpu=uuid",
                                     "--format=csv,noheader,nounits"],
                                    text=True, capture_output=True, timeout=10)
            if not result.returncode:
                gpus = [v.strip() for v in result.stdout.splitlines()
                        if re.fullmatch(r"GPU-[A-Za-z0-9-]+", v.strip())]
        except (OSError, subprocess.TimeoutExpired):
            pass
    return {"cpus": cpus, "memory_mb": mem["MemTotal"],
            "available_memory_mb": mem["MemAvailable"], "gpu_devices": gpus}


@contextlib.contextmanager
def admission_lock(root):
    import fcntl
    parent = Path(root).resolve() / "tmux_jobs"
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Kernel releases the lock even when a submitting process dies.
    with (parent / ".admission.lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        yield


def status(root, jid):
    row = _record(root, jid)
    unknown = {"job_id": jid, "state": "UNKNOWN", "exit_code": "",
               "success": False, "source": "tmux_journal"}
    if not row:
        return unknown
    receipt = _read(_directory(root, jid) / "exit.json")
    if (isinstance(receipt, dict) and receipt.get("job_id") == jid
            and receipt.get("name") == row["name"] and type(receipt.get("code")) is int
            and type(receipt.get("cancelled")) is bool):
        code = receipt["code"]
        state = ("CANCELLED" if receipt["cancelled"] else
                 "COMPLETED" if code == 0 else "FAILED")
        return {**unknown, "state": state,
                "exit_code": f"{code}:0" if code >= 0 else f"0:{-code}",
                "success": state == "COMPLETED"}
    try:
        if _tmux(root, "has-session", "-t", "=" + _session(row["name"])).returncode == 0:
            return {**unknown, "state": "RUNNING"}
    except (OSError, subprocess.TimeoutExpired):
        pass
    return unknown


def active_records(root):
    parent = Path(root).resolve() / "tmux_jobs"
    for path in parent.iterdir() if parent.exists() else ():
        if not re.fullmatch(r"[0-9]{1,39}", path.name):
            continue
        row = _record(root, path.name)
        if not row:
            raise RuntimeError("Incomplete tmux intent; reconcile before launching")
        if status(root, path.name)["state"] not in {"COMPLETED", "FAILED", "CANCELLED"}:
            yield row


# The verifier runs inside the new scope before it executes the job. A site can
# expose systemd-run while withholding the CPU or memory controller.
SCOPE_CHECK = r"""
import os, sys
from pathlib import Path

cpus, memory = map(int, sys.argv[1:3])
try:
    relative = next(line[3:] for line in Path('/proc/self/cgroup').read_text().splitlines()
                    if line.startswith('0::/'))
    root = Path('/sys/fs/cgroup') / relative.lstrip('/')
    quota, period = (root / 'cpu.max').read_text().split()
    if (not root.name.endswith('.scope') or int(quota) <= 0 or int(period) <= 0
            or int(quota) > cpus * int(period)
            or not 0 < int((root / 'memory.max').read_text()) <= memory
            or int((root / 'memory.swap.max').read_text()) != 0):
        raise ValueError('Incomplete cgroup limits')
except (OSError, StopIteration, ValueError):
    raise SystemExit('Cannot verify CPU, memory and swap limits in the systemd scope')
if len(sys.argv) == 3:
    print('AMAZONIA_CGROUP_LIMITS_VERIFIED')
else:
    os.execvp(sys.argv[3], sys.argv[3:])
"""


def scope_command(python, cpus, memory_mb, command=()):
    memory = memory_mb * 1024**2
    return ["systemd-run", "--user", "--scope", "--quiet", "--collect",
            f"--property=CPUQuota={cpus * 100}%", f"--property=MemoryMax={memory}",
            "--property=MemorySwapMax=0", python, "-I", "-c", SCOPE_CHECK,
            str(cpus), str(memory), *command]


# This file is staged separately so the bootstrap can launch before the wheel
# exists. The worker writes its receipt even if the calling SSH session is gone.
WORKER = r"""
import json, os, signal, subprocess, sys, tempfile
from pathlib import Path

directory = Path(sys.argv[1])
row = json.loads((directory / "intent.json").read_text())
cancelled = False
child = None

def write(name, value):
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as stream:
        tmp = stream.name
        json.dump(value, stream)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, directory / name)
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)

def interrupt(signum, frame):
    global cancelled
    cancelled = True
    if child is not None and child.poll() is None:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
    signal.signal(sig, interrupt)
env = dict(os.environ)
for key in list(env):
    if key.startswith("SLURM_"):
        del env[key]
env.update(AMAZONIA_EXECUTION_ROOT=str(directory.parent.parent),
           AMAZONIA_EXECUTION_BACKEND="tmux",
           AMAZONIA_EXECUTION_ID=row["job_id"], AMAZONIA_EXECUTION_NAME=row["name"],
           AMAZONIA_CPUS=str(row["resources"]["cpus"]),
           AMAZONIA_MEMORY_MB=str(row["resources"]["memory_mb"]),
           CUDA_VISIBLE_DEVICES=",".join(row["gpu_devices"]))
code = 1
try:
    with open(row["log"], "xb") as log:
        if not cancelled:
            argv = row.get("scoped_command") or ["bash", str(directory / "command.sh")]
            child = subprocess.Popen(argv,
                cwd=row["cwd"], env=env, stdin=subprocess.DEVNULL, stdout=log,
                stderr=subprocess.STDOUT, start_new_session=True)
            write("running.json", {"pgid": child.pid, "supervisor": os.getpid(),
                  "boot_id": Path("/proc/sys/kernel/random/boot_id").read_text().strip()})
            while True:
                if cancelled:
                    try:
                        os.killpg(child.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        code = child.wait(timeout=15)
                    except subprocess.TimeoutExpired:
                        os.killpg(child.pid, signal.SIGKILL)
                        code = child.wait()
                    break
                try:
                    code = child.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    continue
            # The command must not daemonize or leave detached background work.
            # If its original process group still exists, do not certify success.
            try:
                os.killpg(child.pid, 0)
            except ProcessLookupError:
                pass
            else:
                if not cancelled:
                    raise RuntimeError("Command left a live process group")
                raise RuntimeError("Cancellation left a live process group")
except BaseException:
    # If process termination is not confirmed, leave the result unresolved.
    if child is not None:
        raise
    code = 1
write("exit.json", {"job_id": row["job_id"], "name": row["name"],
                    "code": code, "cancelled": cancelled})
"""


def submit(root, name, resources, cwd, script, log, gpu_devices, *, enforcement="advisory"):
    if enforcement not in {"advisory", "systemd"}:
        raise ValueError("Unknown tmux resource enforcement mode")
    jid = _id(name)
    directory = _directory(root, jid)
    directory.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Never overwrite an old intent, even if its session is gone.
    directory.mkdir(mode=0o700)
    row = {"job_id": jid, "name": name, "started_at": time.time(),
           "resources": resources, "cwd": str(cwd), "log": str(log),
           "gpu_devices": gpu_devices, "resource_enforcement": enforcement}
    if enforcement == "systemd":
        row["scoped_command"] = scope_command(sys.executable, resources["cpus"], resources["memory_mb"],
                                              ["bash", str(directory / "command.sh")])
    _write(directory / "intent.json", row)
    (directory / "command.sh").write_text(script, encoding="utf-8")
    (directory / "worker.py").write_text(WORKER, encoding="utf-8")
    command = shlex.join([sys.executable, str(directory / "worker.py"), str(directory)])
    result = _tmux(root, "new-session", "-d", "-s", _session(name), "-c",
                   str(cwd), "exec " + command)
    if result.returncode:
        raise RuntimeError("tmux submission unconfirmed; reconcile " + name)
    return jid


def verify_identity(root):
    jid = os.environ.get("AMAZONIA_EXECUTION_ID", "")
    name = os.environ.get("AMAZONIA_EXECUTION_NAME", "")
    if os.environ.get("AMAZONIA_EXECUTION_BACKEND") != "tmux" or not jid:
        raise RuntimeError("Verified direct execution required")
    row = _record(root, jid)
    if not row or name != row["name"]:
        raise RuntimeError("Unregistered direct execution")
    # The child can begin before its supervisor writes the running receipt.
    for _ in range(50):
        running = _read(_directory(root, jid) / "running.json")
        if running:
            break
        time.sleep(0.1)
    if (not running or running.get("pgid") != os.getpgrp()
            or running.get("boot_id") != Path("/proc/sys/kernel/random/boot_id").read_text().strip()):
        raise RuntimeError("Direct execution process identity mismatch")
    return jid, name


def cancel(root, jid):
    row = _record(root, jid)
    if not row:
        raise RuntimeError("Unregistered direct execution")
    if status(root, jid)["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
        return
    # Address only the exact managed session. The foreground supervisor
    # handles Ctrl-C and forwards termination to its own child process group.
    result = _tmux(root, "send-keys", "-t", "=" + _session(row["name"]) + ":0.0", "C-c")
    if result.returncode:
        raise RuntimeError("Cancellation not confirmed; reconcile execution")


def main():
    action = sys.argv[1]
    if action == "inventory":
        print(json.dumps(inventory()))
    elif action == "status":
        print(json.dumps(status(sys.argv[2], sys.argv[3])))
    elif action == "bootstrap":
        root, name, raw_resources, cwd = sys.argv[2:]
        resources = json.loads(raw_resources)
        enforcement = resources.pop("resource_enforcement", "advisory")
        with admission_lock(root):
            if list(active_records(root)):
                raise RuntimeError("Existing direct execution; reconcile before bootstrap")
            jid = _id(name)
            log = _directory(root, jid) / "bootstrap.log"
            print(submit(root, name, resources, cwd, sys.stdin.read(), log, [],
                         enforcement=enforcement))
    else:
        raise ValueError("Unknown direct execution operation")


if __name__ == "__main__":
    main()
