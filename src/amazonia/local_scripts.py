"""Execute trusted local project scripts under a bounded Home session authority.

No natural-language keyword routing: Core chooses this capability by reasoning.
Authorization is granted once for a trusted workspace by starting an AMAZONIA
chat in that directory (or using --workspace). The runtime limits which
interpreter, script, directory, time and concurrency may use that authority.

This is NOT an operating-system sandbox. Scripts run as the current user.
Keep untrusted code out of trusted workspaces and prefer Pi's offline sandbox
for code editing/testing when appropriate.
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
SUPPORTED = {
    "rscript": {".r"},
    "python": {".py"},
    "python3": {".py"},
    "julia": {".jl"},
    "bash": {".sh"},
    "sh": {".sh"},
}


def _plain_file(raw: str, *, kind: str) -> Path:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        raise ValueError(f"Specify an absolute {kind} path")
    candidate = Path(raw.strip().strip('"')).expanduser()
    if not candidate.is_absolute():
        raise Blocked(f"Use an absolute {kind} path within the trusted workspace")
    if candidate.is_symlink():
        raise Blocked(f"Refuse symlinked {kind}")
    for parent in candidate.parents:
        if parent.is_symlink():
            raise Blocked(f"Refuse {kind} through symlinked directories")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_file():
        raise Blocked(f"{kind} must be an existing file")
    return resolved


def _inside(root: Path, target: Path) -> bool:
    return target == root or root in target.parents


def _ordinary_within(root: Path, target: Path) -> bool:
    """Reject symlink/junction components even if they resolve inside root."""
    root = root.resolve(strict=True)
    if not _inside(root, target):
        return False
    path = target
    while path != root:
        metadata = path.lstat()
        if path.is_symlink() or getattr(metadata, "st_file_attributes", 0) & 0x400:
            return False
        path = path.parent
    return not root.is_symlink()


def _interpreter(command: str) -> tuple[str, str]:
    if not isinstance(command, str) or not command.strip():
        raise ValueError("Choose an installed script interpreter")
    wanted = command.strip()
    base = Path(wanted).name.lower()
    if base.endswith(".exe"):
        base = base[:-4]
    if (base in {"python", "python3"} or
            (base.startswith("python3.") and
             all(part.isdigit() for part in base[8:].split(".") if part))):
        base = "python"
    if base not in SUPPORTED:
        raise Blocked("Supported script interpreters: Rscript, Python, Julia, bash or sh")
    if Path(wanted).is_absolute():
        path = Path(wanted).resolve(strict=True)
    else:
        resolved = shutil.which(wanted)
        if not resolved and base == "rscript" and os.name == "nt":
            candidates = []
            for environment in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
                parent = os.environ.get(environment)
                if not parent:
                    continue
                base_dir = Path(parent) / ("R" if environment != "LOCALAPPDATA" else "Programs/R")
                if base_dir.is_dir():
                    candidates.extend(base_dir.glob("R-*/bin/Rscript.exe"))
                    candidates.extend(base_dir.glob("R-*/bin/x64/Rscript.exe"))
            matches = sorted((x for x in candidates if x.is_file()), reverse=True)
            resolved = str(matches[0]) if matches else None
        if not resolved:
            raise Blocked("Script interpreter is not installed; install it or supply its absolute path")
        path = Path(resolved).resolve(strict=True)
    if not path.is_file():
        raise Blocked("Script interpreter is not an installed supported executable")
    return base, str(path)


def validate_local_script(parameters: dict, *, workspace: Path,
                          state_root: Path, vault_root: Path) -> dict:
    """Resolve and pin a specific script without executing it."""
    allowed = {"script", "interpreter", "args", "working_dir", "timeout",
               "workspace", "script_sha256", "interpreter_path"}
    if not isinstance(parameters, dict) or set(parameters) - allowed or not {
            "script", "interpreter"} <= set(parameters):
        raise ValueError("Local execution needs a script and its interpreter")
    root = Path(workspace).expanduser().resolve(strict=True)
    if not root.is_dir():
        raise Blocked("Trusted workspace must be a directory")
    for protected in (state_root.resolve(), vault_root.resolve()):
        if _inside(protected, root) or _inside(root, protected):
            raise Blocked("The trusted workspace cannot contain AMAZONIA state or the Obsidian vault")
    if "workspace" in parameters and parameters["workspace"] != str(root):
        raise Blocked("Local execution workspace changed since the authorization")

    script = _plain_file(parameters["script"], kind="script")
    if not _ordinary_within(root, script):
        raise Blocked("Script must be an ordinary file inside the trusted workspace")
    if not 0 < script.stat().st_size <= MAX_SCRIPT_BYTES:
        raise Blocked("Script must be nonempty and at most 25 MB")
    kind, executable = _interpreter(
        parameters.get("interpreter_path") or parameters["interpreter"])
    requested_name = Path(parameters["interpreter"]).name.lower().removesuffix(".exe")
    if requested_name in {"python3", "python"} or (
            requested_name.startswith("python3.") and
            all(part.isdigit() for part in requested_name[8:].split(".") if part)):
        requested_name = "python"
    if kind != requested_name:
        raise Blocked("Script interpreter selection changed")
    if script.suffix.lower() not in SUPPORTED[kind]:
        raise Blocked("Script type does not match its chosen interpreter")
    if "interpreter_path" in parameters and parameters["interpreter_path"] != executable:
        raise Blocked("Script interpreter changed since authorization")

    cwd = Path(parameters.get("working_dir") or script.parent).expanduser()
    if not cwd.is_absolute():
        raise Blocked("Working directory must be absolute")
    cwd = cwd.resolve(strict=True)
    if not cwd.is_dir() or not _ordinary_within(root, cwd):
        raise Blocked("Working directory must be inside the trusted workspace")
    args = parameters.get("args", [])
    if (not isinstance(args, list) or len(args) > MAX_ARGS
            or any(not isinstance(a, str) or len(a) > MAX_ARG_CHARS
                   or any(ord(c) < 32 for c in a) for a in args)):
        raise ValueError("Specify at most 32 bounded script arguments")
    duration = parameters.get("timeout", 300)
    if type(duration) is not int or not 1 <= duration <= 600:
        raise ValueError("A local script is limited to 1-600 seconds")
    expected_hash = checksum(script)
    if "script_sha256" in parameters and parameters["script_sha256"] != expected_hash:
        raise Blocked("Script was modified since it was selected")
    return {"script": str(script), "interpreter": kind,
            "interpreter_path": executable, "script_sha256": expected_hash,
            "workspace": str(root), "working_dir": str(cwd),
            "args": args, "timeout": duration}


class LocalWorkPermission:
    """Session-scoped permission: no per-task confirmations within its bounds.

    It is constructed only by the trusted local chat entrypoint. The LLM
    cannot request a larger root, extend the budget or create a permit.
    """
    def __init__(self, root: Path, *, max_actions: int = 12,
                 max_total_seconds: int = 1800):
        candidate = Path(root).expanduser()
        if candidate.is_symlink() or any(p.is_symlink() for p in candidate.parents):
            raise Blocked("Trusted workspace must not use symlinked directories")
        self.root = candidate.resolve(strict=True)
        if not self.root.is_dir():
            raise Blocked("Select an existing ordinary local workspace directory")
        self.remaining_actions = max_actions
        self.remaining_seconds = max_total_seconds
        self.expiry = time.monotonic() + 7200

    def covers(self, record: dict, store: Store) -> bool:
        if (time.monotonic() >= self.expiry or self.remaining_actions <= 0
                or self.remaining_seconds < 1):
            return False
        parameters = record.get("parameters", {})
        if record.get("action") == "run_local_script":
            return (parameters.get("workspace") == str(self.root)
                    and type(parameters.get("timeout")) is int
                    and parameters["timeout"] <= self.remaining_seconds)
        if record.get("action") == "code_task":
            # Pi is already restricted by reviewed worktrees, managed tools,
            # tests, and a separately verified optional sandbox wrapper.
            project = store.get("projects", parameters.get("project", ""), {})
            path = project.get("path")
            return (bool(path) and _inside(self.root, Path(path).resolve())
                    and not parameters.get("capture_entire", False)
                    and type(parameters.get("timeout", 600)) is int
                    and 1 <= parameters.get("timeout", 600) <= min(600, self.remaining_seconds))
        return False

    def reserve(self, record: dict, store: Store):
        if not self.covers(record, store):
            raise Blocked("Local session permission does not cover this action")
        self.remaining_actions -= 1
        self.remaining_seconds -= record["parameters"].get("timeout", 600)


def clean_local_environment() -> dict[str, str]:
    """Pass functional runtime paths without provider, Git or SSH credentials."""
    allowed = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "TEMP", "TMP",
               "TMPDIR", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA",
               "R_HOME", "R_LIBS", "R_LIBS_USER", "R_ENVIRON_USER",
               "LANG", "LC_ALL", "LC_CTYPE"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def run_local_script(store: Store, request: dict, *, vault_root: Path,
                     permission: LocalWorkPermission) -> dict:
    """Run exactly a scoped, fingerprinted proposal; store a bounded receipt."""
    if not isinstance(permission, LocalWorkPermission):
        raise Blocked("Local script execution requires an active trusted workspace")
    validated = validate_local_script(request, workspace=permission.root,
                                      state_root=store.root, vault_root=vault_root)
    if validated != request:
        raise Blocked("Local script inputs changed after the approved request")
    argv = [validated["interpreter_path"], validated["script"], *validated["args"]]
    started = time.monotonic()
    result = run(argv, cwd=Path(validated["working_dir"]),
                 timeout=validated["timeout"], limit=1_000_000,
                 env=clean_local_environment())
    run_id = "local-" + uuid4().hex
    path = store.root / "local_runs" / run_id
    atomic_bytes(path / "stdout.txt", result.stdout.encode("utf-8"))
    atomic_bytes(path / "stderr.txt", result.stderr.encode("utf-8"))
    duration = round(time.monotonic() - started, 3)
    receipt = {"run_id": run_id, "script": validated["script"],
               "script_sha256": validated["script_sha256"],
               "exit_code": result.code, "elapsed_seconds": duration,
               "stdout_log": str(path / "stdout.txt"), "stderr_log": str(path / "stderr.txt"),
               "stdout_tail": result.stdout[-2500:],
               "stderr_tail": result.stderr[-1500:],
               "scientifically_validated": False}
    store.put("local_run_receipts", run_id,
              {k: v for k, v in receipt.items()
               if k not in {"stdout_tail", "stderr_tail"}} |
              {"status": "completed" if result.code == 0 else "failed"})
    from .telemetry import report_event
    report_event(store, "action_outcome", run_id,
                 status="completed" if result.code == 0 else "failed",
                 metrics={"exit_code": result.code, "elapsed_seconds": duration})
    if result.code:
        raise Blocked("Local script failed (exit " + str(result.code) +
                      "); inspect saved logs at " + str(path) +
                      ". No automatic retry was attempted.")
    return receipt
