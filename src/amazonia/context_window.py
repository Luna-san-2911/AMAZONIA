"""Scope and budget the native step input without altering the tool/approval binding."""
import json
import re

from .context_compaction import TIER1, TRIGGER, clear_old_results, compact, last_request, strip_reasoning
from .route_context import DEFAULT, PIN, cut_note
from .storage import Blocked, canonical, digest, ident

_DEFAULT = 32768
_FIELDS = ("user_inputs", "capsule_digest", "messages", "anchors", "observations", "archives", "context_usage")
# The fields `prepare_step(observe=...)` hands to the step log. `amazonia trace` shows exactly these.
OBSERVED = ("compacted", "messages_before", "messages_after", "bytes_before", "bytes_after",
            "omitted_observations", "reasoning_stripped", "reasoning_bytes_removed", "bytes_stripped",
            "exchanges_dropped", "tier1_clears")
RATE_FLOOR = 1.75
RATE_CAP = 4.0
RATE_MARGIN = 0.9  # Calibrated bytes per prompt token, clamped; raised ceilings budget 1.75 (limits).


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
    # Data averaging at least 1.75 bytes per token fills the
    # budget without exceeding the limit minus the reply reserve. The budget is not in the binding.
    numerator, denominator = (7, 4) if ceiling > _DEFAULT else (3, 1)
    return limit, (limit - reserve) * numerator // denominator - len(canonical(specs)) - 1024


def measured_rate(state):
    """Return bytes per prompt token from the first assistant event after the probe, if available."""
    probe = state.get('rate_probe')
    if not isinstance(probe, dict):
        return None
    bytes_ = probe.get('bytes')
    events = probe.get('events')
    if not (isinstance(bytes_, int) and bytes_ > 0 and isinstance(events, int) and events >= 0):
        return None
    evts = state.get('events')
    if not isinstance(evts, list):
        return None
    start_idx = events
    for i in range(start_idx, len(evts)):
        ev = evts[i]
        if isinstance(ev, dict) and ev.get('type') == 'assistant':
            usage = ev.get('usage')
            if isinstance(usage, dict):
                prompt = usage.get('prompt')
                if isinstance(prompt, int) and prompt > 0:
                    return bytes_ / prompt
    return None


def scaled_budget(state, budget):
    """Return a raised-ceiling checkpoint budget rescaled by measured rate; budget not part of binding."""
    pin_val = state.get(PIN, DEFAULT)
    if not (isinstance(pin_val, int) and pin_val > DEFAULT):
        return (budget, None)
    rate = measured_rate(state)
    if rate is None:
        return (budget, None)
    effective = min(max(rate * RATE_MARGIN, RATE_FLOOR), RATE_CAP)
    new_budget = int(budget * effective / RATE_FLOOR)
    return (new_budget, round(rate, 2))


def _scope_key(session, state, project):
    return digest([session, state["id"], state["binding"], project])


def compaction_count(store, session, project, legacy_focus=""):
    """Read the count for the context a turn will open, including saved project scopes."""
    state = store.get("egin_sessions", session, {})
    if state and state.get("context_project", legacy_focus) != project:
        state = store.get("context_scopes", _scope_key(session, state, project), {})
    count = (state.get("context_usage") or {}).get("compactions")
    return count if type(count) is int else 0


def switch_scope(store, session, state, project):
    if project:
        ident(project)
    old = state.get("context_project", "")
    if old != project:
        if state["messages"]:
            store.put("context_scopes", _scope_key(session, state, old), {k: state[k] for k in _FIELDS if k in state})
        saved = store.get("context_scopes", _scope_key(session, state, project), {})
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
    budget, rate = scaled_budget(state, budget)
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
    cleared, current = 0, plain
    if not finished and plain > available * TIER1:
        messages, cleared = clear_old_results(store, session, state, messages, available)
        current = len(canonical(messages))
    compacted = current > available * TRIGGER and bool(messages)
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
        seen = dict(compacted=compacted, messages_before=before, messages_after=len(messages),
                    bytes_before=used, bytes_after=size - overhead, omitted_observations=dropped,
                    reasoning_stripped=stripped, reasoning_bytes_removed=thought,
                    bytes_stripped=used - plain, exchanges_dropped=removed, tier1_clears=cleared)
        observe.update({name: seen[name] for name in OBSERVED})
    state["context_usage"] = {"limit_tokens": limit, "input_budget_bytes": budget, "bytes": size,
                              "utilization_pct": round(size * 100 / budget, 1),
                              "compactions": previous.get("compactions", 0) + int(compacted),
                              "omitted_observations": dropped if compacted else previous.get("omitted_observations", 0),
                              # Pressure: near the budget, or exchanges of the last turn were dropped.
                              # Omitted observations are routine at the capsule's fill and do not count.
                              "tier1_clears": previous.get("tier1_clears", 0) + cleared,
                              "pressure": size > budget * .85 or bool(removed)}
    if rate is not None:
        state['context_usage']['bytes_per_token'] = rate
    state['rate_probe'] = {'bytes': size, 'events': len(state['events'])}
    payload = {k: state[k] for k in ("id", "messages", "stats")}
    # Full events remain in the durable transcript, including interrupted tool receipts.
    events = state["events"][state.get("scope_event_start", 0):][-32:]
    payload["events"] = events if len(canonical(events)) < min(16000, budget // 4) else []
    if pending:
        payload["message"] = pending
    return {**payload, "calls": 1}


CHOOSE = "Choose a retained archive and a nonnegative page"


def _resolve(keys, selected, page):
    """(key, problem): the retained archive a full key or a 12-64 hex prefix names, or why none."""
    if not page.isdecimal():
        return None, CHOOSE
    if selected in keys:
        return selected, None
    if not 12 <= len(selected) <= 64 or re.fullmatch(r"[0-9a-f]+", selected) is None:
        return None, CHOOSE
    found = sorted({key for key in keys if key.startswith(selected)})
    if len(found) > 1:
        return None, "That archive prefix matches several archives; use more characters"
    return (found[0], None) if found else (None, CHOOSE)


def recall(store, session, project, selector):
    state = store.get("egin_sessions", session, {})
    if project != state.get("context_project", ""):
        raise Blocked("Choose the current conversation project")
    if selector:
        from .egin_history_guard import refuse_legacy_candidate_history
        refuse_legacy_candidate_history(store, session, state, destination_project=project)
    keys = state.get("archives", [])
    if not selector:
        return {"archives": keys, "usage": state.get("context_usage")}
    key, _, page = selector.partition(":")
    key, problem = _resolve(keys, key, page or "0")
    if problem:
        raise Blocked(problem)
    row = store.get("context_archives", key)
    if not row or digest(row) != key or row["project"] != project or row["session"] != session:
        raise Blocked("Archive scope or digest changed")
    data = json.dumps([m for m in row["messages"] if m["role"] != "system"], ensure_ascii=False)
    offset = int(page or "0") * 3200
    return {"archive": key, "text": data[offset:offset + 3200],
            "next_page": int(page or "0") + 1 if offset + 3200 < len(data) else None}
