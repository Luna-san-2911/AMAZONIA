"""Checkpointed deterministic DAG runner.

Approved commands are trusted user-authorized programs, not sandboxed by this
module. A completed DAG means technical completion, never scientific acceptance.
"""
from __future__ import annotations

import time
from dataclasses import asdict, replace
from pathlib import Path
from . import __version__
from .models import Campaign, Step, Resources
from .registry import Registry
from .slurm import Slurm, write_script, ACTIVE
from .execution import scheduler_for
from .storage import Blocked, Store, contained, digest, lock, write_json, checksum


def approve(store: Store, c: Campaign, roots: list[str]) -> dict:
    if c.version != __version__:
        raise Blocked("Campaign runtime version mismatch")
    # Hold immutable contracts in a separate category; acceptance must be
    # invoked by the trusted control plane, not by an LLM tool.
    # Validate authorization scope without writing the workspace.
    reg = Registry(store, roots)
    workspace = reg.path(c.workspace)
    if workspace in reg.roots:
        raise Blocked("Campaign must use a dedicated subdirectory")
    with store.transaction("contracts"):
        # Reject cycles among known campaigns, including forward references.
        graph = {r["contract"]["id"]: set(r["contract"].get("depends_on", []))
                 for r in store.items("contracts")}
        graph[c.id] = set(c.depends_on)
        visiting, done = set(), set()
        def visit(node):
            if node in visiting:
                raise Blocked("Cyclic campaign dependency")
            if node in done:
                return
            visiting.add(node)
            for dep in graph.get(node, ()):
                visit(dep)
            visiting.remove(node)
            done.add(node)
        for node in graph:
            visit(node)
        old = store.get("contracts", c.id)
        rec = {"contract": c.record(), "fingerprint": c.fingerprint}
        if old and old != rec:
            raise Blocked("Existing campaign has a different contract")
        if not old:
            store.put("contracts", c.id, rec)
    return rec


def load_contract(store: Store, campaign_id: str) -> Campaign:
    rec = store.get("contracts", campaign_id)
    if not rec:
        raise Blocked("No approved campaign")
    c = Campaign.load(rec["contract"])
    if c.fingerprint != rec["fingerprint"] or c.version != __version__:
        raise Blocked("Contract fingerprint or runtime version mismatch")
    return c


class Runner:
    def __init__(self, store: Store, campaign: Campaign, config: dict,
                 scheduler: Slurm | None = None):
        self.store = store
        self.c = campaign
        self.scheduler = scheduler or scheduler_for(store, config)
        self.config = config
        self.registry = Registry(store, config["roots"])
        self.state = store.get("states", campaign.id, {
            "id": campaign.id, "fingerprint": campaign.fingerprint,
            "status": "planned", "steps": {}, "artifacts": [], "updated_at": 0})
        if self.state["fingerprint"] != campaign.fingerprint:
            raise Blocked("Checkpoint contract mismatch")
        self.last_logged_status = self.state["status"]

    def save(self, status: str | None = None, reason: str | None = None):
        if status:
            self.state["status"] = status
        self.state["reason"] = reason
        self.state["updated_at"] = time.time()
        self.store.put("states", self.c.id, self.state)
        if self.last_logged_status != self.state["status"]:
            from .telemetry import report_event
            report_event(self.store, "campaign_state", self.c.id,
                         status=self.state["status"],
                         metrics={"attempts": len(self.attempts())})
            self.last_logged_status = self.state["status"]

    def dependencies_ready(self):
        for cid in self.c.depends_on:
            state = self.store.get("states", cid)
            # Technical completion does not grant scientific approval.
            acceptance = self.store.get("acceptances", cid)
            if (not state or state["status"] != "technical_complete"
                or not acceptance or acceptance["fingerprint"] != state["fingerprint"]):
                return False
        return True

    def attempts(self):
        return [a for rec in self.state["steps"].values() for a in rec["attempts"]]

    def qc_reserved(self):
        """Preserve one upfront approved QC allocation until it is submitted."""
        plan = self.store.get("qc_plans", self.c.id)
        if not plan or self.store.get("qc_jobs", self.c.id):
            return (0, 0)
        res = plan["resources"]
        return res["cpus"] * res["minutes"], res["gpus"] * res["minutes"]

    def spend(self):
        cpu = sum(a["resources"]["cpus"] * a["resources"]["minutes"] for a in self.attempts())
        gpu = sum(a["resources"]["gpus"] * a["resources"]["minutes"] for a in self.attempts())
        for record in self.state["steps"].values():
            for check in record.get("preflights", []):
                cpu += check["resources"]["cpus"] * check["resources"]["minutes"]
                gpu += check["resources"]["gpus"] * check["resources"]["minutes"]
        # Include registered controller and independent QC allocations.
        # The separately reserved (but unsent) QC allocation is accounted in
        # admission logic, not double-charged here.
        quality = self.store.get("qc_jobs", self.c.id)
        if quality:
            cpu += quality["resources"]["cpus"] * quality["resources"]["minutes"]
            gpu += quality["resources"]["gpus"] * quality["resources"]["minutes"]
        for a in self.store.get("controllers", self.c.id, {"attempts": []})["attempts"]:
            cpu += a["resources"]["cpus"] * a["resources"]["minutes"]
            gpu += a["resources"]["gpus"] * a["resources"]["minutes"]
        return cpu, gpu

    def profile(self):
        data = self.store.get("host", "profile")
        if not data or time.time() - data["scheduler"]["observed_at"] > self.config["policy"].get("profile_ttl_seconds", 86400):
            raise Blocked("Cluster profile missing/stale; refresh on compute node")
        return data["scheduler"]

    def submit(self, step: Step, rec: dict, resources: Resources):
        """Serialize the capacity decision and persistent submit intent.

        This is a per-host shared-store lock; the site's filesystem must
        provide the documented atomic mkdir semantics before deployment.
        """
        with self.store.transaction("host-job-capacity"):
            from .capacity import assert_capacity
            try:
                assert_capacity(self.store, self.config, self.scheduler)
            except Blocked as exc:
                if "capacity is exhausted" in str(exc):
                    # A finite pending step is retried next controller tick.
                    return
                raise
            return self._submit_admitted(step, rec, resources)

    def submit_preflight(self, step: Step, rec: dict):
        """Reserve and submit a small, explicitly budgeted compatibility check."""
        from .preflight import runtime_key
        resources = step.preflight_resources
        with self.store.transaction("host-job-capacity"):
            from .capacity import assert_capacity
            try:
                assert_capacity(self.store, self.config, self.scheduler)
            except Blocked as exc:
                if "capacity is exhausted" in str(exc):
                    return
                raise
            cpu, gpu = self.spend()
            qc_cpu, qc_gpu = self.qc_reserved()
            production = Resources(**rec["next_resources"]) if rec["status"] == "retry" else step.resources
            if (cpu + qc_cpu + resources.cpus * resources.minutes
                    + production.cpus * production.minutes > self.c.max_cpu_minutes
                    or gpu + qc_gpu + resources.gpus * resources.minutes
                    + production.gpus * production.minutes > self.c.max_gpu_minutes):
                rec["status"] = "failed"
                rec["reason"] = "Insufficient campaign budget for compute preflight"
                self.save()
                return
            self.scheduler.validate(resources, self.profile(), self.config["policy"])
            number = len(rec.get("preflights", [])) + 1
            work = contained(Path(self.c.workspace), Path("preflights") / step.id / f"check-{number:03d}")
            if work.exists():
                raise Blocked("Existing preflight attempt requires reconciliation")
            work.mkdir(parents=True)
            script = work / ".amazonia-preflight.sh"
            command = [self.config["python"], "-m", "amazonia.cli", "_preflight",
                       "--state", str(self.store.root), "--campaign", self.c.id,
                       "--step", step.id]
            write_script(script, command)
            name = "azp-" + digest([self.c.fingerprint, step.id, number])[:28]
            check = {"number": number, "name": name, "started_at": time.time(),
                     "resources": asdict(resources), "work": str(work),
                     "runtime": runtime_key(step, rec),
                     "dependency_recovery": rec.get("next_dependency_recovery"),
                     "status": "submitting", "job_id": None}
            rec.setdefault("preflights", []).append(check)
            rec["status"] = "preflight_active"
            self.save("running")
            check["job_id"] = self.scheduler.submit(
                name=name, resources=resources, cwd=work, script=script,
                log=work / ".amazonia-preflight.log", profile=self.profile(),
                policy=self.config["policy"])
            check["status"] = "submitted"
            self.save()

    def poll_preflight(self, step: Step, rec: dict):
        """Accept only successful scheduler accounting and matching checks."""
        from .preflight import receipt_matches
        from .storage import read_json
        check = rec["preflights"][-1]
        if not check.get("job_id"):
            found = self.scheduler.find_submission(check["name"], check["started_at"])
            if not found:
                raise Blocked("Uncertain preflight submission; reconcile first")
            check["job_id"] = found
            self.save()
        status = self.scheduler.status(check["job_id"])
        check["scheduler_state"] = status.state
        check["exit_code"] = status.exit_code
        check["source"] = status.source
        unresolved = not status.terminal and status.state not in ACTIVE
        check["unknown_streak"] = check.get("unknown_streak", 0) + 1 if unresolved else 0
        self.save()
        if check["unknown_streak"] >= 3:
            raise Blocked("Preflight accounting unresolved; production remains blocked")
        if not status.terminal:
            return
        check["status"] = "terminal"
        receipt = read_json(Path(check["work"]) / "preflight-receipt.json", {})
        if status.success and receipt_matches(self.c, step, rec, check, receipt):
            rec["verified_preflight"] = receipt
            rec["status"] = "pending" if not rec.get("attempts") else "retry"
        else:
            # Retry only explicit, preapproved missing-dependency alternatives.
            # A successfully completed scheduler job with a malformed receipt is
            # NOT an opportunity to install new software.
            alternative = None
            if status.state == "FAILED" and step.software_recovery:
                from .dependency_recovery import choose
                alternative = choose(step.software_recovery,
                                     Path(check["work"]) / ".amazonia-preflight.log",
                                     rec.get("preflights", []))
            if alternative is not None and len(rec["preflights"]) < step.max_attempts:
                rule = step.software_recovery[alternative]
                install_minutes = ((rule["recipe"]["timeout"] + 59) // 60 + 1
                                   if "recipe" in rule else 0)
                if install_minutes + 1 <= step.preflight_resources.minutes:
                    check["recovery_reason"] = "approved missing dependency"
                    rec["next_dependency_recovery"] = alternative
                    rec["status"] = "retry" if rec.get("attempts") else "pending"
                else:
                    rec["status"] = "failed"
                    rec["reason"] = "Approved installation exceeds preflight allocation"
            else:
                rec["status"] = "failed"
                rec["reason"] = "Compute preflight failed or receipt invalid; production not submitted"
        self.save()

    def _submit_admitted(self, step: Step, rec: dict, resources: Resources):
        if step.preflight_tests:
            from .preflight import receipt_matches
            preflight = (rec.get("preflights") or [None])[-1]
            if not preflight or not receipt_matches(self.c, step, rec, preflight, rec.get("verified_preflight")):
                raise Blocked("Production submission requires a verified compute preflight")
        cpu, gpu = self.spend()
        qc_cpu, qc_gpu = self.qc_reserved()
        if (cpu + resources.cpus*resources.minutes + qc_cpu > self.c.max_cpu_minutes
                or gpu + resources.gpus*resources.minutes + qc_gpu > self.c.max_gpu_minutes):
            rec["status"] = "failed"
            rec["reason"] = "Campaign resource budget exhausted"
            self.save()
            return
        self.scheduler.validate(resources, self.profile(), self.config["policy"])
        attempt = len(rec["attempts"]) + 1
        work = contained(Path(self.c.workspace), Path("steps") / step.id / f"attempt-{attempt:03d}")
        if work.exists():
            raise Blocked("Attempt directory already exists; reconcile")
        work.mkdir(parents=True)
        # A downstream job obtains explicit versioned input receipts, rather
        # than consuming a mutable 'latest' symlink.
        upstream = [a for a in self.state["artifacts"] if a["step"] in step.depends]
        for item in upstream:
            path = self.registry.path(item["path"])
            if not path.is_file() or checksum(path) != item["sha256"]:
                raise Blocked("Upstream artifact changed")
        external = [self.registry.artifact(x) for x in self.c.input_artifacts]
        manifest = work / ".amazonia-inputs.json"
        write_json(manifest, external + upstream)
        script = work / ".amazonia-job.sh"
        command = step.argv
        if step.software_environment and not rec.get("next_dependency_recovery"):
            from .software import validated_invocation
            command = [*validated_invocation(self.store, step.software_environment), *command]
        if step.kind == "code":
            command = [self.config["python"], "-m", "amazonia.cli", "_agent_step",
                       "--state", str(self.store.root), "--campaign", self.c.id,
                       "--step", step.id]
        recovery = rec.get("next_dependency_recovery")
        if recovery is not None:
            command = [self.config["python"], "-m", "amazonia.cli", "_recover_dependency",
                       "--state", str(self.store.root), "--campaign", self.c.id,
                       "--step", step.id]
        write_script(script, command, exports={"AMAZONIA_INPUTS": str(manifest)})
        name = "az-" + digest([self.c.fingerprint, step.id, attempt])[:28]
        a = {"number": attempt, "name": name, "started_at": time.time(),
             "resources": asdict(resources), "work": str(work),
             "status": "submitting", "job_id": None}
        if recovery is not None:
            a["dependency_recovery"] = recovery
        # A durable submit intent precedes ALL scheduler side effects.
        rec["attempts"].append(a)
        rec["status"] = "active"
        self.save("running")
        a["job_id"] = self.scheduler.submit(
            name=name, resources=resources, cwd=work, script=script,
            log=work / ".amazonia-job.log", profile=self.profile(),
            policy=self.config["policy"])
        a["status"] = "submitted"
        self.save()

    def finish_step(self, step: Step, rec: dict, a: dict):
        work = Path(a["work"])
        paths = []
        for item in step.outputs:
            raw = work / item
            if raw.is_symlink():
                rec["status"] = "failed"
                rec["reason"] = "Symlink output"
                self.save()
                return
            path = contained(work, item)
            if not path.is_file() or path.stat().st_size == 0:
                rec["status"] = "failed"
                rec["reason"] = f"Missing or empty output: {item}"
                self.save()
                return
            paths.append((item, path))
        for item, path in paths:
            key = "a-" + digest([self.c.fingerprint, step.id, item])[:40]
            artifact = self.registry.publish(self.c, key, path)
            artifact["step"] = step.id
            if not any(x["id"] == key for x in self.state["artifacts"]):
                self.state["artifacts"].append(artifact)
        rec["status"] = "complete"
        self.save()

    def poll(self, step: Step, rec: dict):
        a = rec["attempts"][-1]
        if not a["job_id"]:
            jid = self.scheduler.find_submission(a["name"], a["started_at"])
            if not jid:
                raise Blocked("Uncertain submission; do not submit another job")
            a["job_id"] = jid
            self.save()
        status = self.scheduler.status(a["job_id"])
        a["scheduler_state"] = status.state
        a["exit_code"] = status.exit_code
        a["source"] = status.source
        # Slurm may expose PREEMPTED or an unknown future state even with
        # --no-requeue; neither must poll forever as if it were RUNNING.
        unresolved = not status.terminal and status.state not in ACTIVE
        a["unknown_streak"] = a.get("unknown_streak", 0) + 1 if unresolved else 0
        self.save()
        if a["unknown_streak"] >= 3:
            raise Blocked("Scheduler status unresolved for three consecutive polls; verify accounting before resuming")
        if not status.terminal:
            return
        a["status"] = "terminal"
        if status.success:
            self.finish_step(step, rec, a)
            return
        previous = Resources(**a["resources"])
        next_resources = None
        if status.state == "OUT_OF_MEMORY" and step.max_memory_mb:
            value = min(previous.memory_mb * 2, step.max_memory_mb)
            if value > previous.memory_mb:
                next_resources = replace(previous, memory_mb=value)
        elif status.state == "TIMEOUT" and step.max_minutes:
            value = min(previous.minutes * 2, step.max_minutes)
            if value > previous.minutes:
                next_resources = replace(previous, minutes=value)
        elif status.state in {"NODE_FAIL", "BOOT_FAIL"}:
            next_resources = previous
        elif status.state == "FAILED" and step.software_recovery:
            from .dependency_recovery import choose
            alternative = choose(step.software_recovery,
                                 Path(a["work"]) / ".amazonia-job.log",
                                 rec["attempts"])
            if alternative is not None:
                rule = step.software_recovery[alternative]
                extra = ((rule["recipe"]["timeout"] + 59) // 60 + 1
                         if "recipe" in rule else 0)
                minutes = max(previous.minutes, step.resources.minutes + extra)
                if minutes <= (step.max_minutes or step.resources.minutes):
                    next_resources = replace(previous, minutes=minutes)
                    rec["next_dependency_recovery"] = alternative
                    a["recovery_reason"] = "explicit missing dependency"
        if next_resources and len(rec["attempts"]) < step.max_attempts:
            rec.pop("verified_preflight", None)
            rec["status"] = "retry"
            rec["next_resources"] = asdict(next_resources)
        else:
            rec["status"] = "failed"
            rec["reason"] = f"Job {status.state} ({status.exit_code}); no authorized retry"
        self.save()

    def tick(self) -> str:
        if self.state["status"] in {"technical_complete", "failed", "cancelled"}:
            self.registry.release(self.c, verified_terminal=True)
            return self.state["status"]
        if self.state["status"] == "blocked":
            # A human must authorize a reconciled resumption.
            return "blocked"
        if not self.dependencies_ready():
            self.save("waiting_dependency")
            return self.state["status"]
        self.registry.reserve(self.c)
        # Observe preflights before dispatching production work.
        for step in self.c.steps:
            rec = self.state["steps"].setdefault(step.id, {"status": "pending", "attempts": []})
            if rec["status"] == "preflight_active":
                self.poll_preflight(step, rec)
        # Poll existing jobs first, including when an independent branch failed.
        for step in self.c.steps:
            rec = self.state["steps"].setdefault(step.id, {"status": "pending", "attempts": []})
            if rec["status"] == "active":
                self.poll(step, rec)
        records = self.state["steps"]
        active = sum(r["status"] in {"active", "preflight_active"} for r in records.values())
        if all(r["status"] == "complete" for r in records.values()):
            self.save("technical_complete")
            self.registry.release(self.c, verified_terminal=True)
            return self.state["status"]
        if any(r["status"] == "failed" for r in records.values()):
            # Do not release reservations while another submitted job is active.
            self.save("draining" if active else "failed", "At least one step failed")
            if not active:
                self.registry.release(self.c, verified_terminal=True)
            return self.state["status"]
        # Stop new submissions on a pause request; observe existing jobs.
        if self.store.get("directives", self.c.id, {}).get("pause"):
            self.save("paused")
            return self.state["status"]
        for step in self.c.steps:
            rec = records[step.id]
            if rec["status"] not in {"pending", "retry"}:
                continue
            if active >= self.c.max_parallel:
                break
            if any(records[d]["status"] != "complete" for d in step.depends):
                continue
            resources = Resources(**rec["next_resources"]) if rec["status"] == "retry" else step.resources
            if step.preflight_tests:
                from .preflight import receipt_matches
                check = (rec.get("preflights") or [None])[-1]
                if not check or not receipt_matches(self.c, step, rec, check, rec.get("verified_preflight")):
                    self.submit_preflight(step, rec)
                else:
                    self.submit(step, rec, resources)
            else:
                self.submit(step, rec, resources)
            if rec["status"] in {"active", "preflight_active"}:
                active += 1
            if rec["status"] == "failed":
                break
        if any(r["status"] == "failed" for r in records.values()):
            self.save("draining" if active else "failed", "At least one step failed")
            if not active:
                self.registry.release(self.c, verified_terminal=True)
            return self.state["status"]
        self.save("running")
        return self.state["status"]


def controller(store: Store, campaign_id: str, config: dict, *,
               scheduler: Slurm | None = None, seconds: int = 60,
               max_ticks: int | None = None) -> str:
    c = load_contract(store, campaign_id)
    # A crashed controller leaves an explicit unreconciled lock, rather than
    # allowing another process to race a potentially live owner.
    # Each successor first verifies the previous scheduler owner is terminal.
    # Fail-closed lock acquisition prevents concurrent campaign controllers.
    with lock(store.root / "owners" / c.id):
        runner = Runner(store, c, config, scheduler)
        n = 0
        while True:
            try:
                status = runner.tick()
            except (Blocked, OSError) as exc:
                runner.save("blocked", str(exc))
                return "blocked"
            n += 1
            if status in {"technical_complete", "failed", "paused", "cancelled", "blocked"}:
                return status
            if max_ticks is not None and n >= max_ticks:
                return status
            time.sleep(max(30, seconds))
