"""A reversible archive for Home chats that cannot run under this release.

`amazonia sessions --archive` frees the name of a chat that cannot run (session_status: in
flight, a known definition whose status does not migrate, an unknown definition, unreadable).
The chat's Egin records (checkpoint, effect intents, step log) and its tool receipts stay in
place under the old checkpoint ID, as evidence for reconciliation and for `amazonia trace`;
a new chat under the name gets a new checkpoint ID (session_registry._fresh), so their Egin
records, receipts and name-keyed records never mix, and its new coding task IDs (worktrees,
worker runs) include that checkpoint ID (session_registry.code_task_scope). Only the records
keyed by the name move into the archive entry, byte for byte (base64 and SHA-256), so an
unparsable record moves too. `--force` (a named, idle chat only) archives a chat that could
run, to free the name for restoring an archived one.

Two kinds of record stay under the name and are shared with a new chat, by design:
- Proposals: the entry links those it found, and session_registry.predecessor_proposals tags
  them (and any made before the new chat) as from the archived chat. A tagged proposal is
  listed with its archive ID, is never taken by a bare `yes`, and gets no model follow-up.
- `ssh_verification`: a store-only, replayable check of a saved SSH profile, which the new
  chat may continue or repeat safely.

Every step holds the chat's session, queue, checkpoint and Hub inbox locks, and can be
repeated. The entry (ID `digest([name, checkpoint, round])`, the round counted from the entry
files) is written first as `pending`; a marker on the checkpoint ID then stops the chat, the
Hub inbox and the queue from changing anything until it is finished. Each name-keyed record is
copied into the entry, re-copied if it changed, and removed only once its verified copy is in
the entry, the interactive record last; the entry then becomes `complete`. Restore marks the
entry and the marker `restoring`, writes the interactive record back first (from then on its
marker refuses the chat, the Hub and the queue), then the other records, then marks both
`restored`. Without --yes both only report what they would do. A restore refused because a
newer chat holds the name names the commands: archive that chat with --force, then restore.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import time

from .archive_text import FORCED, REASONS, WARNINGS, reason as _reason
from .archive_rounds import NAMED, earlier as _earlier, idle as _idle, refresh as _refresh
from .home_migration import ARCHIVABLE
from .session_registry import (ARCHIVE_MARKERS, _exclusive_session, inbox_lock, marker,
                               predecessor_proposals)
from .session_status import ARCHIVE, CURRENT_IN_FLIGHT, context, in_flight_details, migration_status, next_step, survey
from .storage import Blocked, atomic_bytes, digest, ident, local_lock

# Records keyed by the chat's name, moved in this order (the interactive record last) and
# restored in the reverse order (the interactive record first).
NAME_KEYED = ("turn_queue", "hub_steering", "session_focus", "memory_sessions", "learning_sessions",
              "user_turns", "interactive_sessions")
OVERRIDES = ("AMAZONIA_EGIN_BIN", "AMAZONIA_EGIN_SHA256")
PER_CHAT_ERRORS = (Blocked, OSError, ValueError, KeyError, TypeError)


def remove(store, category, key):
    store.path(category, key).unlink()


def write(store, category, key, raw):
    atomic_bytes(store.path(category, key), raw)


def _raw(store, category, session):
    path = store.path(category, session)
    return path.read_bytes() if path.exists() else None


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _copy(raw):
    return {"sha256": _sha(raw), "raw": base64.b64encode(raw).decode("ascii")}


def _bytes(copy):
    raw = base64.b64decode(copy["raw"], validate=True)
    if _sha(raw) != copy["sha256"]:
        raise ValueError("An archived record copy does not match its SHA-256")
    return raw


def _same(raw, copy):
    return _sha(raw) == copy["sha256"]


def _points_at(raw, checkpoint):
    try:
        return json.loads(raw).get("egin_id") == checkpoint
    except (ValueError, AttributeError):
        return False


@contextlib.contextmanager
def _locked(store, session, checkpoint):
    queue_lock = store.root / "queue_locks" / (session + ".lock")
    with _exclusive_session(store, session), local_lock(queue_lock, "Queue owner is busy"), \
            store.checkpoint_ownership(checkpoint, True), inbox_lock(store, session):
        yield


def _entries(store, session, checkpoint):
    return [row for row in store.items(ARCHIVE) if isinstance(row, dict)
            and row.get("session") == session and row.get("egin_checkpoint") == checkpoint]


def _summary(entry):
    return {k: v for k, v in entry.items() if k not in ("records", "superseded")}


def _entry_id(session, checkpoint, number):
    return "a-" + digest([session, checkpoint, number])[:40]


def _new_entry(store, row, known, forced=False):
    session, checkpoint = row["id"], row["egin_checkpoint"]
    if migration_status(store, row["model"], checkpoint, known) != row["migration"]:
        raise Blocked(f"Session {session} changed while archiving; run amazonia sessions again")
    if forced:
        _idle(store, session, checkpoint)
    number = 0  # rounds are counted from the entry files, readable or not
    while store.path(ARCHIVE, _entry_id(session, checkpoint, number)).exists():
        number += 1
    entry = {"archive_id": _entry_id(session, checkpoint, number), "round": number,
             "session": session, "egin_checkpoint": checkpoint, "model": row["model"],
             "migration": row["migration"],
             "reason": FORCED.format(row["migration"]) if forced else REASONS[row["migration"]],
             "next": ("restore it with amazonia sessions --restore <archive id> --yes" if forced
                      else next_step(row["migration"], session)), "state": "pending", "records": {},
             "moves": [c for c in NAME_KEYED if store.path(c, session).exists()]}
    if forced:
        entry["forced"] = True
    entry["current"] = row["migration"] in CURRENT_IN_FLIGHT  # saved by this release: reconcile here
    if row["migration"] in WARNINGS:
        entry["warning"] = WARNINGS[row["migration"]]
        entry["in_flight"] = in_flight_details(store, checkpoint, store.get("egin_sessions", checkpoint) or {})
    return entry


def _write_new(store, entry):
    path = store.path(ARCHIVE, entry["archive_id"])
    if path.exists():
        raise Blocked(f"Session {entry['session']}: archive entry {entry['archive_id']} already exists; "
                      "nothing was changed")
    store.put(ARCHIVE, entry["archive_id"], entry)


def _link_proposals(store, entry):
    """Link the proposals under the name that no other archived chat holds (under the locks)."""
    session = entry["session"]
    others = predecessor_proposals(store, session, exclude=entry["archive_id"])
    found = sorted(row["id"] for row in store.items("proposals") if isinstance(row, dict)
                   and row.get("session") == session and isinstance(row.get("id"), str) and row["id"] not in others)
    linked = sorted(set(entry.get("proposals") or []) | set(found))
    if linked != entry.get("proposals"):
        entry["proposals"] = linked
        store.put(ARCHIVE, entry["archive_id"], entry)


def _move(store, entry):
    """Copy, verify and remove each name-keyed record, the interactive record last."""
    session = entry["session"]
    _link_proposals(store, entry)
    for category in NAME_KEYED:
        raw = _raw(store, category, session)
        if raw is None:
            continue
        copy = entry["records"].get(category)
        if copy is None or not _same(raw, copy):
            if copy is not None:  # rewritten while pending: keep the earlier copy too
                entry.setdefault("superseded", []).append({"category": category, **copy})
            entry["records"][category] = _copy(raw)
            store.put(ARCHIVE, entry["archive_id"], entry)
        stored = store.get(ARCHIVE, entry["archive_id"])["records"][category]
        if _bytes(stored) != raw:
            raise Blocked(f"Session {session}: the archived copy of {category} did not verify; nothing removed")
        remove(store, category, session)
    _complete(store, entry)


def _complete(store, entry):
    # The marker first: an entry still pending after a crash here is finished as an orphan.
    _mark(store, entry, "complete")
    entry.update(state="complete", completed_at=time.time())
    store.put(ARCHIVE, entry["archive_id"], entry)


def _archive_one(store, row, yes, known, forced=False):
    session, checkpoint = ident(row["id"]), ident(row["egin_checkpoint"])
    with _locked(store, session, checkpoint):
        pending = [e for e in _entries(store, session, checkpoint) if e.get("state") == "pending"]
        found = marker(store, checkpoint)
        if pending:
            entry = _refresh(store, pending[0], row, known)
            # The marker marks this entry, or was not written yet: then it is absent or still
            # the settled marker of an earlier round.
            ours = found is not None and found.get("archive_id") == entry["archive_id"]
            if found is not None and not (ours and found.get("state") == "pending") and not (
                    not ours and _earlier(store, found, entry)):
                raise Blocked(f"Session {session}: the archive marker does not match; nothing was changed")
        elif row["migration"] == "archive_pending" or found is not None and found.get("state") != "restored":
            raise Blocked(f"Session {session}: no unfinished archive entry matches its marker")
        else:
            entry = _new_entry(store, row, known, forced)
        if not yes:
            return _summary(entry)
        if "archived_at" not in entry:
            entry["archived_at"] = time.time()
            _write_new(store, entry)  # written before anything moves
        _mark(store, entry, "pending")
        _move(store, entry)
        return _summary(entry)


def _finish_orphan(store, entry, yes):
    """A pending entry whose interactive record was already moved: every record moved before it,
    so only the state is left. A record now under the name belongs to a new chat; it is never
    touched."""
    session, checkpoint = ident(entry["session"]), ident(entry["egin_checkpoint"])
    with _locked(store, session, checkpoint):
        entry = store.get(ARCHIVE, entry["archive_id"])
        if entry.get("state") != "pending" or "interactive_sessions" not in entry["records"]:
            raise Blocked(f"Session {session}: the archive entry changed; run amazonia sessions again")
        live = _raw(store, "interactive_sessions", session)
        if live is not None and _same(live, entry["records"]["interactive_sessions"]):
            raise Blocked(f"Session {session}: its interactive record is back; run the archive again")
        if yes:
            _complete(store, entry)
        return _summary(entry)


def _orphans(store, listed):
    return [row for row in store.items(ARCHIVE) if isinstance(row, dict) and row.get("state") == "pending"
            and "interactive_sessions" in row.get("records", {})
            and (row.get("session"), row.get("egin_checkpoint")) not in listed]


def _refuse_bulk(rows):
    """A bulk archive under a binary override, or when every chat looks unknown, would archive
    chats whose definition is fine: the binary or route settings changed, not the chats."""
    if any(os.environ.get(name) for name in OVERRIDES):
        raise Blocked("An Egin binary override (AMAZONIA_EGIN_BIN or AMAZONIA_EGIN_SHA256) is set: chats "
                      "may look unknown_definition only because of it. Unset it, or archive each chat by name.")
    judged = [row["migration"] for row in rows if row["migration"] != "not_started"]
    if judged and set(judged) == {"unknown_definition"}:
        raise Blocked("Every chat is unknown_definition: the Egin binary or the route settings likely changed. "
                      "Check amazonia install and the route settings, or archive each chat by name.")


def archive(store, session, *, all_unmigratable=False, include_uncertain=False, yes=False, force=False):
    """Archive one chat, or every chat whose migration status is archivable.

    force (a named chat only): archive an idle chat whatever its status, to free the name, for
    example for restoring an archived chat. It is as reversible as any archive."""
    if bool(session) == all_unmigratable:
        raise ValueError("Name one session or use --all-unmigratable")
    if force and not session:
        raise ValueError("--force archives one named session, never --all-unmigratable")
    known = context(store)
    rows = survey(store, session, known)
    if all_unmigratable:
        _refuse_bulk(rows)
    orphans = [e for e in _orphans(store, {(r["id"], r["egin_checkpoint"]) for r in rows})
               if not session or e["session"] == session]
    if session and not rows and not orphans:
        raise Blocked("No Home session named " + session)
    done, skipped = [], []
    for row in rows:
        if session and row["migration"] == "restore_pending":
            found = marker(store, row["egin_checkpoint"]) or {}
            raise Blocked(f"Session {session}: its restore did not finish; run amazonia sessions --restore "
                          f"{found.get('archive_id', '<archive id>')} --yes")
        allowed = NAMED if session else ARCHIVABLE  # a current chat in flight only when named
        forced = force and row["migration"] not in allowed
        if row["migration"] not in allowed and not forced:
            if session and not orphans:
                raise Blocked(f"Session {session} is {row['migration']}; only a chat that cannot "
                              "migrate is archived, unless --force is given to free its name")
            continue
        if row["migration"] == "in_flight_uncertain" and not session and not include_uncertain:
            skipped.append({"session": row["id"], "reason": "its last step may have had an effect; reconcile "
                            "with /work, or name it, or pass --include-uncertain"})
            continue
        try:
            done.append(_archive_one(store, row, yes, known, forced))
        except PER_CHAT_ERRORS as exc:
            if session:
                raise
            skipped.append({"session": row["id"], "reason": _reason(exc)})
    for entry in orphans:
        try:
            done.append(_finish_orphan(store, entry, yes))
        except PER_CHAT_ERRORS as exc:
            skipped.append({"session": entry["session"], "reason": _reason(exc)})
    result = {"archived" if yes else "would_archive": done, "skipped": skipped}
    if not yes:
        result["confirm"] = "Nothing changed. Run again with --yes to archive."
    return result


def _restorable(store, saved, session, checkpoint):
    """The copies to write back, the interactive record first; Blocked when the name is in use.

    A live record under the name is the chat's own only when the live interactive record is this
    checkpoint's (a pending archive, or an interrupted restore); otherwise any record without
    the same archived copy belongs to someone else."""
    live = _raw(store, "interactive_sessions", session)
    ours = live is not None and _points_at(live, checkpoint)
    missing = []
    for category in reversed(NAME_KEYED):
        copy, raw = saved["records"].get(category), _raw(store, category, session)
        if raw is None:
            if copy is not None:
                missing.append((category, _bytes(copy)))
        elif copy is not None and not _same(raw, copy) or copy is None and not ours:
            raise Blocked(f"The name {session} is in use again ({category} is not the archived one); nothing "
                          f"was changed. Archive the current chat first with amazonia sessions --archive {session} "
                          f"--force --yes, then run amazonia sessions --restore {saved['archive_id']} --yes.")
    return missing


def restore(store, archive_id, *, yes=False):
    """Put an archived chat's name-keyed records back, if nothing else uses the name now."""
    saved = store.get(ARCHIVE, ident(archive_id))
    if not isinstance(saved, dict) or "records" not in saved:
        raise Blocked("No archived session " + archive_id)
    session, checkpoint = ident(saved["session"]), ident(saved["egin_checkpoint"])
    with _locked(store, session, checkpoint):
        saved = store.get(ARCHIVE, archive_id)
        found = marker(store, checkpoint)
        if saved.get("state") == "restored":
            if yes and found is not None and found.get("archive_id") == archive_id and found.get("state") != "restored":
                _mark(store, saved, "restored")  # interrupted after the entry: finish the marker
            return {"restored": archive_id, "restored_at": saved["restored_at"]}
        if found is not None and found.get("archive_id") != archive_id and found.get("state") != "restored":
            raise Blocked("A later archive of this checkpoint exists; restore that one")
        if yes:
            from .egin_history_guard import REFUSAL, refuse_legacy_candidate_history
            checkpoint_state = store.get("egin_sessions", checkpoint)
            records = saved.get("records")
            if not isinstance(checkpoint_state, dict) or not isinstance(records, dict):
                raise Blocked(REFUSAL)
            destination_project = checkpoint_state.get("context_project", "")
            focus_copy = records.get("session_focus")
            if focus_copy is not None:
                try:
                    focus = json.loads(_bytes(focus_copy))
                except (ValueError, TypeError, KeyError):
                    raise Blocked(REFUSAL) from None
                if not isinstance(focus, dict) or not isinstance(focus.get("project", ""), str):
                    raise Blocked(REFUSAL)
                destination_project = focus.get("project", "")
            refuse_legacy_candidate_history(store, checkpoint, checkpoint_state,
                                             destination_project=destination_project)
        missing = _restorable(store, saved, session, checkpoint)
        if not yes:
            return {"would_restore": archive_id, "session": session,
                    "confirm": "Nothing changed. Run again with --yes to restore."}
        _mark(store, saved, "restoring")
        saved["state"] = "restoring"
        store.put(ARCHIVE, archive_id, saved)
        for category, raw in missing:  # the interactive record first: its marker now refuses changes
            write(store, category, session, raw)
        # The entry first: until the marker follows, the chat refuses with "restore again".
        saved.update(state="restored", restored_at=time.time())
        store.put(ARCHIVE, archive_id, saved)
        _mark(store, saved, "restored")
    return {"restored": archive_id, "session": session}


def _mark(store, entry, state):
    store.put(ARCHIVE_MARKERS, entry["egin_checkpoint"], {"archive_id": entry["archive_id"],
                                                          "session": entry["session"], "state": state})


def archived(store):
    """The archive entries without their record copies."""
    return [_summary(row) for row in store.items(ARCHIVE) if isinstance(row, dict)]
