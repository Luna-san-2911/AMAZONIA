"""Pinned Egin step transport for AMAZONIA-owned, capability-scoped sessions.

Experimental migration foundation. No fallback to another harness, no shell
tools, no direct scheduler actions, and no SQLite database on shared storage.
The caller owns authorization, callback scope, scientific QC, and promotion.
"""
from __future__ import annotations

import contextlib
import hmac
import inspect
import json
import os
import secrets
import tempfile
import threading
import time
import types
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Literal, Union, get_args, get_origin, get_type_hints

from .process import run
from .providers import CLOUD_URL, LOCAL_URL, parse_model, read_credential
from .storage import Blocked, Store, checksum, digest, ident

EGIN_REVISION = "72cf605ab91258336009d7f9c59a16310ea58330"
MAX_TOOLS = 20
MAX_REQUEST = 1_100_000
MAX_REPLY = 2_000_000
MAX_TRACE = 16_000_000


def model_settings(selection):
    """Return non-secret settings and a separate process-only credential map."""
    provider, model = parse_model(selection)
    if provider not in ("ollama-cloud", "ollama-local"):
        raise Blocked("This Egin migration slice supports Ollama Cloud/local only")
    if provider == "ollama-cloud":
        credential = read_credential(provider)
        if not credential:
            raise Blocked("Configure OLLAMA_API_KEY with amazonia setup")
    else:
        credential = "ollama-local"
    return {
        "model": model, "provider": "openai",  # API protocol, not OpenAI service
        "base_url": (CLOUD_URL if provider == "ollama-cloud" else LOCAL_URL) + "/v1",
        "api_key_env": "AMAZONIA_EGIN_MODEL_KEY",
        "tool_style": "external", "web": "off", "mcp_tools": "listed",
        "sandbox": "local", "network": [], "approval": "never",
        "profile": False, "review": False, "helper": False, "ask": False,
        "planning": False, "index": False, "memory_max": 0,
        "batching": False, "compaction": True, "elision": True,
        "summarisation": False, "context_limit": 32768, "context_focus": 32768,
        "tool_output_max": 20000, "max_turns": 1000000, "max_cost": 0.0,
        "bash_background": False, "vision": False,
    }, {"AMAZONIA_EGIN_MODEL_KEY": credential}


def verified_binary():
    """Only an explicitly registered, patched binary may be started."""
    path = Path(os.environ.get("AMAZONIA_EGIN_BIN", ""))
    expected = os.environ.get("AMAZONIA_EGIN_SHA256", "")
    if (not path.is_absolute() or not path.is_file() or len(expected) != 64
            or any(c not in "0123456789abcdef" for c in expected)):
        raise Blocked("Register a verified patched Egin binary and SHA256")
    if not hmac.compare_digest(checksum(path), expected):
        raise Blocked("Egin binary digest changed")
    return path.resolve(), expected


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


def _valid(schema, value):
    if not schema:
        return True
    if "anyOf" in schema:
        return any(_valid(s, value) for s in schema["anyOf"])
    kind = schema.get("type")
    ok = {
        "string": lambda: isinstance(value, str),
        "boolean": lambda: type(value) is bool,
        "integer": lambda: type(value) is int,
        "null": lambda: value is None,
        "array": lambda: isinstance(value, list) and all(_valid(schema.get("items", {}), x) for x in value),
        "object": lambda: isinstance(value, dict),
    }[kind]()
    return ok and ("enum" not in schema or value in schema["enum"])


class Capabilities:
    """Expose only explicitly supplied typed Python callbacks, never a generic RPC."""
    def __init__(self, functions):
        self.functions = {}
        self.specs = []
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
            self.specs.append({"name": name, "description": inspect.getdoc(fn) or name,
                               "inputSchema": schema})
            self.functions[name] = (fn, sig, schema)
        if not self.functions or len(self.functions) > MAX_TOOLS:
            raise ValueError("Egin capability count must be 1-20")
        self._lock = threading.Lock()
        self._calls = 0

    def invoke(self, name, args):
        if not isinstance(name, str) or name not in self.functions or not isinstance(args, dict):
            raise Blocked("Tool not authorized")
        fn, sig, schema = self.functions[name]
        bound = sig.bind(**args)
        for key, value in bound.arguments.items():
            if not _valid(schema["properties"][key], value):
                raise ValueError("Invalid tool parameter: " + key)
        with self._lock:
            self._calls += 1
            if self._calls > 64:
                raise Blocked("Capability invocation budget exhausted")
            return fn(**bound.arguments)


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
            content = json.dumps(value, ensure_ascii=False, default=str, allow_nan=False)
            if len(content.encode("utf-8")) > MAX_REPLY:
                raise Blocked("Capability output too large; request a smaller scope")
            result = {"content": [{"type": "text", "text": content}], "isError": False}
        except (Blocked, ValueError, TypeError, OSError, KeyError) as exc:
            # Never echo raw request bodies, environment variables or exception values.
            result = {"content": [{"type": "text", "text": "Capability failed: " + type(exc).__name__}],
                      "isError": True}
    else:
        return {**envelope, "error": {"code": -32601, "message": "Method not authorized"}}
    return {**envelope, "result": result}


@contextlib.contextmanager
def bridge(capabilities):
    """An ephemeral, authenticated loopback-only MCP connection per turn."""
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path != "/mcp" or not hmac.compare_digest(
                    self.headers.get("Authorization", ""), "Bearer " + token):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
                if not 0 < length <= MAX_REQUEST:
                    raise ValueError("Request exceeds limit")
                self.connection.settimeout(15)
                req = json.loads(self.rfile.read(length))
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

    with Server(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/mcp", token
        finally:
            server.shutdown()
            thread.join()


def _toml(values):
    # These settings are only strings, bools, numbers and arrays of strings.
    return "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n"
                   for key, value in values.items())


def _agent_folder(directory, settings, instructions, url):
    (directory / "workspace").mkdir()
    (directory / "connections").mkdir()
    (directory / "agent.toml").write_text(_toml(settings), encoding="utf-8")
    (directory / "instructions.md").write_text(instructions, encoding="utf-8")
    (directory / "connections" / "amazonia.toml").write_text(
        'url = ' + json.dumps(url) + '\n'
        '[headers]\nAuthorization = "Bearer ${AMAZONIA_EGIN_BRIDGE_TOKEN}"\n',
        encoding="utf-8")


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


class EginSession:
    """One durable reasoning session, with an exclusive owner and bounded turns.

    A committed running checkpoint can be resumed without a new user message.
    An interrupted in-flight step is deliberately blocked until reconciled.
    """

    def __init__(self, store: Store, session: str, selection: str, instructions: str,
                 functions, *, runner=run):
        self.store, self.session = store, ident(session)
        self.selection, self.instructions = selection, instructions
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
        binary, binary_sha = verified_binary()
        caps = Capabilities(self.functions)
        binding = digest([EGIN_REVISION, binary_sha, self.selection, settings,
                          self.instructions, caps.specs])
        with self.store.transaction("egin-" + digest(self.session)[:32]):
            state = self.store.get("egin_sessions", self.session)
            if state is None:
                state = {"binding": binding, "id": uuid.uuid4().hex, "status": "idle",
                         "messages": [], "events": [], "stats": {}, "inflight": False}
            if state.get("binding") != binding:
                raise Blocked("Egin session binding changed; start a new session")
            if state.get("inflight"):
                raise Blocked("Interrupted Egin step requires reconciliation; never replay blindly")
            if message is None:
                if state["status"] != "running":
                    raise Blocked("No checkpointed Egin turn to resume")
            else:
                if state["status"] not in ("idle", "done"):
                    raise Blocked("Previous Egin turn is unresolved")
                state.update(status="running", remaining=max_steps, expires=time.time() + timeout,
                             pending_message=message)
                self.store.put("egin_sessions", self.session, state)
            with bridge(caps) as (url, token), tempfile.TemporaryDirectory(prefix="amazonia-egin-") as tmp:
                directory = Path(tmp)
                _agent_folder(directory, settings, self.instructions, url)
                allow = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                         "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "LANG", "LC_ALL"}
                env = {k: v for k, v in os.environ.items() if k.upper() in allow}
                env.update(credentials, AMAZONIA_EGIN_BRIDGE_TOKEN=token)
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
                        return {"text": done[-1]["text"], "messages": state["messages"],
                                "events": state["events"], "stats": state["stats"]}
                    if state["status"] != "running":
                        raise Blocked("Egin did not complete: " + state["status"])
            raise Blocked("Egin turn budget exhausted; checkpoint preserved")
