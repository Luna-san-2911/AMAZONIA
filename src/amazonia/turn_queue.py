"""Persistent operator-driven queue for zero-cost local continuation slices."""
import time
from urllib.parse import urlsplit

from . import egin_runtime
from .storage import Blocked, digest, ident, local_lock
from .turn_continuation import resume


def _checkpoint(store, session):
    binding = store.get("interactive_sessions", session, {})
    state = store.get("egin_sessions", binding.get("egin_id", session), {})
    if (binding.get("session") != session or state.get("status") != "running"
            or state.get("inflight")):
        raise Blocked("A safely suspended Home turn is required")
    return digest([binding["egin_id"], binding["model"], state])


def _require_local(store, session):
    model = store.get("interactive_sessions", session, {}).get("model", "")
    endpoint = urlsplit(egin_runtime.LOCAL_URL)
    if not model.startswith("ollama-local:") or endpoint.hostname not in {
            "localhost", "127.0.0.1", "::1"}:
        raise Blocked("Cost limit unavailable for this route")


def operate(home, session, operation, *, steps=None, seconds=None, hours=None):
    """Reserve the whole slice before dispatch and never refund uncertain work."""
    if operation != "enqueue" and any(value is not None for value in (steps, seconds, hours)):
        raise ValueError("Limits can only be set when enqueuing")
    session = ident(session)
    store = home.store
    with local_lock(store.root / "queue_locks" / (session + ".lock"), "Queue owner is busy"):
        row = store.get("turn_queue", session)

        def save(status, reason):
            row.update(status=status, reason=reason)
            store.put("turn_queue", session, row)
            return row

        if operation == "enqueue":
            if row is not None:
                raise Blocked("This session already has a queue record")
            if any(type(n) is not int or not 1 <= n <= limit
                   for n, limit in [(steps, 10000), (seconds, 86400), (hours, 24)]):
                raise ValueError("Provide positive limits for steps, seconds and hours (maximum 24 hours)")
            _require_local(store, session)
            now = time.time()
            row = {"session": session, "checkpoint": _checkpoint(store, session),
                   "steps_left": steps, "seconds_left": seconds,
                   "deadline": now + 3600 * hours, "last_clock": now, "cost_limit": 0}
            return save("queued", "operator_enqueued")
        if row is None:
            raise Blocked("No queue record")
        if row["status"] == "running":
            return save("blocked", "interrupted_slice_requires_reconciliation")
        if operation == "show" or row["status"] in {"completed", "cancelled", "blocked"}:
            return row
        if operation == "cancel":
            return save("cancelled", "operator_cancelled")
        if operation == "pause":
            return save("paused", "operator_paused")
        if operation not in {"tick", "continue"}:
            raise ValueError("Unknown queue operation")
        if row["status"] == "paused" and operation != "continue":
            return row
        now = time.time()
        if now < row["last_clock"]:
            return save("blocked", "clock_moved_backwards")
        row["last_clock"] = now
        available = int(row["deadline"] - now)
        slice_seconds = min(available, row["seconds_left"], 30)
        if slice_seconds < 1 or row["steps_left"] < 1:
            return save("blocked", "cumulative_limit_reached")
        if operation == "continue":
            return save("queued", "operator_continued")
        try:
            _require_local(store, session)
            if _checkpoint(store, session) != row["checkpoint"]:
                return save("blocked", "checkpoint_changed")
        except (Blocked, ValueError, OSError):
            return save("blocked", "checkpoint_or_cost_limit_unavailable")
        row["steps_left"] -= 1
        row["seconds_left"] -= slice_seconds
        save("running", "slice_reserved")
        try:
            result = resume(home, session, steps=1, seconds=slice_seconds,
                            expected_checkpoint=row["checkpoint"])
        except (Blocked, OSError, ValueError):
            return save("blocked", "slice_failed_requires_reconciliation")
        if result["status"] == "completed":
            return save("completed", "turn_completed")
        row["checkpoint"] = result["checkpoint"]
        return save("queued", "slice_paused_at_safe_boundary")


def cli(args):
    import json

    from .home import Home
    from .installation import vault_path

    home = Home(args.state, vault_path(args.state))
    try:
        result = operate(home, args.session, args.operation, steps=args.steps,
                         seconds=args.seconds, hours=args.hours)
        print(json.dumps(result, ensure_ascii=True))
        return 0
    finally:
        home.ssh_sessions.close()
