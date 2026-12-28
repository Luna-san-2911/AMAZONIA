"""Home SSH transport, pinned Remote identity and compute-node bootstrap.

The model never receives direct SSH command execution; this client is invoked
only by the approved Home control plane with explicit host/resource contracts.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
import shlex
from dataclasses import dataclass, asdict
from pathlib import Path, PurePosixPath

from . import __version__, PROTOCOL
from .models import Resources
from .process import run
from .slurm import BASE_ENVIRONMENT, INHERIT_STEPS, job_id
from .storage import Blocked, canonical, ident, mark_effect


def absolute_posix(value: str) -> str:
    p = PurePosixPath(value)
    if not p.is_absolute() or ".." in p.parts or p == PurePosixPath("/") or any(ord(x) < 32 for x in value):
        raise ValueError("Expected a non-root absolute remote path")
    return str(p)


@dataclass(frozen=True)
class Host:
    id: str
    ssh_alias: str
    root: str
    revision: str
    headquarters_id: str = ""
    bootstrap_python: str = "python3"
    execution_backend: str = "slurm"

    def __post_init__(self):
        ident(self.id)
        if self.execution_backend not in {"slurm", "tmux"}:
            raise ValueError("Unknown approved execution backend")
        # Use preconfigured SSH aliases, not arbitrary options or host commands.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.ssh_alias):
            raise ValueError("Use an existing SSH config alias")
        absolute_posix(self.root)
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError("A full Git commit SHA is required")
        # "python3" stays allowed: Host records predate P5.1 and are not migrated, and
        # the bootstrap job sets a PATH fallback so the bare name still resolves.
        if self.bootstrap_python != "python3":
            absolute_posix(self.bootstrap_python)
        if self.headquarters_id:
            ident(self.headquarters_id)

    @property
    def state(self):
        return str(PurePosixPath(self.root) / "state")

    @property
    def python(self):
        return str(PurePosixPath(self.root) / "revisions" / self.revision / ".venv/bin/python")


def ssh(host: Host, argv: list[str], data: str | None = None, *, timeout=60, runner=run):
    # OpenSSH passes a shell command to the server. Quote every argument.
    return runner(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
                   "-o", "StrictHostKeyChecking=yes", host.ssh_alias, shlex.join(argv)],
                  data=data, timeout=timeout, limit=2_000_000)


class RemoteCheckFailed(Blocked):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


class Remote:
    def __init__(self, host: Host, runner=run, sessions=None):
        self.host = host
        self.runner = runner
        self.sessions = sessions

    def _ssh(self, argv, data=None, *, timeout=60):
        if self.sessions is not None and self.sessions.profile(self.host.ssh_alias):
            return self.sessions.request(self.host.ssh_alias, argv, data, timeout=timeout)
        return ssh(self.host, argv, data, timeout=timeout, runner=self.runner)

    def request(self, operation: str, **payload):
        mark_effect("remote")
        request = {"protocol": PROTOCOL, "operation": operation, "payload": payload}
        if len(canonical(request)) > 500_000:
            raise Blocked("Remote request exceeds size limit")
        r = self._ssh([self.host.python, "-m", "amazonia.cli", "_rpc",
                            "--state", self.host.state],
                canonical(request).decode())
        if r.code:
            raise RemoteCheckFailed("rpc_exit",
                                    f"Remote operation not confirmed ({r.code}); reconcile before retry: {r.stderr[-1000:]}")
        try:
            response = json.loads(r.stdout)
        except json.JSONDecodeError as exc:
            raise RemoteCheckFailed("invalid_response", "Invalid remote response") from exc
        if not isinstance(response, dict):
            raise RemoteCheckFailed("invalid_response", "Invalid remote response")
        if response.get("protocol") != PROTOCOL or response.get("version") != __version__:
            raise RemoteCheckFailed("protocol_mismatch", "Home/Remote version or protocol mismatch")
        if response.get("revision") != self.host.revision:
            raise RemoteCheckFailed("revision_mismatch", "Home/Remote pinned Git revision mismatch; explicit deployment migration required")
        if response.get("state_schema") != 1:
            raise RemoteCheckFailed("schema_mismatch", "Remote state schema is unsupported; perform explicit migration")
        if (self.host.headquarters_id and
                response.get("headquarters_id") != self.host.headquarters_id):
            raise RemoteCheckFailed("authority_mismatch", "Remote belongs to another Home headquarters; do not use it")
        if not response.get("ok"):
            raise RemoteCheckFailed("rpc_rejected", response.get("error", "Remote request failed"))
        if "result" not in response:
            raise RemoteCheckFailed("invalid_response", "Invalid remote response")
        return response["result"]

    def bootstrap_status(self, jid: str) -> dict:
        """Read one already-submitted installer job without Remote Python."""
        from .slurm import job_id, normalized_state, FAILED, ACTIVE
        if self.host.execution_backend == "tmux":
            jid = job_id(jid)
            launcher = str(PurePosixPath(self.host.root) / ".bootstrap-tmux" / "tmux_jobs.py")
            r = self._ssh([self.host.bootstrap_python, launcher, "status",
                           self.host.root, jid], timeout=60)
            if r.code:
                return {"job_id": jid, "state": "UNKNOWN", "source": "tmux_unavailable"}
            try:
                record = json.loads(r.stdout)
            except ValueError:
                return {"job_id": jid, "state": "UNKNOWN", "source": "invalid_direct_receipt"}
            if record.get("job_id") != jid:
                return {"job_id": jid, "state": "UNKNOWN", "source": "mismatched_direct_receipt"}
            return record
        jid = job_id(jid)
        r = self._ssh(["sacct", "-X", "-nP", "-j", jid,
                            "-o", "JobIDRaw,State,ExitCode"],
                timeout=60)
        if r.code:
            return {"job_id": jid, "state": "UNKNOWN", "source": "sacct_unavailable"}
        rows = [line.split("|") for line in r.stdout.splitlines()]
        exact = [parts for parts in rows if len(parts) >= 3 and parts[0] == jid]
        if len(exact) != 1:
            return {"job_id": jid, "state": "UNKNOWN", "source": "ambiguous_accounting"}
        state, exit_code = normalized_state(exact[0][1]), exact[0][2]
        if state not in ACTIVE | FAILED | {"COMPLETED", "PREEMPTED"}:
            state = "UNKNOWN"
        return {"job_id": jid, "state": state, "exit_code": exit_code,
                "success": state == "COMPLETED" and exit_code == "0:0",
                "source": "sacct"}

    def stage_bundle(self, bundle: dict) -> dict:
        """Home sends a small SHA256-pinned wheel over the configured SSH alias.

        No Git credentials, interactive agent shell, or arbitrary upload path.
        The receiver performs bounded atomic metadata staging only; compute
        allocations perform environment creation and actual installation.
        """
        from .bootstrap_package import RECEIVE_CODE, staged_relative_path
        from .storage import checksum
        relative = staged_relative_path(bundle)
        if bundle["revision"] != self.host.revision:
            raise Blocked("Home installer wheel differs from the selected cluster revision")
        supplied = Path(bundle["path"]).expanduser()
        if supplied.is_symlink():
            raise Blocked("Refuse symlinked local installer wheel")
        path = supplied.resolve(strict=True)
        if (not path.is_file() or path.name != bundle["name"]
                or path.stat().st_size != bundle["size_bytes"]
                or checksum(path) != bundle["sha256"]):
            raise Blocked("Home wheel no longer matches its approved installation receipt")
        payload = base64.b64encode(path.read_bytes()).decode("ascii")
        args = [self.host.bootstrap_python, "-c", RECEIVE_CODE, self.host.root, relative,
                bundle["sha256"], str(bundle["size_bytes"])]
        reply = self._ssh(args, payload, timeout=180)
        if reply.code:
            raise Blocked("Remote package transfer unconfirmed; inspect the staged package before retry")
        try:
            ack = json.loads(reply.stdout)
        except (ValueError, TypeError) as exc:
            raise Blocked("Invalid remote package receipt; reconcile transfer") from exc
        target = str(PurePosixPath(self.host.root) / relative)
        if (ack.get("path") != target or ack.get("sha256") != bundle["sha256"]
                or ack.get("size_bytes") != bundle["size_bytes"]):
            raise Blocked("Remote installation package receipt differs from approved bytes")
        return ack

    def _stage_tmux_launcher(self) -> str:
        """Stage a pinned, stdlib-only launcher before the wheel is installed."""
        local = Path(__file__).with_name("tmux_jobs.py")
        if local.is_symlink() or not local.is_file():
            raise Blocked("Missing trusted tmux launcher")
        payload = local.read_bytes()
        expected = hashlib.sha256(payload).hexdigest()
        if len(payload) > 100_000:
            raise Blocked("Unexpected tmux launcher size")
        receiver = """
import hashlib, os, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1])
source = sys.stdin.buffer.read(100001)
if len(source) > 100000 or hashlib.sha256(source).hexdigest() != sys.argv[2]:
    raise SystemExit("Launcher checksum mismatch")
directory = root / ".bootstrap-tmux"
directory.mkdir(mode=0o700, parents=True, exist_ok=True)
target = directory / "tmux_jobs.py"
if target.is_symlink():
    raise SystemExit("Symlinked launcher prohibited")
if target.exists():
    if target.read_bytes() != source:
        raise SystemExit("Existing launcher differs; reconcile pinned revision")
else:
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as stream:
        temporary = stream.name
        stream.write(source)
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, target)
print(str(target))
"""
        r = self._ssh([self.host.bootstrap_python, "-c", receiver,
                       self.host.root, expected], payload.decode("utf-8"), timeout=60)
        target = str(PurePosixPath(self.host.root) / ".bootstrap-tmux" / "tmux_jobs.py")
        if r.code or r.stdout.strip() != target:
            raise Blocked("Direct launcher staging unconfirmed; reconcile before retry")
        return target

    def bootstrap(self, *, resources: Resources, roots: list[str], policy: dict,
                  bundle: dict, dependency: dict | None = None, egin: dict | None = None):

        # Bootstrap resource request is explicitly approved before this method.
        # No network or environment installation is done on the login node.
        if resources.gpus:
            raise Blocked("Bootstrap must use a CPU allocation")
        # Discovery is unavailable until bootstrap, but operator-approved
        # ceilings must still restrict the initial allocation.
        allowed = policy.get("partitions", {}).get(resources.partition)
        if not isinstance(allowed, dict):
            raise Blocked("Bootstrap partition has no approved site policy")
        for key in ("cpus", "memory_mb", "minutes"):
            limit = allowed.get(key)
            if type(limit) is not int or getattr(resources, key) > limit:
                raise Blocked("Bootstrap resource exceeds approved " + key)
        if (resources.account not in allowed.get("accounts", [])
                or resources.qos not in allowed.get("qos", [])):
            raise Blocked("Bootstrap account or QOS not authorized")
        config = {"id": self.host.id, "roots": [absolute_posix(x) for x in roots],
                  "policy": policy, "revision": self.host.revision,
                  "python": self.host.python}
        if self.host.headquarters_id:
            config["headquarters_id"] = self.host.headquarters_id
        if not roots:
            raise ValueError("Authorized project roots required")
        from .bootstrap_package import staged_relative_path
        from .remote_egin import install_lines
        packages, checks = [], []
        wheels = [bundle, dependency] if dependency is not None else [bundle]
        for wheel in wheels:
            if wheel["revision"] != self.host.revision:
                raise Blocked("Bootstrap wheel revision differs from selected Remote base")
            relative = staged_relative_path(wheel)
            package = shlex.quote(str(PurePosixPath(self.host.root) / relative))
            expected = shlex.quote(wheel["sha256"])
            packages.append(package)
            checks.extend([f"test -f {package}", f"test ! -L {package}",
                           f'printf "%s  %s\\n" {expected} {package} | sha256sum -c -'])
        root = shlex.quote(self.host.root)
        revision = self.host.revision
        checkout = shlex.quote(str(PurePosixPath(self.host.root) / "revisions" / revision))
        # All installation commands are executed by the approved CPU SLURM
        # allocation. Login-node SSH only stages the small wheel and submits.
        # A partial install is preserved for operator reconciliation, never
        # automatically removed or overwritten.
        script = "\n".join([
            "#!/bin/bash", "set -euo pipefail", "umask 077",
            # Submitted with --export=NONE; Home's own variables are never forwarded.
            *BASE_ENVIRONMENT, INHERIT_STEPS,
            f"root={root}", f"checkout={checkout}",
            'mkdir -p "$root/revisions" "$root/state"',
            'mkdir "$root/.bootstrap-lock"',
            'trap \'rmdir "$root/.bootstrap-lock"\' EXIT',
            *checks,
            'if [ -e "$checkout" ]; then',
            '  echo "Preexisting Remote revision; reconcile before installing" >&2',
            '  exit 2',
            'fi',
            shlex.quote(self.host.bootstrap_python) + ' -c ' + shlex.quote('import sys; assert (3,11) <= sys.version_info[:2] < (3,15), "Remote requires Python 3.11-3.14"'),
            'mkdir "$checkout"',
            shlex.quote(self.host.bootstrap_python) + ' -m venv "$checkout/.venv"',
            'export PIP_NO_INDEX=1 PYTHONNOUSERSITE=1',
            '"$checkout/.venv/bin/python" -m pip install --no-index --no-deps ' + " ".join(packages),
            '"$checkout/.venv/bin/python" -m pip check',
            # Existing configuration and scientific state cannot be rewritten.
            f'printf %s {shlex.quote(canonical(config).decode())} | '
            f'{shlex.quote(self.host.python)} -m amazonia.cli _configure --state {shlex.quote(self.host.state)}',
            f'{shlex.quote(self.host.python)} -m amazonia.cli _discover --state {shlex.quote(self.host.state)}',
            *install_lines(self.host.python, self.host.state, egin),
            "",
        ])
        if self.host.execution_backend == "tmux":
            from .execution import backend
            if backend(policy) != "tmux" or resources.partition != "direct":
                raise Blocked("Direct host policy and execution backend disagree")
            launcher = self._stage_tmux_launcher()
            name = "azboot-" + revision[:32]
            runtime = {**asdict(resources), "resource_enforcement": policy.get("resource_enforcement", "advisory")}
            argv = [self.host.bootstrap_python, launcher, "bootstrap", self.host.root,
                    name, json.dumps(runtime, sort_keys=True), self.host.root]
            r = self._ssh(argv, script, timeout=90)
            if r.code or not r.stdout.strip().isdigit():
                raise Blocked("Direct bootstrap unconfirmed; reconcile launcher journal")
            return job_id(r.stdout.strip())
        argv = ["sbatch", "--parsable", "--export=NONE", "--job-name=amazonia-bootstrap", "--nodes=1",
                "--ntasks=1", f"--cpus-per-task={resources.cpus}",
                f"--mem={resources.memory_mb}M", f"--time={resources.minutes}",
                f"--partition={resources.partition}"]
        if resources.account:
            argv.append(f"--account={resources.account}")
        if resources.qos:
            argv.append(f"--qos={resources.qos}")
        r = self._ssh(argv, script)
        if r.code:
            raise Blocked("Bootstrap submission uncertain; inspect scheduler before retry")
        return job_id(r.stdout.strip().split(";")[0])
