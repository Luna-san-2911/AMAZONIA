"""Home-side registry, explicit approvals, and acknowledged knowledge transfer."""
from __future__ import annotations

import sys
import time
import uuid
from dataclasses import asdict, replace
from pathlib import Path
from .memory import Vault
from .models import Campaign, Resources
from .remote_transport import Host, Remote
from .storage import Blocked, Store, digest, ident
from .tool_errors import ToolError, hint


def campaign_conflict(store, c, qc_plan):
    """Why Home records forbid dispatching this campaign now; None when they allow it."""
    for dependency in c.depends_on:
        registered = store.get("delegations", dependency)
        if not registered:
            return "Upstream campaign is not registered in Home; submit the dependency first"
        if registered["contract"]["host"] != c.host:
            return "Cross-host dependency requires approved artifact replication; not yet supported"
        if registered.get("status") != "dispatched":
            return "Upstream campaign dispatch is not confirmed"
    old = store.get("delegations", c.id)
    if old and (old["fingerprint"] != c.fingerprint or old.get("qc_plan") != qc_plan):
        return "Campaign/QC approval contract differs"
    return None


class Home:
    def __init__(self, state: Path, vault: Path, *, remote_factory=Remote):
        self.store = Store(state)
        self.vault = Vault(vault, self.store)
        from .ssh_sessions import SSHSessions
        self.ssh_sessions = SSHSessions(self.store)
        self.remote_factory = (lambda host: Remote(host, sessions=self.ssh_sessions)) if remote_factory is Remote else remote_factory
        # Home authority is shared, not a global interactive-session lock.
        # Only first-time initialization needs a serialized registry write.
        record = self.store.get("headquarters", "primary")
        if record is None:
            for attempt in range(40):
                try:
                    with self.store.transaction("headquarters"):
                        record = self.store.get("headquarters", "primary")
                        if record is None:
                            record = {"id": "home-" + uuid.uuid4().hex,
                                      "role": "primary", "created_at": time.time()}
                            self.store.put("headquarters", "primary", record)
                    break
                except Blocked as exc:
                    if (not str(exc).startswith("Busy or unreconciled lock: headquarters")
                            or attempt == 39):
                        raise
                    time.sleep(0.025)
                    record = self.store.get("headquarters", "primary")
                    if record is not None:
                        break
        if not isinstance(record, dict) or record.get("role") != "primary":
            raise Blocked("AMAZONIA Home authority is inconsistent")
        self.headquarters = record

    def host(self, host_id: str) -> Host:
        row = self.store.get("hosts", ident(host_id))
        if not row:
            raise ToolError("UNKNOWN_HOST", "Unknown host", retryable=True, field="host",
                            suggested_tools=("inspect_status",), **hint(host_id, self.host_ids(), loose=False))
        return Host(**row["host"])

    def host_ids(self) -> list[str]:
        return [row["host"]["id"] for row in self.store.items("hosts") if isinstance(row.get("host"), dict)]

    def register_host(self, host: Host, *, roots: list[str], resources: Resources,
                      policy: dict):
        """Install a second base from Home without cluster-side Git access.

        Wheel building is local. Package staging can be repeated safely, but
        an uncertain SLURM submission is never blindly resubmitted.
        """
        with self.store.transaction("host-bootstrap-" + digest(host.id)[:24]):
            return self._register_host(host, roots, resources, policy)

    def _register_host(self, host, roots, resources, policy):
        from .bootstrap_package import build_bundle, runtime_dependency
        host = replace(host, headquarters_id=self.headquarters["id"])
        bundle = build_bundle(self.store, host.revision)
        evidence = {key: bundle[key] for key in
                    ("revision", "sha256", "name", "size_bytes")}
        spec = {"host": asdict(host), "roots": roots,
                "bootstrap": asdict(resources), "policy": policy,
                "bundle": evidence}
        with self.store.transaction("hosts"):
            old = self.store.get("hosts", host.id)
            if old:
                normalized_old = dict(old)
                normalized_old["host"] = asdict(Host(**old["host"]))
                if any(normalized_old.get(key) != value for key, value in spec.items()):
                    raise Blocked("Existing Remote installation approval differs; explicit migration required")
                if old["status"] in {"bootstrap_submitted", "ready"}:
                    return old
                if old["status"] not in {"stage_intent", "stage_uncertain"}:
                    raise Blocked("Bootstrap may have been submitted; reconcile its job before retry")
                row = old
            else:
                row = {**spec, "status": "stage_intent", "created_at": time.time()}
                self.store.put("hosts", host.id, row)
        connection = self.remote_factory(host)
        try:
            dependency = runtime_dependency(self.store, host.revision)
            staged = connection.stage_bundle(bundle)
            staged_dependency = connection.stage_bundle(dependency)
        except Exception:
            with self.store.transaction("hosts"):
                row["status"] = "stage_uncertain"
                self.store.put("hosts", host.id, row)
            raise
        from .remote_egin import home_asset, stage
        try:  # optional: without it the Remote keeps the install-egin path
            staged_egin = stage(connection, home_asset(self.store))
        except Exception as exc:
            print("Prebuilt Egin not staged (" + str(exc) + ")", file=sys.stderr, flush=True)
            staged_egin = None
        with self.store.transaction("hosts"):
            row.update(status="bootstrap_intent", staged_package=staged,
                       staged_dependency=staged_dependency)
            if staged_egin is not None:
                row["staged_egin"] = staged_egin
            self.store.put("hosts", host.id, row)
        try:
            job = connection.bootstrap(resources=resources, roots=roots,
                                       policy=policy, bundle=bundle, dependency=dependency,
                                       **({"egin": staged_egin} if staged_egin else {}))
        except Exception:
            with self.store.transaction("hosts"):
                row["status"] = "bootstrap_uncertain"
                self.store.put("hosts", host.id, row)
            raise
        with self.store.transaction("hosts"):
            row.update(status="bootstrap_submitted", bootstrap_job_id=job)
            self.store.put("hosts", host.id, row)
        return row

    def hosts(self, *, ssh_alias: str | None = None, host_id: str | None = None):
        from .ssh_sessions import SSHCheckFailed
        from .remote_transport import RemoteCheckFailed

        result = []
        rows = [self.store.get("hosts", ident(host_id))] if host_id is not None else self.store.items("hosts")
        for row in rows:
            if row is None:
                raise Blocked("Unknown host")
            host = Host(**row["host"])
            if ssh_alias is not None and host.ssh_alias != ssh_alias:
                continue
            remote = self.remote_factory(host)
            install = row.get("status")
            try:
                status = remote.request("status")
                # _configure can serve status before _discover finishes, even
                # for records older Home versions already marked ready.
                observed = status.get("profile_observed_at") if isinstance(status, dict) else None
                if type(observed) not in (int, float) or not 0 < observed < float("inf"):
                    if install == "ready":
                        install = "discovery_unverified"
                    raise RemoteCheckFailed("discovery_pending",
                                            "Remote is configured, but installation discovery has not completed")
                self.store.put("host_status", host.id, status)
                if install == "bootstrap_submitted":
                    with self.store.transaction("hosts"):
                        current = self.store.get("hosts", host.id)
                        if current == row:
                            self.store.put("hosts", host.id, {**row, "status": "ready",
                                                              "verified_at": time.time()})
                            install = "ready"
                        elif current and current.get("host") == row["host"]:
                            install = current.get("status")
                from .remote_egin import reconcile
                egin = reconcile(self.store, host.id, row["host"], status)
                result.append({"host": host.id, "reachable": True, "revision": host.revision,
                               "role": "Remote", "headquarters": self.headquarters["id"],
                               "status": status, "installation": install, **egin,
                               **({"resource_enforcement": row.get("policy", {}).get("resource_enforcement", "advisory")}
                                  if host.execution_backend == "tmux" else {})})
            except (Blocked, OSError) as exc:
                accounting = None
                bootstrap_job = row.get("bootstrap_job_id")
                if bootstrap_job and install != "ready":
                    try:
                        accounting = remote.bootstrap_status(bootstrap_job)
                    except (Blocked, OSError):
                        accounting = {"state": "UNKNOWN"}
                    if accounting["state"] in {
                            "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY",
                            "NODE_FAIL", "BOOT_FAIL", "DEADLINE", "REVOKED"}:
                        install = "bootstrap_failed"
                    elif accounting.get("success"):
                        install = "bootstrap_completed_unverified"
                reason = exc.reason if isinstance(exc, (SSHCheckFailed, RemoteCheckFailed)) else "status_unconfirmed"
                result.append({"host": host.id, "reachable": False, "revision": host.revision,
                               "check_reason": reason,
                               "installation": install,
                               "bootstrap_job_id": bootstrap_job,
                               "bootstrap_accounting": accounting,
                               "last_verified": self.store.get("host_status", host.id),
                               "error": str(exc)})
        return result

    def submit(self, c: Campaign, *, approved_fingerprint: str, qc_plan: dict | None = None):
        if c.fingerprint != approved_fingerprint:
            raise Blocked("Approval does not match exact campaign")
        remote = self.remote_factory(self.host(c.host))
        if qc_plan is not None:
            from .scientific_qc import QCPlan
            quality = QCPlan.load(qc_plan)
            if quality.campaign != c.id or quality.fingerprint != c.fingerprint:
                raise Blocked("QC requirements differ from the approved campaign")
        with self.store.transaction("campaigns"):
            problem = campaign_conflict(self.store, c, qc_plan)
            if problem:
                raise Blocked(problem)
            old = self.store.get("delegations", c.id)
            if not old:
                self.store.put("delegations", c.id, {"fingerprint": c.fingerprint,
                               "contract": c.record(), "qc_plan": qc_plan,
                               "status": "dispatch_intent"})
        response = remote.request("submit", contract=c.record(),
                                  fingerprint=c.fingerprint, qc_plan=qc_plan)
        self.store.put("delegations", c.id, {"fingerprint": c.fingerprint,
                       "contract": c.record(), "qc_plan": qc_plan,
                       "status": "dispatched", "response": response})
        return response

    def authorize_project(self, grant, fingerprint):
        """One project-wide fingerprinted terminal approval, not per-task prompts."""
        from .project_authorization import authorization_conflict
        if grant.fingerprint != fingerprint:
            raise Blocked("Project authorization fingerprint mismatch")
        self.host(grant.host)
        with self.store.transaction("autonomous-home"):
            existing = self.store.get("autonomous_home_projects", grant.id)
            problem = authorization_conflict(self.store, grant, fingerprint)
            if problem:
                raise Blocked(problem)
            if existing and existing.get("status") != "dispatch_uncertain":
                return existing
            row = existing or {"id": grant.id, "host": grant.host,
                               "fingerprint": fingerprint, "grant": grant.record(),
                               "status": "dispatch_intent"}
            self.store.put("autonomous_home_projects", grant.id, row)
        try:
            response = self.remote_factory(self.host(grant.host)).request(
                "project_start", grant=grant.record(), fingerprint=fingerprint)
        except Exception:
            row["status"] = "dispatch_uncertain"
            self.store.put("autonomous_home_projects", grant.id, row)
            raise
        row.update(status="authorized", remote=response, authorized_at=time.time())
        self.store.put("autonomous_home_projects", grant.id, row)
        return row

    def projects(self, *, refresh=False, connect=False):
        """Read cached owners; explicit refresh collects bounded status and notes."""
        items = self.store.items("autonomous_home_projects")
        errors = {}
        if refresh:
            by_host = {}
            connection_errors = {}
            connected = set()
            for row in items:
                project = row["id"]
                if row["status"] in {"dispatch_intent", "dispatch_uncertain"}:
                    errors[project] = "Project dispatch requires reconciliation"
                    continue  # Never infer a successful deployment from an intent.
                try:
                    host = self.host(row["host"])
                    alias = host.ssh_alias
                    if connect and alias not in connected and self.ssh_sessions.profile(alias):
                        if alias in connection_errors:
                            raise Blocked(connection_errors[alias])
                        try:
                            self.ssh_sessions.connect(alias)
                        except (Blocked, OSError) as exc:
                            connection_errors[alias] = str(exc)[:500]
                            raise
                        connected.add(alias)
                    current = self.remote_factory(host).request("project_status", project=project)
                    self.store.put("autonomous_home_status", project, current)
                    by_host.setdefault(row["host"], set()).add(project)
                    if current.get("status") in {"completed", "cancelled", "failed"}:
                        row["status"] = current["status"]
                        self.store.put("autonomous_home_projects", project, row)
                except (Blocked, OSError) as exc:
                    errors[project] = str(exc)[:500]
                    self.store.put("autonomous_home_warnings", project,
                                   {"status": "remote_unavailable_or_requires_reconciliation"})
            # The existing outbox/ack exchange, not Obsidian files, controls
            # deduplication. Group project IDs by host to avoid extra SSH calls.
            for host, projects in sorted(by_host.items()):
                try:
                    self.sync(host, allowed_projects=projects)
                except (Blocked, OSError, ValueError) as exc:
                    for project in projects:
                        errors[project] = "Status refreshed, but knowledge sync failed: " + str(exc)[:500]
                    self.store.put("autonomous_home_warnings", "memory-" + host,
                                   {"status": "knowledge_needs_reconciliation",
                                    "error_type": type(exc).__name__})
        return [{"id": row["id"], "host": row["host"], "status": row["status"],
                 "last_remote": self.store.get("autonomous_home_status", row["id"], {}),
                 "fingerprint": row["fingerprint"],
                 **({"refresh_error": errors[row["id"]]} if row["id"] in errors else {})}
                for row in items]

    def ecosystem_scorecard(self):
        """Deterministic cross-project efficiency evidence, no speculative model ratings."""
        owners = self.projects(refresh=False)
        states = {}
        results = {"owners": len(owners), "verified_campaigns": 0,
                   "technical_complete": 0, "unresolved_science": 0,
                   "model_turns": 0, "campaign_failures": 0}
        by_model = {}
        for item in owners:
            states[item["status"]] = states.get(item["status"], 0) + 1
            grant = self.store.get("autonomous_home_projects", item["id"], {}).get("grant", {})
            model = grant.get("model", "unregistered")
            current = item["last_remote"]
            model_data = by_model.setdefault(model, {"projects": 0, "turns": 0,
                                                      "qc_passed": 0, "accepted": 0})
            model_data["projects"] += 1
            model_data["turns"] += current.get("model_turns", 0)
            results["model_turns"] += current.get("model_turns", 0)
            if current.get("status") == "waiting_science":
                results["unresolved_science"] += 1
            for campaign in current.get("campaigns", []):
                if campaign.get("status") == "technical_complete":
                    results["technical_complete"] += 1
                elif campaign.get("status") in {"failed", "blocked"}:
                    results["campaign_failures"] += 1
                model_data["qc_passed"] += int(campaign.get("qc_passed") is True)
                validated = (campaign.get("accepted") is True and
                             campaign.get("qc_passed") is True)
                model_data["accepted"] += int(validated)
                results["verified_campaigns"] += int(validated)
        observations = []
        if results["campaign_failures"]:
            observations.append("Review failed campaign receipts and recovery cost")
        if results["unresolved_science"]:
            observations.append("Researcher biological decision required")
        if results["technical_complete"] > results["verified_campaigns"]:
            observations.append("Reconcile independent scientific QC and acceptance")
        return {"source": "cached explicitly refreshed Remote receipts",
                "states": states, "measurements": results, "by_model": by_model,
                "optimization_signals": observations,
                "limitation": "Outcomes are not controlled model benchmarks; no model ranking or scientific verdict"}

    def sync(self, host_id: str, *, allowed_projects: set[str]):
        remote = self.remote_factory(self.host(host_id))
        imported = []
        allowed = {ident(project) for project in allowed_projects}
        # Remote returns only authorized projects and a bounded batch.
        # No raw vault bytes are ever sent from Home to Remote.
        for update in remote.request("knowledge", projects=sorted(allowed), limit=24):
            if ident(update["project"]) not in allowed:
                raise Blocked("Remote supplied knowledge outside the approved project scope")
            receipt = self.vault.import_update(update)
            try:
                from .project_memory import track_remote_import
                track_remote_import(self, update, receipt)
            except (Blocked, OSError, ValueError) as exc:
                # Keep the observation in the Remote outbox until its Home
                # evidence receipt can be indexed. Re-import is idempotent.
                self.store.put("project_memory_warnings", "remote-" + ident(update["id"]),
                               {"source": ident(update["id"]),
                                "status": "projection_needs_reconciliation",
                                "error_type": type(exc).__name__})
                raise
            remote.request("ack", receipt=receipt)
            imported.append(receipt)
        from .telemetry import report_event
        report_event(self.store, "memory_sync", host_id, status="completed",
                     metrics={"knowledge_receipts": len(imported)})
        return imported

    def remember(self, project: str, text: str):
        # Explicitly requested by user, not automatic model-generated facts.
        update = {"id": "user-" + digest([project, text])[:40], "project": project,
                  "source": "researcher", "text": text}
        return self.vault.import_update(update)
