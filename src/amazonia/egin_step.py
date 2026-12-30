"""Bounded native Egin steps: dispatch marking, step output, safe retry and usage metrics.

The caller owns the checkpoint, its binding and the agent folder. Every step saves its
intent before any model call or trusted callback, and a stopped step is retried at most
once, only when no unsafe capability was dispatched.
"""
from __future__ import annotations

import json
import os
import time
import uuid

from .context_window import prepare_step
from .egin_bridge import bridge, notify_progress
from .events import emit_event
from .process import ProcessTimeout
from .provider_errors import refusal
from .route_context import OUTPUT_PIN, cut_dispatches, output_cut
from .step_log import clean_tool
from .storage import Blocked
from .task_runtime import advance, finish_turn
from .telemetry import report_event

MAX_TRACE = 16_000_000
_ENVIRONMENT = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL",
                # P5.1: proxy and CA settings the model call needs behind a site proxy.
                "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
                "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE"}

_PROXIES = {"HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY"}


class _StoppedStep(Blocked):
    """Egin returned from its subprocess without a successful checkpoint."""


def _parse_step(response):
    if response.code:
        raise _StoppedStep("native_exit")
    result = None
    for line in response.stdout.splitlines():
        try:
            value = json.loads(line)
        except ValueError as exc:
            raise Blocked("Unexpected Egin step output") from exc
        if not isinstance(value, dict):
            raise Blocked("Invalid Egin step event")
        if "result" in value:
            if result is not None:
                raise Blocked("Multiple Egin step results")
            result = value["result"]
    if (not isinstance(result, dict) or not isinstance(result.get("messages"), list)
            or not isinstance(result.get("events"), list) or not isinstance(result.get("stats"), dict)
            or result.get("status") not in ("running", "done", "waiting", "error", "cancelled", "idle")):
        raise Blocked("Missing or invalid Egin checkpoint")
    if result["status"] == "error":
        raise _StoppedStep("native_error")
    return result


def _usage_deltas(previous, current):
    """Report only actual numeric Egin counters; never estimate token costs."""
    if not isinstance(previous, dict) or not isinstance(current, dict):
        return {}
    metrics = {}
    for name in ("input_tokens", "output_tokens", "total_tokens",
                 "prompt_tokens", "completion_tokens"):
        old, new = previous.get(name, 0), current.get(name)
        if (type(new) is int and new >= 0 and type(old) is int and
                0 <= old <= new):
            metrics[name] = new - old
    return metrics


def turn_metrics(state, recent, baseline_stats, model_calls):
    """Counters for one completed turn: calls, actual usage deltas and context usage."""
    metrics = {"model_calls": model_calls,
               "tool_calls": sum(ev.get("type") == "tool_call"
                                 for ev in recent if isinstance(ev, dict))}
    metrics.update(_usage_deltas(baseline_stats, state["stats"]))
    usage = state.get("context_usage", {})
    metrics.update({"context_" + k: v for k, v in usage.items() if type(v) in {float, int}})
    return metrics


def emit_commit(progress, state, result, sent, previous_stats, compactions):
    """Tell the event channel what a committed step added; it can never raise into the turn.

    Returns the compaction count seen, so the caller reports a compaction once. Events are
    display only: the step log stays content-free and is not touched here.
    """
    seen = compactions
    if getattr(progress, "event", None) is None:
        return seen
    try:
        for message in result["messages"][sent:]:
            text = message.get("content") if isinstance(message, dict) and message.get("role") == "assistant" else None
            if isinstance(text, str) and text.strip():
                emit_event(progress, "assistant_text", text=text)
        emit_event(progress, "step_committed", usage=_usage_deltas(previous_stats, state["stats"]))
        usage = dict(state.get("context_usage") or {})
        seen = usage.get("compactions", compactions)
        if type(seen) is int and seen > compactions:
            emit_event(progress, "compacted", compactions=seen)
        emit_event(progress, "context", usage=usage)
    except Exception:  # noqa: BLE001
        pass
    return seen if type(seen) is int else compactions


class DispatchMarker:
    """Record the effect intent of a local step once, before its first unsafe dispatch."""

    def __init__(self, owner):
        self.owner, self.step_id, self.marked = owner, None, None

    def __call__(self):
        owner = self.owner
        if getattr(owner, "cancelled", None) and owner.cancelled():
            raise Blocked("Cancelled before dispatch")
        if self.step_id is None:
            raise Blocked("Capability dispatch outside a recorded Egin step")
        if self.marked != self.step_id:
            owner.store.put("egin_effect_intents", owner.session, {"step": self.step_id})
            self.marked = self.step_id


def step_environment(credentials, url, token):
    """Pass only portable process variables, the model credential and the bridge token."""
    env = {k: v for k, v in os.environ.items() if k.upper() in _ENVIRONMENT}
    for k in [k for k in env if k.upper() in _PROXIES]:
        if "@" in env[k] and k.upper() != "NO_PROXY":
            del env[k]  # a proxy URL with userinfo carries a credential
    env.update(credentials, AMAZONIA_EGIN_BRIDGE_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url)
    return env


def _stopped(owner, state, caps, reason, read_only_dispatches, log, *, abandon=False, **record):
    """Record a stopped step that dispatched no unsafe capability as a recovery, then log it."""
    try:
        advance(caps.task, "blocked" if abandon else "recovering")
        if abandon:
            state.update(status="idle", pending_message=None)
        caps.task.pop("last_read", None)  # the model never saw this step's reads
        state.update(inflight=False, remaining=state["remaining"] - 1,
                     last_recovery={"reason": reason, "read_only_dispatches": read_only_dispatches})
        state.pop("local_inflight_step", None)
        owner.store.put("egin_sessions", owner.session, state)
    except Exception as exc:
        log.finish("failed", reason=type(exc).__name__, **record)
        raise
    log.finish("stopped", reason=reason, **record)
    report_event(owner.store, "recovery", owner.session, status=reason)


def _mark_cuts(state, result, known, unsafe):
    """Flag outputs cut at the pinned output cap on the turn's task, by tool name only.

    One model call per step, so an unsafe dispatch in this step came from its own output."""
    limit = state.get(OUTPUT_PIN)
    if limit is None:
        return
    task, events = state["task"], [e for e in result["events"] if isinstance(e, dict)]
    ran = [clean_tool(name, known) for name in cut_dispatches(events, limit)]
    if ran:
        task["cut_tool_calls_dispatched"] = list(dict.fromkeys(task.get("cut_tool_calls_dispatched", []) + ran))[-8:]
        if unsafe:
            task["cut_unsafe_dispatch"] = True
    replies = [e for e in events if e.get("type") == "assistant"]
    if result["status"] == "done" and replies and output_cut(replies[-1], limit):
        task["reply_truncated"] = True


def _commit(owner, state, result, log, known=frozenset(), unsafe=0):
    """Save a step Egin completed; a completion AMAZONIA rejects is logged as failed and re-raised."""
    try:
        _mark_cuts(state, result, known, unsafe)
        answer = finish_turn(state, result)
        state.update(messages=result["messages"], stats=result["stats"],
                     events=state["events"] + result["events"],
                     status=result["status"], inflight=False,
                     remaining=state["remaining"] - 1, pending_message=None)
        state.pop("local_inflight_step", None)
        owner.store.put("egin_sessions", owner.session, state)
    except Exception as exc:
        log.finish("failed", result=result, reason=type(exc).__name__)
        raise
    log.finish(state["status"], result=result,
               failed_execution=bool(state["task"].get("reply_after_failed_execution"))
               if state["status"] == "done" else None)
    return answer


def run_steps(owner, state, caps, *, connection, directory, binary, env, window,
              prepared, progress, marker, baseline_stats, log):
    """Run bounded steps; return the reply when done, or None when the budget is spent.

    `log` records each step after its checkpoint write; it never fails the turn.
    """
    retried = False
    model_calls = 0
    compactions = (state.get("context_usage") or {}).get("compactions", 0)
    while state["remaining"] > 0:
        left = int(state["expires"] - time.time())
        if left < 1:
            break
        if getattr(owner, "cancelled", None) and owner.cancelled():
            raise Blocked("Investigation cancelled before the next model step")
        payload = prepared or prepare_step(owner.store, owner.session, state, window, owner.instructions,
                                           observe=log.context)
        prepared = None
        # Save the intent before any model call or trusted callback.
        state["inflight"] = True
        if caps.task["phase"] == "planning":
            advance(caps.task, "acting")
        if owner.local_session:
            marker.step_id = uuid.uuid4().hex
            state["local_inflight_step"] = marker.step_id
        owner.store.put("egin_sessions", owner.session, state)
        log.begin(state, payload)
        calls_before, unsafe_before = caps.dispatch_counts
        model_calls += 1
        notify_progress(progress, "model_waiting")
        response = None
        try:
            response = owner.runner([str(binary), "step", str(directory)],
                                    cwd=directory, env=env,
                                    data=json.dumps(payload, ensure_ascii=False) + "\n",
                                    timeout=left, limit=MAX_TRACE)
            result = _parse_step(response)
        except (ProcessTimeout, _StoppedStep) as exc:
            # Release the old token and drain admitted requests before
            # inferring anything from the number of trusted callbacks.
            connection.close()
            calls_after, unsafe_after = caps.dispatch_counts
            reason = "process_timeout" if isinstance(exc, ProcessTimeout) else str(exc)
            unsafe = unsafe_after - unsafe_before
            dispatches = (calls_after - calls_before - unsafe, unsafe)
            if unsafe:
                log.finish("stopped_unreconciled", response=response, reason=reason, dispatches=dispatches)
                raise Blocked("Egin stopped after a capability dispatch; reconcile the interrupted step") from exc
            # Reviewed steering can queue a message inside a turn with committed steps.
            abandonable = (state.get("pending_message") is not None and calls_after == 0
                           and state.get("turn_event_start") == len(state["events"])
                           and "reviewed_steering" not in caps.task["evidence"])
            refused = (refusal(response, secrets=env.values(), abandon=abandonable)
                       if reason == "native_error" and response is not None else None)
            exhausted = retried or state["remaining"] <= 1 or state["expires"] - time.time() < 2
            final_refusal = refused is not None and (exhausted or not refused.retryable)
            _stopped(owner, state, caps, reason, calls_after - calls_before, log,
                     abandon=final_refusal and abandonable, response=response, dispatches=dispatches)
            if final_refusal:
                raise refused from exc
            if exhausted:
                suffix = ". Use /resume-turn to continue" if owner.home_chat else ""
                raise Blocked("Egin stopped without an uncertain effect; safe checkpoint preserved" + suffix) from exc
            retried = True
            time.sleep(0.2)
            url, token = connection.enter_context(bridge(caps, defer=True))
            env.update(AMAZONIA_EGIN_BRIDGE_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url)
            continue
        except Exception as exc:
            # The in-flight checkpoint stays as written; only the log learns how the step ended.
            log.finish("failed", response=response, reason=type(exc).__name__)
            raise
        waited = caps.deferred.apply(result)
        # The model still gets to report an action that outlasted the turn's clock. A worker
        # extends only up to `extend_until`, its approved walltime less the test reserve.
        bound = float("inf") if owner.home_chat else getattr(owner, "extend_until", 0)
        state["expires"] = max(state["expires"], min(state["expires"] + waited, bound))
        previous_stats = state.get("stats", {})
        answer = _commit(owner, state, result, log, frozenset(caps.functions),
                         caps.dispatch_counts[1] - unsafe_before)
        compactions = emit_commit(progress, state, result, len(payload["messages"]), previous_stats, compactions)
        if state["status"] == "running" and owner.local_session and owner.home_chat and owner.review_steering:
            owner._steer(state)
        if state["status"] == "done":
            return owner._reply(state, answer, baseline_stats, model_calls)
        if state["status"] != "running":
            raise Blocked("Egin did not complete: " + state["status"])
    return None
