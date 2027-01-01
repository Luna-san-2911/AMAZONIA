"""Pinned Egin step transport for AMAZONIA-owned, capability-scoped sessions.

No fallback to another harness, no shell
tools, no direct scheduler actions, and no SQLite database on shared storage.
The caller owns authorization, callback scope, scientific QC, and promotion.
"""
from __future__ import annotations

from contextlib import ExitStack
import hmac
import json
import os
import sys
import tempfile
import time
import tomllib
import uuid
from functools import partial
from pathlib import Path

from .context_window import limits
from .egin_checkpoint import new_checkpoint, prepare_task, recover_local_step, resume_budget, start_turn
from .egin_step import DispatchMarker, run_steps, step_environment, turn_metrics
from .step_log import StepLog
from .task_runtime import advance
from .telemetry import report_event
from .skills import AGENT
from .process import run
from .providers import CLOUD_URL, LOCAL_URL, parse_model, read_credential
from .route_context import OUTPUT_PIN, session_settings
from .egin_patch_identity import TRANSPORT_PATCHSET
from .egin_bridge import Capabilities, bridge
from .tool_errors import ToolError
from .storage import Blocked, Store, checksum, digest, ident
from .model_profiles import home_prompt, short_turn_note
from .home_migration import upgrade as _upgrade_home_prompt

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"
UNMIGRATABLE = ("Egin session binding changed; reconcile with the pinned version or start a new session. "
                "amazonia sessions shows why; amazonia sessions --archive <session> keeps the old "
                "checkpoint and frees the name")


class DefinitionChanged(Blocked):
    """The checkpoint was saved under another definition and cannot migrate; nothing ran."""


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
    provider, _ = parse_model(selection)
    from .providers import credential_name, credential_scope
    scope = credential_scope(selection)
    from .cluster_key import in_job
    # The batch step path reports why a key file was refused instead of "no key".
    credential = ("ollama-local" if provider == "ollama-local"
                  else read_credential(scope, step=True) if in_job() else read_credential(scope))
    if not credential:
        raise Blocked("Configure " + credential_name(scope) + " with amazonia setup")
    return definition_settings(selection), {"AMAZONIA_EGIN_MODEL_KEY": credential}


def definition_settings(selection):
    """The non-secret settings of model_settings, without reading any credential."""
    provider, model = parse_model(selection)
    from .providers import byok_route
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
    return settings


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


def verified_transport_binary(store):
    """Return the artifact only when the trusted install receipt binds the patchset.

    Environment-selected paths and hashes deliberately cannot opt into the protected
    transport. The receipt is written by the source build path after the executable runs.
    """
    if os.environ.get("AMAZONIA_EGIN_BIN") or os.environ.get("AMAZONIA_EGIN_SHA256"):
        raise ToolError("PROTECTED_INPUT", "Protected Egin transport requires the installed artifact receipt")
    receipt = store.get("runtime", "egin", {}) or {}
    if receipt.get("source_patchset") != TRANSPORT_PATCHSET:
        raise ToolError("PROTECTED_INPUT", "Installed Egin artifact does not prove the protected transport patchset")
    return verified_binary(store)


def protected_candidate_route_enabled(store, selection):
    """Enable learning on the supported route unless Home has an explicit override."""
    override = os.environ.get("AMAZONIA_EGIN_CANDIDATE_ROUTE")
    if sys.platform != "linux" or (override is not None and override != selection):
        return False
    try:
        from .providers import byok_route, parse_model
        provider, _ = parse_model(selection)
        route = byok_route(selection) if provider == "byok" else None
        if (route is None or route.protocol != "chat-completions"
                or "gemma" not in route.model.casefold()):
            return False
        verified_transport_binary(store)
    except (Blocked, OSError, TypeError, ValueError):
        return False
    return True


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


def _announce_first_compaction(progress, state, seen):
    """Report a compaction that prepare_task made, which run_steps' own baseline would miss."""
    now = (state.get("context_usage") or {}).get("compactions", 0)
    if type(now) is int and type(seen) is int and now > seen:
        from .events import emit_event
        emit_event(progress, "compacted", compactions=now)


class TurnBudgetExhausted(Blocked):
    """A committed running turn has exhausted its bounded step or time budget."""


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
             progress=None, steering_id=None, resume_slice=False, candidate_context=None):
        self._validate_turn(message, timeout, max_steps, steering_id, resume_slice)
        if message is not None and candidate_context is None:
            candidate_context = getattr(self, "_live_candidate_context", None)
        settings, credentials = model_settings(self.selection)
        binary, binary_sha = verified_binary(self.store)
        protected_transport = False
        try:
            protected_binary, protected_sha = verified_transport_binary(self.store)
            protected_transport = protected_binary == binary and hmac.compare_digest(protected_sha, binary_sha)
        except Blocked:
            pass
        marker = DispatchMarker(self)
        # A continuation slice may call replay-safe reads plus a held one-shot candidate callback.
        candidate_handoff = candidate_rejected = None
        if (candidate_context is not None and self.home_chat and self.local_session
                and protected_candidate_route_enabled(self.store, self.selection)):
            from .candidate_guard import commit_candidate
            from .user_turn import mark_outside_result

            def reject_candidate():
                mark_outside_result(self.store, candidate_context.session, "outside_read")

            def handoff_candidate(native_session, call_id, envelope):
                current = self.store.get("egin_sessions", self.session, {})
                step_id = current.get("local_inflight_step") if isinstance(current, dict) else None
                native_id = current.get("id") if isinstance(current, dict) else None
                owned = (isinstance(native_id, str) and native_session == native_id
                         and isinstance(step_id, str) and bool(step_id)
                         and isinstance(current, dict) and current.get("inflight") is True
                         and callable(candidate_context.held) and candidate_context.held())
                if (not owned or not isinstance(call_id, str) or not call_id
                        or not isinstance(envelope, dict) or set(envelope) != {"action", "parameters"}
                        or not isinstance(envelope.get("parameters"), dict)):
                    reject_candidate()
                    return {"accepted": False, "reason": "candidate_refused"}
                native_context = candidate_context.for_native_call(
                    native_session, step_id, call_id,
                    lambda: (callable(candidate_context.held) and candidate_context.held()
                             and self.store.get("egin_sessions", self.session, {}).get("id") == native_session
                             and self.store.get("egin_sessions", self.session, {}).get("inflight") is True
                             and self.store.get("egin_sessions", self.session, {}).get("local_inflight_step")
                             == step_id),
                )
                result = commit_candidate(candidate_context.home, native_context, envelope["parameters"])
                if result.get("reason") == "write_uncertain":
                    reject_candidate()
                return result

            candidate_handoff, candidate_rejected = handoff_candidate, reject_candidate
        caps = Capabilities(self.functions, progress=progress,
                            before_unsafe=marker if self.local_session else None,
                            allowed_calls={fn.__name__ for fn in self.functions
                                           if getattr(fn, "replay_safe_read", False)}
                            if resume_slice else None,
                            candidate_handoff=candidate_handoff,
                            candidate_rejected=candidate_rejected,
                            candidate_session=self.session if candidate_handoff is not None else None)
        caps.receipt = self._tool_receipt
        caps.log_path = self.store.root / "egin_bridge.log"
        with self.store.checkpoint_ownership(self.session, self.local_session):
            state = self.store.get("egin_sessions", self.session)
            try:
                held_continuation = (message is None and candidate_context is not None
                                     and callable(getattr(candidate_context, "held", None))
                                     and candidate_context.held())
            except Exception:  # noqa: BLE001 - malformed in-memory authority cannot bypass replay checks
                held_continuation = False
            if protected_transport and not held_continuation:
                from .egin_history_guard import refuse_legacy_candidate_history
                refuse_legacy_candidate_history(self.store, self.session, state or {},
                                                 destination_project=getattr(self, "context_project", ""))
            # The context ceiling and output cap are pinned per checkpoint; see route_context.
            settings, pins = session_settings(self.store, self.selection, state, settings)
            window = limits(self.store, self.selection, settings, caps.specs)
            identity = [EGIN_REVISION, binary_sha, self.selection, settings]
            binding = digest([*identity, self.instructions, caps.specs])
            if state is None:
                state = {**new_checkpoint(binding), **pins}
            if state.get("binding") != binding:
                # A known previous Home definition migrates (home_migration); nothing else does.
                if not self.home_chat:
                    raise DefinitionChanged("Egin session binding changed; reconcile with the pinned version "
                                            "or start a new session")
                try:
                    migrated = _upgrade_home_prompt(state, identity, self.instructions, binding)
                except DefinitionChanged:
                    raise
                except Blocked as exc:  # packaged previous specs missing or changed: before any step
                    raise DefinitionChanged(UNMIGRATABLE + " " + str(exc)) from None
                if not migrated:
                    raise DefinitionChanged(UNMIGRATABLE)
            if candidate_handoff is not None:
                caps.candidate_session = state["id"]
            if state.get("inflight"):
                recover_local_step(self, state, resume_slice)
            baseline_stats = state.get("stats", {})
            if message is None:
                resume_budget(self, state, timeout=timeout, max_steps=max_steps,
                              renew_exhausted=renew_exhausted, resume_slice=resume_slice)
            else:
                message = start_turn(self, state, message, timeout=timeout, max_steps=max_steps,
                                     steering_id=steering_id,
                                     guidance=partial(short_turn_note, self.selection, max_steps))
            log = StepLog(self.store, self.session, tools=caps.functions, ignored=caps.ignored_arguments,
                          output_limit=state.get(OUTPUT_PIN))
            seen = (state.get("context_usage") or {}).get("compactions", 0)  # before prepare_task
            prepared = prepare_task(self, state, message, timeout=timeout, max_steps=max_steps, window=window,
                                    observe=log.context)
            _announce_first_compaction(progress, state, seen)
            caps.task = state["task"]
            with ExitStack() as connection, tempfile.TemporaryDirectory(prefix="amazonia-egin-") as tmp:
                url, token = connection.enter_context(bridge(caps, defer=True))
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
