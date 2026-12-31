"""ACP approvals: offer client proposals, wait for terminal approvals."""
from __future__ import annotations

import os
import time

from .acp_protocol import (APPROVAL_WAIT_DEFAULT, APPROVAL_WAIT_MAX,
                           MAX_APPROVALS_PER_PROMPT, text_content as _text_content)
from .chat_engine import needs_terminal
from .storage import Blocked


class ApprovalsMixin:
    """Approval flow for `AcpServer`; relies on its `message`, `update`, `request` methods."""

    @staticmethod
    def approval_wait():
        """Seconds a prompt waits for a terminal approval: AMAZONIA_ACP_APPROVAL_WAIT, default 1800, at most 86400."""
        try:
            value = float(os.environ.get("AMAZONIA_ACP_APPROVAL_WAIT", ""))
        except ValueError:
            return APPROVAL_WAIT_DEFAULT
        return min(value, APPROVAL_WAIT_MAX) if value > 0 else APPROVAL_WAIT_DEFAULT

    def _pick_up(self, sess, bus):
        """Stream the follow-up of terminal approvals of this chat; return the proposals they made."""
        proposals = []
        for outcome in sess.engine.pick_up(bus, surface="acp"):
            sess.picked.add(outcome.id)
            self.message(sess, f"Picked up approval {outcome.id} from the terminal.")
            try:
                receipt = sess.actions.receipt(outcome.id, sess.id)
                result = receipt.get("result", {}) if isinstance(receipt, dict) else {}
                if isinstance(receipt, dict) and receipt.get("action") == "remember" \
                        and isinstance(result, dict) and result.get("line"):
                    self.message(sess, result["line"])
            except (Blocked, KeyError, TypeError, ValueError):
                pass
            if outcome.error:
                self.message(sess, f"AMAZONIA: {outcome.error}")
            for note_line in getattr(self.home, "note_lines", {}).pop(sess.id, []):
                self.message(sess, note_line)
            proposals.extend(outcome.proposals)
        return proposals

    def _approvals(self, sess, bus, proposals):
        queue_, handled, waiting = list(proposals), 0, []
        while queue_ or waiting:
            if sess.cancel.is_set():
                return "cancelled"
            if not queue_:
                resolved = self._wait_terminal(sess, bus, waiting)
                if resolved is None:
                    return "cancelled" if sess.cancel.is_set() else "end_turn"
                queue_.extend(resolved)
                continue
            rec = queue_.pop(0)
            if needs_terminal(rec):
                self.message(sess, (
                    f"Waiting for terminal approval: run `amazonia approve {rec['id']}` in a terminal "
                    f"(fingerprint {rec['fingerprint'][:12]})."))
                waiting.append(rec)
                continue
            handled += 1
            if handled > MAX_APPROVALS_PER_PROMPT:
                self.message(sess, f"Proposal {rec['id']} stays pending: too many approvals in one prompt.")
                continue
            decision = self._ask(sess, rec)
            if decision == "cancelled":
                return "cancelled"
            if decision == "reject":
                sess.engine.reject(rec["id"], bus)
                self.message(sess, f"Rejected {rec['action']} {rec['id']}.")
                continue
            try:
                outcome = sess.engine.approve(rec["id"], rec["fingerprint"], bus)
            except Blocked as exc:
                self.message(sess, f"AMAZONIA: {exc}")
                queue_.extend(self._pick_up(sess, bus))  # approved in a terminal meanwhile
                continue
            except Exception as exc:  # noqa: BLE001 - a failed follow-up must not hide the receipt
                self.message(sess, f"AMAZONIA: {type(exc).__name__}: {str(exc)[:300]}")
                continue
            self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": "approval-" + rec["id"],
                               "status": "completed" if outcome.status == "executed" else "failed"})
            if outcome.status != "executed":
                self.message(sess, f"Proposal {rec['id']}: {outcome.status.replace('_', ' ')}.")
            queue_.extend(outcome.proposals)
            queue_.extend(self._pick_up(sess, bus))
        return "end_turn"

    def _wait_terminal(self, sess, bus, waiting):
        """Poll the proposals waiting for `amazonia approve` until a follow-up has run for one.

        Returns the proposals the picked-up follow-ups made (possibly none once nothing waits any
        more), or None when the prompt is cancelled or the wait ran out: the proposals then stay
        pending. This process never approves anything itself."""
        from .proposal_expiry import shown_status
        deadline = time.monotonic() + self.approval_wait()
        while True:
            made = self._pick_up(sess, bus)
            for rec in list(waiting):
                try:
                    status = shown_status(self.home.store, sess.actions.get(rec["id"], sess.id))
                except Exception:  # noqa: BLE001 - unreadable just now; keep waiting
                    continue
                if status in ("pending", "executing"):
                    continue  # still the owner's decision, or the terminal is running it
                waiting.remove(rec)
                if status == "rejected":
                    self.message(sess, f"Proposal {rec['id']} was rejected in the terminal.")
                elif status in ("completed", "failed", "needs_reconciliation"):
                    if rec["id"] not in sess.picked:
                        self.message(sess, f"Proposal {rec['id']} was approved in the terminal; "
                                           "its follow-up was already handled.")
                else:
                    self.message(sess, f"Proposal {rec['id']} is {status} and was not approved.")
            if made or not waiting:
                return made
            if sess.cancel.wait(self.approval_poll) or self.closed.is_set():
                return None
            if time.monotonic() >= deadline:
                ids = ", ".join(rec["id"] for rec in waiting)
                self.message(sess, f"Stopped waiting for terminal approval of {ids}; they stay pending. "
                                   "Approve with `amazonia approve <id>`; the follow-up runs at the "
                                   "next prompt.")
                return None

    def _ask(self, sess, rec):
        """Offer one client proposal; return allow, reject or cancelled. Anything unclear is not allow."""
        from .presentation import describe
        fingerprint = rec["fingerprint"]
        call_id = "approval-" + rec["id"]
        record = describe(rec) + "\nExact approval fingerprint: " + fingerprint
        title = f"Approve {rec['action'].replace('_', ' ')} ({rec['id']})"
        self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title,
                           "kind": "other", "status": "pending", "content": _text_content(record),
                           "rawInput": rec["parameters"]})
        allow, reject = "allow_once:" + fingerprint, "reject_once:" + fingerprint
        answer = self.request(sess, "session/request_permission", {
            "sessionId": sess.id,
            "toolCall": {"toolCallId": call_id, "title": title, "kind": "other", "status": "pending",
                         "content": _text_content(record)},
            "options": [{"optionId": allow, "name": "Allow once", "kind": "allow_once"},
                        {"optionId": reject, "name": "Reject", "kind": "reject_once"}]})
        outcome = ((answer or {}).get("result") or {}).get("outcome") or {}
        if answer is None or outcome.get("outcome") == "cancelled":
            decision = "cancelled"
        elif outcome.get("outcome") == "selected" and outcome.get("optionId") == allow:
            decision = "allow"
        else:
            decision = "reject"  # a reject, an error, or an answer without this fingerprint
        self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                           "status": "in_progress" if decision == "allow" else "failed"})
        return decision

