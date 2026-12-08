"""Pinned Egin step transport for AMAZONIA-owned, capability-scoped sessions.

No fallback to another harness, no shell
tools, no direct scheduler actions, and no SQLite database on shared storage.
The caller owns authorization, callback scope, scientific QC, and promotion.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import tempfile
import time
import tomllib
import uuid
from pathlib import Path

from .skills import AGENT
from .process import run
from .providers import CLOUD_URL, LOCAL_URL, parse_model, read_credential
from .egin_bridge import Capabilities, bridge
from .storage import Blocked, Store, checksum, digest, ident

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"
PR33_HOME_PROMPT_SHA256 = "c2c040cb68d111452745d749eaf40cc906edb4f85bcfb345072240bf83c60202"
MAX_TRACE = 16_000_000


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


def _parse_step(response):
    if response.code:
        raise Blocked("Egin process failed; reconcile the interrupted step")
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
    """Migrate a settled PR #33 chat only when its entire old binding verifies."""
    if state.get("status") != "done" or state.get("inflight") or not state.get("messages"):
        return False
    first = state["messages"][0]
    if first.get("role") != "system" or not isinstance(first.get("content"), str):
        return False
    prompt, separator, environment = first["content"].partition("\n\n# Environment\n")
    old = prompt.replace("\r\n", "\n") + "\n"
    if (not separator or hashlib.sha256(old.encode()).hexdigest() != PR33_HOME_PROMPT_SHA256
            or digest([*identity, old, specs]) != state.get("binding")):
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
                 functions, *, runner=run):
        self.store, self.session = store, ident(session)
        self.selection = selection
        self.home_chat = not instructions.strip()
        base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
        self.instructions = base + ("\n\n" + instructions.strip() if instructions.strip() else "")
        self.functions, self.runner = tuple(functions), runner

    def turn(self, message, *, timeout=600, max_steps=30):
        if type(timeout) is not int or not 1 <= timeout <= 3600:
            raise ValueError("Invalid Egin turn timeout")
        if type(max_steps) is not int or not 1 <= max_steps <= 60:
            raise ValueError("Invalid Egin step budget")
        if message is not None and (not isinstance(message, str) or not message.strip()
                                    or len(message) > 100000):
            raise ValueError("Invalid Egin turn message")
        settings, credentials = model_settings(self.selection)
        binary, binary_sha = verified_binary(self.store)
        caps = Capabilities(self.functions)
        identity = [EGIN_REVISION, binary_sha, self.selection, settings]
        binding = digest([*identity, self.instructions, caps.specs])
        with self.store.transaction("egin-" + digest(self.session)[:32]):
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
                raise Blocked("Interrupted Egin step requires reconciliation; never replay blindly")
            baseline_stats = state.get("stats", {})
            model_calls = 0
            if message is None:
                if state["status"] != "running":
                    raise Blocked("No checkpointed Egin turn to resume")
            else:
                if state["status"] not in ("idle", "done"):
                    raise Blocked("Previous Egin turn is unresolved")
                state.update(status="running", remaining=max_steps, expires=time.time() + timeout,
                             pending_message=message, turn_event_start=len(state['events']))
                self.store.put("egin_sessions", self.session, state)
            with bridge(caps) as (url, token), tempfile.TemporaryDirectory(prefix="amazonia-egin-") as tmp:
                directory = Path(tmp)
                _agent_folder(directory, settings, self.instructions)
                allow = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                         "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL"}
                env = {k: v for k, v in os.environ.items() if k.upper() in allow}
                env.update(credentials, AMAZONIA_EGIN_BRIDGE_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url)
                while state["remaining"] > 0:
                    left = int(state["expires"] - time.time())
                    if left < 1:
                        break
                    payload = {k: state[k] for k in ("id", "messages", "events", "stats")}
                    if state.get("pending_message") is not None:
                        payload["message"] = state["pending_message"]
                    payload["calls"] = 1
                    # Save the intent before any model call or trusted callback.
                    state["inflight"] = True
                    self.store.put("egin_sessions", self.session, state)
                    model_calls += 1
                    response = self.runner([str(binary), "step", str(directory)],
                                           cwd=directory, env=env,
                                           data=json.dumps(payload, ensure_ascii=False) + "\n",
                                           timeout=left, limit=MAX_TRACE)
                    result = _parse_step(response)
                    state.update(messages=result["messages"], stats=result["stats"],
                                 events=state["events"] + result["events"],
                                 status=result["status"], inflight=False,
                                 remaining=state["remaining"] - 1, pending_message=None)
                    self.store.put("egin_sessions", self.session, state)
                    if state["status"] == "done":
                        done = [ev for ev in result["events"] if ev.get("type") == "done"]
                        if not done or not isinstance(done[-1].get("text"), str):
                            raise Blocked("Egin completion lacks a confirmed answer")
                        recent = state["events"][state.get("turn_event_start", 0):]
                        from .telemetry import report_event
                        metrics = {"model_calls": model_calls,
                                   "tool_calls": sum(ev.get("type") == "tool_call"
                                                     for ev in recent if isinstance(ev, dict))}
                        metrics.update(_usage_deltas(baseline_stats, state["stats"]))
                        report_event(self.store, "egin_turn", self.session,
                                     status="completed", metrics=metrics)
                        return {"text": done[-1]["text"], "messages": state["messages"],
                                "events": state["events"], "turn_events": recent,
                                "stats": state["stats"]}
                    if state["status"] != "running":
                        raise Blocked("Egin did not complete: " + state["status"])
            raise Blocked("Egin turn budget exhausted; checkpoint preserved")
