"""Home-side registry, explicit approvals, and acknowledged knowledge transfer."""
from __future__ import annotations

import time
from pathlib import Path
from .memory import Vault
from .models import Campaign, Resources
from .remote import Host, Remote
from .storage import Blocked, Store, digest, ident


class Home:
    def __init__(self, state: Path, vault: Path, *, remote_factory=Remote):
        self.store = Store(state)
        self.vault = Vault(vault, self.store)
        self.remote_factory = remote_factory

    def host(self, host_id: str) -> Host:
        row = self.store.get("hosts", ident(host_id))
        if not row:
            raise Blocked("Unknown host")
        return Host(**row["host"])

    def register_host(self, host: Host, *, roots: list[str], resources: Resources,
                      policy: dict):
        from dataclasses import asdict
        spec = {"host": asdict(host), "roots": roots,
                "bootstrap": asdict(resources), "policy": policy}
        with self.store.transaction("hosts"):
            old = self.store.get("hosts", host.id)
            if old:
                raise Blocked("Host already registered; reconcile prior bootstrap before retry")
            row = {**spec, "status": "bootstrap_intent", "created_at": time.time()}
            self.store.put("hosts", host.id, row)
        job = self.remote_factory(host).bootstrap(resources=resources, roots=roots, policy=policy)
        row.update(status="bootstrap_submitted", bootstrap_job_id=job)
        self.store.put("hosts", host.id, row)
        return row

    def hosts(self):
        result = []
        for row in self.store.items("hosts"):
            host = Host(**row["host"])
            try:
                status = self.remote_factory(host).request("status")
                self.store.put("host_status", host.id, status)
                result.append({"host": host.id, "reachable": True, "status": status})
            except (Blocked, OSError) as exc:
                result.append({"host": host.id, "reachable": False,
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
            for dependency in c.depends_on:
                registered = self.store.get("delegations", dependency)
                if not registered:
                    raise Blocked("Upstream campaign is not registered in Home; submit the dependency first")
                if registered["contract"]["host"] != c.host:
                    raise Blocked("Cross-host dependency requires approved artifact replication; not yet supported")
                if registered.get("status") != "dispatched":
                    raise Blocked("Upstream campaign dispatch is not confirmed")
            old = self.store.get("delegations", c.id)
            if old and (old["fingerprint"] != c.fingerprint
                        or old.get("qc_plan") != qc_plan):
                raise Blocked("Campaign/QC approval contract differs")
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

    def sync(self, host_id: str, *, allowed_projects: set[str]):
        remote = self.remote_factory(self.host(host_id))
        imported = []
        for update in remote.request("knowledge"):
            if update["project"] not in allowed_projects:
                continue
            receipt = self.vault.import_update(update)
            remote.request("ack", receipt=receipt)
            imported.append(receipt)
        from .telemetry import append_event
        append_event(self.store, "memory_sync", host_id, status="completed",
                     metrics={"knowledge_receipts": len(imported)})
        return imported

    def remember(self, project: str, text: str):
        # Explicitly requested by user, not automatic model-generated facts.
        update = {"id": "user-" + digest([project, text])[:40], "project": project,
                  "source": "researcher", "text": text}
        return self.vault.import_update(update)
