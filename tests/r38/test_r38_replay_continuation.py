"""R38 Stage A: continuation slices, the turn queue (P1.7) and binding faults.

Egin steps use a fake runner with a placeholder binary; the runner calls the real
loopback MCP bridge with the per-turn token, as the native process would.
"""
import json
import time
import urllib.request

import pytest

from amazonia import turn_queue
from amazonia.action_dispatch import ACTIONS
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, replay_safe_read
from amazonia.egin_runtime import EginSession
from amazonia.process import Result
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, Store


def slice_session(store, functions, runner):
    return EginSession(store, "home", "ollama-local:fixture", "", functions,
                       runner=runner, local_session=True)


def running(payload):
    return Result(0, json.dumps({"result": {"status": "running", "stats": {}, "events": [],
                                            "messages": [{"role": "user", "content": "original"}]}}), "")


def resume_slice_calling(tmp_path, functions, names):
    """Save a running turn, then run one continuation slice whose step calls `names`."""
    outcomes = {}

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        if "message" in payload:
            return running(payload)
        env = kwargs["env"]
        for name in names:
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": {}}}).encode()
            request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"], data=body, headers={
                "Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]})
            with urllib.request.urlopen(request, timeout=5) as response:
                outcomes[name] = json.load(response)["result"]["isError"]
        result = {"status": "done", "stats": {}, "events": [{"type": "done", "text": "ok"}],
                  "messages": payload["messages"] + [{"role": "assistant", "content": "ok"}]}
        return Result(0, json.dumps({"result": result}), "")

    session = slice_session(Store(tmp_path / "state"), functions, runner)
    with pytest.raises(Blocked, match="budget exhausted"):
        session.turn("original", max_steps=1)
    session.turn(None, max_steps=1, timeout=30, resume_slice=True)
    return outcomes


@replay_safe_read
def software_context() -> dict:
    """Replay-safe read outside the original slice allowlist."""
    return {"managed": []}


def test_continuation_slice_refuses_unsafe_tools(tmp_path, binary):
    proposed = []

    def propose() -> str:
        """Not replay-safe."""
        proposed.append(1)
        return "pending"

    outcomes = resume_slice_calling(tmp_path, [software_context, propose], ["propose"])
    assert outcomes == {"propose": True} and proposed == []


@pytest.mark.xfail(strict=True, reason="R38 P1.7: continuation slices may call every replay-safe read")
def test_continuation_slice_allows_every_replay_safe_read(tmp_path, binary):
    outcomes = resume_slice_calling(tmp_path, [software_context], ["software_context"])
    assert outcomes == {"software_context": False}


def declare_covered(home, model, *, steps, hours):
    """The terminal-only declaration this corpus assumes P1.7 adds; adapt here if the API differs."""
    home.store.put("runtime", "covered_routes", {"routes": {model: {
        "declared_from": "terminal", "max_steps": steps, "max_hours": hours}}})


def seed(home, session, model):
    with open_interactive(home.store, session, model) as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})


REMOTE_ROUTE = "ollama-cloud:gemma4:31b"


@pytest.mark.xfail(strict=True, reason="R38 P1.7: the queue accepts an operator-declared covered route")
def test_queue_accepts_a_declared_route_and_rechecks_it_each_tick(home, monkeypatch):
    seed(home, "queue", REMOTE_ROUTE)
    declare_covered(home, REMOTE_ROUTE, steps=20, hours=2)
    monkeypatch.setattr(turn_queue, "resume", lambda home, session, **_: {
        "status": "paused", "checkpoint": turn_queue._checkpoint(home.store, session)})
    assert turn_queue.operate(home, "queue", "enqueue", steps=10, seconds=300, hours=1)["status"] == "queued"
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "slice_paused_at_safe_boundary"
    home.store.put("runtime", "covered_routes", {"routes": {}})
    assert turn_queue.operate(home, "queue", "tick")["status"] == "blocked"


@pytest.mark.parametrize("steps,hours", [(50, 1), (10, 5)], ids=["over-step-cap", "over-hour-cap"])
def test_queue_refuses_limits_beyond_the_declared_caps(home, steps, hours):
    # Holds today only because no route can be declared; it becomes meaningful once P1.7 lands.
    seed(home, "over", REMOTE_ROUTE)
    declare_covered(home, REMOTE_ROUTE, steps=20, hours=2)
    with pytest.raises((Blocked, ValueError)):
        turn_queue.operate(home, "over", "enqueue", steps=steps, seconds=300, hours=hours)
    assert home.store.get("turn_queue", "over") is None


def test_queue_refuses_an_undeclared_remote_route(home):
    seed(home, "queue", REMOTE_ROUTE)
    with pytest.raises(Blocked, match="Cost limit unavailable"):
        turn_queue.operate(home, "queue", "enqueue", steps=10, seconds=300, hours=1)
    assert home.store.get("turn_queue", "queue") is None


def test_model_surface_cannot_declare_a_covered_route(home):
    words = ("cover", "queue", "route", "continu")
    assert not [action for action in ACTIONS if any(word in action for word in words)]
    tools = create_tools(home, Actions(home), "replay")
    schema = json.dumps(Capabilities(tools).specs).lower()
    assert not [word for word in ("cover", "queue") if word in schema]
    propose = next(fn for fn in tools if fn.__name__ == "propose")
    for action in ("declare_covered_route", "enqueue_turn"):
        with pytest.raises(ValueError):
            propose(action, {"model": REMOTE_ROUTE, "steps": 10, "hours": 1})
    assert home.store.get("runtime", "covered_routes") is None


def test_binding_change_on_an_inflight_checkpoint_blocks_without_replay(tmp_path, binary):
    store, calls = Store(tmp_path / "state"), []
    saved = {"binding": "0" * 64, "id": "fixture", "status": "running", "inflight": True,
             "local_inflight_step": "a" * 32, "remaining": 3, "expires": time.time() + 600,
             "messages": [{"role": "user", "content": "original"}], "events": [], "stats": {}}
    store.put("egin_sessions", "home", saved)

    def ping() -> str:
        """Return a constant."""
        return "pong"

    with pytest.raises(Blocked, match="binding changed"):
        slice_session(store, [ping], lambda *a, **k: calls.append(k) or running({})).turn(None, max_steps=1)
    assert calls == [] and store.get("egin_sessions", "home") == saved
    assert store.get("egin_effect_intents", "home") is None
