"""Deterministic SLURM adapter, inspired by ASCEND hpcrun.

No agent builds scheduler directives. Submission intents must be persisted
before calling this adapter; an ambiguous submit must never be blindly retried.
"""
from __future__ import annotations

import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from .models import Resources
from .process import run, Result
from .storage import Blocked, atomic_bytes, ident

ACTIVE = {"PENDING", "RUNNING", "CONFIGURING", "COMPLETING", "SUSPENDED",
          "RESIZING", "REQUEUED", "REQUEUE_FED", "REQUEUE_HOLD", "SIGNALING",
          "STAGE_OUT", "STOPPED"}
FAILED = {"FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL",
          "BOOT_FAIL", "DEADLINE", "REVOKED", "SPECIAL_EXIT"}
# PREEMPTED can requeue. Treat it as uncertain until scheduler reconciliation.


def wall_minutes(value: str) -> int | None:
    if value.upper() in {"UNLIMITED", "INFINITE"}:
        return 2**31 - 1
    if value.upper() in {"N/A", "NOT_SET", "UNKNOWN", ""}:
        return None
    try:
        days, _, tail = value.rpartition("-")
        parts = [int(x) for x in tail.split(":")]
        if len(parts) == 3:
            h, m, s = parts
        elif len(parts) == 2:
            h, m, s = 0, *parts
        elif len(parts) == 1:
            h, m, s = 0, parts[0], 0
        else:
            return None
        if min(h, m, s) < 0:
            return None
        return int(days or 0)*1440 + h*60 + m + s//60
    except ValueError:
        return None


def gpu_count(gres: str) -> int:
    # e.g. gpu:a100:4(S:0-3),gpu:h100:2; ignore unrelated GRES.
    return sum(int(x) for x in re.findall(r"(?:^|,)gpu(?::[^,:()]+)*:(\d+)(?=,|\(|$)", gres))


def parse_nodes(text: str) -> list[dict]:
    nodes = []
    for line in text.splitlines():
        fields = line.split("|")
        if len(fields) != 7:
            continue
        part, cpus, mem, wall, gres, state, name = fields
        try:
            record = {"partition": ident(part.rstrip("*")), "cpus": int(cpus),
                      "memory_mb": int(mem), "minutes": wall_minutes(wall),
                      "gpus": gpu_count(gres), "gres": gres, "state": state,
                      "node": name}
        except ValueError:
            continue
        nodes.append(record)
    return nodes


@dataclass(frozen=True)
class JobStatus:
    state: str
    exit_code: str = ""
    source: str = ""

    @property
    def terminal(self):
        return self.state == "COMPLETED" or self.state in FAILED

    @property
    def success(self):
        return self.state == "COMPLETED" and self.exit_code == "0:0"


def normalized_state(text: str) -> str:
    return text.strip().split()[0].rstrip("+") if text.strip() else "UNKNOWN"


def job_id(value: str) -> str:
    # This runtime manages non-array, single-cluster job IDs only.
    if not re.fullmatch(r"[0-9]+", value):
        raise Blocked("Unsupported or malformed job ID")
    return value


class Slurm:
    def __init__(self, runner: Callable = run):
        self.runner = runner

    def query(self, argv: list[str]) -> str:
        r = self.runner(argv, timeout=45)
        if r.code:
            raise Blocked(f"Scheduler query failed: {argv[0]} ({r.code})")
        return r.stdout

    def probe(self) -> dict:
        nodes = parse_nodes(self.query(["sinfo", "-N", "-h", "-o", "%P|%c|%m|%l|%G|%T|%N"]))
        if not nodes:
            raise Blocked("No parseable node inventory")
        # These may be restricted by the institution. Preserve uncertainty.
        extra = {}
        for key, args in {
            "partitions": ["scontrol", "show", "partition", "-o"],
            "associations": ["sacctmgr", "-nP", "show", "assoc", "where",
                             "user=" + __import__("getpass").getuser(),
                             "format=Account,Partition,QOS"],
            "qos": ["sacctmgr", "-nP", "show", "qos",
                    "format=Name,MaxWall,MaxTRESPU,MaxJobsPU,MaxSubmitPU"],
        }.items():
            try:
                extra[key] = {"status": "observed", "text": self.query(args)}
            except (Blocked, OSError):
                extra[key] = {"status": "unknown"}
        return {"observed_at": time.time(), "nodes": nodes, **extra}

    @staticmethod
    def validate(resources: Resources, profile: dict, policy: dict) -> None:
        """Require a node shape AND explicit site-authorized ceilings.

        Node resources are not the user's effective QOS limits. The latter
        must be entered/confirmed during site registration. Slurm is the
        final authority; stale profiles are refreshed before launching.
        """
        if time.time() - profile["observed_at"] > policy.get("profile_ttl_seconds", 86400):
            raise Blocked("Infrastructure profile is stale")
        allowed = policy.get("partitions", {}).get(resources.partition)
        if not allowed:
            raise Blocked("Partition not authorized")
        for key in ("cpus", "memory_mb", "minutes", "gpus"):
            ceiling = allowed.get(key)
            if type(ceiling) is not int or getattr(resources, key) > ceiling:
                raise Blocked(f"Unknown or exceeded authorized {key}")
        if resources.account not in allowed.get("accounts", []):
            raise Blocked("Account not authorized")
        if resources.qos not in allowed.get("qos", []):
            raise Blocked("QOS not authorized")
        if not any(n["partition"] == resources.partition and n["minutes"] is not None
                   and all(getattr(resources, k) <= n[k]
                           for k in ("cpus", "memory_mb", "minutes", "gpus"))
                   for n in profile["nodes"]):
            raise Blocked("No matching node shape")

    def submit(self, *, name: str, resources: Resources, cwd: Path,
               script: Path, log: Path, profile: dict, policy: dict,
               dependency: str | None = None) -> str:
        self.validate(resources, profile, policy)
        ident(name)
        argv = ["sbatch", "--parsable", f"--job-name={name}", "--nodes=1",
                "--ntasks=1", f"--cpus-per-task={resources.cpus}",
                f"--mem={resources.memory_mb}M", f"--time={resources.minutes}",
                f"--partition={resources.partition}", f"--chdir={cwd}",
                f"--output={log}", f"--error={log}", "--no-requeue",
                # Only the variables the generated script sets reach the job (P5.1).
                "--export=NONE"]
        if resources.account:
            argv.append(f"--account={resources.account}")
        if resources.qos:
            argv.append(f"--qos={resources.qos}")
        if resources.gpus:
            # Typed GPU requirements are site-specific; do not guess.
            gres = policy["partitions"][resources.partition].get("gpu_gres")
            if not gres or not re.fullmatch(r"gpu(?::[A-Za-z0-9_.-]+)?", gres):
                raise Blocked("GPU GRES is not confirmed for this partition")
            argv.append(f"--gres={gres}:{resources.gpus}")
        if dependency is not None:
            argv.append("--dependency=afterany:" + job_id(dependency))
        argv.append(str(script))
        r = self.runner(argv, timeout=60)
        if r.code:
            # A transport failure or nonzero result is not proof no job exists.
            raise Blocked(f"Submission not confirmed ({r.code}); reconcile {name}")
        return job_id(r.stdout.strip().split(";")[0])

    def status(self, jid: str) -> JobStatus:
        jid = job_id(jid)
        try:
            query = self.runner(["squeue", "-h", "-j", jid, "-o", "%i|%T"], timeout=45)
            if query.code and "invalid job id specified" not in query.stderr.lower():
                return JobStatus("UNKNOWN", source="squeue_unavailable")
            rows = query.stdout if not query.code else ""
            for row in rows.splitlines():
                fields = row.split("|")
                if len(fields) == 2 and fields[0] == jid:
                    state = normalized_state(fields[1])
                    if state in ACTIVE:
                        return JobStatus(state, source="squeue")
                    # Do not declare success based on squeue.
        except (Blocked, OSError):
            # sacct may contain stale data after a requeue or query failure.
            return JobStatus("UNKNOWN", source="squeue_unavailable")
        try:
            rows = self.query(["sacct", "-X", "-nP", "-j", jid,
                               "-o", "JobIDRaw,State,ExitCode"])
            matches = [row.split("|") for row in rows.splitlines()
                       if row.split("|")[0] == jid]
            if len(matches) == 1 and len(matches[0]) >= 3:
                _, state, code = matches[0][:3]
                return JobStatus(normalized_state(state), code, "sacct")
        except (Blocked, OSError):
            pass
        return JobStatus("UNKNOWN", source="scheduler")

    def find_submission(self, name: str, since: float) -> str | None:
        ident(name)
        # A unique scheduler name is a correlation ID, not an idempotency key.
        # A negative search cannot prove an earlier submission did not happen.
        ids = set()
        for line in self.query(["squeue", "-h", "-n", name, "-o", "%i|%j"]).splitlines():
            fields = line.split("|")
            if len(fields) == 2 and fields[1] == name:
                ids.add(job_id(fields[0]))
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(since - 300))
        for line in self.query(["sacct", "-X", "-nP", "-S", stamp, "-o",
                                "JobIDRaw,JobName%100"]).splitlines():
            fields = line.split("|")
            if len(fields) >= 2 and fields[1] == name:
                ids.add(job_id(fields[0]))
        if len(ids) > 1:
            raise Blocked("Multiple matching submissions; human reconciliation required")
        return next(iter(ids), None)

    def cancel(self, jid: str) -> None:
        self.query(["scancel", job_id(jid)])


BASE_ENVIRONMENT = [
    'export HOME="${HOME:-$(cd ~ && pwd)}"',
    'export PATH="${PATH:-/usr/local/bin:/usr/bin:/bin}"',
    'if [ -n "${TMPDIR:-}" ]; then export TMPDIR; fi']
# After the explicit exports: srun steps inside the job inherit this environment
# instead of the --export=NONE that sbatch put in SLURM_EXPORT_ENV.
INHERIT_STEPS = "export SLURM_EXPORT_ENV=ALL"


def write_script(path: Path, argv: list[str], *, exports: dict[str, str] | None = None):
    if not argv or any(not isinstance(x, str) or "\0" in x for x in argv):
        raise ValueError("Nonempty argv required")
    from .cluster_key import refuse_secret_export, script_exports
    # Jobs run with --export=NONE: set a minimal, explicit, non-secret environment.
    lines = ["#!/bin/bash", "set -euo pipefail", "umask 077", *BASE_ENVIRONMENT]
    for k, v in {**script_exports(), **(exports or {})}.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise ValueError("Invalid variable name")
        refuse_secret_export(k)
        lines.append(f"export {k}={shlex.quote(v)}")
    lines += [INHERIT_STEPS, "exec " + shlex.join(argv)]
    atomic_bytes(path, ("\n".join(lines) + "\n").encode())
