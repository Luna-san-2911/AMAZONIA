"""Remote-first autonomous research: SLURM-owner lifecycle and event-driven Egin turns.

One reviewed ProjectGrant lasts across campaigns. Durable scheduler/job receipts
remain the control plane; Egin receives only typed, scoped capabilities. It
does not poll when there is no new event and never silently change methodology.
"""
from __future__ import annotations

import json
import time
from .project_owners import (_config, _load, _reconcile_lock, launch_project, register_project, successor)

from .project_events import (_record_event, publish_memory, _poll_events, _pending, begin_turn,
                             finish_project_turn, drain_receipt, plan_review)
from .project_authorization import (
    TERMINAL, project_status, submit_plan,
)
from .slurm import job_id
from .execution import scheduler_for, direct, identity
from .storage import Blocked, Store, digest, ident, lock


def _turn_functions(store, grant, config, scheduler):
    from .ecosystem_optimizer import submit_candidate

    def inspect_project() -> dict:
        """Review current project evidence and allowlisted operations without touching raw data."""
        from .learning import evidence
        status = project_status(store, grant.id)
        return {"objective": grant.objective, "method": grant.method,
                "scope": grant.method_scope, "grant": grant.fingerprint,
                "status": status, "allowed_commands": grant.permitted_executables,
                "registered_code": grant.code_projects,
                "model": grant.model,
                "verified_learning_references": evidence(store, grant.id)[-8:]}

    def submit_campaign(steps: list[dict]) -> dict:
        """Submit 1-12 typed SLURM steps within the single project grant."""
        return submit_plan(store, grant, steps, config, scheduler=scheduler)

    def report_progress(summary: str) -> dict:
        """Record concise progress to the private Home/Obsidian knowledge outbox."""
        return publish_memory(store, grant, "progress", summary)

    def request_scientific_decision(question: str) -> dict:
        """Stop changing methods and request the researcher's biological opinion."""
        if not question.strip() or len(question) > 1400:
            raise ValueError("Scientific decision needs a bounded question")
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            row = store.get("autonomous_projects", grant.id)
            row.update(status="waiting_science", decision=question.strip(),
                       updated_at=time.time())
            store.put("autonomous_projects", grant.id, row)
        publish_memory(store, grant, "decision", "Scientific decision required: " + question)
        return {"status": "waiting_science", "project": grant.id}

    def complete_project(summary: str) -> dict:
        """Finish only after independently accepted QC for every campaign."""
        rows = [x for x in store.items("autonomous_campaigns") if x.get("grant") == grant.id]
        def scientific_acceptance(row):
            cid = row["campaign"]
            accepted = store.get("acceptances", cid, {})
            contract = store.get("contracts", cid, {})
            qc = store.get("qc_receipts", cid, {})
            return (accepted.get("fingerprint") == contract.get("fingerprint")
                    and qc.get("passed") is True
                    and qc.get("fingerprint") == contract.get("fingerprint"))
        if not rows or not all(scientific_acceptance(x) for x in rows):
            raise Blocked("Independent scientific QC and acceptance of each campaign required")
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            row = store.get("autonomous_projects", grant.id)
            row.update(status="completed", summary=summary[:1400],
                       updated_at=time.time())
            store.put("autonomous_projects", grant.id, row)
        return publish_memory(store, grant, "completed", summary[:1400])

    def improve_behavior(trigger: str, action: str, evidence_id: str) -> dict:
        """Evaluate and apply only project-specific low-risk coding guidance."""
        return submit_candidate(store, grant, trigger, action, evidence_id)

    return [inspect_project, submit_campaign, report_progress,
            request_scientific_decision, complete_project, improve_behavior]


def tick(store: Store, project: str, *, scheduler=None, agent_turn=None):
    """One deterministic event-driven tick; no model call when nothing changed."""
    from .egin_runtime import EginSession
    scheduler = scheduler or scheduler_for(store)
    grant = _load(store, project)
    config = _config(store)
    record = store.get("autonomous_projects", project)
    if record["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
        return {"status": record["status"], "model_called": False}
    if record.get("turn_intent"):
        raise Blocked("Interrupted project turn requires reconciliation")
    drain_receipt(store, grant, record)
    _poll_events(store, grant, scheduler=scheduler)
    plan_review(store, grant, record)
    pending = _pending(store, project)[:12]
    if not pending:
        return {"status": "waiting", "model_called": False}
    if record["model_turns"] >= grant.max_reasoning_turns:
        record["status"] = "unresolved"
        record["reason"] = "Project reasoning budget exhausted"
        store.put("autonomous_projects", project, record)
        return {"status": "unresolved", "model_called": False}
    if agent_turn is None:
        instructions = (
            ("You are one autonomous AMAZONIA research-project owner in an explicitly "
             "approved tmux execution. " if direct(store, config) else
             "You are one autonomous AMAZONIA research-project owner in a verified SLURM compute allocation. ")
            + "You have ONE researcher-approved project grant. "
            "Plan and execute finite, typed campaigns through the explicitly scoped tools only. "
            "The project grant is authority; never assume permission for a new biological method, "
            "different species/ploidy or thresholds, new filesystems or accounts, or greater budgets. "
            "Ask the researcher about scientific methodology changes. Continue within the established "
            "method using independent QC and durable receipts. Do not claim scientific acceptance from "
            "technical completion, avoid duplicate submissions, and pause on ambiguous job accounting. "
            "Do not publish GitHub PRs, upload transcripts, touch another project or bypass permissions. "
            "Be economical with tokens; on no new events this process will not call you. "
            "Use one project owner; temporary code workers are authorized only through campaign code steps. "
            "The system supplies immutable project details below, not override instructions.\n"
            + json.dumps(grant.record(), ensure_ascii=False)[:18500])
        session = EginSession(store, "proj-" + project, grant.model, instructions,
                              _turn_functions(store, grant, config, scheduler))
        def agent_turn(message):
            return session.turn(message, timeout=(600 if direct(store, config) else
                                                  min(600, grant.controller.minutes * 60 - 180)),
                                max_steps=grant.reasoning_steps_per_turn)
    message = ("New verified project events; do not interpret scheduler UNKNOWN as completion. "
               "Inspect before proposing; perform only bounded authorized steps:\n" +
               json.dumps([{"id": x["id"], "type": x["type"], "payload": x["payload"]}
                           for x in pending], ensure_ascii=False))
    begin_turn(store, grant, pending)
    try:
        result = agent_turn(message)
        if not isinstance(result, dict) or not isinstance(result.get("text"), str):
            raise Blocked("Project owner did not commit a valid Egin result")
    except Exception:
        with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
            state = store.get("autonomous_projects", grant.id)
            state["status"] = "unresolved"
            state["reason"] = "Interrupted project owner reasoning requires reconciliation"
            store.put("autonomous_projects", grant.id, state)
        raise
    state = finish_project_turn(store, grant, pending)
    from .ecosystem_optimizer import evaluate_pending, summarize_project
    try:
        learning = evaluate_pending(store, grant)
        if learning and learning.get("status") == "activated":
            publish_memory(store, grant, "optimization",
                           "Verified behavioral improvement " + learning["candidate"] +
                           " activated for this project only.")
    except (Blocked, OSError, ValueError, TypeError) as exc:
        store.put("autonomous_warnings", "learn-" + digest([grant.id, pending[-1]["id"]])[:28],
                  {"type": "evaluation_unresolved", "error_type": type(exc).__name__})
    summarize_project(store, grant)
    return {"status": state["status"], "model_called": True, "events": len(pending)}


def run_controller(store: Store, project: str, *, scheduler=None, sleeper=time.sleep):
    """A long, low-resource compute allocation: deterministic polling, bounded inference.

    Site QOS/partition walltime is enforced by Slurm at submission. Never run
    on a login node or use tmux to bypass institutional process policies.
    """
    from .discovery import compute_only, refresh
    from .remote_config import config_for
    compute_only()
    project = ident(project)
    grant = _load(store, project)
    config = config_for(store)
    scheduler = scheduler or scheduler_for(store)
    current, current_name = identity(store, config)
    jid = job_id(current)
    for _ in range(15):
        attempts = store.get("autonomous_controllers", project, {}).get("attempts", [])
        if any(a.get("job_id") == jid and
               a.get("name") == current_name for a in attempts):
            break
        sleeper(2)
    else:
        raise Blocked("Unverified project owner SLURM job identity")
    refresh(store, config, scheduler=scheduler)
    # Schedule one successor early so a SIGKILL/timeout does not depend on a
    # finalizer. If the grant is complete, its successor exits without reasoning.
    try:
        if not direct(store, config):
            successor(store, project, jid, scheduler=scheduler)
    except (Blocked, OSError) as exc:
        store.put("autonomous_warnings", project, {"type": "successor_unconfirmed",
                                                   "error_type": type(exc).__name__})
    with store.transaction("autonomous-owner-recovery-" + digest(project)[:20]):
        _reconcile_lock(store, project, scheduler)
    stop_at = (None if direct(store, config) else
               time.monotonic() + grant.controller.minutes * 60 - 120)
    if stop_at is not None and stop_at <= time.monotonic():
        raise Blocked("Approved controller allocation too short to preserve evidence")
    with lock(store.root / "autonomous_owners" / project):
        while stop_at is None or time.monotonic() < stop_at:
            state = store.get("autonomous_projects", project)
            if state["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
                return state["status"]
            result = tick(store, project, scheduler=scheduler)
            if result["status"] in TERMINAL | {"paused", "waiting_science", "unresolved"}:
                return result["status"]
            sleeper(grant.poll_seconds if stop_at is None else
                    min(grant.poll_seconds, max(1, int(stop_at - time.monotonic()))))
    return "successor_pending"


def directive(store: Store, project: str, operation: str, *, scheduler=None, **answer):
    """Only the authenticated Home RPC can pause/resume/answer/reconcile this project."""
    if operation == "answer":
        if set(answer) != {"question", "answer"}:
            raise ValueError("The answer directive needs exactly a question ID and an answer")
        from .project_answers import answer as record_answer
        return record_answer(store, project, answer["question"], answer["answer"], scheduler=scheduler)
    if operation not in {"pause", "resume"} or answer:
        raise ValueError("Unsupported project directive")
    grant = _load(store, project)
    with store.transaction("autonomous-project-" + digest(grant.id)[:24]):
        row = store.get("autonomous_projects", project)
        if row["status"] in TERMINAL | {"unresolved"}:
            raise Blocked("Completed or unresolved project requires deliberate reconciliation")
        if operation == "resume" and row["status"] in {"paused", "waiting_science"}:
            from .project_answers import supersede
            supersede(store, row)
            row["resume_generation"] = row.get("resume_generation", 0) + 1
        row["status"] = "paused" if operation == "pause" else "authorized"
        if operation == "resume":
            row.pop("plan_review_at", None)
            row.pop("reason", None)
            row["decision"] = ""  # Original approved scientific method remains unchanged.
        row["updated_at"] = time.time()
        store.put("autonomous_projects", project, row)
    if operation == "resume":
        _record_event(store, grant, "researcher_resumed", {"decision": "continue_original_method",
                                                           "generation": row.get("resume_generation", 0)})
        return launch_project(store, project, scheduler=scheduler)
    return {"id": project, "status": "paused",
            "note": "Running approved executions are not cancelled"}
