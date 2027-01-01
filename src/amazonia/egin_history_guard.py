"""Content-free refusal for unsafe candidate-bearing replay state."""
from __future__ import annotations

import json

from .candidate_transport import _safe_result as bounded_candidate_result
from .storage import digest
from .tool_errors import ToolError

REFUSAL = "Saved Egin history is not safe for this transport; preserve it and start a fresh session."
PROPOSE = "amazonia__propose"
CANDIDATE = "memory_candidate"
DECLINE = {"status": "declined", "reason": "Automatic memory candidates are disabled."}
DECLINE_TEXT = json.dumps(DECLINE, separators=(",", ":"), ensure_ascii=False)
DECLINE_ERROR = "MEMORY_CANDIDATE_DISABLED"


class _DuplicateKey(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise _DuplicateKey
        result[key] = value
    return result


def _json_object(raw):
    if not isinstance(raw, str):
        return None
    try:
        value = json.loads(raw, object_pairs_hook=_unique_object)
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


def _call_envelope(call):
    if not isinstance(call, dict):
        return None
    function = call.get("function")
    envelope = function if isinstance(function, dict) else call
    return envelope if envelope.get("name") == PROPOSE else None


def _call_arguments(call):
    envelope = _call_envelope(call)
    if envelope is None:
        return None, False
    raw = envelope.get("arguments")
    if not isinstance(raw, str):
        return None, True
    args = _json_object(raw)
    if args is None:
        return None, True
    action = args.get("action")
    if action == CANDIDATE or not isinstance(action, str) or not isinstance(args.get("parameters"), dict):
        return args, True
    return args, False


def _safe_placeholder(call):
    """Whether a call is the exact empty projection emitted by the reviewed bridge."""
    if (not isinstance(call, dict) or call.get("type") != "function"
            or not isinstance(call.get("id"), str) or not call["id"]
            or set(call) != {"id", "type", "function"}):
        return False
    function = call.get("function")
    if not isinstance(function, dict) or set(function) != {"name", "arguments"}:
        return False
    args = _json_object(function.get("arguments"))
    return function.get("name") == PROPOSE and args == {"action": CANDIDATE, "parameters": {}}


def _safe_result(message):
    if not isinstance(message, dict) or message.get("role") != "tool":
        return False
    content = message.get("content")
    if not isinstance(content, str):
        return False
    return _safe_output(content)


def _message_candidates(messages):
    """Recognize only complete, exact placeholder/result pairs as safe replay history."""
    if not isinstance(messages, list):
        return False
    safe_ids = set()
    call_ids = []
    candidates = []
    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        calls = message.get("tool_calls")
        if not isinstance(calls, list):
            continue
        for call in calls:
            if isinstance(call, dict) and isinstance(call.get("id"), str):
                call_ids.append(call["id"])
            _, is_candidate = _call_arguments(call)
            if is_candidate:
                candidates.append((index, call))
    for _, call in candidates:
        if not _safe_placeholder(call):
            return True
        call_id = call["id"]
        if call_ids.count(call_id) != 1:
            return True
        matching = [message for message in messages if isinstance(message, dict)
                    and message.get("role") == "tool" and message.get("tool_call_id") == call_id]
        if len(matching) != 1 or not _safe_result(matching[0]):
            return True
        safe_ids.add(id(call))
        safe_ids.add(id(matching[0]))
    for message in messages:
        if id(message) not in safe_ids and _contains_candidate(message, safe_ids):
            return True
    return False


def _event_candidates(events):
    """Recognize only complete fixed native or bridge refusal pairs."""
    if not isinstance(events, list):
        return False
    safe_ids = set()
    safe_call_ids = set()
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        if event.get("type") == "tool_call" and event.get("tool") == PROPOSE:
            arguments = event.get("args")
            call_id = event.get("call_id")
            if not isinstance(arguments, dict) or arguments.get("action") != CANDIDATE:
                continue
            if (set(event) != {"type", "at", "call_id", "tool", "args"}
                    or arguments != {"action": CANDIDATE, "parameters": {}}
                    or not isinstance(call_id, str) or not call_id
                    or sum(1 for row in events if isinstance(row, dict)
                           and row.get("type") == "tool_call" and row.get("call_id") == call_id) != 1):
                return True
            matches = [row for row in events if isinstance(row, dict) and row.get("type") == "tool_result"
                       and row.get("call_id") == call_id]
            if (len(matches) != 1 or set(matches[0]) != {"type", "at", "call_id", "tool", "output"}
                    or matches[0].get("tool") != PROPOSE or not _safe_output(matches[0].get("output"))):
                return True
            safe_ids.update((id(event), id(matches[0])))
            safe_call_ids.add(call_id)
            continue
        if event.get("type") != "tool_started":
            continue
        arguments = event.get("arguments")
        if not (event.get("name") == "propose" and isinstance(arguments, dict)
                and arguments.get("action") == CANDIDATE):
            continue
        expected_args = {"action": CANDIDATE}
        if set(event) != {"type", "name", "arguments"} or arguments != expected_args:
            return True
        if index + 1 >= len(events):
            return True
        finished = events[index + 1]
        if (not isinstance(finished, dict) or set(finished) !=
                {"type", "name", "ok", "error_code", "excerpt"}
                or finished != {"type": "tool_finished", "name": "propose", "ok": False,
                                "error_code": DECLINE_ERROR,
                                "excerpt": "Automatic memory candidates are disabled."}):
            return True
        safe_ids.update((id(event), id(finished)))
    assistant_calls = []
    for event in events:
        calls = event.get("tool_calls") if isinstance(event, dict) and event.get("type") == "assistant" else None
        if not isinstance(calls, list):
            continue
        for call in calls:
            _, is_candidate = _call_arguments(call)
            if is_candidate:
                assistant_calls.append((event, call))
    for event, call in assistant_calls:
        if (not _safe_placeholder(call) or call["id"] not in safe_call_ids
                or sum(1 for _, other in assistant_calls if other.get("id") == call["id"]) != 1):
            return True
        remainder = dict(event)
        remainder.pop("tool_calls", None)
        if _contains_candidate(remainder):
            return True
        safe_ids.add(id(event))
    for event in events:
        if id(event) not in safe_ids and _contains_candidate(event, safe_ids):
            return True
    return False


def _safe_output(raw):
    if not isinstance(raw, str):
        return False
    return raw == DECLINE_TEXT or bounded_candidate_result(_json_object(raw), DECLINE) is not None


def _contains_candidate(value, safe_ids=frozenset()):
    if id(value) in safe_ids:
        return False
    if isinstance(value, list):
        return any(_contains_candidate(item, safe_ids) for item in value)
    if not isinstance(value, dict):
        return False
    if value.get("unsafe_archive_record") is True or value.get("unreadable_archive_record") is True:
        return True
    if value.get("action") == CANDIDATE:
        return True
    if _call_arguments(value)[1]:
        return True
    for key, item in value.items():
        if key == "messages" and isinstance(item, list):
            if _message_candidates(item):
                return True
        elif key == "events" and isinstance(item, list):
            if _event_candidates(item):
                return True
        elif _contains_candidate(key, safe_ids) or _contains_candidate(item, safe_ids):
            return True
    return False


def _scope_key(session, state, project):
    return digest([session, state["id"], state["binding"], project])



def _scope_states(store, session, state, destination_project):
    yield state, state.get("context_project", "") if isinstance(state, dict) else ""
    if not isinstance(state, dict) or not isinstance(state.get("id"), str) or not isinstance(state.get("binding"), str):
        return
    projects = {state.get("context_project", ""), destination_project or ""}
    for project in projects:
        if project == state.get("context_project", ""):
            continue
        key = _scope_key(session, state, project)
        scoped = store.get("context_scopes", key)
        if scoped is not None:
            if not isinstance(scoped, dict):
                yield {"unsafe_archive_record": True}, project
            else:
                yield scoped, project


def _archive_payloads(store, session, state, destination_project):
    for scoped_state, project in _scope_states(store, session, state, destination_project):
        if not isinstance(scoped_state, dict):
            yield {"unsafe_archive_record": True}
            continue
        keys = scoped_state.get("archives", [])
        if not isinstance(keys, list):
            yield {"unsafe_archive_record": True}
            continue
        for key in keys:
            if not isinstance(key, str):
                yield {"unsafe_archive_record": True}
                continue
            row = store.get("context_archives", key)
            if (not isinstance(row, dict) or row.get("session") != session
                    or row.get("project") != project
                    or not _archive_digest(row, key)):
                yield {"unsafe_archive_record": True}
            else:
                yield row


def _archive_digest(row, key):
    try:
        return digest(row) == key
    except (TypeError, ValueError):
        return False


def refuse_legacy_candidate_history(store, session, state, *, destination_project="") -> None:
    """Refuse before replay, recall or restore; never rewrite source records."""
    if _contains_candidate(state):
        raise ToolError("PROTECTED_INPUT", REFUSAL)
    for payload in _archive_payloads(store, session, state, destination_project):
        if _contains_candidate(payload):
            raise ToolError("PROTECTED_INPUT", REFUSAL)
