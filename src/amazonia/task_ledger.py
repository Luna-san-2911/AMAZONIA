"""A deterministic, bounded ledger of what a long task asked, did, lacks and tripped over (R40 P2).

The capsule written by compaction carries it, so the objective survives however many times the
messages are cut. It is derived from the checkpoint only (no model call), never raises on a
malformed or old checkpoint, and stays within MAX_BYTES of canonical JSON.
"""
from .step_log import error_code
from .storage import canonical, digest

MAX_BYTES = 2048
USAGE = "continuation_usage"  # written by auto_continue: {"slices": n} per session
_REQUEST_CHARS, _PLAN_CHARS = 300, 400
# Progressively tighter shapes: (requests kept, chars each, list items kept, chars each, plan chars).
_STAGES = ((8, _REQUEST_CHARS, 8, 120, _PLAN_CHARS), (5, 200, 6, 80, 300), (3, 120, 4, 60, 160),
           (2, 80, 2, 40, 80), (1, 60, 1, 30, 0))


def _text(value, limit):
    value = value if isinstance(value, str) else ""
    return value if len(value) <= limit else value[:max(0, limit - 3)] + "..."


def _list(value):
    return value if isinstance(value, list) else []


def _dict(value):
    return value if isinstance(value, dict) else {}


def _marked(row):
    return "for_calls" in row or any(isinstance(k, str) and k.startswith("egin_") for k in row)


def _requests(state, given):
    """The user's requests in order: the given/anchored ones, else the last one in the messages."""
    found = [a for a in (given if given is not None else _list(state.get("anchors"))) if isinstance(a, str)]
    if given is None:
        inputs = _dict(state.get("user_inputs"))
        rows = [m for m in _list(state.get("messages")) if isinstance(m, dict)
                and m.get("role") == "user" and isinstance(m.get("content"), str) and not _marked(m)]
        last = rows[-1]["content"] if rows else None
        last = inputs.get(digest(last), last) if last else None
        if last and last not in found:
            found.append(last)
        pending = state.get("pending_message")
        if isinstance(pending, str) and pending and pending not in found:
            found.append(pending)
    return found


def _failures(events):
    """Recent tool error codes as `tool:code`, newest last."""
    names, found = {}, []
    for event in events:
        if not isinstance(event, dict):
            continue
        if event.get("type") == "tool_call":
            names[event.get("call_id")] = event.get("tool")
        elif event.get("type") == "tool_result":
            output = event.get("output")
            if isinstance(output, str) and output.startswith("error"):
                try:
                    code = error_code(output)
                except Exception:
                    code = "unparsed"
                tool = names.get(event.get("call_id"))
                found.append(_text((tool if isinstance(tool, str) else "tool").replace("amazonia__", ""), 40)
                             + ":" + _text(str(code), 30))
    return found[-8:]


def _plan(state):
    rows = [m for m in _list(state.get("messages")) if isinstance(m, dict) and m.get("role") == "assistant"
            and isinstance(m.get("content"), str) and m["content"].strip()
            and not m["content"].startswith("Previous work (")]
    if rows:
        return rows[-1]["content"].strip()
    for event in reversed(_list(state.get("events"))):
        if isinstance(event, dict) and event.get("type") == "assistant":
            for key in ("content", "text"):
                if isinstance(event.get(key), str) and event[key].strip():
                    return event[key].strip()
    return ""


def _build(parts, stage):
    keep, chars, items, item_chars, plan_chars = stage
    requests = parts["requests"]
    if len(requests) > keep:
        requests = requests[:1] + requests[len(requests) - keep + 1:] if keep > 1 else requests[-1:]
    ledger = {"objective": [_text(r, chars) for r in requests],
              "done": [_text(r, item_chars) for r in parts["done"][-items:]],
              "pending": [_text(r, item_chars) for r in parts["pending"][:items]],
              "failures": parts["failures"][-min(items, 5):]}
    if parts["plan"] and plan_chars:
        ledger["last_plan"] = _text(parts["plan"], plan_chars)
    if parts["slices"] is not None:
        ledger["slices"] = parts["slices"]
    if parts["context"]:
        ledger["context"] = parts["context"] if stage[0] > 2 else {
            k: parts["context"][k] for k in ("utilization_pct", "compactions") if k in parts["context"]}
    return ledger


def ledger(state, store=None, session=None, *, requests=None):
    """Return the task ledger of a checkpoint; `requests` overrides the anchored user requests.

    The ledger is a pure function of the checkpoint, except `slices`: without a count in the
    checkpoint it is the continuation slices recorded for `session` in `store` (auto_continue).
    """
    state = _dict(state)
    task = _dict(state.get("task"))
    slices = state.get("slices", task.get("slices"))
    if slices is None and store is not None and session:
        try:
            used = (store.get(USAGE, session) or {}).get("slices")
        except Exception:  # noqa: BLE001 - the ledger never raises
            used = None
        slices = used if type(used) is int and used > 0 else None
    usage = {k: v for k, v in _dict(state.get("context_usage")).items()
             if isinstance(v, (int, float, bool)) or v is None}
    parts = {"requests": _requests(state, requests),
             "done": [e for e in _list(task.get("evidence")) if isinstance(e, str)],
             "pending": [e for e in _list(task.get("pending")) if isinstance(e, str)],
             "failures": _failures(_list(state.get("events"))), "plan": _plan(state),
             "slices": slices if type(slices) is int and slices >= 0 else None, "context": usage}
    for stage in _STAGES:
        result = _build(parts, stage)
        if len(canonical(result)) <= MAX_BYTES:
            return result
    return {"objective": [_text(r, 200) for r in parts["requests"][-1:]]}
