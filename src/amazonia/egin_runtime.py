"""Pinned Egin step transport for AMAZONIA-owned, capability-scoped sessions.

No fallback to another harness, no shell
tools, no direct scheduler actions, and no SQLite database on shared storage.
The caller owns authorization, callback scope, scientific QC, and promotion.
"""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import hmac
import json
import os
import tempfile
import time
import tomllib
import uuid
from pathlib import Path

from .context_window import limits, prepare_step, switch_scope
from .task_runtime import advance, finish_turn, task_state
from .telemetry import report_event
from .skill_assets import AGENT
from .process import ProcessTimeout, run
from .providers import CLOUD_URL, LOCAL_URL, parse_model, read_credential
from .egin_bridge import Capabilities, bridge, notify_progress
from .storage import Blocked, Store, checksum, digest, ident

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"
PR33_HOME_PROMPT_SHA256 = "c2c040cb68d111452745d749eaf40cc906edb4f85bcfb345072240bf83c60202"
# R36 Home prompt, before R37 added verify-before-reply guidance.
R36_HOME_PROMPT_SHA256 = "f4ab6c42e1cd66c7567eb3118c2743c7b367397af2ce21208d3bb2dfd3b174b0"
MAX_TRACE = 16_000_000


def _turn_guidance(selection, steps):
    if parse_model(selection)[1] != "nemotron-3-super-120b-a12b":
        return ""
    text = AGENT.joinpath("bounded_turn.md").read_text(encoding="utf-8").strip()
    return text if steps <= 3 else text.splitlines()[0]


def model_settings(selection):
    """Return non-secret settings and a separate process-only credential map."""
    provider, model = parse_model(selection)
    from .providers import byok_route, credential_name, credential_scope
    endpoints = {"ollama-cloud": CLOUD_URL + "/v1", "ollama-local": LOCAL_URL + "/v1",
                 "openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}
    scope = credential_scope(selection)
    credential = "ollama-local" if provider == "ollama-local" else read_credential(scope)
    if not credential:
        raise Blocked("Configure " + credential_name(scope) + " with amazonia setup")
    settings = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
    if settings.get("tool_style") != "external":
        raise Blocked("AMAZONIA requires Egin external-tools-only mode")
    if provider == "byok":
        route = byok_route(selection)
        # Egin gateway transport always speaks Chat Completions, independently
        # of the model alias. Existing agent definition disables server tools.
        settings.update(model=model, provider="gateway" if route.protocol == "chat-completions"
                        else "anthropic", base_url=route.base_url)
    else:
        settings.update(model=model, provider="anthropic" if provider == "anthropic" else "openai",
                        base_url=endpoints[provider])
    return settings, {"AMAZONIA_EGIN_MODEL_KEY": credential}


def verified_binary(store=None):
    """Check the installed patched binary or an explicitly supplied digest."""
    receipt = store.get("runtime", "egin", {}) if store is not None else {}
    explicit = os.environ.get("AMAZONIA_EGIN_BIN") or os.environ.get("AMAZONIA_EGIN_SHA256")
    if not explicit and receipt.get("revision") != EGIN_REVISION:
        raise Blocked("Install the pinned Egin runtime with amazonia install")
    path = Path(os.environ.get("AMAZONIA_EGIN_BIN", "") if explicit else receipt.get("path", ""))
    expected = os.environ.get("AMAZONIA_EGIN_SHA256", "") if explicit else receipt.get("sha256", "")
    if (not path.is_absolute() or not path.is_file() or len(expected) != 64
            or any(c not in "0123456789abcdef" for c in expected)):
        raise Blocked("Register a verified patched Egin binary and SHA256")
    if not hmac.compare_digest(checksum(path), expected):
        raise Blocked("Egin binary digest changed")
    return path.resolve(), expected


def _toml(values):
    # These settings are only strings, bools, numbers and arrays of strings.
    return "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
                   for key, value in values.items())


def _agent_folder(directory, settings, instructions):
    (directory / "workspace").mkdir()
    (directory / "connections").mkdir()
    (directory / "agent.toml").write_text(_toml(settings), encoding="utf-8")
    (directory / "instructions.md").write_text(instructions, encoding="utf-8")
    (directory / "connections" / "amazonia.toml").write_bytes(
        AGENT.joinpath("connections", "amazonia.toml").read_bytes())


class TurnBudgetExhausted(Blocked):
    """A committed running turn has exhausted its bounded step or time budget."""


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


def _upgrade_home_prompt(state, identity, specs, instructions, binding):
    """Migrate a known prior Home prompt only when its entire old binding verifies.

    PR #33 chats must be settled. R36 chats may also be paused between steps,
    because R37 only adds guidance; an in-flight step is never migrated.
    """
    if state.get("status") not in ("done", "running") or state.get("inflight") or not state.get("messages"):
        return False
    first = state["messages"][0]
    if first.get("role") != "system" or not isinstance(first.get("content"), str):
        return False
    prompt, separator, environment = first["content"].partition("\n\n# Environment\n")
    old = prompt.replace("\r\n", "\n") + "\n"
    known = {R36_HOME_PROMPT_SHA256} | ({PR33_HOME_PROMPT_SHA256} if state["status"] == "done" else set())
    if (not separator or hashlib.sha256(old.encode()).hexdigest() not in known
            or state.get("binding") not in (digest([*identity, old, specs]),
                                            digest([*identity, old.rstrip("\n"), specs]))):
        return False
    state["previous_definition"] = {"binding": state["binding"], "system_message": first}
    state["messages"][0] = {**first, "content": instructions + separator + environment}
    state["binding"] = binding
    return True


class EginSession:
    """One durable reasoning session, with an exclusive owner and bounded turns.

    A committed running checkpoint can be resumed without a new user message.
    An interrupted in-flight step is deliberately blocked until reconciled.
    """

    def __init__(self, store: Store, session: str, selection: str, instructions: str,
                 functions, *, runner=run, local_session=False, review_steering=None):
        self.store, self.session = store, ident(session)
        self.selection = selection
        self.home_chat = not instructions.strip()
        base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
        self.instructions = base + ("\n\n" + instructions.strip() if instructions.strip() else "")
        self.functions, self.runner = tuple(functions), runner
        self.local_session = local_session
        self.review_steering = review_steering

    def _tool_receipt(self, name, arguments_sha256):
        key = "call-" + uuid.uuid4().hex
        row = {"session_sha256": digest(self.session), "tool": name, "arguments_sha256": arguments_sha256,
               "status": "started", "started_at": time.time()}
        self.store.put("tool_receipts", key, row)

        def finish(status, evidence):
            field = "result_sha256" if status == "returned" else "error"
            self.store.put("tool_receipts", key, {**row, "status": status, field: evidence,
                                                 "finished_at": time.time()})
        return finish

    def _validate_turn(self, message, timeout, max_steps, steering_id, resume_slice):
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError("Invalid Egin turn timeout")
        if type(max_steps) is not int or not 1 <= max_steps <= 60:
            raise ValueError("Invalid Egin step budget")
        if message is not None and (not isinstance(message, str) or not message.strip()
                                    or len(message) > 100000):
            raise ValueError("Invalid Egin turn message")
        if steering_id is not None and (message is None or not self.local_session):
            raise ValueError("A Hub message must start an owned local model turn")
        if resume_slice and (message is not None or not self.home_chat or not self.local_session
                             or self.review_steering is not None):
            raise ValueError("A continuation slice requires a saved Home turn without interactive steering")

    def turn(self, message, *, timeout=600, max_steps=30, renew_exhausted=False,
             progress=None, steering_id=None, resume_slice=False):
        self._validate_turn(message, timeout, max_steps, steering_id, resume_slice)
        settings, credentials = model_settings(self.selection)
        binary, binary_sha = verified_binary(self.store)
        step_id = marked_step = None

        def record_dispatch():
            nonlocal marked_step
            if getattr(self, "cancelled", None) and self.cancelled():
                raise Blocked("Cancelled before dispatch")
            if step_id is None:
                raise Blocked("Capability dispatch outside a recorded Egin step")
            if marked_step != step_id:
                self.store.put("egin_effect_intents", self.session, {"step": step_id})
                marked_step = step_id

        caps = Capabilities(self.functions, progress=progress,
                            before_unsafe=record_dispatch if self.local_session else None,
                            allowed_calls={"action_history", "action_schema", "skill_library"}
                            if resume_slice else None)
        caps.receipt = self._tool_receipt
        window = limits(self.store, self.selection, settings, caps.specs)
        identity = [EGIN_REVISION, binary_sha, self.selection, settings]
        binding = digest([*identity, self.instructions, caps.specs])
        with self.store.checkpoint_ownership(self.session, self.local_session):
            state = self.store.get("egin_sessions", self.session)
            if state is None:
                state = {"binding": binding, "id": uuid.uuid4().hex, "status": "idle",
                         "messages": [], "events": [], "stats": {}, "inflight": False}
            if state.get("binding") != binding:
                if not self.home_chat or not _upgrade_home_prompt(
                        state, identity, caps.specs, self.instructions, binding):
                    raise Blocked("Egin session binding changed; reconcile with the pinned version "
                                  "or start a new session")
            if state.get("inflight"):
                if resume_slice:
                    raise Blocked("In-flight checkpoint requires interactive reconciliation")
                interrupted = state.get("local_inflight_step")
                recorded = self.store.get("egin_effect_intents", self.session, {})
                if (not self.local_session or not isinstance(interrupted, str) or len(interrupted) != 32
                        or state.get("status") != "running" or not isinstance(recorded, dict)
                        or recorded.get("step") == interrupted):
                    raise Blocked("Interrupted Egin step requires reconciliation; never replay blindly")
                state.update(inflight=False, remaining=max(0, state["remaining"] - 1),
                             last_recovery={"reason": "local_owner_terminated"})
                state.pop("local_inflight_step")
                self.store.put("egin_sessions", self.session, state)
            baseline_stats = state.get("stats", {})
            model_calls = 0
            if message is None:
                if state["status"] != "running":
                    raise Blocked("No checkpointed Egin turn to resume")
                if resume_slice:
                    now = time.time()
                    remaining = state["remaining"]
                    expires = state["expires"]
                    if remaining == 0 or expires - now < 1:
                        remaining, expires = max_steps, now + timeout
                    state.update(remaining=min(remaining, max_steps), expires=min(expires, now + timeout))
                    self.store.put("egin_sessions", self.session, state)
                elif self.home_chat and renew_exhausted and (
                        state["remaining"] == 0 or state["expires"] - time.time() < 1):
                    state.update(remaining=max_steps, expires=time.time() + timeout)
                    self.store.put("egin_sessions", self.session, state)
            else:
                if state["status"] not in ("idle", "done"):
                    raise Blocked("Previous Egin turn is unresolved")
                if self.home_chat:
                    state.setdefault("context_project", getattr(self, "legacy_focus", ""))
                    switch_scope(self.store, self.session, state, getattr(self, "context_project", ""))
                    raw = getattr(self, "user_request", None)
                    if guidance := _turn_guidance(self.selection, max_steps):
                        raw = raw if raw and message.startswith(raw) else message
                        message += "\n\n" + guidance
                    if raw and message.startswith(raw):
                        state.setdefault("user_inputs", {})[digest(message)] = raw
                state.update(status="running", remaining=max_steps, expires=time.time() + timeout,
                             pending_message=message, turn_event_start=len(state['events']))
                if getattr(self, "worker_turn_id", None):
                    state["worker_turn_id"] = self.worker_turn_id
                if steering_id is not None:
                    state["last_steering_id"] = ident(steering_id)
            prepared = None
            if message is not None or "task" not in state:
                state["task"] = task_state(message or state.get("pending_message") or state["id"],
                                           constraints={"max_steps": max_steps, "timeout": timeout},
                                           criteria=["reply"])
                # Reject an oversized new request before replacing the last resumable state.
                prepared = prepare_step(self.store, self.session, state, window, self.instructions)
                self.store.put("egin_sessions", self.session, state)
            caps.task = state["task"]
            with ExitStack() as connection, tempfile.TemporaryDirectory(prefix="amazonia-egin-") as tmp:
                url, token = connection.enter_context(bridge(caps))
                directory = Path(tmp)
                _agent_folder(directory, settings, self.instructions)
                allow = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                         "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL"}
                env = {k: v for k, v in os.environ.items() if k.upper() in allow}
                env.update(credentials, AMAZONIA_EGIN_BRIDGE_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url)
                retried = False
                while state["remaining"] > 0:
                    left = int(state["expires"] - time.time())
                    if left < 1:
                        break
                    if getattr(self, "cancelled", None) and self.cancelled():
                        raise Blocked("Investigation cancelled before the next model step")
                    payload = prepared or prepare_step(self.store, self.session, state, window, self.instructions)
                    prepared = None
                    # Save the intent before any model call or trusted callback.
                    state["inflight"] = True
                    if caps.task["phase"] == "planning":
                        advance(caps.task, "acting")
                    if self.local_session:
                        step_id = uuid.uuid4().hex
                        state["local_inflight_step"] = step_id
                    self.store.put("egin_sessions", self.session, state)
                    calls_before, unsafe_before = caps.dispatch_counts
                    model_calls += 1
                    notify_progress(progress, "model_waiting")
                    try:
                        response = self.runner([str(binary), "step", str(directory)],
                                               cwd=directory, env=env,
                                               data=json.dumps(payload, ensure_ascii=False) + "\n",
                                               timeout=left, limit=MAX_TRACE)
                        result = _parse_step(response)
                    except (ProcessTimeout, _StoppedStep) as exc:
                        # Release the old token and drain admitted requests before
                        # inferring anything from the number of trusted callbacks.
                        connection.close()
                        calls_after, unsafe_after = caps.dispatch_counts
                        if unsafe_after != unsafe_before:
                            raise Blocked("Egin stopped after a capability dispatch; reconcile the interrupted step") from exc
                        reason = "process_timeout" if isinstance(exc, ProcessTimeout) else str(exc)
                        advance(caps.task, "recovering")
                        state.update(inflight=False, remaining=state["remaining"] - 1,
                                     last_recovery={"reason": reason, "read_only_dispatches": calls_after - calls_before})
                        state.pop("local_inflight_step", None)
                        self.store.put("egin_sessions", self.session, state)
                        report_event(self.store, "recovery", self.session, status=reason)
                        if retried or not state["remaining"] or state["expires"] - time.time() < 2:
                            suffix = ". Use /resume-turn to continue" if self.home_chat else ""
                            raise Blocked("Egin stopped without an uncertain effect; safe checkpoint preserved" + suffix) from exc
                        retried = True
                        time.sleep(0.2)
                        url, token = connection.enter_context(bridge(caps))
                        env.update(AMAZONIA_EGIN_BRIDGE_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url)
                        continue
                    answer = finish_turn(state, result)
                    state.update(messages=result["messages"], stats=result["stats"],
                                 events=state["events"] + result["events"],
                                 status=result["status"], inflight=False,
                                 remaining=state["remaining"] - 1, pending_message=None)
                    state.pop("local_inflight_step", None)
                    self.store.put("egin_sessions", self.session, state)
                    if state["status"] == "running" and self.local_session and self.home_chat and self.review_steering:
                        self._steer(state)
                    if state["status"] == "done":
                        return self._reply(state, answer, baseline_stats, model_calls)
                    if state["status"] != "running":
                        raise Blocked("Egin did not complete: " + state["status"])
            suffix = ". Type /resume to grant another bounded continuation" if self.home_chat else ""
            raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved" + suffix)


    def _reply(self, state, answer, baseline_stats, model_calls):
        recent = state["events"][state.get("turn_event_start", 0):]
        metrics = {"model_calls": model_calls,
                   "tool_calls": sum(ev.get("type") == "tool_call"
                                     for ev in recent if isinstance(ev, dict))}
        metrics.update(_usage_deltas(baseline_stats, state["stats"]))
        usage = state.get("context_usage", {})
        metrics.update({"context_" + k: v for k, v in usage.items() if type(v) in {float, int}})
        report_event(self.store, "egin_turn", self.session,
                     status="completed", metrics=metrics)
        return {"text": answer, "task": state["task"], "messages": state["messages"],
                "events": state["events"], "turn_events": recent,
                "stats": state["stats"]}

    def _steer(self, state):
        """Only reviewed Home messages can enter a committed, non-inflight step."""
        reviewed = self.review_steering(state.get("last_steering_id"))
        if reviewed is None:
            return
        message_id, text, acknowledge = reviewed
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 4000 or "\0" in text:
            raise Blocked("Invalid steering message")
        state["pending_message"] = text
        state["last_steering_id"] = ident(message_id)
        advance(state["task"], "planning", evidence="reviewed_steering")
        self.store.put("egin_sessions", self.session, state)
        acknowledge()
