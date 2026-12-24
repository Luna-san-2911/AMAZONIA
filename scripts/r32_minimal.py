"""Minimal non-Egin Chat Completions loop for the paired benchmark."""
import inspect
import json
from time import monotonic
from urllib.request import Request, build_opener, HTTPRedirectHandler, ProxyHandler


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def complete(endpoint, model, messages, tools, elapsed_limit, credential=None):
    payload = {"model": model, "messages": messages, "tools": tools,
               "stream": False, "max_tokens": 2048}
    headers = {"Content-Type": "application/json"}
    if credential:
        headers["Authorization"] = "Bearer " + credential
    request = Request(endpoint + "/chat/completions", json.dumps(payload).encode(), headers)
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=elapsed_limit) as reply:
        raw = reply.read(256_001)
    if len(raw) > 256_000:
        raise ValueError("Provider response exceeds cap")
    return json.loads(raw)


def tool_spec(function):
    fields = {}
    required = []
    for name, param in inspect.signature(function).parameters.items():
        fields[name] = {"type": {str: "string", int: "integer"}[param.annotation]}
        if param.default is inspect.Parameter.empty:
            required.append(name)
    return {"type": "function", "function": {
        "name": function.__name__, "description": function.__doc__,
        "parameters": {"type": "object", "properties": fields,
                       "required": required, "additionalProperties": False},
    }}


class MinimalSession:
    def __init__(self, request, instructions, functions):
        self.request = request
        self.instructions = instructions
        self.functions = {f.__name__: f for f in functions}
        self.tools = [tool_spec(f) for f in functions]
        self.stats = {"model_calls": 0, "tool_calls": 0, "tool_failures": 0,
                      "prompt_tokens": 0, "completion_tokens": 0, "usage_missing": 0}

    def turn(self, prompt, *, timeout, max_steps):
        deadline = monotonic() + timeout
        messages = [{"role": "system", "content": self.instructions},
                    {"role": "user", "content": prompt}]
        for _ in range(max_steps):
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            self.stats["model_calls"] += 1
            reply = self.request(messages, self.tools, remaining)
            usage = reply.get("usage") or {}
            if not all(type(usage.get(k)) is int and usage[k] >= 0
                       for k in ("prompt_tokens", "completion_tokens")):
                self.stats["usage_missing"] += 1
            else:
                for key in ("prompt_tokens", "completion_tokens"):
                    self.stats[key] += usage[key]
            msg = reply["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return {"text": msg.get("content") or "", "completed": True}
            if len(calls) != 1:
                raise ValueError("Expected one tool call per request")
            call, = calls
            messages.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
            if monotonic() >= deadline:
                break
            self.stats["tool_calls"] += 1
            try:
                target = self.functions[call["function"]["name"]]
                arguments = json.loads(call["function"]["arguments"])
                if not isinstance(arguments, dict):
                    raise ValueError("Tool arguments must be an object")
                for key, value in arguments.items():
                    if type(value) is not inspect.signature(target).parameters[key].annotation:
                        raise ValueError("Invalid tool argument")
                result = target(**arguments)
            except (KeyError, TypeError, ValueError):
                self.stats["tool_failures"] += 1
                result = {"error": "Tool rejected input"}
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(result)[:14000]})
        return {"text": "", "completed": False}
