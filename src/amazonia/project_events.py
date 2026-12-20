"""Idempotent project events and scheduler observation cursors."""
import time

from .storage import Blocked, digest
from .task_runtime import advance, task_state


def _record_event(store, grant, kind, data):
    """Idempotent facts, no raw logs or private datasets in the event queue."""
    fingerprint = digest([grant.fingerprint, kind, data])
    key = "ev-" + fingerprint[:40]
    with store.transaction("autonomous-events-" + digest(grant.id)[:24]):
        existing = store.get("autonomous_events", key)
        if existing:
            return existing
        event = {"id": key, "project": grant.id, "type": kind,
                 "payload": data, "observed_at": time.time(), "handled": False}
        store.put("autonomous_events", key, event)
    return event


def publish_memory(store, grant, category, summary):
    """Send bounded project notes to Home's existing acknowledged knowledge outbox."""
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 1600:
        raise ValueError("Project progress must be concise")
    if not isinstance(category, str) or category not in {
            "progress", "decision", "completed", "optimization"}:
        raise ValueError("Unknown project progress category")
    row = {"project": grant.id, "source": grant.host, "category": category,
           "text": summary.strip(), "outcome": "observed"}
    key = "k-" + digest([grant.fingerprint, row])[:40]
    row["id"] = key
    with store.transaction("knowledge"):
        if not store.get("knowledge_ack", key) and not store.get("knowledge_outbox", key):
            store.put("knowledge_outbox", key, row)
    return {"outbox": key, "category": category}


def _poll_events(store, grant, *, scheduler):
    from .memory import Vault
    from .project_memory import observe
    observations = []
    rows = [x for x in store.items("autonomous_campaigns") if x.get("grant") == grant.id]
    for row in rows:
        cid = row["campaign"]
        runtime = store.get("states", cid, {})
        plan = store.get("qc_jobs", cid, {})
        result = {"campaign": cid, "execution": runtime.get("status", "planned")}
        if plan.get("job_id"):
            status = scheduler.status(plan["job_id"])
            result["qc_scheduler"] = status.state
            result["qc_scheduler_success"] = status.success
        receipt = store.get("qc_receipts", cid, {})
        result["qc_passed"] = receipt.get("passed") is True
        result["accepted"] = bool(store.get("acceptances", cid))
        key = "status-" + digest([grant.id, cid])[:32]
        previous = store.get("autonomous_observations", key, {})
        if previous.get("observation", previous) != result:
            generation = previous.get("generation", 0) + 1
            # Publish first. A retry uses the same event key until the cursor advances.
            _record_event(store, grant, "campaign_changed", {**result, "generation": generation})
            store.put("autonomous_observations", key, {"observation": result, "generation": generation})
            observations.append(result)
            # Independent QC is numeric evidence, not final biological acceptance.
            if result["qc_passed"] and result.get("qc_scheduler_success"):
                try:
                    observe(Vault(store.root / "remote_learning_vault", store),
                            grant.id, "remote:" + cid, "campaign", "campaign:" + cid,
                            "verified", independently_verified=True, evidence="qc:" + cid)
                except (Blocked, OSError):
                    store.put("autonomous_warnings", cid, {"kind": "learning_view_reconciliation"})
    if not rows:
        _record_event(store, grant, "project_authorized",
                      {"grant": grant.fingerprint})
    return observations


def _pending(store, project):
    return sorted((x for x in store.items("autonomous_events")
                   if x.get("project") == project and x.get("handled") is False),
                  key=lambda x: (x["observed_at"], x["id"]))


def begin_turn(store, grant, pending):
    """Charge the turn before invoking the model, so a lost response cannot reset its budget."""
    with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
        state = store.get("autonomous_projects", grant.id)
        if state["status"] not in {"authorized", "running", "waiting"}:
            raise Blocked("Project is no longer active")
        if state.get("turn_intent"):
            raise Blocked("Interrupted project turn requires reconciliation")
        ids = [item["id"] for item in pending]
        state["turn_intent"] = ids
        state["model_turns"] += 1
        state["task"] = task_state(ids, constraints={"grant": grant.fingerprint}, criteria=["event_receipt"])
        advance(state["task"], "acting")
        store.put("autonomous_projects", grant.id, state)


def finish_project_turn(store, grant, pending):
    """Commit the receipt before consuming events. The cursor survives a partial drain."""
    with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
        state = store.get("autonomous_projects", grant.id)
        state["consumed_events"] = state.pop("turn_intent")
        state["last_event"] = pending[-1]["id"]
        state["updated_at"] = time.time()
        advance(state["task"], "completed", evidence=state["last_event"], satisfied=["event_receipt"])
        if state["status"] in {"authorized", "running", "waiting"}:
            state["status"] = "waiting"
            campaigns = any(row.get("grant") == grant.id for row in store.items("autonomous_campaigns"))
            if campaigns:
                state.pop("plan_review_at", None)
            elif any(item["type"] == "plan_required" for item in pending):
                state.update(status="paused", reason="No campaign or decision after a bounded planning retry")
                state.pop("plan_review_at", None)
            else:
                state["plan_review_at"] = state["updated_at"] + grant.poll_seconds
        store.put("autonomous_projects", grant.id, state)
    drain_receipt(store, grant, state)
    return state


def drain_receipt(store, grant, state):
    if not state.get("consumed_events"):
        return
    with store.transaction("autonomous-events-" + digest(grant.id)[:24]):
        for key in state["consumed_events"]:
            item = store.get("autonomous_events", key)
            if item and item["handled"] is False:
                item.update(handled=True, completed_at=state["updated_at"])
                store.put("autonomous_events", key, item)


def plan_review(store, grant, state):
    if (state.get("plan_review_at", float("inf")) <= time.time()
            and not any(row.get("grant") == grant.id for row in store.items("autonomous_campaigns"))):
        _record_event(store, grant, "plan_required", {
            "after": state["last_event"],
            "next": "Submit a bounded plan under the existing grant or request a researcher decision."})
