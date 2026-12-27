"""Bounded subprocesses without implicit shell evaluation."""
from __future__ import annotations
import os
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from .storage import Blocked, mark_effect


class ProcessTimeout(Blocked):
    """The timeout handler stopped and reaped the subprocess."""


@dataclass(frozen=True)
class Result:
    code: int
    stdout: str
    stderr: str


def run(argv: list[str], *, cwd: Path | None = None, data: str | None = None,
        timeout: int = 60, limit: int = 1_000_000, env: dict | None = None) -> Result:
    if not argv or not all(isinstance(v, str) and "\0" not in v for v in argv):
        raise ValueError("Expected non-empty argv")
    mark_effect()
    # Spool output rather than loading unbounded logs into memory.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE,
                                stdout=stdout, stderr=stderr,
                                start_new_session=os.name != "nt")
        try:
            proc.communicate(None if data is None else data.encode("utf-8"), timeout=timeout)
        except BaseException as exc:
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            else:
                proc.kill()
            proc.communicate()
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
            raise ProcessTimeout(f"Timed out: {Path(argv[0]).name}; reconcile any external effects")
        def read(file):
            file.seek(0)
            b = file.read(limit + 1)
            if len(b) > limit:
                raise Blocked("Command output exceeded limit; inspect evidence separately")
            return b.decode("utf-8", errors="replace")
        return Result(proc.returncode, read(stdout), read(stderr))


def checked(argv: list[str], **kwargs) -> str:
    r = run(argv, **kwargs)
    if r.code:
        raise Blocked(f"{Path(argv[0]).name} failed ({r.code}): {r.stderr[-1500:]}")
    return r.stdout


def clean_environment():
    # Do not forward arbitrary API, cloud, Git, proxy or SSH credentials to
    # generated code, subprocess helpers, Docker CLI or the test container.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
               "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
               "LANG", "LC_ALL", "DOCKER_HOST", "DOCKER_CONTEXT",
               "DOCKER_CONFIG", "XDG_RUNTIME_DIR"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}
