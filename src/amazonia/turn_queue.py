"""Persistent queue of bounded continuation slices on a free or operator-covered route.

Only a local model on the loopback Ollama daemon is free. Every other route, including an
Ollama cloud-offload tag served through that daemon, needs a declaration the operator made
in the terminal (covered_routes). Every tick re-checks the route before a slice runs.
"""
import time

from . import covered_routes
from .session_registry import refuse_unfinished
from .storage import Blocked, digest, ident, local_lock
from .egin_runtime import DefinitionChanged
from .queue_checkpoint import checkpoint
from .turn_continuation import resume


_checkpoint = checkpoint


def _cost_limit(store, session, steps, hours):
    """0 for a free local model; otherwise the covered route, its declaration and these caps.

    Raise when the route is neither free nor declared, or the limits exceed the declared caps.
    """
    model = store.get("interactive_sessions", session, {}).get("model", "")
    if covered_routes.free_route(model):
        return 0
    declared = covered_routes.declaration(store, model)
    if declared is None:
        raise Blocked("Cost limit unavailable for this route")
    if steps > declared["max_steps"] or hours > declared["max_hours"]:
        raise Blocked("Queue limits exceed the covered route caps ("
                      + covered_routes.caps_text(declared["max_steps"], declared["max_hours"]) + ")")
    return {"route": declared["model"], "endpoint_host": declared["endpoint_host"],
            "max_steps": steps, "max_hours": hours, "declaration": declared["digest"]}


def _still_covered(store, session, cost):
    """The route, endpoint host, declaration and caps the row was enqueued under still hold."""
    try:
        steps, hours = (cost["max_steps"], cost["max_hours"]) if cost else (1, 1)
        return _cost_limit(store, session, steps, hours) == cost
    except (Blocked, ValueError, OSError, KeyError, TypeError):
        return False


def _next_step(store, session):
    """What `amazonia sessions` says to do about this chat (session_status.next_step)."""
    from .session_status import next_step, survey
    try:
        return next_step(survey(store, session)[0]["migration"], session)
    except (Blocked, OSError, ValueError, IndexError, KeyError, TypeError):
        return "amazonia sessions --session " + session


def operate(home, session, operation, *, steps=None, seconds=None, hours=None):
    """Reserve the whole slice before dispatch and never refund uncertain work."""
    if operation != "enqueue" and any(value is not None for value in (steps, seconds, hours)):
        raise ValueError("Limits can only be set when enqueuing")
    session = ident(session)
    store = home.store
    with local_lock(store.root / "queue_locks" / (session + ".lock"), "Queue owner is busy"):
        if operation != "show":
            refuse_unfinished(store, session)  # an archive or restore of this chat did not finish
        row = store.get("turn_queue", session)

        def save(status, reason):
            row.update(status=status, reason=reason)
            store.put("turn_queue", session, row)
            return row

        if operation == "enqueue":
            if row is not None:
                raise Blocked("This session already has a queue record")
            if any(type(n) is not int or not 1 <= n <= limit for n, limit in [
                    (steps, covered_routes.MAX_STEPS), (seconds, 86400), (hours, covered_routes.MAX_HOURS)]):
                raise ValueError("Provide positive limits for steps, seconds and hours (maximum 24 hours)")
            cost = _cost_limit(store, session, steps, hours)
            now = time.time()
            row = {"session": session, "checkpoint": _checkpoint(store, session),
                   "steps_left": steps, "seconds_left": seconds,
                   "deadline": now + 3600 * hours, "last_clock": now, "cost_limit": cost}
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
        if not _still_covered(store, session, row["cost_limit"]):
            return save("blocked", "route_no_longer_covered")
        try:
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
        except DefinitionChanged:
            # Refused at the binding check, before any step: the reservation is returned.
            row["steps_left"] += 1
            row["seconds_left"] += slice_seconds
            row["next"] = _next_step(store, session)
            return save("blocked", "checkpoint_cannot_migrate")
        except (Blocked, OSError, ValueError):
            return save("blocked", "slice_failed_requires_reconciliation")
        if result["status"] == "completed":
            return save("completed", "turn_completed")
        row["checkpoint"] = result["checkpoint"]
        return save("queued", "slice_paused_at_safe_boundary")


def schedule(home, session, *, polls, interval):
    """Drive a previously enqueued session for a finite number of polls."""
    session = ident(session)
    if (type(polls) is not int or not 1 <= polls <= 120
            or type(interval) is not int or not 1 <= interval <= 60):
        raise ValueError("Use 1-120 polls and a 1-60 second interval")
    lock = home.store.root / "queue_scheduler_locks" / (session + ".lock")
    with local_lock(lock, "Queue scheduler already active"):
        for count in range(1, polls + 1):
            row = operate(home, session, "tick")
            if row["status"] != "queued":
                return {"reason": row["reason"], "polls": count, "queue": row}
            if count < polls:
                time.sleep(interval)
        return {"reason": "poll_limit_reached", "polls": polls, "queue": row}


def cli(args):
    import json

    from .home import Home
    from .installation import vault_path

    home = Home(args.state, vault_path(args.state))
    try:
        if args.operation != "clear" and getattr(args, "reconciled", False):
            raise ValueError("--reconciled applies only to clear")
        if args.operation == "clear":
            from .turn_queue_clear import clear, terminal_confirm
            if any(getattr(args, n) is not None for n in ("steps", "seconds", "hours", "polls", "interval")):
                raise ValueError("Clear takes no limits")
            result = clear(home, args.session, reconciled=args.reconciled, confirm=terminal_confirm)
        elif args.operation == "schedule":
            if any(value is not None for value in (args.steps, args.seconds, args.hours)):
                raise ValueError("Schedule uses the existing queue budget")
            result = schedule(home, args.session, polls=args.polls, interval=args.interval)
        else:
            if args.polls is not None or args.interval is not None:
                raise ValueError("Poll count and interval apply only to schedule")
            result = operate(home, args.session, args.operation, steps=args.steps,
                             seconds=args.seconds, hours=args.hours)
        print(json.dumps(result, ensure_ascii=True))
        return 0
    finally:
        home.ssh_sessions.close()
