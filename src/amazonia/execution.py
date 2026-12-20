"""Backend selection and tmux adapter. Existing SLURM contracts are unchanged."""
from __future__ import annotations

import os
import time
from dataclasses import asdict

from .slurm import Slurm, JobStatus
from .storage import Blocked, ident


def backend(policy):
    value = policy.get("execution_backend", "slurm")
    if value not in {"slurm", "tmux"}:
        raise Blocked("Unknown execution backend")
    if value == "tmux" and (policy.get("direct_execution_authorized") is not True
                            or policy.get("unlimited_walltime") is not True):
        raise Blocked("Direct execution requires explicit host authorization")
    if value == "tmux" and policy.get("resource_enforcement", "advisory") not in {"systemd", "advisory"}:
        raise Blocked("Unknown direct-execution resource enforcement mode")
    return value


def direct(store, config=None):
    config = config if config is not None else store.get("host", "config", {})
    return backend(config.get("policy", {})) == "tmux"


def scheduler_for(store, config=None, *, slurm=Slurm):
    config = config if config is not None else store.get("host", "config", {})
    return Tmux(store, config["policy"]) if direct(store, config) else slurm()


def identity(store, config=None):
    if direct(store, config):
        from .tmux_jobs import verify_identity
        try:
            return verify_identity(store.root)
        except (OSError, ValueError, RuntimeError) as exc:
            raise Blocked(str(exc)) from exc
    return os.environ.get("SLURM_JOB_ID", ""), os.environ.get("SLURM_JOB_NAME")


class Tmux:
    """Same typed execution operations as Slurm; no scheduling or walltime."""
    def __init__(self, store, policy):
        if backend(policy) != "tmux":
            raise Blocked("Host is not authorized for direct execution")
        self.store = store
        self.policy = policy

    def probe(self):
        from .tmux_jobs import inventory
        try:
            info = inventory()
        except (OSError, ValueError, RuntimeError) as exc:
            raise Blocked("Direct host inventory unavailable") from exc
        return {"backend": "tmux", "observed_at": time.time(),
                "unlimited_walltime": True, "budget_semantics": "planning_estimates",
                "resource_enforcement": self.policy.get("resource_enforcement", "advisory"),
                "nodes": [{"partition": "direct", "node": "local", "state": "available",
                           "cpus": info["cpus"], "memory_mb": info["memory_mb"],
                           "minutes": None, "gpus": len(info["gpu_devices"])}],
                **info}

    def validate(self, resources, profile, policy):
        if backend(policy) != "tmux" or resources.partition != "direct" or resources.account or resources.qos:
            raise Blocked("Direct execution uses partition=direct, empty account and QOS")
        limits = policy.get("partitions", {}).get("direct", {})
        observed = self.probe()
        for key in ("cpus", "memory_mb", "gpus"):
            ceiling = limits.get(key)
            if type(ceiling) is not int or getattr(resources, key) > ceiling or getattr(resources, key) > observed["nodes"][0][key]:
                raise Blocked("Unknown or exceeded authorized direct " + key)
        devices = policy.get("gpu_devices", [])
        if (not isinstance(devices, list) or len(set(devices)) != len(devices)
                or len(devices) != limits.get("gpus")
                or any(gpu not in observed["gpu_devices"] for gpu in devices)):
            raise Blocked("Approved direct GPU inventory changed")
        # minutes is a positive planning estimate, not an execution deadline.

    def _available(self, resources, policy):
        from .tmux_jobs import active_records
        self.validate(resources, None, policy)
        limits = policy["partitions"]["direct"]
        info = self.probe()
        records = list(active_records(self.store.root))
        for key in ("cpus", "memory_mb", "gpus"):
            if sum(row["resources"][key] for row in records) + getattr(resources, key) > limits[key]:
                raise Blocked("Direct host capacity is exhausted: " + key)
        if resources.memory_mb > info["available_memory_mb"]:
            raise Blocked("Direct host capacity is exhausted: available memory")
        used = {gpu for row in records for gpu in row["gpu_devices"]}
        available = [gpu for gpu in policy["gpu_devices"] if gpu not in used]
        if len(available) < resources.gpus:
            raise Blocked("Direct host capacity is exhausted: GPU devices")
        return available[:resources.gpus]

    def check_available(self, resources, policy):
        from .tmux_jobs import admission_lock
        with admission_lock(self.store.root):
            self._available(resources, policy)

    def submit(self, *, name, resources, cwd, script, log, profile, policy, dependency=None):
        from .tmux_jobs import admission_lock, submit
        ident(name)
        if dependency is not None:
            raise Blocked("Direct execution does not support scheduled successors")
        try:
            with admission_lock(self.store.root):
                devices = self._available(resources, policy)
                return submit(self.store.root, name, asdict(resources), cwd,
                              script.read_text(), log, devices,
                              enforcement=policy.get("resource_enforcement", "advisory"))
        except (OSError, RuntimeError, ValueError) as exc:
            raise Blocked("Direct submission unconfirmed: " + str(exc)) from exc

    def status(self, jid):
        from .tmux_jobs import status
        try:
            row = status(self.store.root, jid)
            return JobStatus(row["state"], row["exit_code"], row["source"])
        except (OSError, ValueError, RuntimeError):
            return JobStatus("UNKNOWN", source="tmux_journal")

    def find_submission(self, name, since):
        from .tmux_jobs import _id, _record
        jid = _id(name)
        row = _record(self.store.root, jid)
        if row and row["name"] == name and row["started_at"] >= since - 300:
            return jid
        return None

    def cancel(self, jid):
        from .tmux_jobs import cancel
        try:
            cancel(self.store.root, jid)
        except (OSError, ValueError, RuntimeError) as exc:
            raise Blocked("Direct cancellation unconfirmed: " + str(exc)) from exc
