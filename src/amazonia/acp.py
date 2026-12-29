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

Approvals follow R40 decision D1: a `client` proposal (non-floor, not NEVER_AUTO) is offered to the
client with the exact record and fingerprint and runs only after an allow answer that carries that
fingerprint in its option id. Floor-class and NEVER_AUTO proposals are never offered: they wait for
the trusted terminal. The engine refuses them on its own as well (ChatEngine.approve). The prompt
stays open while one waits (AMAZONIA_ACP_APPROVAL_WAIT seconds); once `amazonia approve <id>` ran in
a terminal, this process picks it up and streams the model's follow-up turn in the same prompt.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack

from . import __version__
from .auto_continue import status as continuation_status
from .chat_engine import ChatEngine, needs_terminal
from .events import WARNING_TEXT, EventBus, turn_warnings
from .storage import Blocked

PROTOCOL_VERSION = 1
MAX_APPROVALS_PER_PROMPT = 10
APPROVAL_WAIT_DEFAULT, APPROVAL_WAIT_MAX, APPROVAL_POLL = 1800.0, 86400.0, 2.0
INVALID_PARAMS, METHOD_NOT_FOUND, INTERNAL, PARSE_ERROR, BUSY = -32602, -32601, -32603, -32700, -32000
# Home capability names that only read; every other call is `other` (no edit/fetch kinds exist in Home).
READ_TOOLS = frozenset({"inspect_status", "action_history", "action_schema", "read_context",
                        "software_context", "skill_library"})


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def tool_kind(name):
    return "read" if name in READ_TOOLS else "other"


def tool_title(name, arguments, limit=90):
    """The tool name and a short summary of simple arguments, for a client's list."""
    parts = []
    for key, value in (arguments or {}).items():
        if isinstance(value, (str, int, float, bool)) and value != "":
            parts.append(f"{key}={str(value)[:30]}")
        if len(parts) == 2:
            break
    title = name + (" " + " ".join(parts) if parts else "")
    return title if len(title) <= limit else title[:limit - 1] + "…"


def prompt_text(blocks):
    """The user message from a prompt's text and resource_link blocks; other blocks are not offered."""
    if not isinstance(blocks, list):
        raise RpcError(INVALID_PARAMS, "prompt must be a list of content blocks")
    parts = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "resource_link" and isinstance(block.get("uri"), str):
            parts.append(f"Linked resource: {block.get('name') or block['uri']} ({block['uri']})")
    text = "\n\n".join(p for p in parts if p.strip()).strip()
    if not text:
        raise RpcError(INVALID_PARAMS, "The prompt has no text")
    return text


def _default_agent(home, egin_session, model, session, actions):
    from .core_tools import create_tools
    from .egin_runtime import EginSession
    return EginSession(home.store, egin_session, model, "", create_tools(home, actions, session),
                       local_session=True)


class AcpSession:
    """One ACP session: one Home chat held open until the process exits."""

    def __init__(self, sid, stack, engine, actions, agent):
        self.id, self.stack, self.engine, self.actions, self.agent = sid, stack, engine, actions, agent
        self.cancel = threading.Event()
        self.busy = threading.Lock()
        agent.cancelled = self.cancel.is_set
        self.open_calls, self.counter, self.streamed = {}, 0, set()
        self.picked = set()  # proposals whose terminal approval this process followed up


class AcpServer:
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
                sess.cancel.set()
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
        self.home.continuation_status = continuation_status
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
            else:
                _settle(self.home, sess.id, outcome, sys.stderr)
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
        limits = ac.default_limits(self.home.store, sess.id)
        return limits is not None and ac.allowed(self.home.store, self.model, limits)[0]

    def _continue(self, sess, bus, exc, started):
        """Continue a spent turn within the terminal-set default limits; None when it stays unfinished.

        Session ids here are random, so the owner sets the limits with `amazonia autonomy continue
        --all-sessions`. `session/cancel` stops the loop between slices.
        """
        from . import auto_continue as ac
        from .chat_engine import TurnOutcome
        limits = ac.default_limits(self.home.store, sess.id)
        if limits is None:
            self.message(sess, f"AMAZONIA: {exc}. " + self._commands(None))
            return None
        ok, why = ac.allowed(self.home.store, self.model, limits)
        if not ok:
            self.message(sess, f"AMAZONIA: {exc}. {why}")
            return None
        reply, reason, _ = ac.continue_turn(sess.agent, limits, store=self.home.store, session=sess.id,
                                            model=self.model, bus=bus, should_stop=sess.cancel.is_set)
        if reply is None:
            if reason == "pending_proposal":
                outcome = TurnOutcome({"text": "", "turn_events": []})
                outcome.proposals = sess.engine.new_proposals(started)
                return outcome
            if reason != "cancelled":
                self.message(sess, f"AMAZONIA: continuation stopped ({reason}). "
                             + ac.stop_text(reason, self.home.store, self.model, limits)
                             + " " + self._commands(limits))
            return None
        outcome = TurnOutcome(reply)
        outcome.proposals = sess.engine.new_proposals(started)
        bus.emit("turn_finished", text=reply.get("text", ""), stop=outcome.stop, warnings=turn_warnings(reply))
        return outcome

    def _commands(self, limits):
        """The exact terminal commands that let this route continue by itself."""
        from . import auto_continue as ac
        limits = limits or ac.ContinuationLimits(5, 2)
        text = (f"To continue automatically, run in a terminal: amazonia autonomy continue --slices "
                f"{limits.slices} --hours {limits.hours:g} --all-sessions")
        if not ac.covered_routes.free_route(self.model):
            text += ". This route is paid, so also run: " + ac.declare_command(self.model, limits)
        return text

    def message(self, sess, text):
        self.update(sess, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})

    def _render(self, sess, event):
        """Map one engine event to session/update notifications; never raises into a turn."""
        kind = event["type"]
        if kind == "assistant_text":
            sess.streamed.add(event["text"])
            self.message(sess, event["text"])
        elif kind == "tool_started":
            sess.counter += 1
            call_id = f"call-{sess.counter}"
            sess.open_calls.setdefault(event["name"], deque()).append(call_id)
            self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": call_id,
                               "title": tool_title(event["name"], event["arguments"]),
                               "kind": tool_kind(event["name"]), "status": "in_progress",
                               "rawInput": event["arguments"]})
        elif kind == "tool_finished":
            pending = sess.open_calls.get(event["name"])
            ok = event["ok"]
            if pending:
                self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": pending.popleft(),
                                   "status": "completed" if ok else "failed",
                                   "content": _text_content(event["excerpt"])})
            else:  # refused before dispatch: it never started, so report it as one failed call
                sess.counter += 1
                self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": f"call-{sess.counter}",
                                   "title": tool_title(event["name"], {}), "kind": tool_kind(event["name"]),
                                   "status": "failed", "content": _text_content(event["excerpt"])})
        elif kind == "compacted":
            self.update(sess, {"sessionUpdate": "agent_thought_chunk",
                               "content": {"type": "text", "text": "Context compacted to stay within the model window."}})
        elif kind == "turn_finished":
            if event["text"] and event["text"] not in sess.streamed:
                self.message(sess, event["text"])
            notes = [WARNING_TEXT[code] for code in event.get("warnings", ()) if code in WARNING_TEXT]
            if notes:
                self.message(sess, "Note: " + " ".join(notes))
        # model_waiting, step_committed, context, proposal, approval_result, error: no client noise.

    # -- approvals (D1) ----------------------------------------------------------------------

    @staticmethod
    def approval_wait():
        """Seconds a prompt waits for a terminal approval: AMAZONIA_ACP_APPROVAL_WAIT, default 1800, at most 86400."""
        try:
            value = float(os.environ.get("AMAZONIA_ACP_APPROVAL_WAIT", ""))
        except ValueError:
            return APPROVAL_WAIT_DEFAULT
        return min(value, APPROVAL_WAIT_MAX) if value > 0 else APPROVAL_WAIT_DEFAULT

    def _pick_up(self, sess, bus):
        """Stream the follow-up of terminal approvals of this chat; return the proposals they made."""
        proposals = []
        for outcome in sess.engine.pick_up(bus, surface="acp"):
            sess.picked.add(outcome.id)
            self.message(sess, f"Picked up approval {outcome.id} from the terminal.")
            if outcome.error:
                self.message(sess, f"AMAZONIA: {outcome.error}")
            proposals.extend(outcome.proposals)
        return proposals

    def _approvals(self, sess, bus, proposals):
        queue_, handled, waiting = list(proposals), 0, []
        while queue_ or waiting:
            if sess.cancel.is_set():
                return "cancelled"
            if not queue_:
                resolved = self._wait_terminal(sess, bus, waiting)
                if resolved is None:
                    return "cancelled" if sess.cancel.is_set() else "end_turn"
                queue_.extend(resolved)
                continue
            rec = queue_.pop(0)
            if needs_terminal(rec):
                self.message(sess, (
                    f"Waiting for terminal approval: run `amazonia approve {rec['id']}` in a terminal "
                    f"(fingerprint {rec['fingerprint'][:12]})."))
                waiting.append(rec)
                continue
            handled += 1
            if handled > MAX_APPROVALS_PER_PROMPT:
                self.message(sess, f"Proposal {rec['id']} stays pending: too many approvals in one prompt.")
                continue
            decision = self._ask(sess, rec)
            if decision == "cancelled":
                return "cancelled"
            if decision == "reject":
                sess.engine.reject(rec["id"], bus)
                self.message(sess, f"Rejected {rec['action']} {rec['id']}.")
                continue
            try:
                outcome = sess.engine.approve(rec["id"], rec["fingerprint"], bus)
            except Blocked as exc:
                self.message(sess, f"AMAZONIA: {exc}")
                queue_.extend(self._pick_up(sess, bus))  # approved in a terminal meanwhile
                continue
            except Exception as exc:  # noqa: BLE001 - a failed follow-up must not hide the receipt
                self.message(sess, f"AMAZONIA: {type(exc).__name__}: {str(exc)[:300]}")
                continue
            self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": "approval-" + rec["id"],
                               "status": "completed" if outcome.status == "executed" else "failed"})
            if outcome.status != "executed":
                self.message(sess, f"Proposal {rec['id']}: {outcome.status.replace('_', ' ')}.")
            queue_.extend(outcome.proposals)
            queue_.extend(self._pick_up(sess, bus))
        return "end_turn"

    def _wait_terminal(self, sess, bus, waiting):
        """Poll the proposals waiting for `amazonia approve` until a follow-up has run for one.

        Returns the proposals the picked-up follow-ups made (possibly none once nothing waits any
        more), or None when the prompt is cancelled or the wait ran out: the proposals then stay
        pending. This process never approves anything itself."""
        from .proposal_expiry import shown_status
        deadline = time.monotonic() + self.approval_wait()
        while True:
            made = self._pick_up(sess, bus)
            for rec in list(waiting):
                try:
                    status = shown_status(self.home.store, sess.actions.get(rec["id"], sess.id))
                except Exception:  # noqa: BLE001 - unreadable just now; keep waiting
                    continue
                if status in ("pending", "executing"):
                    continue  # still the owner's decision, or the terminal is running it
                waiting.remove(rec)
                if status == "rejected":
                    self.message(sess, f"Proposal {rec['id']} was rejected in the terminal.")
                elif status in ("completed", "failed", "needs_reconciliation"):
                    if rec["id"] not in sess.picked:
                        self.message(sess, f"Proposal {rec['id']} was approved in the terminal; "
                                           "its follow-up was already handled.")
                else:
                    self.message(sess, f"Proposal {rec['id']} is {status} and was not approved.")
            if made or not waiting:
                return made
            if sess.cancel.wait(self.approval_poll) or self.closed.is_set():
                return None
            if time.monotonic() >= deadline:
                ids = ", ".join(rec["id"] for rec in waiting)
                self.message(sess, f"Stopped waiting for terminal approval of {ids}; they stay pending. "
                                   "Approve with `amazonia approve <id>`; the follow-up runs at the "
                                   "next prompt.")
                return None

    def _ask(self, sess, rec):
        """Offer one client proposal; return allow, reject or cancelled. Anything unclear is not allow."""
        from .presentation import describe
        fingerprint = rec["fingerprint"]
        call_id = "approval-" + rec["id"]
        record = describe(rec) + "\nExact approval fingerprint: " + fingerprint
        title = f"Approve {rec['action'].replace('_', ' ')} ({rec['id']})"
        self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": call_id, "title": title,
                           "kind": "other", "status": "pending", "content": _text_content(record),
                           "rawInput": rec["parameters"]})
        allow, reject = "allow_once:" + fingerprint, "reject_once:" + fingerprint
        answer = self.request(sess, "session/request_permission", {
            "sessionId": sess.id,
            "toolCall": {"toolCallId": call_id, "title": title, "kind": "other", "status": "pending",
                         "content": _text_content(record)},
            "options": [{"optionId": allow, "name": "Allow once", "kind": "allow_once"},
                        {"optionId": reject, "name": "Reject", "kind": "reject_once"}]})
        outcome = ((answer or {}).get("result") or {}).get("outcome") or {}
        if answer is None or outcome.get("outcome") == "cancelled":
            decision = "cancelled"
        elif outcome.get("outcome") == "selected" and outcome.get("optionId") == allow:
            decision = "allow"
        else:
            decision = "reject"  # a reject, an error, or an answer without this fingerprint
        self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": call_id,
                           "status": "in_progress" if decision == "allow" else "failed"})
        return decision

    def close(self):
        for sess in self.sessions.values():
            sess.cancel.set()
        for thread in self._threads:
            thread.join(timeout=30)
        for sess in self.sessions.values():
            sess.stack.close()
        self.sessions.clear()


def _text_content(text):
    return [{"type": "content", "content": {"type": "text", "text": text}}]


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
