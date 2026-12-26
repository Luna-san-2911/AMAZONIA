"""The migration status of each Home chat, as `amazonia sessions` lists it. Reads only.

home_migration.status says whether a checkpoint runs, migrates or cannot run under this
release. Here an in-flight checkpoint is split by resume_rules.turn_kind: `in_flight` when
its last step died before any recorded effect intent, `in_flight_uncertain` when it may have
had an effect. A chat whose archive or restore started but did not finish is
`archive_pending` or `restore_pending`.
"""
from __future__ import annotations

from .home_migration import status
from .resume_rules import turn_kind
from .session_registry import ARCHIVE, list_sessions, marker
from .storage import Blocked, digest

# Statuses under which the chat's next turn runs (after migrating, for `migratable`).
RUNNABLE = frozenset({"current", "migrated", "migratable", "not_started"})
# A step in flight under the current binding: this release recovers it (/resume), so it is
# archived only when named, never by --all-unmigratable.
CURRENT_IN_FLIGHT = frozenset({"in_flight_current", "in_flight_uncertain_current"})
__all__ = ["ARCHIVE", "CURRENT_IN_FLIGHT", "RUNNABLE", "context", "in_flight_details", "migration_status", "next_step", "survey"]


def context(store):
    """(binary digest, or None when Egin is not verified; current Home specs)."""
    from .core_tools import create_tools
    from .egin_bridge import Capabilities
    from .egin_runtime import verified_binary
    try:
        _, binary_sha = verified_binary(store)
    except Blocked:
        binary_sha = None
    return binary_sha, Capabilities(create_tools(None, None, "binding")).specs


def migration_status(store, selection, checkpoint, known):
    """The migration status of one Home chat checkpoint; reads no credential. A step in flight
    under the current binding is `in_flight_current` / `in_flight_uncertain_current`."""
    from .egin_runtime import EGIN_REVISION, definition_settings
    from .model_profiles import home_prompt
    from .route_context import session_settings
    from .skill_assets import AGENT
    found = marker(store, checkpoint)
    if found and found.get("state") in ("pending", "restoring"):
        return "archive_pending" if found["state"] == "pending" else "restore_pending"
    state = store.get("egin_sessions", checkpoint)
    if not isinstance(state, dict) or not state:
        return "not_started"
    binary_sha, specs = known
    if binary_sha is None:
        return "unverifiable"
    try:
        settings, _ = session_settings(store, selection, state, definition_settings(selection))
    except (Blocked, ValueError, KeyError, TypeError):
        return "unreadable"
    identity = [EGIN_REVISION, binary_sha, selection, settings]
    base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
    binding = digest([*identity, home_prompt(base, selection), specs])
    try:
        found = status(state, identity, binding)
    except Blocked:  # the packaged previous Home specs are missing or changed (frozen_specs)
        return "definition_unavailable"
    if found == "in_flight" and turn_kind(state, store.get("egin_effect_intents", checkpoint, {})) == "uncertain":
        found = "in_flight_uncertain"
    if found.startswith("in_flight") and state.get("binding") == binding:
        found += "_current"
    return found


def survey(store, session="", known=None):
    """list_sessions rows with `migration` and the status of the chat's queue row, if any."""
    rows = list_sessions(store, session)
    known = known or context(store)
    for row in rows:
        row["migration"] = migration_status(store, row["model"], row["egin_checkpoint"], known)
        queue = store.get("turn_queue", row["id"])
        row["queue"] = queue.get("status") if isinstance(queue, dict) else None
    return rows


def next_step(migration, session):
    """What to do about a chat that cannot run under this release."""
    archive = "amazonia sessions --archive " + session
    if migration == "unknown_definition":
        return "the Egin binary or settings changed: reinstall the pinned version or archive with " + archive
    if migration == "in_flight_uncertain":
        return "reconcile the last step with /work in the old release, then " + archive
    if migration == "in_flight_current":
        return "/resume recovers it in this release"
    if migration == "in_flight_uncertain_current":
        return "check the step with /work in this release before /resume or new work"
    if migration == "definition_unavailable":
        return "reinstall AMAZONIA: its packaged previous Home definitions are missing or changed"
    if migration == "unverifiable":
        return "verify the pinned Egin runtime with amazonia install"
    if migration == "archive_pending":
        return "finish the archive with " + archive + " --yes"
    if migration == "restore_pending":
        return "finish the restore with amazonia sessions --restore <archive id> --yes (see --archived)"
    return archive


def in_flight_details(store, checkpoint, state):
    """The interrupted step and the tool calls that started and never finished; no arguments."""
    unfinished = [{"tool": row.get("tool"), "started_at": row.get("started_at"), "receipt": path.stem}
                  for path in sorted((store.root / "tool_receipts").glob("*.json"))
                  for row in [store.get("tool_receipts", path.stem)]
                  if isinstance(row, dict) and row.get("session_sha256") == digest(checkpoint)
                  and row.get("status") == "started"]
    intent = store.get("egin_effect_intents", checkpoint, {})
    return {"step": state.get("local_inflight_step"),
            "effect_intent_step": intent.get("step") if isinstance(intent, dict) else None,
            "tool_receipts_session_sha256": digest(checkpoint), "unfinished_tool_calls": unfinished}

