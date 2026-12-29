"""What a coding worker can run, and whether the Docker engine answers.

The note rides on each run's user message, never on the worker instructions or tool
specs: those are part of the Egin binding, so existing checkpoints stay resumable.
"""
from __future__ import annotations

import shutil
import subprocess

from .effects import refusal
from .process import clean_environment
from .remote_config import is_remote
from .storage import Blocked

PROBE_SECONDS = 3


def engine_state() -> str:
    """One `docker version` with a short timeout: no image pull, no container."""
    reason = _engine_problem()
    return "engine unreachable: " + reason if reason else "engine reachable"


def _engine_problem():
    docker = shutil.which("docker")
    if not docker:
        return "Docker not found on PATH"
    try:
        probe = subprocess.run([docker, "version", "--format", "{{.Server.Os}}"], env=clean_environment(),
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=PROBE_SECONDS)
    except subprocess.TimeoutExpired:
        return f"no answer in {PROBE_SECONDS} s"
    except (OSError, subprocess.SubprocessError):
        return "cannot start docker"
    if probe.returncode:
        error = " ".join(probe.stderr.strip().splitlines()[:1])
        if any(mark in error.lower() for mark in ("failed to connect", "cannot connect", "error during connect")):
            return "cannot connect (is Docker running?)"
        return "".join(c for c in error if c.isprintable())[:60] or f"docker exit code {probe.returncode}"
    if probe.stdout.strip() != "linux":
        return "not a Linux engine"
    return None


def refuse_exploration(resume):
    """Exploration was approved but no verified sandbox answers: stop before any work."""
    state = engine_state()
    error = Blocked(f"Exploratory commands need the verified local Docker sandbox ({state}). Start Docker "
                    "or run amazonia setup sandbox, or propose the task without exploration_seconds")
    # A resume keeps its unresolved state; only a fresh run is a clean no-effect failure.
    raise error if resume else refusal(error)


def sandbox_note(store, budget, write) -> str:
    """Appended to the run's objective; it overrides the general advice to experiment."""
    if budget.exploration:  # its endpoint was verified by exploration_endpoint before this run
        where = "cluster sandbox wrapper configured" if is_remote(store) else "Docker engine reachable"
        return f"\n\nSandbox for this run: {where}. run_experiment is available."
    note = "\n\nSandbox for this run: you have no run_experiment tool. "
    if not budget.tests:
        note += "You cannot run code or tests."
    elif write and budget.repairs:
        note += ("You cannot run commands of your own choosing; check_approved_tests runs only the "
                 "approved tests.")
    else:
        note += "You cannot run commands yourself; the approved tests run after your reply."
    return (note + " Do not experiment, even if asked or told to elsewhere, and do not write helper "
            "scripts or marker files to try: reason from the code, then reply saying what remains unverified.")
