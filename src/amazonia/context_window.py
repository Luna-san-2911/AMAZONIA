"""Scope and budget the native step input without altering the tool/approval binding."""
import json

from .context_compaction import TRIGGER, compact, last_request, strip_reasoning
from .route_context import cut_note
from .storage import Blocked, canonical, digest, ident

_DEFAULT = 32768
_FIELDS = ("user_inputs", "capsule_digest", "messages", "anchors", "observations", "archives", "context_usage")


def limits(store, selection, settings, specs):
    # A local operator can lower the native ceiling for a smaller model.
    configured = store.get("runtime", "context_limits", {}).get(selection, {})
    ceiling = settings.get("context_limit", _DEFAULT)
    limit = configured.get("tokens", ceiling)
    if type(limit) is not int or not 2048 <= limit <= ceiling:
        raise Blocked("Invalid model context limit. Check runtime/context_limits")
    reserve = configured.get("reply_tokens", min(4096, limit // 5))
    if type(reserve) is not int or not 256 <= reserve <= limit // 2:
        raise Blocked("Invalid response reserve")
    # A session with a pinned output cap (route_context) keeps room for a whole capped reply.
    output = settings.get("max_tokens")
    reserve = max(reserve, output) if type(output) is int and output <= limit // 2 else reserve
    # Approximate bytes per token, leaving headroom for provider-specific formatting: 3 for
    # the shipped ceiling. A raised per-route ceiling (route_context) counts 1.75, so numeric
    # data averaging at least 1.75 bytes per token (R38 P2.2 measured about 1.8) fills the
    # budget without exceeding the limit minus the reply reserve. The budget is not in the binding.
    numerator, denominator = (7, 4) if ceiling > _DEFAULT else (3, 1)
    return limit, (limit - reserve) * numerator // denominator - len(canonical(specs)) - 1024


def switch_scope(store, session, state, project):
    if project:
        ident(project)
    old = state.get("context_project", "")
    if old != project:
        def key(scope):
            return digest([session, state["id"], state["binding"], scope])
        if state["messages"]:
            store.put("context_scopes", key(old), {k: state[k] for k in _FIELDS if k in state})
        saved = store.get("context_scopes", key(project), {})
        for name in _FIELDS:
            state.pop(name, None)
        state.update(saved)
        state.setdefault("messages", [])
        state["scope_event_start"] = len(state["events"])
    state["context_project"] = project


def prepare_step(store, session, state, window, instructions, observe=None):
    """Return the next step input; `observe` (a dict) receives the context sizes, nothing else.

    Reasoning before the last request is removed from the checkpoint, not only the payload: Egin
    returns the messages it was given. The text stays in the `assistant` events.
    """
    limit, budget = window
    pending = state.get("pending_message") or ""
    original = state["messages"]
    used, before = len(canonical(original)), len(original)
    overhead = len(canonical(pending)) + (0 if original else len(instructions.encode()))
    available = budget - overhead
    previous = state.get("context_usage", {})
    if available < 256:
        raise Blocked("Current request exceeds the model context budget. Shorten the request or raise the limit")
    # A pending request at a turn start makes every earlier reply history. Reviewed steering
    # arrives mid-turn, after events of the running turn: the chain it interrupts stays as it is.
    # start_turn always records turn_event_start, so a running turn without one was not just started.
    start = state.get("turn_event_start")
    steering = bool(pending) and (start < len(state["events"]) if type(start) is int
                                  else state.get("status") == "running")
    finished = bool(pending) and not steering
    end = len(original) if finished else (last_request(original) or 0)
    messages, stripped, thought = strip_reasoning(original, end)
    plain = len(canonical(messages))
    compacted = plain > available * TRIGGER and bool(messages)
    dropped = removed = 0
    if compacted:
        messages, dropped, removed = compact(store, session, state, messages, available, finished)
    # After a cut output, tell the model once (an Egin-marked note; not in the binding).
    note = cut_note(state, messages)
    if note is not None:
        messages = messages + [note]
    state["messages"] = messages
    size = len(canonical(messages)) + overhead
    if observe is not None:
        observe.update(compacted=compacted, messages_before=before, messages_after=len(messages),
                       bytes_before=used, bytes_after=size - overhead, omitted_observations=dropped,
                       reasoning_stripped=stripped, reasoning_bytes_removed=thought,
                       bytes_stripped=used - plain, exchanges_dropped=removed)
    state["context_usage"] = {"limit_tokens": limit, "input_budget_bytes": budget, "bytes": size,
                              "utilization_pct": round(size * 100 / budget, 1),
                              "compactions": previous.get("compactions", 0) + int(compacted),
                              "omitted_observations": dropped if compacted else previous.get("omitted_observations", 0),
                              # Pressure: near the budget, or exchanges of the last turn were dropped.
                              # Omitted observations are routine at the capsule's fill and do not count.
                              "pressure": size > budget * .85 or bool(removed)}
    payload = {k: state[k] for k in ("id", "messages", "stats")}
    # Full events remain in the durable transcript, including interrupted tool receipts.
    events = state["events"][state.get("scope_event_start", 0):][-32:]
    payload["events"] = events if len(canonical(events)) < min(16000, budget // 4) else []
    if pending:
        payload["message"] = pending
    return {**payload, "calls": 1}


def recall(store, session, project, selector):
    state = store.get("egin_sessions", session, {})
    if project != state.get("context_project", ""):
        raise Blocked("Choose the current conversation project")
    keys = state.get("archives", [])
    if not selector:
        return {"archives": keys, "usage": state.get("context_usage")}
    key, _, page = selector.partition(":")
    if key not in keys or not (page or "0").isdecimal():
        raise Blocked("Choose a retained archive and a nonnegative page")
    row = store.get("context_archives", key)
    if not row or digest(row) != key or row["project"] != project or row["session"] != session:
        raise Blocked("Archive scope or digest changed")
    data = json.dumps([m for m in row["messages"] if m["role"] != "system"], ensure_ascii=False)
    offset = int(page or "0") * 3200
    return {"archive": key, "text": data[offset:offset + 3200],
            "next_page": int(page or "0") + 1 if offset + 3200 < len(data) else None}
