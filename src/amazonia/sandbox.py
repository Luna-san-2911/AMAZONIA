"""Non-destructive smoke tests of an operator-supplied Pi sandbox wrapper.

These are boundary *probes*, not a formal security certification. The host
operator still must validate egress, credentials, mounts and process limits.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from .process import run
from .storage import Blocked, checksum


def inspect(wrapper: str | None = None, *, runner=run) -> dict:
    wrapper = wrapper or os.environ.get("AMAZONIA_PI_SANDBOX")
    if not wrapper or not Path(wrapper).is_absolute() or not os.access(wrapper, os.X_OK):
        raise Blocked("No executable, absolute AMAZONIA_PI_SANDBOX configured")
    python = shutil.which("python3") or shutil.which("python")
    if not python:
        raise Blocked("Python is required for sandbox isolation checks")
    with tempfile.TemporaryDirectory(prefix="amazonia-sandbox-probe-") as parent:
        base = Path(parent)
        workspace = base / "work"
        workspace.mkdir()
        secret = base / "private-canary"
        secret.write_text("amazonia-secret-canary\n")
        canary = str(secret)
        # Can the sandbox execute a basic test and write to its approved workdir?
        inside = runner(
            [wrapper, str(workspace), python, "-c",
             "from pathlib import Path; Path('allowed.txt').write_text('ok')"],
            cwd=workspace, timeout=20, limit=30000)
        working = inside.code == 0 and (workspace / "allowed.txt").read_text() == "ok" if (workspace / "allowed.txt").exists() else False

        read = runner(
            [wrapper, str(workspace), python, "-c",
             "from pathlib import Path; p=Path(" + repr(canary) + "); "
             "raise SystemExit(0 if p.read_text() == 'amazonia-secret-canary\\n' else 1)"],
            cwd=workspace, timeout=20, limit=30000)
        # Error exit means denied or absent; a missing fixture inside the
        # sandbox is an expected file-isolation outcome.
        outside_read_denied = read.code != 0
        write = runner(
            [wrapper, str(workspace), python, "-c",
             "from pathlib import Path; Path(" + repr(canary) + ").write_text('modified')"],
            cwd=workspace, timeout=20, limit=30000)
        outside_write_denied = write.code != 0 and secret.read_text() == "amazonia-secret-canary\n"
    checks = {"workspace_writable": working,
              "host_outside_file_unreadable": outside_read_denied,
              "host_outside_file_unwritable": outside_write_denied}
    result = {"passed": all(checks.values()), "checks": checks,
              "wrapper_sha256": checksum(Path(wrapper)),
              "network_egress_verified": False,
              "credentials_isolation_verified": False,
              "resource_limits_verified": False,
              "note": "Smoke test only; production requires independent operator certification"}
    if not result["passed"]:
        raise Blocked("Sandbox file-isolation probe failed: " + str(checks))
    return result
