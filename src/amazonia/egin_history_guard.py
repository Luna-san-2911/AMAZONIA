"""Content-free refusal for legacy candidate-bearing native replay state."""
from __future__ import annotations

import base64
import json

from .storage import Blocked

REFUSAL = "Saved Egin history is not safe for this transport; preserve it and start a fresh session."
PROPOSE = "amazonia__propose"
CANDIDATE = "memory_candidate"


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _call_is_candidate(call):
    if not isinstance(call, dict):
        return False
    function = call.get("function")
    envelope = function if isinstance(function, dict) else call
    name = envelope.get("name")
    if name != PROPOSE:
        return False
    raw = envelope.get("arguments")
    if isinstance(raw, str):
        try:
            args = json.loads(raw, object_pairs_hook=_unique_object)
        except (ValueError, TypeError):
            return True
    else:
        args = envelope.get("input")
    if not isinstance(args, dict):
        return True
    action, parameters = args.get("action"), args.get("parameters")
    return action == CANDIDATE or not isinstance(action, str) or not isinstance(parameters, dict)


def _contains_candidate(value):
    if isinstance(value, str):
        return CANDIDATE in value
    if isinstance(value, list):
        return any(_contains_candidate(item) for item in value)
    if isinstance(value, dict):
        if value.get("unsafe_archive_record") is True:
            return True
        if value.get("action") == CANDIDATE:
            return True
        if _call_is_candidate(value):
            return True
        return any(_contains_candidate(key) or _contains_candidate(item)
                   for key, item in value.items())
    return False


def _archive_payloads(store, state, session):
    # Scope keys bind the checkpoint and project but omit a reverse session index.
    # Inspect every retained scope rather than guessing which opaque key is relevant.
    scopes = store.items("context_scopes")
    yield from scopes
    for scoped_state in [state, *scopes]:
        for key in scoped_state.get("archives", []) if isinstance(scoped_state, dict) else []:
            if isinstance(key, str):
                row = store.get("context_archives", key)
                yield row if isinstance(row, dict) else {"unsafe_archive_record": True}
    for entry in store.items("archived_sessions"):
        if not isinstance(entry, dict) or entry.get("session") != session:
            continue
        records = entry.get("records")
        if not isinstance(records, dict):
            yield {"unsafe_archive_record": True}
            continue
        for record in records.values():
            if not isinstance(record, dict) or not isinstance(record.get("raw"), str):
                yield {"unsafe_archive_record": True}
                continue
            try:
                yield json.loads(base64.b64decode(record["raw"], validate=True))
            except (ValueError, TypeError):
                # An unreadable retained archive cannot establish a safe replay.
                yield {"unreadable_archive_record": True}


def refuse_legacy_candidate_history(store, session, state) -> None:
    """Refuse before native input/progress/provider work; never rewrite source records."""
    if _contains_candidate(state):
        raise Blocked(REFUSAL)
    for payload in _archive_payloads(store, state, session):
        if _contains_candidate(payload):
            raise Blocked(REFUSAL)
