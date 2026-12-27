"""Which Home chats are stranded or stuck, and the one command to run next. Reads only.

A chat needs attention when this release cannot run its checkpoint (session_status), when
`/resume` would list it as unfinished or needing reconciliation (chat_resume.survey), when
a pending proposal expired (proposal_expiry; next is `reject <id>`, typed in the chat), when
its turn-queue row stopped, or when an older release's checkpoint lock is still on disk.
Each flag carries one exact command; the row's `next` is the first flag's. A command that
starts with "/" or "reject " is typed in the chat that `in` opens. Nothing here retries, reconciles,
archives or removes a lock: the operator runs the command. A chat open in a terminal is
running, so its in-flight step and `/resume` candidates are not flagged.
"""
from __future__ import annotations

from . import chat_resume
from .banner_text import state_flag
from .session_registry import marker
from .session_status import CURRENT_IN_FLIGHT, RUNNABLE, next_step, survey
from .storage import Blocked, local_lock
from .turn_queue_clear import needs_reconciliation

# Queue reasons that stop at a safe boundary with no step taken: /resume continues in the chat.
# Every other reason (an interrupted or failed slice, a changed checkpoint, a reason this
# release does not know) needs /work first.
SAFE_STOP = frozenset({"cumulative_limit_reached", "route_no_longer_covered", "clock_moved_backwards"})


def _migration(store, row, flag):
    """The command for a checkpoint this release cannot run as it is, else None."""
    status, name = row["migration"], row["id"]
    if status in RUNNABLE or (status in CURRENT_IN_FLIGHT and row["active"]):
        return None
    if status == "in_flight_current":
        return "/resume"
    if status == "in_flight_uncertain_current":
        return "/work"
    if status in ("definition_unavailable", "unverifiable"):
        return "amazonia install" + flag
    if status in ("unreadable", "in_flight_uncertain"):
        # An uncertain step is reconciled before any archive: trace reads it, changing nothing.
        return f"amazonia trace {name}" + flag
    if status == "restore_pending":
        archive_id = (marker(store, row["egin_checkpoint"]) or {}).get("archive_id")
        if not isinstance(archive_id, str):
            return "amazonia sessions --archived" + flag
        return f"amazonia sessions --restore {archive_id} --yes" + flag
    return f"amazonia sessions --archive {name} --yes" + flag


def _slice_running(store, name):
    """A queue slice holds the queue lock while it runs; a free or missing lock means it was
    interrupted. The probe creates no file."""
    try:
        with local_lock(store.root / "queue_locks" / (name + ".lock"), "Queue owner is busy", create=False):
            return False
    except FileNotFoundError:
        return False
    except Blocked:
        return True


def _queue(store, name, flag, migration):
    row = store.get("turn_queue", name)
    status = row.get("status") if isinstance(row, dict) else None
    reason = row.get("reason") if isinstance(row, dict) else None
    if status == "running" and not _slice_running(store, name):
        return [("queue_slice_interrupted", "the last queued slice did not finish; `show` records it as "
                "interrupted (it refuses while a slice holds the queue lock) and runs nothing", f"amazonia turn-queue show {name}" + flag)]
    if status != "blocked":
        return []
    why = f"the queued continuation stopped ({reason}); the queue row stays blocked"
    if reason == "checkpoint_cannot_migrate":
        first = migration or "/work"
    else:
        first = "/resume" if reason in SAFE_STOP else "/work"
    # Clearing frees the chat for a new enqueue; it comes after /work, never instead of it.
    uncertain = needs_reconciliation(row)
    clear = (f"amazonia turn-queue clear {name}" + (" --reconciled" if uncertain else "") + flag)
    return [("queue_" + str(reason), why, first),
            ("queue_clear_" + ("after_reconcile" if uncertain else "blocked"),
             "after " + first + ", clearing moves the blocked row to history so the chat can be enqueued again"
             + (" (confirm at a terminal that /work reconciled the slice)" if uncertain else ""), clear)]


def _resume(store, row, flag, flags):
    """chat_resume's candidates and reconciliation rows, as `/resume` and `/work` show them."""
    found, attention = chat_resume.survey(store, row["id"])
    if not row["active"]:
        for item in found:
            if item["kind"] == "ssh":
                flags.append(("ssh_check_unfinished", "an SSH check did not finish", "/resume"))
            elif item["kind"] != "turn":  # the turn is flagged by its migration status
                flags.append((item["kind"] + "_unfinished", f"{item['state']}", f"/resume {item['id']}"))
    for item in attention:
        if item["kind"] == "turn" and item["command"] is None and item["id"] != row["egin_checkpoint"]:
            flags.append(("archived_chat_uncertain", "an archived chat under this name may have had an effect",
                          "amazonia sessions --archived" + flag))
        elif item["kind"] == "turn" and row["migration"] in RUNNABLE and not row["active"]:
            command = item["command"] or "amazonia chat --new-session" + flag
            flags.append(("turn_" + ("stopped" if item["command"] is None else "needs_work"),
                          "the last turn " + ("stopped and cannot continue" if item["command"] is None
                                              else "was blocked or may have had an effect"), command))
        elif item["kind"] != "turn":
            flags.append(("proposal_needs_reconciliation", item["state"], item["command"]))


def _expired(store, row, flags):
    """Expired pending proposals (F1.5): reject-only, typed in the chat; the record stays."""
    from .proposal_expiry import UNKNOWN_AGE, state, window
    limit = window(store)
    for rec in store.items("proposals"):
        if isinstance(rec, dict) and rec.get("session") == row["id"]:
            found = state(store, rec, limit=limit)
            if found:
                age = " (no creation time on record)" if found == UNKNOWN_AGE else ""
                flags.append(("proposal_expired", f"{rec.get('action')} proposal is {found}{age}; it cannot be "
                              "approved: reject it and propose it again if still wanted", f"reject {rec.get('id')}"))


def flags(store, row):
    """[{flag, why, next}] for one `survey` row, most urgent first."""
    flag = state_flag(store)
    found = []
    if store.legacy_checkpoint_lock(row["egin_checkpoint"]).exists():
        found.append(("legacy_lock_unresolved", "an older release's lock on this checkpoint is still on disk; "
                      "it is never removed automatically: inspect the checkpoint before reconciling it",
                      f"amazonia trace {row['id']}" + flag))
    migration = _migration(store, row, flag)
    if migration:
        why = next_step(row["migration"], row["id"])
        if row["migration"] == "in_flight_uncertain":
            why = ("the last step may have had an effect: reconcile it with /work in the previous release, "
                   f"then amazonia sessions --archive {row['id']} --yes{flag}")
        found.append(("migration_" + row["migration"], why, migration))
    found.extend(_queue(store, row["id"], flag, migration))
    _resume(store, row, flag, found)
    _expired(store, row, found)
    return [{"flag": name, "why": why, "next": command} for name, why, command in found]


def annotate(store, row):
    """Add `attention`, `next` and, for an in-chat command, `in` (how to open the chat)."""
    try:
        row["attention"] = flags(store, row)
    except (Blocked, OSError, ValueError, KeyError) as exc:  # an unreadable or corrupt record
        row["attention"] = [{"flag": "records_unreadable", "why": f"a record could not be read ({type(exc).__name__})",
                             "next": f"amazonia trace {row['id']}" + state_flag(store)}]
    row["next"] = row["attention"][0]["next"] if row["attention"] else None
    if row["next"] and row["next"].startswith(("/", "reject ")):
        row["in"] = f"amazonia chat --session {row['id']}" + state_flag(store)
    return row


def listing(store, session=""):
    """`amazonia sessions`: session_status.survey rows, each annotated."""
    return [annotate(store, row) for row in survey(store, session)]


def summary(rows, *, hint=True):
    """The count of chats that need attention; the --stuck hint only for the full listing."""
    stuck = sum(1 for row in rows if row.get("attention"))
    return f"{stuck} of {len(rows)} chats need attention" + (" (amazonia sessions --stuck)" if hint else "")
