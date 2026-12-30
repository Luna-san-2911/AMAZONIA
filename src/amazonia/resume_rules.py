"""Store-only rules for what may be resumed; shared by the resume paths and `/resume`.

Each predicate is the acceptance rule of the function that performs the resume:
`verification.verify_ssh`, `egin_checkpoint.recover_local_step` with `resume_budget`,
`Actions.get`, `Actions.resume_code` and `Actions.resume_investigation`. Those functions
call these predicates, so for proposals and SSH status the selector offers only what they
accept. A turn the selector offers can still be refused by `agent.turn` (binding, local
session or SSH profile checks happen there). Nothing
here writes: a predicate only reads records it is given or reads from the store.
"""
from __future__ import annotations

import time

from .storage import digest

UNFINISHED_SSH = frozenset({"blocked", "running"})
CODE_INTERRUPTED = frozenset({"executing", "needs_reconciliation"})
# Worker states written at a committed pre-test boundary, or after a result was saved.
CODE_CHECKPOINTS = frozenset({"ready_to_verify", "completed", "checking", "model_turn"})
WORKER_TIME_STATES = frozenset({"ready_to_verify"})  # continues only inside the approved walltime
DEFAULT_WALLTIME = 600  # project_worker.run's default `timeout`
INVESTIGATIONS = frozenset({"investigate_code", "investigate_dossier"})
INVESTIGATION_STATUSES = frozenset({"executing", "needs_reconciliation", "completed"})
SETTLED_INVESTIGATION = frozenset({"completed", "partial", "cancelled"})
# Turn kinds: `unfinished` and `interrupted` resume; `uncertain` needs reconciliation.
RESUMABLE_TURN = frozenset({"unfinished", "interrupted"})


def ssh_unfinished(saved) -> bool:
    """verify_ssh(resume=True) continues only a blocked or running check."""
    return isinstance(saved, dict) and saved.get("status") in UNFINISHED_SSH


def local_step_recoverable(state, intent) -> bool:
    """recover_local_step: a running turn whose local step ended before any recorded effect intent."""
    step = state.get("local_inflight_step")
    return (state.get("status") == "running" and isinstance(step, str) and len(step) == 32
            and isinstance(intent, dict) and intent.get("step") != step)


def turn_kind(state, intent):
    """How a checkpoint stands: unfinished, interrupted, uncertain, stopped, blocked or None."""
    if not isinstance(state, dict):
        return None
    if state.get("inflight"):
        return "interrupted" if local_step_recoverable(state, intent) else "uncertain"
    status = state.get("status")
    if status == "running":
        return "unfinished"  # resume_budget accepts only a running turn
    if status not in (None, "idle", "done"):
        return "stopped"  # start_turn and resume_budget both refuse it
    task = state.get("task")
    if isinstance(task, dict) and task.get("phase") == "blocked":
        return "blocked"
    return None


def checkpoint_turn(store, key):
    """(checkpoint, turn kind) for an Egin checkpoint key, read from the store."""
    state = store.get("egin_sessions", key) if key else None
    if not isinstance(state, dict):
        return None, None
    return state, turn_kind(state, store.get("egin_effect_intents", key, {}))


def intact(rec) -> bool:
    """Actions.get: the approved body still matches its fingerprint."""
    return digest({k: rec[k] for k in ("action", "parameters", "session")}) == rec["fingerprint"]


def code_work_id(parameters) -> str:
    return "w-" + digest([parameters["project"], parameters["task_id"]])[:40]


def code_interrupted(rec) -> bool:
    """resume_code: an approved coding task that started and did not settle."""
    return (rec["action"] == "code_task" and bool(rec.get("started_at"))
            and rec["status"] in CODE_INTERRUPTED)


def code_checkpoint(store, rec):
    """resume_code: the worker's saved state, or None when it is not a safe checkpoint.

    The record must belong to this proposal: a continuation run of another proposal is never
    resumed under this one. A record without a proposal (from an older record or a run 0 dispatched without one)
    is accepted only as run 0; run_worker then still refuses any contract other than its own.
    """
    if (rec.get("verification") or {}).get("refusal") == "code_task_continuation":
        return None  # refused before its own run started: nothing of its own to resume
    if "contract differs" in str(rec.get("error") or ""):
        return None # fallback for older receipts, which carry only the refusal text
    record = store.get("worker_runs", code_work_id(rec["parameters"]), {})
    owner = record.get("proposal")
    if (owner != rec.get("id")) if owner else record.get("run"):
        return None
    status = record.get("status")
    return status if status in CODE_CHECKPOINTS else None


def walltime_exhausted(store, rec):
    """The approved walltime in seconds when this run has used it all, else None.

    The worker keeps `expires`, the clock time its approved walltime ends. Only a run that needs
    a verification checkpoint (`ready_to_verify`) is refused: it has no slice to run in. A
    `model_turn` keeps the bounded slice the owner's /resume grants (project_worker), and a
    `checking` or `completed` run only recovers a saved result. A record without a clock is not judged.
    """
    record = store.get("worker_runs", code_work_id(rec["parameters"]), {})
    expires = record.get("expires")
    if (record.get("status") in WORKER_TIME_STATES and isinstance(expires, (int, float))
            and not isinstance(expires, bool) and expires - time.time() < 1):
        return int(rec["parameters"].get("timeout", DEFAULT_WALLTIME))
    return None


def walltime_message(rec, seconds) -> str:
    return (f"This run used all of its approved walltime ({seconds} s); it cannot continue. "
            f"Settle it in a terminal: amazonia code-task accept|abandon {rec['id']}")


def investigation_accepted(rec) -> bool:
    """resume_investigation: an approved batch that started."""
    return (rec["action"] in INVESTIGATIONS and rec["status"] in INVESTIGATION_STATUSES
            and bool(rec.get("started_at")))


def investigation_settled(rec) -> bool:
    """resume_investigation returns the saved receipt of a settled batch instead of running it."""
    return rec.get("result", {}).get("status") in SETTLED_INVESTIGATION
