"""Interactive remote capability checks and resource ceilings for SSH setup."""
from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import PurePosixPath

from .home import Home
from .models import Resources
from .remote_transport import absolute_posix
from .storage import Blocked, ident


def _answer(message: str, default: str = "") -> str:
    value = input(message + (f" [{default}]" if default else "") + ": ").strip()
    return value or default


def _positive(label: str, default: int, max_value: int) -> int:
    raw = _answer(label, str(default))
    try:
        value = int(raw)
    except ValueError:
        raise Blocked(label + " must be an integer") from None
    if not 1 <= value <= max_value:
        raise Blocked(label + f" must be between 1 and {max_value}")
    return value


def _confirm(question: str) -> bool:
    return input(question + " [y/N]: ").strip().lower() in {"y", "yes"}


def _read_remote(home: Home, alias: str, argv: list[str], *, label: str) -> str:
    reply = home.ssh_sessions.request(alias, argv, timeout=30)
    if reply.code:
        error = (reply.stderr or reply.stdout).strip()[-500:]
        raise Blocked(label + " failed (exit " + str(reply.code) + "): " +
                      (error or "No diagnostic text returned"))
    return reply.stdout.strip()


def _slurm_partitions(home: Home, alias: str) -> list[str]:
    """Discover SLURM without assuming login-shell modules are inherited.

    Ordinary clusters need no extra configuration. If the noninteractive
    command fails, accept an operator-verified *directory*, confirm essential
    executables there, persist it, then rerun the exact inventory query.
    """
    argv = ["sinfo", "-h", "-o", "%P"]
    reply = home.ssh_sessions.request(alias, argv, timeout=30)
    if reply.code:
        diagnostic = (reply.stderr or reply.stdout).strip()[-500:]
        print("SLURM was not available in this non-interactive SSH session "
              "(exit " + str(reply.code) + ").")
        if diagnostic:
            print("Remote diagnostic: " + diagnostic)
        print("Some clusters load SLURM with a login module that is absent "
              "in non-interactive SSH.")
        directory = _answer(
            "Remote SLURM bin directory (absolute path; Enter to stop)")
        if not directory:
            raise Blocked("SLURM discovery stopped. No Remote installation submitted.")
        # The SSHProfile validates this path as a single POSIX directory.
        candidate = replace(home.ssh_sessions.profile(alias), slurm_bin=directory)
        # Verify command availability on the authenticated remote host using
        # literal argv. Do not load user startup files, run arbitrary shell
        # snippets, or install software on the login node.
        for program in ("sinfo", "sbatch", "squeue", "sacct"):
            executable = str(PurePosixPath(candidate.slurm_bin) / program)
            check = home.ssh_sessions.request(
                alias, ["test", "-x", executable], timeout=20)
            if check.code:
                raise Blocked("SLURM directory is missing executable " + executable +
                              "; no path settings were changed")
        home.ssh_sessions.set_slurm_bin(alias, candidate.slurm_bin)
        reply = home.ssh_sessions.request(alias, argv, timeout=30)
        if not reply.code:
            print("PASS  SLURM available without an interactive login shell.")
    if reply.code:
        error = (reply.stderr or reply.stdout).strip()[-500:]
        raise Blocked("SLURM partition inventory failed (exit " + str(reply.code)
                      + "): " + (error or "No remote diagnostic available"))
    return sorted(set(p.rstrip("*") for p in reply.stdout.splitlines()
                      if p.strip()))


def _execution_backend(home: Home, alias: str) -> str:
    """Detect deterministically, never bypass an available site scheduler."""
    slurm = home.ssh_sessions.request(alias, ["sinfo", "-h", "-o", "%P"], timeout=30)
    if not slurm.code:
        return "slurm"
    tmux = home.ssh_sessions.request(alias, ["tmux", "-V"], timeout=20)
    if tmux.code:
        return "slurm"  # Preserve the established SLURM module-path recovery.
    print("SLURM unavailable; tmux available on this Linux server.")
    answer = _answer("Execution backend (tmux or slurm)", "tmux").lower()
    if answer not in {"tmux", "slurm"}:
        raise Blocked("Choose tmux or slurm explicitly")
    return answer


def _bootstrap_python(home: Home, alias: str, requested: str | None) -> str:
    """Check installed interpreters without creating environments or downloading packages."""
    candidates = [requested] if requested else ["python3", "python3.12", "python3.11", "python3.13", "python3.14"]
    probe = (
        "import importlib.util, json, sys; "
        "print(json.dumps([sys.executable, list(sys.version_info[:3]), "
        "all(importlib.util.find_spec(name) is not None for name in ('venv', 'ensurepip'))]))"
    )
    for command in candidates:
        reply = home.ssh_sessions.request(alias, [command, "-I", "-c", probe], timeout=15)
        if reply.code:
            continue
        try:
            path, version, has_venv = json.loads(reply.stdout)
            if (not isinstance(version, list) or len(version) != 3
                    or any(type(part) is not int for part in version)
                    or not (3, 11) <= tuple(version[:2]) < (3, 15) or has_venv is not True):
                continue
            interpreter = absolute_posix(path)
        except (TypeError, ValueError):
            continue
        print(f"PASS  Remote Python {'.'.join(map(str, version))}: {interpreter}")
        return requested or interpreter
    raise Blocked("Remote bootstrap requires Python 3.11–3.14 with venv and ensurepip. "
                  "Make one available and rerun 'amazonia ssh --python /absolute/path/to/python'.")


def _tmux_contract(home: Home, alias: str, remote_root: str, python: str) -> dict:
    """Operator approves direct host ceilings; tmux is not a resource scheduler."""
    code = (
        "import json,os,subprocess,shutil;"
        "cpus=len(os.sched_getaffinity(0));"
        "mem=int(next(x.split()[1] for x in open('/proc/meminfo') "
        "if x.startswith('MemTotal:')))//1024;"
        "gpu=[];"
        "r=subprocess.run(['nvidia-smi','--query-gpu=uuid',"
        "'--format=csv,noheader,nounits'],text=True,capture_output=True,timeout=10) "
        "if shutil.which('nvidia-smi') else None;"
        "gpu=[x.strip() for x in r.stdout.splitlines()] if r is not None "
        "and r.returncode==0 else [];"
        "print(json.dumps(dict(cpus=cpus,memory_mb=mem,gpu_devices=gpu)))"
    )
    reply = home.ssh_sessions.request(alias, [python, "-c", code], timeout=30)
    if reply.code:
        raise Blocked("Direct host requires accessible Python 3 and resource inventory")
    try:
        inventory = json.loads(reply.stdout)
        ncpu, nmem = int(inventory["cpus"]), int(inventory["memory_mb"])
        devices = inventory["gpu_devices"]
        if (ncpu < 1 or nmem < 2048 or not isinstance(devices, list)
                or any(not re.fullmatch(r"GPU-[A-Za-z0-9-]+", x)
                       for x in devices)):
            raise ValueError("Unusable resource inventory")
    except (KeyError, TypeError, ValueError) as exc:
        raise Blocked("Invalid direct host resource inventory") from exc
    project_root = absolute_posix(_answer(
        "Existing research project directory (separate from AMAZONIA installation)"))
    if (project_root == remote_root
            or PurePosixPath(project_root) in PurePosixPath(remote_root).parents
            or PurePosixPath(remote_root) in PurePosixPath(project_root).parents):
        raise Blocked("Remote installation and scientific project directories must be separate")
    _read_remote(home, alias, ["test", "-d", project_root], label="Project directory")
    print("Direct execution is allowed only on a server where the owner permits it.")
    print("Detected capacity: " + str(ncpu) + " CPUs, "
          + str(nmem) + " MB RAM, " + str(len(devices)) + " GPUs.")
    cpus = _positive("Maximum CPUs for AMAZONIA", min(ncpu, 4), ncpu)
    memory = _positive("Maximum memory for AMAZONIA (MB)", min(nmem, 8192), nmem)
    gpu_raw = _answer("Maximum GPUs for AMAZONIA", "0")
    try:
        gpu_count = int(gpu_raw)
    except ValueError:
        raise Blocked("GPU limit must be an integer") from None
    if not 0 <= gpu_count <= len(devices):
        raise Blocked("GPU limit exceeds observed devices")
    parallel = _positive("Maximum concurrent scientific steps", 5, 5)
    from .tmux_jobs import scope_command
    probe = home.ssh_sessions.request(alias, scope_command(python, 1, 128), timeout=20)
    enforcement = ("systemd" if not probe.code and probe.stdout.strip() == "AMAZONIA_CGROUP_LIMITS_VERIFIED"
                   else "advisory")
    if enforcement == "systemd":
        print("Verified systemd cgroup CPU and memory enforcement for each job.")
    else:
        print("Host cgroup enforcement is unavailable. CPU and memory limits apply to admission only. "
              "Approve advisory mode only if the server owner permits it.")
    print("tmux execution has no mandatory walltime. CPU/GPU-minute budgets "
          "remain bounded planning and reasoning allowances.")
    resources = Resources("direct", 1, min(memory, 2048), 30)
    policy = {
        "execution_backend": "tmux",
        "direct_execution_authorized": True,
        "unlimited_walltime": True,
        "resource_enforcement": enforcement,
        "max_active_steps": parallel,
        "gpu_devices": devices[:gpu_count],
        "partitions": {"direct": {"cpus": cpus, "memory_mb": memory,
                                  "gpus": gpu_count, "minutes": 100000,
                                  "accounts": [""], "qos": [""]}}
    }
    return {"project_root": project_root, "remote_root": remote_root,
            "resources": resources, "policy": policy}


def _installation_contract(home: Home, alias: str, remote_root: str,
                           backend: str, python: str) -> dict:
    if backend == "tmux":
        return _tmux_contract(home, alias, remote_root, python)
    if backend != "slurm":
        raise Blocked("Unsupported execution backend")
    partitions = _slurm_partitions(home, alias)
    if not partitions:
        raise Blocked("No SLURM partitions were reported; cannot install a compute-node Remote")
    print("Available SLURM partitions: " + ", ".join(partitions[:25]))
    partition = ident(_answer("Partition for Remote installation", partitions[0]))
    if partition not in partitions:
        raise Blocked("Choose a partition confirmed by the remote scheduler")
    account = _answer("SLURM account (Enter for site default)")
    qos = _answer("SLURM QoS (Enter for site default)")
    if account:
        ident(account)
    if qos:
        ident(qos)
    project_root = absolute_posix(_answer(
        "Existing HPC research project directory (separate from AMAZONIA installation)"))
    if (project_root == remote_root or PurePosixPath(project_root) in PurePosixPath(remote_root).parents
            or PurePosixPath(remote_root) in PurePosixPath(project_root).parents):
        raise Blocked("Remote installation and scientific project directories must be separate")
    _read_remote(home, alias, ["test", "-d", project_root], label="Project directory")

    print("Enter the site-approved limits for AMAZONIA jobs on this partition.")
    print("Do not enter limits higher than your institution authorizes.")
    maximum_cpus = _positive("Maximum CPUs per job", 4, 1024)
    maximum_memory = _positive("Maximum memory per job (MB)", 8192, 16_000_000)
    maximum_minutes = _positive("Maximum walltime per job (minutes)", 120, 100_000)
    maximum_gpus = _answer("Maximum GPUs per job", "0")
    try:
        gpus = int(maximum_gpus)
    except ValueError:
        raise Blocked("GPU limit must be an integer") from None
    if not 0 <= gpus <= 256:
        raise Blocked("GPU ceiling must be between 0 and 256")
    # Reserve a small CPU-only allocation for the Remote installation.
    resources = Resources(partition, 1, min(maximum_memory, 2048),
                          min(maximum_minutes, 30), account=account, qos=qos)
    policy = {"partitions": {partition: {
        "cpus": maximum_cpus, "memory_mb": maximum_memory,
        "minutes": maximum_minutes, "gpus": gpus,
        "accounts": [account], "qos": [qos]}}}
    return {"project_root": project_root, "remote_root": remote_root,
            "resources": resources, "policy": policy}
