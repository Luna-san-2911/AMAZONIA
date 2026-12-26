"""The texts of an archive entry (session_archive): its reason, warning and skip reasons."""
from __future__ import annotations

from .storage import Blocked

REASONS = {
    "in_flight": "its last step died in flight before any recorded effect; an in-flight chat never migrates",
    "in_flight_uncertain": "its last step was in flight after an effect intent: it may have had an effect",
    "not_migratable": "saved by a known previous release, in a status that does not migrate",
    "unknown_definition": "no known definition reproduces its binding (another release, binary or route settings)",
    "unreadable": "its route settings or pins could not be read",
    "in_flight_current": "archived by name: its last step (this release) died before any recorded effect",
    "in_flight_uncertain_current": "archived by name: its last step (this release) may have had an effect",
}
FORCED = "archived on request (--force) to free its name; it could run under this release ({})"
WARNINGS = {
    "in_flight": "No effect was recorded for the interrupted step; its earlier tool calls are listed.",
    "in_flight_uncertain": "The last step may have had an effect. Restore it and reconcile it with the "
                           "previous release, which can run it; in this release /work after restoring shows "
                           "the step and its receipts, and the turn cannot be resumed here.",
    "in_flight_current": "No effect was recorded for the interrupted step. Restore it, then /resume in this "
                         "release recovers it.",
    "in_flight_uncertain_current": "The last step may have had an effect. It was saved by this release (the "
                                   "previous release refuses it): restore it, then check the step with /work "
                                   "and /resume in this release.",
}


def reconcile_hint(entry, session):
    """How to reconcile an archived chat whose last step may have had an effect."""
    head = (f"free the name with amazonia sessions --archive {session} --force --yes, then amazonia sessions "
            f"--restore {entry['archive_id']} --yes, ")
    if entry.get("current"):
        return head + "then /work and /resume in this release"
    return head + "and reconcile it with the previous release (here /work only shows the step)"


def reason(exc):
    """A skipped chat's reason: the error type and a message without file paths."""
    if isinstance(exc, Blocked):
        return f"{type(exc).__name__}: {exc}"
    if isinstance(exc, OSError):
        return f"{type(exc).__name__}: {exc.strerror or 'storage error'}"
    return f"{type(exc).__name__}: a record could not be read; run amazonia sessions --archive <session>"
