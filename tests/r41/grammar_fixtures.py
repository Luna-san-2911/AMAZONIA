"""A scripted Egin runtime for the event-grammar tests: real step loop, fake runner, no model or network."""
from __future__ import annotations

import json

from amazonia import events as ev
from amazonia.actions import Actions
from amazonia.chat_engine import ChatEngine
from amazonia.egin_runtime import EginSession
from amazonia.process import Result

SESSION = "grammar"
MODEL = "ollama-local:fixture"
LIMIT = 10240  # tokens; small enough that a few large exchanges overfill the context budget


def exchange(n, size=9000):
    """One assistant tool call and its large result, in the checkpoint's message shape."""
    call = f"call-{n}"
    return [{"role": "assistant", "content": "", "tool_calls": [{
                "id": call, "type": "function", "function": {
                    "name": "amazonia__inspect_status", "arguments": json.dumps({"campaign": call})}}]},
            {"role": "tool", "tool_call_id": call, "content": f"RESULT-{n} " + "log line " * (size // 9)}]


def step(messages, *, status="running", text=None):
    """A step result that appends `messages` (and an assistant reply when `text`) to the checkpoint."""
    def run(payload):
        reply = [{"role": "assistant", "content": text}] if text else []
        # Egin puts the system message and the pending request first on a new checkpoint.
        start = [] if payload["messages"] else [{"role": "system", "content": "fixture system prompt"},
                                                {"role": "user", "content": payload["message"]}]
        return {"messages": payload["messages"] + start + messages + reply, "events": [{"type": "done", "text": text}] if status == "done" else [],
                "status": status,
                "stats": {"input_tokens": 10, "output_tokens": 2}}
    return run


def compacting_script(steps=14, width=4):
    """Steps that each add `width` large results until the window overflows and compacts, then a final answer."""
    wide = (step([m for k in range(width) for m in exchange(n * width + k, 5000)], text=f"read {n}")
            for n in range(steps))
    return [*wide, step([], status="done", text="all done")]


def ping(note: str) -> str:
    """Fixture capability."""
    return "pong " + note


def scripted_engine(home, steps):
    """A ChatEngine on an EginSession whose runner serves `steps` (functions of the payload) in order."""
    calls = []

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        calls.append(payload)
        result = steps[len(calls) - 1](payload)
        return Result(0, json.dumps({"result": result}) + "\n", "")

    home.store.put("runtime", "context_limits", {MODEL: {"tokens": LIMIT}})
    agent = EginSession(home.store, SESSION, MODEL, "", [ping], runner=runner, local_session=True)
    return ChatEngine(home, agent, Actions(home), SESSION), calls


def run_turn(home, steps, *, user="please check", compactions=0, **bus_options):
    """Run one turn; return (events, bus). The bus is not strict unless the caller says so."""
    engine, _ = scripted_engine(home, steps)
    seen = []
    bus = ev.EventBus(SESSION, seen.append, compactions=compactions, **bus_options)
    engine.run_turn(user, bus)
    return seen, bus
