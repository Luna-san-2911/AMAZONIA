"""Run an explicitly approved local R script with an immutable script receipt.

This is a deterministic Home-side execution capability, not a new agent or an
unrestricted shell tool. Script execution uses the operator's OS permissions:
it is NOT a sandbox. The terminal must display and approve the exact path,
hash, argv, working directory and time limit before dispatch.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from uuid import uuid4

from .process import run
from .storage import Blocked, Store, atomic_bytes, checksum

MAX_SCRIPT_BYTES = 25_000_000
MAX_ARGS = 32
MAX_ARG_CHARS = 1000


def _absolute_file(raw: str, *, kind: str) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ValueError(f"Specify an absolute {kind} path")
    candidate = Path(raw.strip().strip('"')).expanduser()
    if not candidate.is_absolute():
        raise Blocked(f"Use an absolute {kind} path on this Home computer")
    if candidate.is_symlink():
        raise Blocked(f"Refuse symlinked {kind}; select a real local file")
    path = candidate.resolve(strict=True)
    if not path.is_file():
        raise Blocked(f"{kind} path is not a regular file")
    return path


def _rscript_executable(explicit: str = "") -> Path:
    if explicit:
        path = _absolute_file(explicit, kind="Rscript executable")
    else:
        found = shutil.which("Rscript")
        path = Path(found).resolve(strict=True) if found else None
        if path is None and os.name == "nt":
            # R's Windows installer does not always put Rscript.exe on PATH.
            candidates = []
            for environment in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
                base = os.environ.get(environment)
                if not base:
                    continue
                directory = (Path(base) / "R" if environment != "LOCALAPPDATA"
                             else Path(base) / "Programs" / "R")
                if directory.is_dir():
                    candidates.extend(directory.glob("R-*/bin/Rscript.exe"))
                    candidates.extend(directory.glob("R-*/bin/x64/Rscript.exe"))
            choices = sorted((p.resolve() for p in candidates if p.is_file()), reverse=True)
            path = choices[0] if choices else None
    if not path or not path.is_file() or path.name.lower() not in {"rscript", "rscript.exe"}:
        raise Blocked("Rscript is not installed or discoverable. Install R, add Rscript to PATH, "
                      "or provide the absolute rscript_executable.")
    return path


def _outside_internal_state(path: Path, *, state_root: Path, vault_root: Path) -> None:
    for blocked_root in (state_root.resolve(), vault_root.resolve()):
        if path == blocked_root or blocked_root in path.parents:
            raise Blocked("Do not execute scientific scripts inside AMAZONIA's state or Obsidian vault")


def validate_r_script(parameters: dict, *, state_root: Path, vault_root: Path) -> dict:
    """Pin exact reviewed inputs at proposal time without executing anything."""
    if not isinstance(parameters, dict) or "script" not in parameters:
        raise ValueError("Local R execution requires an absolute script path")
    allowed = {"script", "args", "working_dir", "timeout", "rscript_executable", "script_sha256"}
    if set(parameters) - allowed:
        raise ValueError("Unexpected local R execution parameter")
    script = _absolute_file(parameters["script"], kind="R script")
    if script.suffix.lower() != ".r":
        raise Blocked("Only explicit .R scripts can run through this capability")
    if script.stat().st_size <= 0 or script.stat().st_size > MAX_SCRIPT_BYTES:
        raise Blocked("R script must be nonempty and no larger than 25 MB")
    _outside_internal_state(script, state_root=state_root, vault_root=vault_root)
    args = parameters.get("args", [])
    if (not isinstance(args, list) or len(args) > MAX_ARGS
            or any(not isinstance(x, str) or len(x) > MAX_ARG_CHARS
                   or any(ord(c) < 32 for c in x) for x in args)):
        raise ValueError("Specify at most 32 simple Rscript arguments")
    limit = parameters.get("timeout", 600)
    if type(limit) is not int or not 1 <= limit <= 3600:
        raise ValueError("Local R execution must have a 1-3600 second time limit")
    raw_cwd = parameters.get("working_dir") or str(script.parent)
    cwd = Path(raw_cwd).expanduser()
    if not cwd.is_absolute():
        raise Blocked("R working directory must be absolute")
    cwd = cwd.resolve(strict=True)
    if not cwd.is_dir():
        raise Blocked("R working directory does not exist")
    _outside_internal_state(cwd, state_root=state_root, vault_root=vault_root)
    program = _rscript_executable(parameters.get("rscript_executable", ""))
    expected = checksum(script)
    if "script_sha256" in parameters and parameters["script_sha256"] != expected:
        raise Blocked("R script has changed since the previously reviewed proposal")
    return {"script": str(script), "script_sha256": expected,
            "working_dir": str(cwd), "rscript_executable": str(program),
            "args": args, "timeout": limit}


def run_local_r(store: Store, request: dict, *, vault_root: Path) -> dict:
    """Execute exactly the approved Rscript argv; fail closed if bytes changed."""
    expected = request["script_sha256"]
    verified = validate_r_script(request, state_root=store.root, vault_root=vault_root)
    if verified != request or verified["script_sha256"] != expected:
        raise Blocked("Approved Rscript inputs changed; review and authorize a new execution")

    # Most R workflows inherit PATH and R_LIBS, but cloud/model, cluster and
    # other account secrets must not be passed implicitly to script processes.
    unsafe = ("TOKEN", "PASSWORD", "SECRET", "API_KEY", "CREDENTIAL",
              "AWS_", "AZURE_", "GOOGLE_", "GITHUB_", "GH_TOKEN",
              "SSH_AUTH_SOCK", "SSH_AGENT_PID", "ENTIRE_", "OPENAI_",
              "ANTHROPIC_", "OLLAMA_API_KEY")
    env = {k: v for k, v in os.environ.items()
           if not any(marker in k.upper() for marker in unsafe)}
    argv = [verified["rscript_executable"], verified["script"], *verified["args"]]
    started = time.monotonic()
    result = run(argv, cwd=Path(verified["working_dir"]), timeout=verified["timeout"],
                 limit=1_000_000, env=env)
    elapsed = time.monotonic() - started
    run_id = "r-" + uuid4().hex
    evidence = store.root / "local_runs" / run_id
    atomic_bytes(evidence / "stdout.txt", result.stdout.encode("utf-8"))
    atomic_bytes(evidence / "stderr.txt", result.stderr.encode("utf-8"))
    receipt = {"run_id": run_id, "script": verified["script"],
               "script_sha256": expected, "exit_code": result.code,
               "elapsed_seconds": round(elapsed, 3),
               "stdout_log": str(evidence / "stdout.txt"),
               "stderr_log": str(evidence / "stderr.txt"),
               "stdout_tail": result.stdout[-2500:],
               "stderr_tail": result.stderr[-1500:],
               "scientifically_validated": False}
    store.put("local_run_receipts", run_id, {
        **{k: v for k, v in receipt.items()
           if k not in {"stdout_tail", "stderr_tail"}},
        "status": "completed" if result.code == 0 else "failed"})
    from .telemetry import report_event
    report_event(store, "action_outcome", run_id,
                 status="completed" if result.code == 0 else "failed",
                 metrics={"exit_code": result.code, "elapsed_seconds": round(elapsed, 3)})
    if result.code:
        raise Blocked("Rscript returned exit code " + str(result.code) +
                      "; logs are saved locally under " + str(evidence) +
                      ". Output was not interpreted as scientific success.")
    return receipt
