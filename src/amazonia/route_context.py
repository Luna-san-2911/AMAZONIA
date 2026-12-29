"""Per-route context ceilings, raised only from a context length the provider reported.

The shipped `agent.toml` keeps 32,768 tokens for every route. A route listed in CEILINGS may
use the reported context length, up to its CEILINGS entry, once its own `/v1/models` reported
at least MIN_RAISE tokens: `max_input_tokens` (LiteLLM gateways such as NaviGator) or `max_model_len` (vLLM); when
a row has both, the smaller counts. The model list is read only at setup or `amazonia
model-check` (`refresh`), never during a turn: urllib's timeout applies to each socket
operation, redirects are refused, and the credential goes only to the route's own base URL,
which `providers.normalize_endpoint` restricts to HTTPS or loopback HTTP. The reported value
is non-secret and stored under Home state (`model_contexts`, keyed by the selection digest).

The record only decides the ceiling of a NEW checkpoint. A checkpoint pins its ceiling in
`context_ceiling` when it is created, and every later turn uses that pin, so a changed record
or a changed CEILINGS table never changes an existing session's settings or binding. A checkpoint without a pin (R37 or
earlier, or created before a record existed) uses 32,768 and keeps its previous binding.

Output cap (R38 P3.4): a NEW checkpoint of a route in OUTPUT_LIMITS pins `output_limit`, sent
to Egin as `max_tokens`; it needs no record. A checkpoint without that pin sends no
`max_tokens` and keeps its binding. Egin keeps no finish_reason, so a model output whose
reported completion tokens reach the cap counts as cut off (`output_cut`); without reported
usage a cut cannot be seen. `reasoning_effort` and sampling settings are added to a route
only when its model profile needs them; Nemotron needs none.
"""
from __future__ import annotations

import time

from .live_check import _request
from .providers import NAVIGATOR_URL, byok_route, read_credential
from .storage import Blocked, digest

NAVIGATOR_NEMOTRON = "byok:chat-completions:" + NAVIGATOR_URL + "|nemotron-3-super-120b-a12b"
DEFAULT = 32768
# Selection -> the context_limit and context_focus a new session may use once the reported
# context length allows it.
CEILINGS = {NAVIGATOR_NEMOTRON: 262144}
MIN_RAISE = 131072  # reported context length must be at least this to trigger a ceiling raise
# A reported length outside this range is treated as no report.
SANE = range(2048, (1 << 24) + 1)
FIELDS = ("max_input_tokens", "max_model_len")
TIMEOUT = 8
CATEGORY = "model_contexts"
PIN = "context_ceiling"
OUTPUT_PIN = "output_limit"
# Selection -> max_tokens of a new session. R38 P2.2: 8,192 cut none of 2,941 normal
# NaviGator Nemotron calls; three runaway outputs of 63k-243k tokens took 27% of model time.
# A new entry needs evidence that the provider counts reasoning in completion_tokens (B5 on
# NaviGator: completion >= reasoning in all 4,902 calls, median reasoning share 0.71);
# otherwise `output_cut` cannot see a cut.
OUTPUT_LIMITS = {NAVIGATOR_NEMOTRON: 8192}
OUTPUT_SANE = range(256, 262144 + 1)
# Egin's own refusal of a tool call whose arguments are not JSON (agent/run.rs); nothing ran.
_JSON_REFUSAL = "error: arguments are not valid JSON"
CUT_NOTE = ("Your previous output reached the {limit:,}-token output limit and was cut off. Split large "
            "content (files, code, long answers) into smaller pieces and keep your reasoning short.")
CUT_MARK = "egin_amazonia_output_cut"  # Egin strips egin_* keys before a model call


def _sane(value):
    return value if type(value) is int and value in SANE else None


def stored_record(store, selection):
    """The stored record for exactly this selection; an unreadable record counts as none."""
    try:
        row = store.get(CATEGORY, digest(selection), {})
    except (OSError, ValueError, TypeError, Blocked):
        return {}
    return row if isinstance(row, dict) and row.get("selection") == selection else {}


def observed(store, selection):
    """The validated context length last reported for this selection, or None."""
    return _sane(stored_record(store, selection).get("reported_context"))


def new_session_ceiling(store, selection):
    """The ceiling a checkpoint created now pins: raised only on a sufficient report."""
    ceiling = CEILINGS.get(selection)
    observed_val = observed(store, selection) or 0
    if ceiling is None or observed_val < MIN_RAISE:
        return DEFAULT
    return min(ceiling, observed_val)


def session_ceiling(store, selection, state):
    """The pinned ceiling of an existing checkpoint, or the record's ceiling for a new one.

    A pin is written only on a route that was eligible when the checkpoint was created, so a
    valid pin is honoured even if CEILINGS later changes or drops the route; CEILINGS
    affects new sessions only. A checkpoint without a pin uses 32,768. A pin that is not a
    sane int is a corrupt checkpoint: falling back would silently change its binding.
    """
    if state is None:
        return new_session_ceiling(store, selection)
    if PIN not in state:
        return DEFAULT
    pinned = state[PIN]
    if _sane(pinned) is None:
        raise Blocked("Corrupt checkpoint context pin; reconcile the checkpoint or start a new session")
    return pinned


def with_ceiling(settings, ceiling):
    """Settings at `ceiling`: unchanged at the shipped 32,768 (or None), else raised or lowered."""
    if ceiling is None or ceiling == DEFAULT:
        return settings
    return {**settings, "context_limit": ceiling, "context_focus": ceiling}


def pin(state, selection, ceiling):
    """Record the ceiling on a new checkpoint of a route that has a raised ceiling."""
    if selection in CEILINGS:
        state[PIN] = ceiling


def session_output_limit(selection, state):
    """The pinned output cap of a checkpoint (None without a pin), or the table's for a new one."""
    if state is None:
        return OUTPUT_LIMITS.get(selection)
    if OUTPUT_PIN not in state:
        return None
    pinned = state[OUTPUT_PIN]
    if type(pinned) is not int or pinned not in OUTPUT_SANE:
        raise Blocked("Corrupt checkpoint output pin; reconcile the checkpoint or start a new session")
    return pinned


def session_settings(store, selection, state, settings):
    """(settings, pins) for a checkpoint; `state` None is a new one, and `pins` are what it records.

    Settings change only by the pinned ceiling and output cap, so a checkpoint without pins
    keeps the shipped settings and its binding."""
    ceiling = session_ceiling(store, selection, state)
    output = session_output_limit(selection, state)
    settings = with_ceiling(settings, ceiling)
    if output is not None:
        settings = {**settings, "max_tokens": output}
    pins = {}
    if state is None:
        pin(pins, selection, ceiling)
        if output is not None:
            pins[OUTPUT_PIN] = output
    return settings, pins


def _reported(result, model):
    """(value, field) from the rows for `model`. Each row takes the smaller of its present
    fields; any invalid present field, no matching row, or rows that disagree give None."""
    rows = result.get("data")
    if not isinstance(rows, list):
        return None
    found = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("id") != model:
            continue
        present = [(row[field], field) for field in FIELDS if row.get(field) is not None]
        if not present or any(_sane(value) is None for value, _ in present):
            return None
        found.add(min(present))
    return found.pop() if len(found) == 1 else None


def observe(store, selection, *, timeout=TIMEOUT):
    """Read the route's `/v1/models` once; None for a route without a raised ceiling.

    A failed request (unreachable, HTTP error, redirect, non-JSON) raises Blocked. A JSON
    answer without a usable value returns status `not_reported`. In both cases the existing
    record is kept. Only a valid reported number replaces it, so a smaller one lowers it.
    """
    if selection not in CEILINGS:
        return None
    route = byok_route(selection)
    if route.protocol != "chat-completions":
        raise Blocked("Context probing supports Chat Completions routes only")
    key = read_credential(selection)
    if not key:
        raise Blocked("The route's API key is unavailable; run amazonia setup model")
    result = _request(route.base_url + "/models",
                      {"Accept": "application/json", "Authorization": "Bearer " + key},
                      timeout=timeout, no_redirect=True, response_limit=4 * 1024 * 1024)
    reported = _reported(result, route.model)
    if reported is None:
        return {"status": "not_reported"}
    row = {"selection": selection, "reported_context": reported[0], "reported_field": reported[1],
           "observed_at": time.time()}
    store.put(CATEGORY, digest(selection), row)
    return {"status": "reported", **row}


def refresh(store, selection):
    """Probe and describe the outcome for setup and model-check; None without a raised ceiling."""
    if selection not in CEILINGS:
        return None
    try:
        outcome = observe(store, selection)
    except Blocked as exc:
        outcome = {"status": "probe_failed", "reason": str(exc)[:200]}
    ceiling = new_session_ceiling(store, selection)
    if outcome["status"] == "reported":
        text = f"Reported {outcome['reported_field']} = {outcome['reported_context']:,}; "
    elif outcome["status"] == "not_reported":
        text = "The model list gave no usable context length; the previous record is kept; "
    else:
        text = "Model list unavailable (" + outcome["reason"] + "); the previous record is kept; "
    verb = "raised to" if ceiling > DEFAULT else "kept at"
    text += f"new sessions: {verb} {ceiling:,} tokens. Existing sessions keep their own limit."
    return {**outcome, "new_session_ceiling": ceiling, "message": text}


def output_cut(event, limit):
    """Whether an Egin `assistant` event's reported completion tokens reached the cap `limit`."""
    usage = event.get("usage") if isinstance(event, dict) and event.get("type") == "assistant" else None
    used = usage.get("completion") if isinstance(usage, dict) else None
    return type(limit) is int and type(used) is int and used >= limit


def cut_dispatches(events, limit):
    """Tool names of calls from cut outputs that still ran: Egin answered them with a
    tool_result (it refuses arguments that are not JSON without one, but runs blank arguments
    as {}, and a provider may re-close cut arguments into valid JSON)."""
    results = {e.get("call_id"): e.get("output") for e in events
               if isinstance(e, dict) and e.get("type") == "tool_result"}
    names = []
    for event in events:
        if not output_cut(event, limit) or not isinstance(event.get("tool_calls"), list):
            continue
        for call in event["tool_calls"]:
            if not isinstance(call, dict) or call.get("id") not in results:
                continue
            output = results[call["id"]]
            if not (isinstance(output, str) and output.startswith(_JSON_REFUSAL)):
                function = call.get("function")
                names.append(function.get("name") if isinstance(function, dict) else None)
    return names


def cut_note(state, messages):
    """The note telling the model its last output was cut, once per cut output, or None.

    Added as an Egin-marked user message (never the system prompt, so the binding is
    unchanged), and not while the last message holds tool calls still awaiting results."""
    limit = state.get(OUTPUT_PIN)
    events = state.get("events") or []
    index = next((i for i in reversed(range(len(events)))
                  if isinstance(events[i], dict) and events[i].get("type") == "assistant"), None)
    if index is None or state.get("output_cut_noted") == index or not output_cut(events[index], limit):
        return None
    last = messages[-1] if messages and isinstance(messages[-1], dict) else {}
    if last.get("role") == "assistant" and last.get("tool_calls"):
        return None
    state["output_cut_noted"] = index
    return {"role": "user", "content": CUT_NOTE.format(limit=limit), CUT_MARK: limit}
