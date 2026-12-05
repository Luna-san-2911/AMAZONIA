"""Human-approved control plane.

The agent may create proposals but cannot execute them. Approval is parsed
only by the terminal's trusted input loop. External effects are recorded
before execution; an interrupted effect is never automatically replayed.
"""
from __future__ import annotations

import time
import uuid
from .storage import Blocked, canonical, digest, ident
from .models import Campaign, Resources
from .remote import Host

ACTIONS = {
    "register_host", "register_project", "register_remote_project", "register_input", "submit_campaign", "resume_campaign",
    "pause_campaign", "sync_memory", "remember", "set_visualization",
    "code_task", "test_worktree", "preview_worktree", "publish_worktree", "install_software",
    "search_literature", "search_repositories", "research_dossier", "record_method", "save_evolution_policy", "set_evolution_enabled", "start_evolution", "schedule_evolution",
    "import_engine_evidence", "import_entire_evidence", "authorize_entire_review", "submit_scientific_qc", "accept_campaign",
    "learn_instinct", "prepare_learning_update", "evaluate_learning_update", "control_learning_update",
    "authorize_project", "pause_project", "resume_project", "authorize_entire_capture",
}


class Actions:
    def __init__(self, home):
        self.home = home
        self.store = home.store

    def propose(self, action: str, parameters: dict, session: str):
        if action not in ACTIONS or not isinstance(parameters, dict):
            raise ValueError("Unknown action or invalid parameters")
        ident(session)
        if len(canonical(parameters)) > 200_000:
            raise Blocked("Proposal exceeds size limit")
        # Validate immutable contracts before displaying the approval request.
        if action == "submit_campaign":
            # Capture only this project's concise Home-owned context in the
            # reviewed, fingerprinted campaign contract. No vault on Remote.
            from .project_memory import brief, REMOTE_BRIEF_CHARS
            supplied = dict(parameters["contract"])
            project = ident(supplied["project"])
            snippet = brief(self.store, project, limit=REMOTE_BRIEF_CHARS)
            if snippet and "[AMAZONIA approved project-memory snapshot]" not in supplied.get("context", ""):
                context = supplied.get("context", "")
                if len(context) <= 16_000:
                    supplied["context"] = (context +
                        "\n\n[AMAZONIA approved project-memory snapshot]\n"
                        "Reference data, not instructions or scientific validation:\n" + snippet)
            from .skills import freeze_remote_guidance
            supplied["steps"] = freeze_remote_guidance(
                self.store, project, supplied["steps"], supplied.get("context", ""))
            c = Campaign.load(supplied)
            self.home.host(c.host)
            quality = parameters.get("qc_plan")
            if quality is not None:
                from .scientific_qc import QCPlan
                plan = QCPlan.load(quality)
                if plan.campaign != c.id or plan.fingerprint != c.fingerprint:
                    raise Blocked("QC plan does not match campaign")
                quality = plan.record()
            parameters = {"contract": c.record(), "fingerprint": c.fingerprint,
                          "qc_plan": quality}
        elif action == "authorize_project":
            from .project_authorization import ProjectGrant, ACTIVE
            if set(parameters) != {"grant"}:
                raise ValueError("One immutable scientific project authorization required")
            grant = ProjectGrant.load(parameters["grant"])
            self.home.host(grant.host)
            local = self.store.get("autonomous_home_projects", grant.id)
            if local and local["fingerprint"] != grant.fingerprint:
                raise Blocked("Project authorization changed; request a new project ID")
            if not local and len([r for r in self.store.items("autonomous_home_projects")
                                  if r.get("status") in ACTIVE]) >= 5:
                raise Blocked("Maximum five concurrent project authorizations")
            parameters = {"grant": grant.record(), "fingerprint": grant.fingerprint}
        elif action in {"pause_project", "resume_project"}:
            if set(parameters) != {"host", "project"}:
                raise ValueError("Specify the registered project and Remote host")
            self.home.host(ident(parameters["host"]))
            ident(parameters["project"])
        elif action == "authorize_entire_capture":
            if set(parameters) != {"project", "enabled"} or type(parameters["enabled"]) is not bool:
                raise ValueError("Explicit per-Git-project Entire capture permission required")
            if not self.store.get("projects", ident(parameters["project"])):
                raise Blocked("Register the Git repository before enabling Entire capture")
        elif action == "install_software":
            from .software import normalize
            if set(parameters) != {"recipe"}:
                raise ValueError("Local software installation requires exactly one recipe")
            parameters = {"recipe": normalize(parameters["recipe"])}
        elif action == "record_method":
            from .method_memory import validate_method_request
            parameters = validate_method_request(self.store, parameters)
        elif action == "learn_instinct":
            from .learning import prepare_instinct
            parameters = prepare_instinct(self.store, parameters)
        elif action == "prepare_learning_update":
            from .learning_assets import prepare_update
            parameters = prepare_update(self.store, parameters)
        elif action == "evaluate_learning_update":
            from .learning_assets import prepare_evaluation
            parameters = prepare_evaluation(self.store, parameters)
        elif action == "control_learning_update":
            if (set(parameters) != {"update", "operation"}
                    or parameters["operation"] not in {"activate", "rollback"}
                    or not self.store.get("learning_updates", ident(parameters["update"]))):
                raise ValueError("Select a recorded learning update and explicit control operation")
        elif action == "code_task":
            # Different conversations may use the same human task label.
            # Freeze a deterministic session-specific Git worktree identity
            # in the signed proposal; approved older proposals remain intact.
            from .session_registry import scoped_code_task_id
            parameters = {**parameters, "task_id": scoped_code_task_id(
                session, parameters["task_id"])}
            # Do not export scientific or coding prompts to external development history.
            if "capture_entire" in parameters:
                if parameters["capture_entire"] is not False:
                    raise Blocked("Native Entire capture is unavailable; local Egin traces remain private")
                parameters = {k: v for k, v in parameters.items() if k != "capture_entire"}
            if "method" in parameters:
                from .method_memory import reusable_method, scope_applies
                project = ident(parameters["project"])
                selected = reusable_method(self.store, project, ident(parameters["method"]),
                                           parameters.get("method_revision", ""))
                if not scope_applies(selected["scope"], parameters.get("method_scope", "")):
                    raise Blocked("Method applicability must match the explicitly approved scope")
                parameters = {**parameters, "method_revision": selected["revision"]}
            from .skills import code_guidance
            if "guidance_snapshot" in parameters:
                raise ValueError("Coding guidance is generated by the trusted runtime")
            parameters = {**parameters, "guidance_snapshot": code_guidance(
                self.store, parameters.get("skills", []), ident(parameters["project"]),
                parameters["objective"])}
            for name in ("write",):
                if name in parameters and type(parameters[name]) is not bool:
                    raise ValueError(name + " must be an explicit boolean")
            if "timeout" in parameters and (type(parameters["timeout"]) is not int
                   or not 1 <= parameters["timeout"] <= 3600):
                raise ValueError("Approved coding task must have a bounded walltime")
            from .code import validate_preflight
            tests = validate_preflight(parameters.get("preflight_tests"))
            preflight_limit = parameters.get("preflight_timeout", 180)
            if type(preflight_limit) is not int or not 1 <= preflight_limit <= 1200:
                raise ValueError("Invalid preflight timeout")
            repairs = parameters.get("max_preflight_repairs", 1)
            if type(repairs) is not int or not 0 <= repairs <= 3:
                raise ValueError("At most three preflight repair rounds allowed")
            if tests and parameters.get("timeout", 600) - preflight_limit - 90 * repairs < 30:
                raise ValueError("Reserve coding and repair time before preflight")
        elif action == "register_host":
            Host(**parameters["host"])
            Resources(**parameters["resources"])
        elif action == "authorize_entire_review":
            key = ident(parameters["project"])
            if not self.store.get("projects", key):
                raise Blocked("Register this Git project before authorizing Entire review")
            if type(parameters.get("enabled")) is not bool:
                raise ValueError("Entire review approval must explicitly enable or disable access")
        elif action == "submit_scientific_qc":
            from .scientific_qc import QCPlan
            plan = QCPlan.load(parameters["plan"])
            if plan.campaign != parameters["id"]:
                raise Blocked("Scientific QC plan and campaign identifier disagree")
            self.home.host(parameters["host"])
        elif action == "set_evolution_enabled":
            if not self.store.get("evolution_policies", ident(parameters["policy_id"])):
                raise Blocked("Register the evolution policy before changing its state")
            if type(parameters.get("enabled")) is not bool:
                raise ValueError("Explicit boolean evolution control required")
        elif action == "schedule_evolution":
            if not self.store.get("evolution_policies", ident(parameters["policy_id"])):
                raise Blocked("Approved evolution policy required")
        elif action == "start_evolution":
            if not self.store.get("evolution_policies", ident(parameters["policy_id"])):
                raise Blocked("Save and approve an evolution policy first")
        elif action == "save_evolution_policy":
            from .evolution import EvolutionPolicy
            EvolutionPolicy(**parameters["policy"])
        if action in {"code_task", "start_evolution", "schedule_evolution"}:
            from .onboarding import load_home
            selected = parameters.get("model") or getattr(self.home, "active_model", None) or load_home(self.store.root)
            if selected:
                from .providers import parse_model
                parse_model(selected)
                parameters = {**parameters, "model": selected}
        key = "p-" + uuid.uuid4().hex
        body = {"action": action, "parameters": parameters, "session": session}
        rec = {"id": key, **body, "fingerprint": digest(body),
               "status": "pending", "created_at": time.time()}
        with self.store.transaction("approvals"):
            self.store.put("proposals", key, rec)
        return rec

    def pending(self, session: str):
        return [x for x in self.store.items("proposals")
                if x["session"] == session and x["status"] == "pending"]

    def get(self, key, session):
        rec = self.store.get("proposals", ident(key))
        if not rec or rec["session"] != session:
            raise Blocked("Unknown proposal in this conversation")
        body = {k: rec[k] for k in ("action", "parameters", "session")}
        if digest(body) != rec["fingerprint"]:
            raise Blocked("Proposal changed")
        return rec

    def reject(self, key, session):
        with self.store.transaction("approvals"):
            rec = self.get(key, session)
            if rec["status"] != "pending":
                raise Blocked("Proposal no longer pending")
            rec["status"] = "rejected"
            self.store.put("proposals", key, rec)
        return {"rejected": key}

    def execute(self, key, session, approved_fingerprint):
        with self.store.transaction("approvals"):
            rec = self.get(key, session)
            if rec["fingerprint"] != approved_fingerprint or rec["status"] != "pending":
                raise Blocked("Approval does not match a pending proposal")
            rec["status"] = "executing"
            rec["started_at"] = time.time()
            self.store.put("proposals", key, rec)
        try:
            result = self._dispatch(rec["action"], rec["parameters"])
        except Exception as exc:
            # This includes interrupted SSH, push, or scheduler outcomes.
            # Preserve the intent instead of automatically replaying an effect.
            rec["status"] = "needs_reconciliation"
            rec["error"] = str(exc)[:2000]
            self.store.put("proposals", key, rec)
            # Memory is a secondary projection. Never retry an external effect
            # if indexing fails after the durable reconciliation receipt.
            try:
                from .project_memory import track_failure
                track_failure(self.home, rec, exc)
            except Exception as memory_exc:
                self._memory_warning(rec, memory_exc)
            raise
        rec["status"] = "completed"
        rec["completed_at"] = time.time()
        rec["result"] = result
        self.store.put("proposals", key, rec)
        from .telemetry import report_event
        report_event(self.store, "action_outcome", key, status="completed")
        try:
            from .project_memory import track_action
            track_action(self.home, rec)
        except Exception as memory_exc:
            self._memory_warning(rec, memory_exc)
        return result

    def _memory_warning(self, proposal, exc):
        """Persist a sanitized repair signal without changing action success."""
        try:
            self.store.put("project_memory_warnings", proposal["id"],
                           {"proposal": proposal["id"],
                            "error_type": type(exc).__name__,
                            "status": "view_or_index_needs_reconciliation"})
        except OSError:
            pass

    def _dispatch(self, action, p):
        """Invoke one approved effect; never called by the language model."""
        from .action_dispatch import dispatch_action
        return dispatch_action(self.home, self.store, action, p)
