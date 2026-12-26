"""Per-route context ceilings, raised only from a context length the provider reported.

The shipped `agent.toml` keeps 32,768 tokens for every route. A route listed in CEILINGS may
use its larger ceiling once its own `/v1/models` reported a context length at least that
large: `max_input_tokens` (LiteLLM gateways such as NaviGator) or `max_model_len` (vLLM); when
a row has both, the smaller counts. The model list is read only at setup or `amazonia
model-check` (`refresh`), never during a turn: urllib's timeout applies to each socket
operation, redirects are refused, and the credential goes only to the route's own base URL,
which `providers.normalize_endpoint` restricts to HTTPS or loopback HTTP. The reported value
is non-secret and stored under Home state (`model_contexts`, keyed by the selection digest).

The record only decides the ceiling of a NEW checkpoint. A checkpoint pins its ceiling in
`context_ceiling` when it is created, and every later turn uses that pin, so a changed record
or a changed CEILINGS table never changes an existing session's settings or binding. A checkpoint without a pin (R37 or
earlier, or created before a record existed) uses 32,768 and keeps its previous binding.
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
CEILINGS = {NAVIGATOR_NEMOTRON: 131072}
# A reported length outside this range is treated as no report.
SANE = range(2048, (1 << 24) + 1)
FIELDS = ("max_input_tokens", "max_model_len")
TIMEOUT = 8
CATEGORY = "model_contexts"
PIN = "context_ceiling"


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
    if ceiling is None or (observed(store, selection) or 0) < ceiling:
        return DEFAULT
    return ceiling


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
