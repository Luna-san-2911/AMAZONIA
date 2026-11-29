"""Compute-node bootstrap and a narrow SSH RPC control plane.

Only bounded JSON metadata and scheduler operations execute on login nodes.
SSH authenticates the operator; model output never becomes an SSH command.
An installation and its state directory must be writable only by the user.
"""
from __future__ import annotations

import json
import os
import base64
import re
import shlex
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from . import __version__, PROTOCOL
from .campaign import Runner, approve, load_contract, controller
from .discovery import compute_only, refresh
from .memory import acknowledge
from .models import Campaign, Resources
from .process import checked, run
from .slurm import Slurm, job_id, write_script
from .storage import Blocked, Store, canonical, digest, ident, lock, read_json, write_json

REPOSITORY = "https://github.com/Luna-san-2911/AMAZONIA.git"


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

    def __post_init__(self):
        ident(self.id)
        # Use preconfigured SSH aliases, not arbitrary options or host commands.
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", self.ssh_alias):
            raise ValueError("Use an existing SSH config alias")
        absolute_posix(self.root)
        if not re.fullmatch(r"[0-9a-f]{40}", self.revision):
            raise ValueError("A full Git commit SHA is required")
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
        request = {"protocol": PROTOCOL, "operation": operation, "payload": payload}
        if len(canonical(request)) > 500_000:
            raise Blocked("Remote request exceeds size limit")
        r = self._ssh([self.host.python, "-m", "amazonia.cli", "_rpc",
                            "--state", self.host.state],
                canonical(request).decode())
        if r.code:
            raise Blocked(f"Remote operation not confirmed ({r.code}); reconcile before retry: {r.stderr[-1000:]}")
        try:
            response = json.loads(r.stdout)
        except json.JSONDecodeError as exc:
            raise Blocked("Invalid remote response") from exc
        if response.get("protocol") != PROTOCOL or response.get("version") != __version__:
            raise Blocked("Home/Remote version or protocol mismatch")
        if response.get("revision") != self.host.revision:
            raise Blocked("Home/Remote pinned Git revision mismatch; explicit deployment migration required")
        if response.get("state_schema") != 1:
            raise Blocked("Remote state schema is unsupported; perform explicit migration")
        if (self.host.headquarters_id and
                response.get("headquarters_id") != self.host.headquarters_id):
            raise Blocked("Remote belongs to another Home headquarters; do not use it")
        if not response.get("ok"):
            raise Blocked(response.get("error", "Remote request failed"))
        return response["result"]

    def bootstrap_status(self, jid: str) -> dict:
        """Read one already-submitted installer job without Remote Python."""
        from .slurm import job_id, normalized_state, FAILED, ACTIVE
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

    def bootstrap(self, *, resources: Resources, roots: list[str], policy: dict,
                  bundle: dict):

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
        relative = staged_relative_path(bundle)
        if bundle["revision"] != self.host.revision:
            raise Blocked("Bootstrap wheel revision differs from selected Remote base")
        remote_wheel = str(PurePosixPath(self.host.root) / relative)
        root = shlex.quote(self.host.root)
        revision = self.host.revision
        checkout = shlex.quote(str(PurePosixPath(self.host.root) / "revisions" / revision))
        package = shlex.quote(remote_wheel)
        expected = shlex.quote(bundle["sha256"])
        # All installation commands are executed by the approved CPU SLURM
        # allocation. Login-node SSH only stages the small wheel and submits.
        # A partial install is preserved for operator reconciliation, never
        # automatically removed or overwritten.
        script = "\n".join([
            "#!/bin/bash", "set -euo pipefail", "umask 077",
            f"root={root}", f"checkout={checkout}", f"package={package}",
            'mkdir -p "$root/revisions" "$root/state"',
            'mkdir "$root/.bootstrap-lock"',
            'trap \'rmdir "$root/.bootstrap-lock"\' EXIT',
            'test -f "$package" && test ! -L "$package"',
            f'printf "%s  %s\\n" {expected} "$package" | sha256sum -c -',
            'if [ -e "$checkout" ]; then',
            '  echo "Preexisting Remote revision; reconcile before installing" >&2',
            '  exit 2',
            'fi',
            shlex.quote(self.host.bootstrap_python) + ' -c ' + shlex.quote('import sys; assert (3,11) <= sys.version_info[:2] < (3,15), "Remote requires Python 3.11-3.14"'),
            'mkdir "$checkout"',
            shlex.quote(self.host.bootstrap_python) + ' -m venv "$checkout/.venv"',
            'export PIP_NO_INDEX=1 PYTHONNOUSERSITE=1',
            '"$checkout/.venv/bin/python" -m pip install --no-index --no-deps "$package"',
            # Existing configuration and scientific state cannot be rewritten.
            f'printf %s {shlex.quote(canonical(config).decode())} | '
            f'{shlex.quote(self.host.python)} -m amazonia.cli _configure --state {shlex.quote(self.host.state)}',
            f'{shlex.quote(self.host.python)} -m amazonia.cli _discover --state {shlex.quote(self.host.state)}',
            "",
        ])
        argv = ["sbatch", "--parsable", "--job-name=amazonia-bootstrap", "--nodes=1",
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


def config_for(store: Store) -> dict:
    config = store.get("host", "config")
    if not config:
        raise Blocked("Remote installation not configured")
    revision = config.get("revision", "")
    schema = store.get("host", "state_schema")
    if (not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not isinstance(schema, dict) or schema.get("version") != 1
            or schema.get("installed_revision") != revision):
        raise Blocked("Unverified remote Git revision/state schema; migration required")
    return config


def configure(store: Store, config: dict):
    compute_only()
    ident(config["id"])
    for root in config["roots"]:
        absolute_posix(root)
        if not Path(root).is_dir():
            raise Blocked("Authorized project root does not exist")
    with store.transaction("configuration"):
        if config.get("headquarters_id"):
            ident(config["headquarters_id"])
        if not re.fullmatch(r"[0-9a-f]{40}", config.get("revision", "")):
            raise Blocked("Remote Git revision must be pinned at installation")
        expected_python = str(Path(config["python"]))
        if "/revisions/" + config["revision"] + "/.venv/" not in expected_python:
            raise Blocked("Configured executable must belong to the pinned installation revision")
        schema = store.get("host", "state_schema")
        if schema and schema.get("version") != 1:
            raise Blocked("Unknown remote storage schema; migration required")
        if schema is None and store.get("host", "config"):
            raise Blocked("Existing pre-schema remote installation requires explicit migration")
        old = store.get("host", "config")
        if old and old != config:
            raise Blocked("Changing an existing host requires explicit migration")
        store.put("host", "config", config)
        if schema is None:
            store.put("host", "state_schema", {"version": 1,
                                              "installed_revision": config["revision"]})
    return {"configured": config["id"], "revision": config["revision"], "state_schema": 1}


def launch(store: Store, campaign_id: str, *, scheduler: Slurm | None = None):
    """Record one controller intent, reconcile it after ambiguous responses.

    Subsequent controllers can resume only after a confirmed terminal owner.
    No automatic deletion of stale controller locks or scheduler retries.
    """
    scheduler = scheduler or Slurm()
    config = config_for(store)
    c = load_contract(store, campaign_id)
    if c.host != config["id"]:
        raise Blocked("Campaign assigned to a different host")
    with store.transaction("launch-" + digest(c.id)[:24]):
        rec = store.get("controllers", c.id, {"attempts": []})
        if rec["attempts"]:
            old = rec["attempts"][-1]
            if not old.get("job_id"):
                jid = scheduler.find_submission(old["name"], old["started_at"])
                if not jid:
                    raise Blocked("Previous controller submission is unresolved")
                old["job_id"] = jid
                store.put("controllers", c.id, rec)
            status = scheduler.status(old["job_id"])
            if not status.terminal:
                return {"job_id": old["job_id"], "state": status.state, "existing": True}
            if (store.root / "owners" / c.id).exists():
                reconcile_owner(store, c.id, scheduler=scheduler)
            if store.get("states", c.id, {}).get("status") in {"technical_complete", "failed", "cancelled"}:
                return {"job_id": old["job_id"], "state": "finished", "existing": True}
        profile = store.get("host", "profile")
        if not profile:
            raise Blocked("Run cluster discovery first")
        resources = c.controller
        scheduler.validate(resources, profile["scheduler"], config["policy"])
        # Conservatively account for every requested controller allocation.
        spent_cpu, spent_gpu = Runner(store, c, config, scheduler).spend()
        qc_cpu, qc_gpu = Runner(store, c, config, scheduler).qc_reserved()
        if (spent_cpu + resources.cpus*resources.minutes + qc_cpu > c.max_cpu_minutes or
                spent_gpu + resources.gpus*resources.minutes + qc_gpu > c.max_gpu_minutes):
            raise Blocked("Insufficient approved budget for controller allocation")
        n = len(rec["attempts"]) + 1
        work = store.root / "controller_scripts" / c.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_controller", "--state", str(store.root),
                              "--campaign", c.id])
        a = {"number": n, "name": "azc-" + digest([c.fingerprint, n])[:28],
             "started_at": time.time(), "resources": asdict(resources), "job_id": None}
        rec["attempts"].append(a)
        store.put("controllers", c.id, rec)
        a["job_id"] = scheduler.submit(name=a["name"], resources=resources, cwd=work,
                                      script=script, log=work / "controller.log",
                                      profile=profile["scheduler"], policy=config["policy"])
        store.put("controllers", c.id, rec)
        return {"job_id": a["job_id"], "state": "submitted", "existing": False}



def ensure_successor(store: Store, campaign_id: str, current_jid: str,
                     *, scheduler: Slurm | None = None) -> dict:
    """Provision at most one afterany controller successor per predecessor.

    A successor is submitted early, before significant analysis work, so a
    killed controller does not rely on a finalizer to restart its campaign.
    Each new controller provisions its next successor within the approved
    worst-case budget. Every intent is persisted before sbatch; uncertainty
    blocks instead of duplicating jobs.
    """
    scheduler = scheduler or Slurm()
    jid = job_id(current_jid)
    config = config_for(store)
    c = load_contract(store, campaign_id)
    if c.host != config["id"]:
        raise Blocked("Wrong campaign host")
    with store.transaction("launch-" + digest(c.id)[:24]):
        rec = store.get("controllers", c.id, {"attempts": []})
        attempts = rec["attempts"]
        parent_index = next((i for i, a in enumerate(attempts)
                             if a.get("job_id") == jid), None)
        if parent_index is None:
            raise Blocked("Controller job is not registered to this campaign")
        if parent_index < len(attempts) - 1:
            child = attempts[parent_index + 1]
            if not child.get("job_id"):
                found = scheduler.find_submission(child["name"], child["started_at"])
                if not found:
                    raise Blocked("Successor submission unresolved")
                child["job_id"] = found
                store.put("controllers", c.id, rec)
            return {"successor": child["job_id"], "existing": True}
        current = store.get("states", c.id, {})
        if current.get("status") in {"technical_complete", "failed", "cancelled",
                                     "blocked", "paused"}:
            return {"successor": None, "reason": "campaign finished"}
        allocated = Runner(store, c, config, scheduler).spend()
        cpu, gpu = allocated
        res = c.controller
        qc_cpu, qc_gpu = Runner(store, c, config, scheduler).qc_reserved()
        if (cpu + res.cpus * res.minutes + qc_cpu > c.max_cpu_minutes
            or gpu + res.gpus * res.minutes + qc_gpu > c.max_gpu_minutes):
            return {"successor": None, "reason": "approved controller budget exhausted"}
        profile = store.get("host", "profile")
        if not profile:
            raise Blocked("No verified infrastructure profile")
        scheduler.validate(res, profile["scheduler"], config["policy"])
        n = len(attempts) + 1
        work = store.root / "controller_scripts" / c.id / f"{n:04d}"
        work.mkdir(parents=True, exist_ok=False)
        script = work / "controller.sh"
        write_script(script, [config["python"], "-m", "amazonia.cli",
                              "_controller", "--state", str(store.root),
                              "--campaign", c.id])
        attempt = {"number": n, "name": "azc-" + digest([c.fingerprint, n])[:28],
                   "started_at": time.time(), "resources": asdict(res),
                   "job_id": None, "depends_afterany": jid}
        attempts.append(attempt)
        store.put("controllers", c.id, rec)
        # Missing response or transport failure must be resolved from scheduler.
        attempt["job_id"] = scheduler.submit(
            name=attempt["name"], resources=res, cwd=work,
            script=script, log=work / "controller.log",
            profile=profile["scheduler"], policy=config["policy"],
            dependency=jid)
        store.put("controllers", c.id, rec)
        return {"successor": attempt["job_id"], "existing": False}


def reconcile_owner(store: Store, campaign_id: str,
                    *, scheduler: Slurm | None = None) -> bool:
    """Reclaim only a *confirmed terminal* previous controller's lock.

    Never infer the absence of a job from PID, timestamp or unavailable sacct.
    The journal lock must be supported by the configured shared filesystem.
    """
    scheduler = scheduler or Slurm()
    owner_dir = store.root / "owners" / ident(campaign_id)
    if not owner_dir.exists():
        return False
    with store.transaction("owner-recovery-" + digest(campaign_id)[:20]):
        if not owner_dir.exists():
            return False
        owner = read_json(owner_dir / "owner.json")
        if not isinstance(owner, dict):
            raise Blocked("Incomplete owner receipt: manual reconciliation required")
        previous = owner.get("slurm_job_id")
        if not previous:
            raise Blocked("Owner receipt has no scheduler ID; manual reconciliation required")
        previous = job_id(previous)
        known = store.get("controllers", campaign_id, {"attempts": []})["attempts"]
        if not any(a.get("job_id") == previous for a in known):
            raise Blocked("Owner job is not a registered controller")
        status = scheduler.status(previous)
        if not status.terminal:
            raise Blocked("Owner is active or scheduler evidence is unavailable")
        # The prior process has ended; no automatic takeover based on time.
        (owner_dir / "owner.json").unlink()
        owner_dir.rmdir()
        from .storage import fsync_dir
        fsync_dir(owner_dir.parent)
        return True

def summary(store: Store, *, scheduler: Slurm | None = None):
    scheduler = scheduler or Slurm()
    config = config_for(store)
    states = store.items("states")
    by_id = {x["id"]: x for x in states}
    result = []
    for contract in store.items("contracts"):
        c = Campaign.load(contract["contract"])
        state = by_id.get(c.id, {"status": "planned", "steps": {}})
        controllers = store.get("controllers", c.id, {}).get("attempts", [])
        latest = controllers[-1] if controllers else None
        controller_status = None
        if latest and latest.get("job_id"):
            controller_status = asdict(scheduler.status(latest["job_id"]))
        acceptance = store.get("acceptances", c.id)
        quality = store.get("qc_receipts", c.id)
        quality_job = store.get("qc_jobs", c.id)
        warning = store.get("qc_warnings", c.id)
        quality_state = (scheduler.status(quality_job["job_id"])
                         if quality_job and quality_job.get("job_id")
                         and not acceptance else None)
        if acceptance:
            science_status = "scientifically_accepted"
        elif quality is not None and quality.get("passed") is True:
            science_status = ("qc_passed_awaiting_review" if quality_state
                              and quality_state.success else "qc_receipt_unconfirmed")
        elif quality is not None:
            science_status = "qc_failed"
        elif quality_job is not None:
            if quality_state and quality_state.terminal:
                science_status = ("qc_missing_receipt_after_success"
                                  if quality_state.success else "qc_job_failed")
            elif quality_state and quality_state.state == "UNKNOWN":
                science_status = "qc_job_accounting_unresolved"
            else:
                science_status = "qc_submitted_or_running"
        elif warning:
            science_status = "qc_submission_requires_reconciliation"
        elif state["status"] == "technical_complete":
            science_status = "qc_not_completed"
        else:
            science_status = "not_yet_technically_complete"
        result.append({"id": c.id, "project": c.project, "status": state["status"],
                       "scientific_status": science_status, "qc_warning": warning,
                       "updated_at": state.get("updated_at"), "reason": state.get("reason"),
                       "controller": latest, "controller_status": controller_status,
                       "job_count": sum(len(s["attempts"]) for s in state["steps"].values()),
                       "active_steps": sum(s["status"] in {"active", "preflight_active"} for s in state["steps"].values())})
    return {"host": config["id"], "observed_at": time.time(), "campaigns": result,
            "profile_observed_at": store.get("host", "profile", {}).get("observed_at")}


def dispatch(store: Store, request: dict, *, scheduler: Slurm | None = None):
    if request.get("protocol") != PROTOCOL:
        raise Blocked("Unsupported protocol")
    op = request["operation"]
    p = request.get("payload", {})
    config = config_for(store)
    if op == "status":
        return summary(store, scheduler=scheduler)
    if op == "profile":
        return store.get("host", "profile")
    if op == "software_inventory":
        from .software import inventory
        return inventory(store)
    if op == "register_input":
        from .inputs import register_request
        req = Resources(**p["resources"])
        return register_request(store, key=p["key"], path=p["path"],
                                expected_sha256=p.get("expected_sha256"),
                                resources=req, config=config, scheduler=scheduler)
    if op == "input_status":
        key = ident(p["key"])
        request = store.get("input_jobs", key)
        if not request:
            raise Blocked("No input registration request")
        # Source data need not be read by the login-node RPC.
        status = None
        if request.get("job_id"):
            status = asdict((scheduler or Slurm()).status(request["job_id"]))
        return {"id": key, "status": request["status"], "scheduler": status,
                "sha256": request.get("artifact", {}).get("sha256"),
                "size": request.get("artifact", {}).get("size")}
    if op == "register_project":
        from .code import register_project
        from .registry import Registry
        path = Registry(store, config["roots"]).path(p["directory"])
        if path not in [Path(x).resolve(strict=True) for x in config["roots"]]:
            # A registered source must be inside, not above, an approved root.
            return register_project(store, ident(p["project"]), str(path))
        raise Blocked("Refuse to register the entire authorized storage root as a project")
    if op == "campaign":
        cid = ident(p["id"])
        return {"contract": store.get("contracts", cid),
                "state": store.get("states", cid),
                "controllers": store.get("controllers", cid)}
    if op == "submit":
        c = Campaign.load(p["contract"])
        if c.host != config["id"] or c.fingerprint != p["fingerprint"]:
            raise Blocked("Campaign host or approved fingerprint mismatch")
        # Store approved contracts here; the compute-node controller performs
        # path and scientific-input checks before any scientific job runs.
        approve(store, c, config["roots"])
        if p.get("qc_plan") is not None:
            from .scientific_qc import register_qc_contract
            register_qc_contract(store, config, p["qc_plan"])
        launched = launch(store, c.id, scheduler=scheduler)
        successor = ensure_successor(store, c.id, launched["job_id"], scheduler=scheduler)
        return {**launched, **successor}
    if op == "resume":
        cid = ident(p["id"])
        scheduler = scheduler or Slurm()
        c = load_contract(store, cid)
        current = store.get("controllers", cid, {"attempts": []})["attempts"]
        if current:
            last = current[-1]
            if not last.get("job_id") or not scheduler.status(last["job_id"]).terminal:
                raise Blocked("Existing controller must be confirmed terminal before manual resume")
        reconcile_owner(store, cid, scheduler=scheduler)
        with store.transaction("directives"):
            state = store.get("states", cid)
            if state and state["status"] == "blocked":
                state["status"] = "planned"
                store.put("states", cid, state)
            store.put("directives", cid, {"pause": False})
        launched = launch(store, cid, scheduler=scheduler)
        successor = ensure_successor(store, cid, launched["job_id"], scheduler=scheduler)
        return {**launched, **successor}
    if op == "pause":
        cid = ident(p["id"])
        load_contract(store, cid)
        with store.transaction("directives"):
            store.put("directives", cid, {"pause": True})
        return {"id": cid, "pause_requested": True}
    if op == "submit_qc":
        from .scientific_qc import plan_qc
        return plan_qc(store, config, p["plan"], scheduler=scheduler)
    if op == "qc_status":
        cid = ident(p["id"])
        job = store.get("qc_jobs", cid)
        state = asdict((scheduler or Slurm()).status(job["job_id"])) if job and job.get("job_id") else None
        return {"campaign": cid, "job": job, "receipt": store.get("qc_receipts", cid),
                "scheduler_status": state}
    if op == "accept":
        cid = ident(p["id"])
        c = load_contract(store, cid)
        if c.fingerprint != p["fingerprint"]:
            raise Blocked("Scientific acceptance contract mismatch")
        evidence = p["evidence"]
        if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 40000:
            raise ValueError("Explicit scientific review evidence required")
        from .registry import Registry
        from .storage import checksum
        registry = Registry(store, config["roots"])
        with store.transaction("acceptances"):
            state = store.get("states", cid)
            if not state or state["status"] != "technical_complete":
                raise Blocked("Campaign has not technically completed")
            # No large-file access or scientific assessment on the login node.
            # These expensive checks execute only in a registered QC allocation.
            receipt = store.get("qc_receipts", cid)
            plan = store.get("qc_plans", cid)
            qc_job = store.get("qc_jobs", cid)
            if not receipt or not plan or not qc_job or not receipt.get("passed"):
                raise Blocked("Approved independent scientific QC must pass before acceptance")
            quality_state = (scheduler or Slurm()).status(qc_job["job_id"])
            if not quality_state.success:
                raise Blocked("QC scheduler job must be confirmed COMPLETED with exit code 0 before acceptance")
            from .scientific_qc import QCPlan
            approved_qc = QCPlan.load(plan)
            expected_metrics = {item.metric: item for item in approved_qc.criteria}
            observed_metrics = receipt.get("metrics", {})
            if (receipt["fingerprint"] != c.fingerprint
                    or approved_qc.fingerprint != c.fingerprint
                    or receipt["plan_sha256"] != digest(plan)
                    or receipt["job_id"] != qc_job.get("job_id")
                    or not expected_metrics
                    or set(observed_metrics) != set(expected_metrics)):
                raise Blocked("Scientific QC receipt is unverified or inconsistent")
            for name, approved in expected_metrics.items():
                observed = observed_metrics[name]
                value = observed.get("value")
                if (type(value) not in (int, float)
                    or not __import__("math").isfinite(value)
                    or observed.get("operator") != approved.operator
                    or observed.get("threshold") != approved.threshold
                    or observed.get("passed") is not True):
                    raise Blocked("Scientific QC thresholds or measured evidence have changed")
                condition = (value >= approved.threshold if approved.operator == "min" else
                             value <= approved.threshold if approved.operator == "max" else
                             value == approved.threshold)
                if not condition:
                    raise Blocked("Scientific QC evidence does not meet the approved threshold")
            expected = {art["id"]: art["sha256"] for art in state["artifacts"]}
            if not expected or receipt["artifacts"] != expected:
                raise Blocked("QC was not performed on these exact campaign outputs")
            if any(not store.get("artifacts", key)
                   or store.get("artifacts", key)["sha256"] != value
                   for key, value in expected.items()):
                raise Blocked("Published artifact registry has changed since QC")
            artifacts = sorted(expected)
            old = store.get("acceptances", cid)
            record = {"campaign": cid, "fingerprint": c.fingerprint,
                      "evidence": evidence, "artifacts": sorted(artifacts),
                      "qc_receipt_sha256": digest(receipt)}
            if old:
                if {k: old[k] for k in record} != record:
                    raise Blocked("Acceptance already recorded; preserve original")
                return old
            record["accepted_at"] = time.time()
            store.put("acceptances", cid, record)
        return record
    if op == "knowledge":
        # Scope and size are enforced by the Remote, not only by the Home
        # caller. Importing a batch never grants access to other projects.
        projects = p.get("projects")
        if (not isinstance(projects, list) or not 1 <= len(projects) <= 128
                or any(not isinstance(x, str) for x in projects)):
            raise Blocked("Remote memory request requires explicit project scope")
        allowed = {ident(x) for x in projects}
        limit = p.get("limit", 24)
        if type(limit) is not int or not 1 <= limit <= 24:
            raise Blocked("Remote memory batch exceeds limit")
        rows = []
        for update in store.items("knowledge_outbox"):
            if update["project"] in allowed:
                if len(update.get("text", "").encode("utf-8")) > 8_000:
                    raise Blocked("Oversized remote observation needs manual reconciliation")
                rows.append(update)
                if len(rows) >= limit:
                    break
        return rows
    if op == "ack":
        acknowledge(store, p["receipt"])
        return {"acknowledged": p["receipt"]["id"]}
    raise Blocked("Unknown remote operation")


def run_controller(store: Store, cid: str):
    compute_only()
    config = config_for(store)
    # A current profile is needed because an installation can outlive changes
    # to a cluster. Probe on compute, not on the login node.
    refresh(store, config)
    scheduler = Slurm()
    current = os.environ.get("SLURM_JOB_ID")
    if not current:
        raise Blocked("Controller must have a registered scheduler job ID")
    for _ in range(15):
        registered = store.get("controllers", cid, {"attempts": []})["attempts"]
        if any(a.get("job_id") == current and
               a.get("name") == os.environ.get("SLURM_JOB_NAME") for a in registered):
            break
        time.sleep(2)
    else:
        raise Blocked("Controller scheduler receipt not persisted or job identity mismatched")
    try:
        successor = ensure_successor(store, cid, current, scheduler=scheduler)
    except (Blocked, OSError) as exc:
        successor = {"successor": None, "error": str(exc), "recovery": "not_guaranteed"}
        store.put("recovery_warnings", cid, successor)
    reconcile_owner(store, cid, scheduler=scheduler)
    result = controller(store, cid, config)
    c = load_contract(store, cid)
    state = store.get("states", cid)
    if result == "technical_complete":
        qc_plan = store.get("qc_plans", cid)
        if qc_plan:
            from .scientific_qc import plan_qc
            try:
                plan_qc(store, config, qc_plan, scheduler=scheduler)
            except (Blocked, OSError) as exc:
                # Preserve the finite campaign; scientific acceptance remains
                # blocked until the independent QC submission is reconciled.
                store.put("qc_warnings", cid, {"reason": str(exc),
                                               "needs_reconciliation": True})
    if state and result in {"technical_complete", "failed", "blocked"}:
        # Export a scoped operational observation; not a scientific verdict.
        update_id = "k-" + digest([c.fingerprint, state])[:40]
        # Only bounded identifiers and technical status travel to Home:
        # never raw logs, biomedical payloads, or freeform failure reasons.
        artifacts = state.get("artifacts", [])
        artifact_ids = [str(a.get("id", ""))[:96] for a in artifacts[:12]
                        if isinstance(a, dict)]
        update = {"id": update_id, "project": c.project, "source": c.host,
                  "campaign": cid,
                  "outcome": "completed" if result == "technical_complete"
                             else "failed" if result == "failed" else "observed",
                  "text": f"Campaign {cid}: {result}.\n"
                          f"Registered artifact IDs: {', '.join(artifact_ids)[:1200]}.\n"
                          "Technical completion does not establish scientific validity."}
        with store.transaction("knowledge"):
            if not store.get("knowledge_ack", update_id):
                store.put("knowledge_outbox", update_id, update)
    return result



def run_agent_step(store: Store, campaign_id: str, step_id: str) -> dict:
    """Execute a contract-bound Pi worker *inside a scheduled allocation*."""
    from .registry import Registry
    from .storage import contained, checksum, digest
    compute_only()
    c = load_contract(store, campaign_id)
    step = next((s for s in c.steps if s.id == step_id), None)
    if step is None or step.kind != "code":
        raise Blocked("No approved Code agent step")
    config = config_for(store)
    if c.host != config["id"]:
        raise Blocked("Agent step assigned to a different host")
    registry = Registry(store, config["roots"])
    state = store.get("states", c.id)
    if not state:
        raise Blocked("No campaign execution receipt")
    rec = state["steps"].get(step.id)
    if not rec or not rec["attempts"] or rec["status"] != "active":
        raise Blocked("No active agent attempt")
    attempt = rec["attempts"][-1]
    current = os.environ["SLURM_JOB_ID"]
    if not current.isdigit():
        raise Blocked("Invalid scheduled job ID")
    # An sbatch job may start before the controller receives the job ID.
    # Compare the persisted unique name first, then wait a bounded interval
    # for the durable submit receipt rather than invent an identity.
    if os.environ.get("SLURM_JOB_NAME") != attempt["name"]:
        raise Blocked("Job name does not match the approved attempt")
    for _ in range(15):
        state = store.get("states", c.id)
        attempt = state["steps"][step.id]["attempts"][-1]
        if attempt.get("job_id") is not None:
            break
        time.sleep(2)
    if attempt.get("job_id") != current:
        raise Blocked("Agent worker job is not registered or receipt is incomplete")
    work = registry.path(attempt["work"])
    if Path.cwd().resolve() != work:
        raise Blocked("Agent worker has an unexpected working directory")
    manifest = contained(work, ".amazonia-inputs.json")
    rows = read_json(manifest)
    if not isinstance(rows, list):
        raise Blocked("Missing or invalid input manifest")
    for row in rows:
        path = registry.path(row["path"])
        if not path.is_file() or checksum(path) != row["sha256"]:
            raise Blocked("Code worker input was modified")
    from .code import pi_worker
    from .skills import preferences, skill
    guidance = "\n\n".join(skill(name) for name in step.agent_skills)
    if "visualization" in step.agent_skills:
        guidance += "\nUser visualization preferences: " + json.dumps(
            preferences(store), sort_keys=True)
    objective = (step.agent_objective + "\n\nApproved source context:\n" + c.context
                 + "\n\n" + guidance + "\n\nInput manifest: "
                 + str(manifest) + "\nDo not alter unapproved scientific contracts.")
    result = pi_worker(store, project=step.agent_project,
                       task_id="run-" + digest([c.fingerprint, step.id, attempt["number"]])[:40],
                       objective=objective, model=step.agent_model,
                       timeout=min(max(60, step.resources.minutes * 60 - 60), 3600),
                       write=True)
    # Persist technical evidence; independent scientific review comes later.
    output = {"campaign": c.id, "step": step.id, "attempt": attempt["number"],
              "result": result, "scientifically_validated": False}
    write_json(work / "result.json", output)
    return {"output": str(work / "result.json"), "status": "technical_result"}
