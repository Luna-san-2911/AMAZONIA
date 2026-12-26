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

from .context_window import limits
from .egin_checkpoint import new_checkpoint, prepare_task, recover_local_step, resume_budget, start_turn
from .egin_step import DispatchMarker, run_steps, step_environment, turn_metrics
# Re-exported: step mechanics moved to egin_step; existing imports keep working.
from .egin_step import _usage_deltas  # noqa: F401  (tests/test_learning.py imports it here)
from .step_log import StepLog
from .task_runtime import advance
from .telemetry import report_event
from .skill_assets import AGENT
from .process import run
from .providers import CLOUD_URL, LOCAL_URL, parse_model, read_credential
from .route_context import OUTPUT_PIN, session_settings
from .egin_bridge import Capabilities, bridge
from .storage import Blocked, Store, checksum, digest, ident
from .model_profiles import home_prompt, short_turn_note

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"
PR33_HOME_PROMPT_SHA256 = "c2c040cb68d111452745d749eaf40cc906edb4f85bcfb345072240bf83c60202"
R36_HOME_PROMPT_SHA256 = "f4ab6c42e1cd66c7567eb3118c2743c7b367397af2ce21208d3bb2dfd3b174b0"
# The R37 Home prompt: instructions.md alone, for every model (guidance then rode on each user
# message). Frozen in tests/r38/fixtures/home_prompt_r37.md; kept for the P3.5 migration.
R37_HOME_PROMPT_SHA256 = "6de103879ed659fd8a8d03642cbb9499f50fbd19f5b898b523ce6fb2b06dfba6"


def _turn_guidance(selection, steps):
    """Per-turn Home text: only the short-turn note of a family profile; see model_profiles."""
    return short_turn_note(selection, steps)


def endpoint_url(selection):
    """The provider base URL a selection sends inference to; reads no credential."""
    provider, _ = parse_model(selection)
    if provider == "byok":
        from .providers import byok_route
        return byok_route(selection).base_url
    return {"ollama-cloud": CLOUD_URL + "/v1", "ollama-local": LOCAL_URL + "/v1",
            "openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com"}[provider]


def model_settings(selection):
    """Return non-secret settings and a separate process-only credential map.

    The shipped context ceiling and no max_tokens apply here; EginSession.turn applies the
    checkpoint's pinned ceiling and output cap (route_context), so callers without a
    checkpoint keep 32,768 and no cap."""
    provider, model = parse_model(selection)
    from .providers import byok_route, credential_name, credential_scope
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
                        base_url=endpoint_url(selection))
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


def _upgrade_home_prompt(state, identity, specs, instructions, binding):
    """Migrate a verified prior Home prompt: settled PR #33, or settled/paused R36; never in-flight."""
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
        # Home guidance is chosen by model family and sent once, in the system prompt. Other
        # sessions (workers, investigations, probes, benchmarks) bring their own instructions.
        self.instructions = home_prompt(base, selection) if self.home_chat else base + "\n\n" + instructions.strip()
        self.functions, self.runner = tuple(functions), runner
        self.local_session = local_session
        self.review_steering = review_steering

    def _tool_receipt(self, name, arguments_sha256):
        """Record one capability call. result_sha256 hashes the presented result, which
        includes time-dependent ages and as_of; never use it for duplicate detection."""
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
        marker = DispatchMarker(self)
        # A continuation slice may call exactly the capabilities flagged replay-safe reads.
        caps = Capabilities(self.functions, progress=progress,
                            before_unsafe=marker if self.local_session else None,
                            allowed_calls={fn.__name__ for fn in self.functions
                                           if getattr(fn, "replay_safe_read", False)}
                            if resume_slice else None)
        caps.receipt = self._tool_receipt
        with self.store.checkpoint_ownership(self.session, self.local_session):
            state = self.store.get("egin_sessions", self.session)
            # The context ceiling and output cap are pinned per checkpoint; see route_context.
            settings, pins = session_settings(self.store, self.selection, state, settings)
            window = limits(self.store, self.selection, settings, caps.specs)
            identity = [EGIN_REVISION, binary_sha, self.selection, settings]
            binding = digest([*identity, self.instructions, caps.specs])
            if state is None:
                state = {**new_checkpoint(binding), **pins}
            if state.get("binding") != binding:
                if not self.home_chat or not _upgrade_home_prompt(
                        state, identity, caps.specs, self.instructions, binding):
                    raise Blocked("Egin session binding changed; reconcile with the pinned version "
                                  "or start a new session")
            if state.get("inflight"):
                recover_local_step(self, state, resume_slice)
            baseline_stats = state.get("stats", {})
            if message is None:
                resume_budget(self, state, timeout=timeout, max_steps=max_steps,
                              renew_exhausted=renew_exhausted, resume_slice=resume_slice)
            else:
                # The lambda keeps egin_runtime._turn_guidance as the patch point used by
                # scripts/verify_r23_nemotron.py; start_turn calls it only for a Home chat.
                message = start_turn(self, state, message, timeout=timeout, max_steps=max_steps,
                                     steering_id=steering_id,
                                     guidance=lambda: _turn_guidance(self.selection, max_steps))
            log = StepLog(self.store, self.session, tools=caps.functions, ignored=caps.ignored_arguments,
                          output_limit=state.get(OUTPUT_PIN))
            prepared = prepare_task(self, state, message, timeout=timeout, max_steps=max_steps, window=window,
                                    observe=log.context)
            caps.task = state["task"]
            with ExitStack() as connection, tempfile.TemporaryDirectory(prefix="amazonia-egin-") as tmp:
                url, token = connection.enter_context(bridge(caps))
                directory = Path(tmp)
                _agent_folder(directory, settings, self.instructions)
                reply = run_steps(self, state, caps, connection=connection, directory=directory,
                                  binary=binary, env=step_environment(credentials, url, token),
                                  window=window, prepared=prepared, progress=progress,
                                  marker=marker, baseline_stats=baseline_stats, log=log)
                if reply is not None:
                    return reply
            suffix = ". Type /resume to grant another bounded continuation" if self.home_chat else ""
            raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved" + suffix)

    def _reply(self, state, answer, baseline_stats, model_calls):
        recent = state["events"][state.get("turn_event_start", 0):]
        report_event(self.store, "egin_turn", self.session, status="completed",
                     metrics=turn_metrics(state, recent, baseline_stats, model_calls))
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
