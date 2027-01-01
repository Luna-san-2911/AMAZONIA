"""Authenticated, typed, bounded MCP capability bridge for the Egin process."""
from __future__ import annotations
import contextlib
import hmac
import inspect
import json
import secrets
import sys
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Literal, Union, get_args, get_origin, get_type_hints
from .deferred_calls import DeferredCalls, log_traceback
from .events import emit_event, excerpt
from .storage import Blocked, digest, ident
from .task_runtime import observe_tool, repeated_read
from .argument_repair import repair
from .tool_arguments import check_arguments, ignored_arguments
from .tool_errors import ToolError, hint, public_error

MAX_TOOLS = 20
MAX_REQUEST = 1_100_000
MAX_REPLY = 2_000_000
MEMORY_CANDIDATE_DECLINE = {"status": "declined", "reason": "Automatic memory candidates are disabled."}
# Egin's MCP client gives a call 120 s in total; see deferred_calls.
REPLY_DEADLINE = 100.0
READ_NUDGE = ("This range was already returned and the file has not changed since, so reading it again "
              "gives the same text. Use the text you already have: make the change with edit_code using an "
              "exact excerpt copied from it, or reply with a summary of what you found.")

def replay_safe_read(callback):
    """Mark a trusted callback whose every invocation is safe to read again."""
    callback.replay_safe_read = True
    return callback

def invalid_argument(hook):
    """Give a callback its own curated error for a value its schema rejects.

    `hook(field, value)` returns an ArgumentError, or None for the generic schema error. It
    runs only after the schema check failed, so it can never accept a value.
    """
    def mark(callback):
        callback.invalid_argument = hook
        return callback
    return mark


def model_text(render):
    """Send `render(result)` to the model as it is, instead of the JSON encoding of the result.

    For source text: a model copies JSON escapes of newlines and quotes into the files it writes.
    """
    def mark(callback):
        callback.model_text = render
        return callback
    return mark


def notify_progress(observer, phase, name=""):
    if observer is not None:
        try:
            observer(phase, name)
        except Exception:
            # A display error must never affect a capability or its receipt.
            pass

def _schema(annotation):
    origin, args = get_origin(annotation), get_args(annotation)
    if origin is Literal:
        if not all(isinstance(a, str) for a in args):
            raise TypeError("Only string Literal tool arguments are supported")
        return {"type": "string", "enum": list(args)}
    if origin in (Union, types.UnionType):
        return {"anyOf": [_schema(a) for a in args]}
    if annotation is type(None):
        return {"type": "null"}
    if annotation is str:
        return {"type": "string"}
    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation in (list, dict) or origin in (list, dict):
        if annotation is list or origin is list:
            return {"type": "array", "items": _schema(args[0]) if args else {}}
        if args:
            raise TypeError("Use a plain dict for arbitrary JSON parameters")
        return {"type": "object"}
    raise TypeError("Unsupported Egin tool annotation: " + repr(annotation))


def _note_ignored(name, result):
    """Tell the model its arguments were ignored: one fixed key on a dict result, never a value."""
    if not isinstance(result, dict) or "arguments_ignored" in result:
        return result
    return {**result, "arguments_ignored": f"{name} takes no parameters; the arguments were ignored and it ran with none."}


def _note_repaired(result, repairs):
    """Tell the model which argument shapes were mended: one fixed key holding closed codes only."""
    if not repairs or not isinstance(result, dict) or "arguments_repaired" in result:
        return result
    return {**result, "arguments_repaired": repairs}


class Capabilities:
    """Expose only explicitly supplied typed Python callbacks, never a generic RPC."""
    def __init__(self, functions, *, progress=None, before_unsafe=None, allowed_calls=None,
                 candidate_handoff=None):
        self.functions = {}
        self.specs = []
        self.progress = progress
        self.task = None
        self.before_unsafe = before_unsafe
        self.allowed_calls = allowed_calls
        self.candidate_handoff = candidate_handoff
        self._handoff_lock = threading.Lock()
        self._handoff_results = {}
        self.receipt = None
        self.deferred = DeferredCalls()
        # Where the bridge writes tracebacks; None drops them.
        self.log_path = None
        # One entry per call whose stray arguments a tool without parameters ignored.
        self.ignored_arguments = []
        for fn in functions:
            name = ident(fn.__name__)
            if name in self.functions:
                raise ValueError("Duplicate tool")
            hints = get_type_hints(fn)
            sig = inspect.signature(fn)
            props, required = {}, []
            for key, param in sig.parameters.items():
                if param.kind not in (param.POSITIONAL_OR_KEYWORD, param.KEYWORD_ONLY):
                    raise TypeError("Tool arguments must be named")
                props[key] = _schema(hints[key])
                if param.default is inspect.Parameter.empty:
                    required.append(key)
            schema = {"type": "object", "properties": props, "required": required,
                      "additionalProperties": False}
            description = inspect.getdoc(fn)
            if not description:
                # The description is part of the specs and so of the Egin binding: a stripped
                # docstring (python -OO) must not silently change it.
                raise TypeError(f"Capability {name} has no docstring; its description is part of the "
                                "Egin binding (do not run AMAZONIA with python -OO)")
            self.specs.append({"name": name, "description": description, "inputSchema": schema})
            self.functions[name] = (fn, sig, schema)
        if not self.functions or len(self.functions) > MAX_TOOLS:
            raise ValueError("Egin capability count must be 1-20")
        self._lock = threading.Lock()
        self._calls = 0
        self._unsafe_calls = 0

    @property
    def dispatch_counts(self):
        with self._lock:
            return self._calls, self._unsafe_calls

    def handoff_candidate(self, request):
        """Consume one authenticated, process-local native candidate handoff."""
        if (not isinstance(request, dict) or set(request) != {"session", "call_id", "raw_arguments"}
                or not isinstance(request["session"], str) or not request["session"]
                or not isinstance(request["call_id"], str) or not request["call_id"]
                or not isinstance(request["raw_arguments"], str)
                or len(request["raw_arguments"].encode("utf-8")) > MAX_REQUEST):
            return dict(MEMORY_CANDIDATE_DECLINE)
        call_id = request["call_id"]
        with self._handoff_lock:
            if call_id in self._handoff_results:
                return dict(self._handoff_results[call_id])
            if len(self._handoff_results) >= 64:
                return dict(MEMORY_CANDIDATE_DECLINE)
            def unique_object(pairs):
                value = {}
                for key, item in pairs:
                    if key in value:
                        raise ValueError("duplicate key")
                    value[key] = item
                return value

            payload = None
            try:
                payload = json.loads(request["raw_arguments"], object_pairs_hook=unique_object)
                if (not isinstance(payload, dict) or set(payload) != {"action", "parameters"}
                        or payload.get("action") != "memory_candidate"
                        or not isinstance(payload.get("parameters"), dict)):
                    result = dict(MEMORY_CANDIDATE_DECLINE)
                elif self.candidate_handoff is None:
                    result = dict(MEMORY_CANDIDATE_DECLINE)
                else:
                    result = self.candidate_handoff(request["session"], call_id, payload)
                    encoded = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
                    if not isinstance(result, dict) or len(encoded.encode("utf-8")) > 4096:
                        result = dict(MEMORY_CANDIDATE_DECLINE)
            except Exception:  # noqa: BLE001
                result = dict(MEMORY_CANDIDATE_DECLINE)
            finally:
                if isinstance(payload, dict):
                    payload.clear()
                request.clear()
            self._handoff_results[call_id] = dict(result)
            return dict(result)

    def invoke(self, name, args):
        entry = self.functions.get(name) if isinstance(name, str) else None
        with self._lock:
            # Every admitted request counts, including schema-invalid ones, so a
            # model cannot loop on the same malformed call past the cap.
            if self._calls >= 64:
                raise ToolError("CALL_BUDGET_EXHAUSTED", "Capability invocation budget exhausted: this capability "
                                "session allows 64 calls. Answer from the evidence already gathered.")
            self._calls += 1
            if entry is None:
                raise ToolError("TOOL_NOT_AUTHORIZED", "Tool not authorized; call one of the allowed tools.",
                                retryable=True, field="name", **hint(name, sorted(self.functions)))
            fn, sig, schema = entry
            replay_safe = getattr(fn, "replay_safe_read", False)
            if self.allowed_calls is not None and (name not in self.allowed_calls or not replay_safe):
                raise ToolError("TERMINAL_REQUIRED", "This tool requires the interactive terminal; a continuation "
                                "slice may call only the allowed replay-safe reads.",
                                allowed=sorted(n for n in self.allowed_calls if n in self.functions
                                               and getattr(self.functions[n][0], "replay_safe_read", False)))
            # Keep candidate payloads out of validation errors, repair fingerprints, task state,
            # receipts and progress events. This reserved route is deliberately disabled here.
            if name == "propose" and isinstance(args, dict) and args.get("action") == "memory_candidate":
                # The native transport pairs this refusal with the original call ID. Keep the
                # bridge-side event equally content-free: even the reserved token is unnecessary
                # once the dispatch branch has been selected.
                notify_progress(self.progress, "tool_started", name)
                emit_event(self.progress, "tool_started", name=name, arguments={})
                notify_progress(self.progress, "tool_finished", name)
                emit_event(self.progress, "tool_finished", name=name, ok=False,
                           error_code="MEMORY_CANDIDATE_DISABLED", excerpt="Automatic memory candidates are disabled.")
                return dict(MEMORY_CANDIDATE_DECLINE)
            ignored = ignored_arguments(name, schema, args)
            if ignored is not None:
                # Downstream (loop detection, receipts, progress) this is the call with {}.
                args = {}
            repairs = []
            if ignored is None:
                # Before the loop check and validation: downstream this is the repaired call.
                args, repairs = repair(schema, args)
            failure = (self.task or {}).get("last_failure", {})
            if failure.get("count", 0) >= 2 and failure["key"] == digest([name, args]):
                advice = "or change the arguments" if schema["properties"] else "before calling it again"
                raise ToolError("NO_PROGRESS", f"The same call failed twice. Inspect the evidence {advice}.",
                                suggested_tools=tuple(n for n in ("action_schema", "search_code", "inspect_status")
                                                      if n in self.functions))
            try:
                bound = check_arguments(name, sig, schema, args,
                                        invalid=getattr(fn, "invalid_argument", None))
            except ToolError as exc:
                # Recorded like a failed call, so NO_PROGRESS applies and a turn whose
                # last call was invalid ends blocked (finish_turn), not completed.
                if self.task is not None:
                    observe_tool(self.task, name, args, error=exc.details["code"])
                emit_event(self.progress, "tool_finished", name=name, ok=False,
                           error_code=exc.details["code"], excerpt=excerpt(str(exc)))
                raise
            if not replay_safe:
                self._unsafe_calls += 1
                if self.before_unsafe is not None:
                    self.before_unsafe()
            ticket = self.receipt(name, digest(args)) if self.receipt else None
            notify_progress(self.progress, "tool_started", name)
            emit_event(self.progress, "tool_started", name=name, arguments=args)
            try:
                result = fn(**bound.arguments)
            except BaseException as exc:
                if ignored is not None:
                    self.ignored_arguments.append(ignored)
                if self.task is not None:
                    observe_tool(self.task, name, args, error=public_error(exc)["code"], ran=True)
                if ticket:
                    ticket("failed", public_error(exc)["code"])
                notify_progress(self.progress, "tool_failed", name)
                failure = public_error(exc)
                emit_event(self.progress, "tool_finished", name=name, ok=False,
                           error_code=failure["code"], excerpt=excerpt(failure.get("message", str(exc))))
                raise
            if self.task is not None:
                observe_tool(self.task, name, args, result=result)
                if repeated_read(self.task):
                    # The read ran and changed nothing; the model gets a nudge, not the same text.
                    if ticket:
                        ticket("failed", "NO_PROGRESS")
                    notify_progress(self.progress, "tool_failed", name)
                    emit_event(self.progress, "tool_finished", name=name, ok=False,
                               error_code="NO_PROGRESS", excerpt=excerpt(READ_NUDGE))
                    raise ToolError("NO_PROGRESS", READ_NUDGE, suggested_tools=tuple(
                        n for n in ("edit_code", "search_code") if n in self.functions))
            if ticket:
                # The receipt digests the tool's own result, the same as for a call with {}.
                ticket("returned", digest(result))
            notify_progress(self.progress, "tool_finished", name)
            emit_event(self.progress, "tool_finished", name=name, ok=True, error_code="",
                       excerpt=excerpt(result))
            if ignored is not None:
                self.ignored_arguments.append(ignored)
                result = _note_ignored(name, result)
            return _note_repaired(result, repairs)


def rpc(capabilities, req):
    """Minimal JSON-RPC MCP surface: initialize, list, call; no other methods."""
    if not isinstance(req, dict) or req.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if req.get("method") == "notifications/initialized" and "id" not in req:
        return None
    envelope = {"jsonrpc": "2.0", "id": req.get("id")}
    method = req.get("method")
    params = req.get("params", {})
    if method == "initialize":
        result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}},
                  "serverInfo": {"name": "amazonia-capabilities", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": capabilities.specs}
    elif method == "tools/call":
        try:
            if not isinstance(params, dict):
                raise ValueError("Invalid parameters")
            value = capabilities.invoke(params.get("name"), params.get("arguments", {}))
            render = getattr(capabilities.functions[params["name"]][0], "model_text", None)
            content = (render(value) if render else
                       json.dumps(value, ensure_ascii=False, default=str, allow_nan=False))
            if len(content.encode("utf-8")) > MAX_REPLY:
                raise Blocked("Capability output too large; request a smaller scope")
            result = {"content": [{"type": "text", "text": content}], "isError": False}
        except (Blocked, ValueError, TypeError, OSError, KeyError) as exc:
            # Never echo raw request bodies, environment variables or exception values.
            result = {"content": [{"type": "text", "text": json.dumps({"status": "failed", "error": public_error(exc)})}],
                      "isError": True}
    else:
        return {**envelope, "error": {"code": -32601, "message": "Method not authorized"}}
    return {**envelope, "result": result}


@contextlib.contextmanager
def bridge(capabilities, *, defer=False):
    """An ephemeral, authenticated loopback-only MCP connection per turn.

    With `defer`, a long tools/call is answered early and the caller must pass the step
    result to `capabilities.deferred.apply` before the next model call.
    """
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(3)

        def _deny(self):
            # Windows may reset the socket if a POST closes with unread data.
            # Discard only a bounded body, without parsing it or invoking RPC.
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if 0 < size <= MAX_REQUEST:
                    self.connection.settimeout(1)
                    self.rfile.read(size)
            except (ValueError, OSError):
                pass
            self.send_error(403)

        def do_POST(self):
            if self.path not in ("/mcp", "/candidate") or not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + token):
                self._deny()
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
                if not 0 < length <= MAX_REQUEST:
                    raise ValueError("Request exceeds limit")
                self.connection.settimeout(15)
                req = json.loads(self.rfile.read(length))
                if self.path == "/candidate":
                    answer = capabilities.handoff_candidate(req)
                elif defer and isinstance(req, dict) and req.get("method") == "tools/call":
                    answer = capabilities.deferred.answer(
                        lambda: rpc(capabilities, req), {"jsonrpc": "2.0", "id": req.get("id")},
                        REPLY_DEADLINE, capabilities.log_path)
                else:
                    answer = rpc(capabilities, req)
                body = b"" if answer is None else json.dumps(answer, ensure_ascii=False).encode("utf-8")
            except (ValueError, OSError, TypeError):
                self.send_error(400)
                return
            self.send_response(202 if answer is None else 200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    class Server(ThreadingHTTPServer):
        daemon_threads = False
        block_on_close = True

        def handle_error(self, request, client_address):
            # A dropped client or a failed handler: keep the traceback out of the chat.
            log_traceback(capabilities.log_path, sys.exc_info()[1])

    try:
        with Server(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                yield f"http://127.0.0.1:{server.server_port}/mcp", token
            finally:
                server.shutdown()
                thread.join()
    finally:
        # Only after the server has joined its handlers: one may still be answering early.
        capabilities.deferred.wait()
