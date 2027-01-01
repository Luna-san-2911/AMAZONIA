"""`amazonia acp`: AMAZONIA as an Agent Client Protocol (ACP) v1 agent over stdio.

Protocol pages used (verified at implementation time, protocol version 1):
- https://agentclientprotocol.com/protocol/initialization  (initialize, version negotiation)
- https://agentclientprotocol.com/protocol/prompt-turn      (session/prompt, session/update,
  session/cancel, stop reasons)
- https://agentclientprotocol.com/protocol/tool-calls       (tool_call, tool_call_update,
  session/request_permission and its outcomes)
- https://agentclientprotocol.com/protocol/content          (text and resource_link blocks)
- https://agentclientprotocol.com/protocol/session-setup    (session/new)

Transport: JSON-RPC 2.0, one JSON object per line. Stdout carries protocol and nothing else;
logs and stray prints go to stderr. A reader thread dispatches messages, a lock serializes
writes, and each `session/prompt` runs in its own thread so a `session/cancel` or the answer to
a permission request can arrive while it waits.

Approvals are split by class: a `client` proposal (non-floor, not NEVER_AUTO) is offered to the
client with the exact record and fingerprint and runs only after an allow answer that carries that
fingerprint in its option id. Floor-class and NEVER_AUTO proposals are never offered: they wait for
the trusted terminal. The engine refuses them on its own as well (ChatEngine.approve). The prompt
stays open while one waits (AMAZONIA_ACP_APPROVAL_WAIT seconds); once `amazonia approve <id>` ran in
a terminal, this process picks it up and streams the model's follow-up turn in the same prompt.
"""
from __future__ import annotations

import json
import queue
import sys
import threading
import time
import uuid
from contextlib import ExitStack

from . import __version__
from .auto_continue import route_status
from .acp_approvals import ApprovalsMixin
from .acp_protocol import (APPROVAL_POLL, BUSY, INTERNAL, INVALID_PARAMS, METHOD_NOT_FOUND, PARSE_ERROR,
                           PROTOCOL_VERSION, RpcError, prompt_text)
from .acp_render import RenderMixin
from .chat_engine import ChatEngine
from .events import EventBus, turn_warnings
from .storage import Blocked


def _default_agent(home, egin_session, model, session, actions):
    from .core_tools import create_tools
    from .egin_runtime import EginSession
    tools = create_tools(home, actions, session, route_status=route_status(home.store, model))
    return EginSession(home.store, egin_session, model, "", tools, local_session=True)


class AcpSession:
    """One ACP session: one Home chat held open until the process exits."""

    def __init__(self, sid, stack, engine, actions, agent):
        self.id, self.stack, self.engine, self.actions, self.agent = sid, stack, engine, actions, agent
        self.cancel = threading.Event()
        self.busy = threading.Lock()
        agent.cancelled = self.cancel.is_set
        self.open_calls, self.counter, self.streamed = {}, 0, set()
        self.picked = set()  # proposals whose terminal approval this process followed up


class AcpServer(RenderMixin, ApprovalsMixin):
    def __init__(self, home, model, inp, out, *, make_agent=None):
        self.home, self.model, self.inp, self.out = home, model, inp, out
        self.make_agent = make_agent or _default_agent
        self.sessions, self.closed = {}, threading.Event()
        self._write_lock, self._ids, self._waiting = threading.Lock(), iter(range(1000, 10**9)), {}
        self._threads = []
        self.approval_poll = APPROVAL_POLL

    # -- transport ---------------------------------------------------------------------------

    def send(self, message):
        line = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=True, default=str)
        with self._write_lock:
            self.out.write(line + "\n")
            self.out.flush()

    def notify(self, method, params):
        self.send({"method": method, "params": params})

    def update(self, sess, update):
        self.notify("session/update", {"sessionId": sess.id, "update": update})

    def serve(self):
        """Read until EOF, then cancel running turns and release every session."""
        reader = threading.Thread(target=self._read_loop, name="acp-reader", daemon=True)
        reader.start()
        reader.join()
        self.close()

    def _read_loop(self):
        try:
            for line in self.inp:
                if line.strip():
                    self._handle_line(line)
        finally:
            self.closed.set()

    def _handle_line(self, line):
        try:
            message = json.loads(line)
        except ValueError:
            self.send({"id": None, "error": {"code": PARSE_ERROR, "message": "Parse error"}})
            return
        if not isinstance(message, dict):
            self.send({"id": None, "error": {"code": -32600, "message": "Invalid request"}})
            return
        if "method" not in message:  # a response to a request this agent made
            waiter = self._waiting.get(message.get("id"))
            if waiter is not None:
                waiter.put(message)
            return
        method, params, rid = message["method"], message.get("params") or {}, message.get("id")
        if method == "session/cancel":
            sess = self.sessions.get(params.get("sessionId"))
            if sess is not None:
                context = getattr(sess.agent, "_live_candidate_context", None)
                lock = getattr(context, "owner_lock", None)
                if lock is None:
                    sess.cancel.set()
                else:
                    with lock:
                        sess.cancel.set()
                        if getattr(sess.agent, "_live_candidate_context", None) is context:
                            sess.agent._live_candidate_context = None
                            sess.agent._candidate_owner = None
            return
        if method == "session/prompt":  # long: its own thread keeps the reader free
            thread = threading.Thread(target=self._dispatch, args=(method, params, rid), daemon=True)
            self._threads.append(thread)
            thread.start()
        else:
            self._dispatch(method, params, rid)

    def _dispatch(self, method, params, rid):
        try:
            handler = {"initialize": self._initialize, "session/new": self._new,
                       "session/prompt": self._prompt}.get(method)
            if handler is None:
                raise RpcError(METHOD_NOT_FOUND, "Method not found: " + str(method))
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = handler(params)
        except RpcError as exc:
            error = {"code": exc.code, "message": exc.message}
        except Exception as exc:  # noqa: BLE001 - the connection must survive a failed request
            print(f"AMAZONIA acp: {type(exc).__name__}: {str(exc)[:500]}", file=sys.stderr)
            error = {"code": INTERNAL, "message": f"{type(exc).__name__}: {str(exc)[:300]}"}
        else:
            if rid is not None:
                self.send({"id": rid, "result": result})
            return
        if rid is not None:
            self.send({"id": rid, "error": error})

    def request(self, sess, method, params):
        """Send a request to the client and wait for its answer; None if the turn is cancelled."""
        rid = next(self._ids)
        box = queue.Queue()
        self._waiting[rid] = box
        try:
            self.send({"id": rid, "method": method, "params": params})
            while True:
                try:
                    return box.get(timeout=0.2)
                except queue.Empty:
                    if sess.cancel.is_set() or self.closed.is_set():
                        return None
        finally:
            self._waiting.pop(rid, None)

    # -- methods -----------------------------------------------------------------------------

    def _initialize(self, params):
        # The spec: answer with the requested version if supported, else the latest supported (1).
        return {"protocolVersion": PROTOCOL_VERSION,
                "agentCapabilities": {"loadSession": False,
                                      "promptCapabilities": {"image": False, "audio": False,
                                                             "embeddedContext": False},
                                      "mcpCapabilities": {"http": False, "sse": False}},
                "agentInfo": {"name": "amazonia", "title": "AMAZONIA", "version": __version__},
                "authMethods": []}

    def _new(self, params):
        from .actions import Actions
        from .egin_runtime import model_settings, verified_binary
        from .session_registry import open_interactive
        if not self.model:
            raise RpcError(INTERNAL, "Set AMAZONIA_MODEL to a configured provider:model, or use --model")
        sid = "acp-" + uuid.uuid4().hex[:12]
        try:
            model_settings(self.model)  # credential and route check only
            verified_binary(self.home.store)
            stack = ExitStack()
            egin_session = stack.enter_context(open_interactive(self.home.store, sid, self.model))
        except Blocked as exc:
            raise RpcError(INTERNAL, str(exc)) from None
        actions = Actions(self.home)
        self.home.active_model = self.model
        agent = self.make_agent(self.home, egin_session, self.model, sid, actions)
        self.sessions[sid] = AcpSession(sid, stack, ChatEngine(self.home, agent, actions, sid), actions, agent)
        return {"sessionId": sid}

    def _prompt(self, params):
        sess = self.sessions.get(params.get("sessionId"))
        if sess is None:
            raise RpcError(INVALID_PARAMS, "Unknown session")
        text = prompt_text(params.get("prompt"))
        if not sess.busy.acquire(blocking=False):
            raise RpcError(BUSY, "This session is already running a prompt")
        try:
            sess.cancel.clear()
            return {"stopReason": self._run_prompt(sess, text)}
        finally:
            sess.busy.release()

    # -- one prompt turn ---------------------------------------------------------------------

    def _run_prompt(self, sess, text):
        from .egin_runtime import TurnBudgetExhausted
        from .headless import _settle
        sess.streamed, sess.open_calls = set(), {}
        bus = EventBus(sess.id, lambda event: self._render(sess, event))
        stop, started = "end_turn", time.time()
        try:
            try:
                picked = self._pick_up(sess, bus)  # approved in a terminal while no prompt ran
                if picked:
                    stop = self._approvals(sess, bus, picked)
                    if stop != "end_turn" or sess.cancel.is_set():
                        return "cancelled" if sess.cancel.is_set() else stop
                outcome = sess.engine.run_turn(text, bus, budget_continues=lambda: self._continues(sess))
            except TurnBudgetExhausted as exc:
                outcome = self._continue(sess, bus, exc, started)
            if outcome is None:
                stop = "max_turn_requests"
            elif not sess.cancel.is_set():
                _settle(self.home, sess.id, outcome, sys.stderr, display_notes=False)
                for note_line in getattr(self.home, "note_lines", {}).pop(sess.id, []):
                    self.message(sess, note_line)
                stop = self._approvals(sess, bus, outcome.proposals)
        except TurnBudgetExhausted as exc:
            self.message(sess, f"AMAZONIA: {exc}")
            stop = "max_turn_requests"
        except (Blocked, ValueError, KeyError, TypeError, OSError) as exc:
            self.message(sess, f"AMAZONIA: {exc}")
        if sess.cancel.is_set():
            return "cancelled"
        return stop

    def _continues(self, sess):
        """True when a spent budget goes on by itself, so the first slice does not end the turn."""
        from . import auto_continue as ac
        from .autonomy import default_limits
        limits = default_limits(self.home.store, sess.id)
        return limits is not None and ac.allowed(self.home.store, self.model, limits)[0]

    def _continue(self, sess, bus, exc, started):
        """Continue a spent turn within the terminal-set default limits; None when it stays unfinished.

        Session ids here are random, so the owner sets the limits with `amazonia autonomy continue
        --all-sessions`. `session/cancel` stops the loop between slices.
        """
        from . import auto_continue as ac
        from .autonomy import default_limits
        from .chat_engine import TurnOutcome
        if bus.grammar.state != "sliced":
            from .candidate_guard import clear_live_context
            clear_live_context(sess.agent)
            self.message(sess, f"AMAZONIA: {exc}. " + self._commands(default_limits(self.home.store, sess.id)))
            return None
        limits = default_limits(self.home.store, sess.id)
        if limits is None:
            from .candidate_guard import clear_live_context
            clear_live_context(sess.agent)
            self.message(sess, f"AMAZONIA: {exc}. " + self._commands(None))
            bus.emit("turn_finished", text="", stop="budget", warnings=[])
            return None
        try:
            reply, reason, _ = ac.continue_turn(sess.agent, limits, store=self.home.store, session=sess.id,
                                                model=self.model, bus=bus, should_stop=sess.cancel.is_set)
        except (OSError, KeyError, TypeError, ValueError) as failure:
            from .events import GrammarError
            if isinstance(failure, GrammarError):
                raise
            self.message(sess, f"AMAZONIA: {type(failure).__name__}: {failure}")
            bus.emit("turn_finished", text="", stop="blocked", warnings=[])
            return None
        if reply is None:
            if reason == "pending_proposal":
                outcome = TurnOutcome({"text": "", "turn_events": []})
                outcome.proposals = sess.engine.new_proposals(started)
                bus.emit("turn_finished", text="", stop="waiting_approval", warnings=[])
                return outcome
            if reason != "cancelled":
                self.message(sess, f"AMAZONIA: continuation stopped ({reason}). "
                             + ac.stop_text(reason, self.home.store, self.model, limits)
                             + " " + self._commands(limits))
            bus.emit("turn_finished", text="", stop="blocked" if reason == "blocked" else "budget", warnings=[])
            return None
        from .note_session import resumed_receipt
        outcome = TurnOutcome(reply, getattr(sess.agent, "_memory_receipt", None),
                              resumed_receipt(self.home.store, getattr(sess.agent, "session", None)))
        outcome.proposals = sess.engine.new_proposals(started)
        bus.emit("turn_finished", text=reply.get("text", ""), stop=outcome.stop, warnings=turn_warnings(reply))
        return outcome

    def _commands(self, limits):
        """The exact terminal commands that let this route continue by itself."""
        from . import auto_continue as ac
        from .autonomy import ContinuationLimits
        limits = limits or ContinuationLimits(5, 2)
        text = (f"To continue automatically, run in a terminal: amazonia autonomy continue --slices "
                f"{limits.slices} --hours {limits.hours:g} --all-sessions")
        if not ac.covered_routes.free_route(self.model):
            text += ". This route is paid, so also run: " + ac.declare_command(self.model, limits)
        return text

    def close(self):
        for sess in self.sessions.values():
            sess.cancel.set()
        for thread in self._threads:
            thread.join(timeout=30)
        for sess in self.sessions.values():
            sess.stack.close()
        self.sessions.clear()


def serve(home, *, model, stdin=None, stdout=None):
    """Run the ACP agent until the client closes stdin. Returns the process exit code."""
    inp, out = stdin or sys.stdin, stdout or sys.stdout
    if stdout is None:
        sys.stdout = sys.stderr  # a stray print can never corrupt the protocol stream
    server = AcpServer(home, model, inp, out)
    try:
        server.serve()
    finally:
        if stdout is None:
            sys.stdout = out
    return 0
