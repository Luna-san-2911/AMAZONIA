"""Human-approved control plane.

The agent may create proposals but cannot execute them. Approval is parsed
only by the terminal's trusted input loop. External effects are recorded
before execution; an interrupted effect is never automatically replayed.
"""
from __future__ import annotations

import time
import uuid
from .outcomes import assess, record as outcome_record
from .task_runtime import advance, task_state
from .effects import effect_ledger, no_effect
from .storage import Blocked, canonical, digest, ident
from .tool_errors import ToolError
from .project_tests import tests_note
from .user_turn import taint_before_dispatch
from .proposal_expiry import live, require_fresh, shown_status
from .worker_continuation import run_parameters, with_continuation
from .action_dispatch import ACTIONS, dispatch_action
from .action_registry import registry
from .resume_rules import (code_checkpoint, code_interrupted, intact, investigation_accepted,
                           investigation_settled, walltime_exhausted, walltime_message)


# Who approved: the surface, recorded in the receipt (R40). A closed set, never model-chosen.
APPROVED_VIA = ("terminal", "terminal-cli", "client", "grant")
STARTED = {"executing", "completed", "failed", "needs_reconciliation"}


def approval_source(record):
    """The surface that approved a started proposal. Receipts written before R40 read as terminal
    (or grant when they carry `approved_under`); a proposal nobody approved yet has none."""
    if record.get("status") not in STARTED:
        return None
    via = record.get("approved_via")
    if via in APPROVED_VIA:
        return via
    return "grant" if record.get("approved_under") else "terminal"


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
        # Names first, so a wrong parameter is refused with the allowed names before any step runs.
        known = registry()
        known.check_parameters(action, parameters)
        if (prepare := known.actions[action].prepare) is not None:
            parameters = prepare(self.home, self.store, parameters, session)
        key = "p-" + uuid.uuid4().hex
        body = {"action": action, "parameters": parameters, "session": session}
        rec = {"id": key, **body, "fingerprint": digest(body),
               "status": "pending", "created_at": time.time(), **tests_note(self.store, action, parameters)}
        with self.store.transaction("approvals"):
            self.store.put("proposals", key, rec)
        return rec

    def pending(self, session: str):
        """Pending proposals; one from an archived chat under this name carries `archived_chat`."""
        from .session_registry import tag_proposals
        rows = [x for x in self.store.items("proposals") if x["session"] == session and x["status"] == "pending"]
        return tag_proposals(self.store, session, live(self.store, rows))

    def recent(self, session: str):
        from .session_registry import tag_proposals
        rows = [row for row in self.store.items("proposals") if row["session"] == session]
        rows.sort(key=lambda row: row.get("created_at") or 0, reverse=True)
        return [{**{key: row[key] for key in ("id", "action", "archived_chat") if key in row},
                 "status": shown_status(self.store, row)} for row in tag_proposals(self.store, session, rows[:20])]

    def receipt(self, proposal_id: str, session: str):
        record = self.get(proposal_id, session)
        view = {key: record[key] for key in ("id", "action", "status", "result", "error", "task", "verification", "approved_under") if key in record}
        view["status"] = shown_status(self.store, record)
        if via := approval_source(record):
            view["approved_via"] = via
        result = record.get("result") or {}
        if record["status"] == "completed" and "verification" not in view:
            view["verification"] = outcome_record(record["action"], [], next_step="Legacy receipt. Verify the outcome.")
        if record["action"] == "browser_check" and result.get("passed"):
            from .browser_check import receipt_verification
            view["verification"] = receipt_verification(self.store, record, result) or view.get("verification")
        if (record["action"] == "investigate_code" and record["parameters"].get("acceptance")
                and result.get("status") in {"completed", "partial"}):
            from .investigation_review import summarize
            latest = summarize(self.store, record["parameters"], result["findings"])
            view["result"] = {**result, "synthesis": latest}
            if latest.get("review") == "incomplete_or_stale":
                view["verification"] = outcome_record("candidate_review", [("current evidence", True, False)],
                                                      next_step="Recheck candidate patches before relying on review.")
        if ((record["action"] == "code_task" and result.get("preflight"))
                or (record["action"] == "test_worktree" and result.get("passed"))):
            from .code import check_worktree_evidence
            from pathlib import Path
            try:
                if record["action"] == "test_worktree":
                    from .coding_checks import require_current
                    from .git_worktrees import git
                    work = self.store.get("worktrees", record["parameters"]["key"])
                    if not work:
                        raise Blocked("Worktree unavailable")
                    require_current(Path(work["path"]), result, git)
                else:
                    work = result["worktree"]
                    check_worktree_evidence(self.store, work["id"], Path(work["path"]))
            except (Blocked, OSError):
                view["result"] = {**result, "verification_status": "stale_or_unresolved"}
                view["verification"] = outcome_record("code", [("current evidence", True, False)],
                                                      next_step="Recheck the current worktree and review patch.")
        return with_continuation(record, view, self.store)

    def get(self, key, session):
        rec = self.store.get("proposals", ident(key))
        if not rec or rec["session"] != session:
            raise ToolError("UNKNOWN_PROPOSAL", "Unknown proposal in this conversation", retryable=True,
                            field="proposal_id", suggested_tools=("action_history",))
        if not intact(rec):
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

    def execute(self, key, session, approved_fingerprint, approved_under=None, approved_via=None):
        """Run one approved proposal. `approved_via` names the surface (APPROVED_VIA); the default
        is the chat y/N, or `grant` when a class grant is passed."""
        approved_via = approved_via or ("grant" if approved_under is not None else "terminal")
        if approved_via not in APPROVED_VIA:
            raise ToolError("TERMINAL_REQUIRED", "Unknown approval surface")
        with self.store.transaction("approvals"):
            rec = self.get(key, session)
            if rec["fingerprint"] != approved_fingerprint or rec["status"] != "pending":
                raise Blocked("Approval does not match a pending proposal")
            require_fresh(self.store, rec)
            if approved_under is not None:  # F2.2: the grant, re-checked in this transaction
                rec["approved_under"] = approved_under(rec)  # raises if it no longer holds
            rec["approved_via"] = approved_via
            rec["task"] = task_state(rec["fingerprint"], constraints={"approval": rec["fingerprint"]},
                                     criteria=["effect_receipt"])
            advance(rec["task"], "acting")
            rec["status"] = "executing"
            rec["started_at"] = time.time()
            self.store.put("proposals", key, rec)
        return self._finish(rec, fresh=True)

    def claim_follow_up(self, key, session, surface):
        """Mark that `surface` runs the model's follow-up turn for this executed proposal.

        True for the one caller that sets the marker (under the approvals transaction, before its
        turn runs); False when another process or surface already did. Not a body field, so the
        fingerprint is unchanged."""
        with self.store.transaction("approvals", wait=10):
            rec = self.get(key, session)
            if rec.get("followed_up_by"):
                return False
            rec["followed_up_by"], rec["followed_up_at"] = surface, time.time()
            self.store.put("proposals", key, rec)
        return True

    def resume_code(self, key, session):
        """Resume only a committed pre-test boundary or recover a lost result."""
        rec = self.get(key, session)
        if not code_interrupted(rec):
            raise Blocked("Only an interrupted approved coding task can be resumed")
        if code_checkpoint(self.store, rec) is None:
            raise Blocked("No safe coding checkpoint; reconcile the interrupted effect")
        if (seconds := walltime_exhausted(self.store, rec)) is not None:
            raise ToolError("TERMINAL_REQUIRED", walltime_message(rec, seconds))  # nothing runs and no limit is raised
        if rec.get("task"):
            advance(rec["task"], "recovering")
        return self._finish(rec)

    def resume_investigation(self, key, session):
        """Continue a batch covered by the original terminal authorization."""
        rec = self.get(key, session)
        if not investigation_accepted(rec):
            raise Blocked("Only an approved investigation can be resumed")
        if investigation_settled(rec):
            return self.receipt(key, session)["result"]
        return self._finish(rec)

    def _finish(self, rec, *, fresh=False):
        key = rec["id"]
        ledger = None
        taint_before_dispatch(self, rec, fresh)  # F2.3: outside the ledger, before any fetch
        try:
            with effect_ledger() as ledger:
                result = self._dispatch(rec["action"], run_parameters(rec, fresh))
        except Exception as exc:
            # Only a fresh run can prove nothing happened: a resumed one may follow earlier effects.
            if fresh and no_effect(ledger, exc):
                self._failed(rec, exc)
                raise
            # This includes interrupted SSH, push, or scheduler outcomes.
            # Preserve the intent instead of automatically replaying an effect.
            if rec.get("task"):
                advance(rec["task"], "blocked")
            rec["status"] = "needs_reconciliation"
            rec["error"] = str(exc)[:2000]
            rec["verification"] = assess(rec, error=exc)
            self.store.put("proposals", key, rec)
            from .telemetry import report_event
            report_event(self.store, "action_outcome", key, status=rec["status"])
            # Memory is a secondary projection. Never retry an external effect
            # if indexing fails after the durable reconciliation receipt.
            try:
                from .project_memory import track_failure
                track_failure(self.home, rec, exc)
            except Exception as memory_exc:
                self._memory_warning(rec, memory_exc)
            raise
        rec["verification"] = assess(rec, result)
        if rec.get("task") and rec["task"]["phase"] != "completed":
            phase = {"verified": "completed", "failed": "blocked", "unverified": "unverified"}
            advance(rec["task"], phase[rec["verification"]["status"]], evidence=key, satisfied=["effect_receipt"])
        rec["status"] = "completed"
        rec.pop("error", None)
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

    def _failed(self, rec, exc):
        """Terminal: a read-only precondition failed before the first effect; nothing ran."""
        if rec.get("task"):
            advance(rec["task"], "blocked")
        rec["status"] = "failed"
        rec["error"] = "failed before any effect: " + str(exc)[:2000]
        rec["verification"] = assess(rec, error=exc, no_effect=True)
        rec["failed_at"] = time.time()
        self.store.put("proposals", rec["id"], rec)
        from .telemetry import report_event
        report_event(self.store, "action_outcome", rec["id"], status="failed")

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
        return dispatch_action(self.home, self.store, action, p)
