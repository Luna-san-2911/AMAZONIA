"""R38 P1.7: replay-safe continuation slices and terminal-declared covered queue routes.

Offline: the Home uses the scripted fake Remote, Egin steps use a fake runner that calls
the real loopback MCP bridge, and the CLI runs in-process with a scripted terminal.
"""
import ast
import functools
import json
import re
import sys
import urllib.request
from pathlib import Path

import pytest

from amazonia import cli, covered_routes, egin_runtime, turn_continuation, turn_queue
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EginSession
from amazonia.process import Result
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, Store

REMOTE_ROUTE = "ollama-cloud:gemma4:31b"
BYOK_ROUTE = "byok:chat-completions:https://gateway.example/v1/tenant-abc123|model-x"
SRC = Path(covered_routes.__file__).parent
REPLAY_SAFE = {"action_history", "action_schema", "skill_library", "software_context"}
# Valid arguments for each of the eight Home capabilities.
ARGUMENTS = {
    "inspect_status": {"scope": "overview"},
    "read_context": {"scope": "projects"},
    "software_context": {"scope": "inventory"},
    "skill_library": {"scope": "list"},
    "action_schema": {},
    "propose": {"action": "remember", "parameters": {"project": "sample", "text": "fixture"}},
    "action_history": {"scope": "recent"},
    "review_science": {"project": "sample", "dossier_id": "d-1", "question": "Why?"},
}


def seed(home, session, model):
    with open_interactive(home.store, session, model) as key:
        home.store.put("egin_sessions", key, {"status": "running", "inflight": False})


def paused(monkeypatch):
    monkeypatch.setattr(turn_queue, "resume", lambda home, session, **_: {
        "status": "paused", "checkpoint": turn_queue._checkpoint(home.store, session)})


def slice_runner(calls, outcomes):
    """A fake Egin step: a first turn stops running; a slice step makes `calls` over MCP."""
    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        if "message" in payload:
            result = {"status": "running", "stats": {}, "events": [],
                      "messages": [{"role": "user", "content": "original"}]}
            return Result(0, json.dumps({"result": result}), "")
        env = kwargs["env"]
        for label, (name, arguments) in calls.items():
            body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": name, "arguments": arguments}}).encode()
            request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"], data=body, headers={
                "Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]})
            with urllib.request.urlopen(request, timeout=5) as response:
                reply = json.load(response)["result"]
            text = json.loads(reply["content"][0]["text"])
            outcomes[label] = text["error"]["code"] if reply["isError"] else "ok"
        result = {"status": "done", "stats": {}, "events": [{"type": "done", "text": "ok"}],
                  "messages": payload["messages"] + [{"role": "assistant", "content": "ok"}]}
        return Result(0, json.dumps({"result": result}), "")
    return runner


# Continuation slices ---------------------------------------------------------

def test_slice_allows_every_replay_safe_home_capability_and_refuses_the_rest(home, binary):
    tools = create_tools(home, Actions(home), "replay")
    assert {fn.__name__ for fn in tools if getattr(fn, "replay_safe_read", False)} == REPLAY_SAFE
    assert set(ARGUMENTS) == {fn.__name__ for fn in tools}
    outcomes = {}
    runner = slice_runner({name: (name, args) for name, args in ARGUMENTS.items()}, outcomes)
    session = EginSession(home.store, "home", "ollama-local:fixture", "", tools,
                          runner=runner, local_session=True)
    with pytest.raises(Blocked, match="budget exhausted"):
        session.turn("original", max_steps=1)
    session.turn(None, max_steps=1, timeout=30, resume_slice=True)
    assert outcomes == {name: "ok" if name in REPLAY_SAFE else "TERMINAL_REQUIRED" for name in ARGUMENTS}
    assert home.store.items("proposals") == []


def test_queued_slice_never_contacts_a_remote(home, remote, binary, monkeypatch):
    """software_context is replay-safe, but its host inventory is a Remote RPC over SSH."""
    model, outcomes = "ollama-local:fixture", {}
    runner = slice_runner({"local": ("software_context", {"scope": "inventory"}),
                           "remote": ("software_context", {"scope": "inventory", "host": "host-1"})},
                          outcomes)
    with open_interactive(home.store, "queue", model) as key:
        first = EginSession(home.store, key, model, "", create_tools(home, Actions(home), "queue"),
                            runner=runner, local_session=True)
        with pytest.raises(Blocked, match="budget exhausted"):
            first.turn("original", max_steps=1)
    monkeypatch.setattr(turn_continuation, "EginSession", functools.partial(EginSession, runner=runner))
    assert turn_continuation.resume(home, "queue", steps=1, seconds=30)["status"] == "completed"
    assert outcomes == {"local": "ok", "remote": "TERMINAL_REQUIRED"}
    assert remote.requests == []
    view = turn_continuation.slice_view(home)
    assert Capabilities(create_tools(view, Actions(view), "queue")).specs == Capabilities(
        create_tools(home, Actions(home), "queue")).specs
    # The copy shares Home records but never the operator's SSH sessions or Remote factory.
    assert view.store is home.store and view.headquarters == home.headquarters
    assert view.ssh_sessions is not home.ssh_sessions and view.ssh_sessions.sessions == {}
    assert home.remote_factory("host-1") is remote


# Queue -----------------------------------------------------------------------

def test_enqueue_records_the_covered_caps_instead_of_a_money_figure(home, monkeypatch):
    seed(home, "queue", REMOTE_ROUTE)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    entry = covered_routes.declaration(home.store, REMOTE_ROUTE)
    row = turn_queue.operate(home, "queue", "enqueue", steps=20, seconds=300, hours=2)
    assert row["cost_limit"] == {"route": REMOTE_ROUTE, "endpoint_host": "ollama.com",
                                 "max_steps": 20, "max_hours": 2, "declaration": entry["digest"]}
    seed(home, "local", "ollama-local:test")
    assert turn_queue.operate(home, "local", "enqueue", steps=3, seconds=90, hours=1)["cost_limit"] == 0


def test_a_row_written_by_the_previous_release_still_ticks(home, monkeypatch):
    seed(home, "queue", "ollama-local:test")
    paused(monkeypatch)
    now = turn_queue.time.time()
    home.store.put("turn_queue", "queue", {
        "session": "queue", "checkpoint": turn_queue._checkpoint(home.store, "queue"), "steps_left": 3,
        "seconds_left": 90, "deadline": now + 3600, "last_clock": now, "cost_limit": 0,
        "status": "queued", "reason": "operator_enqueued"})
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "slice_paused_at_safe_boundary"


CLOUD_TAGS = ["ollama-local:gpt-oss:120b-cloud", "ollama-local:glm-4.6:cloud", "ollama-local:GLM-4.6:CLOUD"]


@pytest.mark.parametrize("model", CLOUD_TAGS)
def test_an_ollama_cloud_offload_tag_is_not_free(home, monkeypatch, model):
    seed(home, "queue", model)
    with pytest.raises(Blocked, match="Cost limit unavailable"):
        turn_queue.operate(home, "queue", "enqueue", steps=1, seconds=60, hours=1)
    covered_routes.declare(home.store, model, max_steps=5, max_hours=1)
    row = turn_queue.operate(home, "queue", "enqueue", steps=5, seconds=60, hours=1)
    assert row["cost_limit"]["endpoint_host"] == "localhost:11434"
    assert "ollama.com" in covered_routes.confirmation(model, 5, 1)


@pytest.mark.parametrize("model", ["ollama-local:gemma3:4b", "ollama-local:qwen3:latest",
                                   "ollama-local:soundcloud"])
def test_a_local_model_stays_free(model):
    assert covered_routes.free_route(model)


@pytest.mark.parametrize("declared", [False, True], ids=["undeclared", "declared"])
@pytest.mark.parametrize("model", CLOUD_TAGS)
def test_a_cloud_tag_row_queued_as_free_blocks_at_its_next_tick(home, monkeypatch, model, declared):
    """A row an earlier build enqueued with cost_limit 0 must not keep spending credits."""
    seed(home, "queue", model)
    calls = []
    monkeypatch.setattr(turn_queue, "resume", lambda *a, **k: calls.append(k))
    now = turn_queue.time.time()
    home.store.put("turn_queue", "queue", {
        "session": "queue", "checkpoint": turn_queue._checkpoint(home.store, "queue"), "steps_left": 3,
        "seconds_left": 90, "deadline": now + 3600, "last_clock": now, "cost_limit": 0,
        "status": "queued", "reason": "operator_enqueued"})
    if declared:
        covered_routes.declare(home.store, model, max_steps=5, max_hours=1)
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "route_no_longer_covered"
    assert calls == []


def test_covering_one_route_does_not_cover_another(home):
    seed(home, "queue", REMOTE_ROUTE)
    covered_routes.declare(home.store, "ollama-cloud:other:7b", max_steps=20, max_hours=2)
    with pytest.raises(Blocked, match="Cost limit unavailable"):
        turn_queue.operate(home, "queue", "enqueue", steps=1, seconds=60, hours=1)


def test_tick_after_revocation_blocks_before_any_slice(home, monkeypatch):
    seed(home, "queue", REMOTE_ROUTE)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    calls = []
    monkeypatch.setattr(turn_queue, "resume", lambda *a, **k: calls.append(k))
    turn_queue.operate(home, "queue", "enqueue", steps=10, seconds=300, hours=1)
    assert covered_routes.revoke(home.store, REMOTE_ROUTE)["revoked"] == [
        {"id": covered_routes.route_id(REMOTE_ROUTE), "model": REMOTE_ROUTE}]
    row = turn_queue.operate(home, "queue", "tick")
    assert (row["status"], row["reason"], row["steps_left"]) == ("blocked", "route_no_longer_covered", 10)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "route_no_longer_covered"
    assert calls == []


@pytest.mark.parametrize("steps,hours", [(20, 2), (50, 3), (50, 1)], ids=["same", "raised", "lowered"])
def test_a_new_declaration_blocks_rows_queued_under_the_old_one(home, monkeypatch, steps, hours):
    """Revoke then declare again, even with the same or higher caps: queued rows need re-enqueuing."""
    seed(home, "queue", REMOTE_ROUTE)
    paused(monkeypatch)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    turn_queue.operate(home, "queue", "enqueue", steps=10, seconds=300, hours=2)
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "slice_paused_at_safe_boundary"
    covered_routes.revoke(home.store, REMOTE_ROUTE)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=steps, max_hours=hours)
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "route_no_longer_covered"


def test_endpoint_change_invalidates_the_declaration(home, monkeypatch):
    seed(home, "queue", REMOTE_ROUTE)
    paused(monkeypatch)
    covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    turn_queue.operate(home, "queue", "enqueue", steps=10, seconds=300, hours=1)
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "slice_paused_at_safe_boundary"
    monkeypatch.setattr(egin_runtime, "CLOUD_URL", "https://relay.example")
    assert covered_routes.declaration(home.store, REMOTE_ROUTE) is None
    assert turn_queue.operate(home, "queue", "tick")["reason"] == "route_no_longer_covered"
    seed(home, "fresh", REMOTE_ROUTE)
    with pytest.raises(Blocked, match="Cost limit unavailable"):
        turn_queue.operate(home, "fresh", "enqueue", steps=1, seconds=60, hours=1)


def test_a_damaged_declaration_covers_nothing(home):
    seed(home, "queue", REMOTE_ROUTE)
    entry = covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=20, max_hours=2)
    record = home.store.get(covered_routes.TABLE, covered_routes.KEY)
    record["routes"][entry["selection_sha256"]]["max_steps"] = 10000
    home.store.put(covered_routes.TABLE, covered_routes.KEY, record)
    with pytest.raises(Blocked, match="Cost limit unavailable"):
        turn_queue.operate(home, "queue", "enqueue", steps=100, seconds=60, hours=1)


@pytest.mark.parametrize("steps,hours", [(0, 1), (10001, 1), (1, 0), (1, 25), (True, 1), (1, 1.5)])
def test_declaration_bounds_match_the_queue_bounds(home, steps, hours):
    with pytest.raises(ValueError):
        covered_routes.declare(home.store, REMOTE_ROUTE, max_steps=steps, max_hours=hours)
    assert home.store.get(covered_routes.TABLE, covered_routes.KEY) is None


# Terminal CLI ----------------------------------------------------------------

class Terminal:
    def __init__(self, tty):
        self.tty = tty

    def isatty(self):
        return self.tty


def run_cli(monkeypatch, capsys, state, *argv, tty=False, answer=None):
    prompts = []

    def ask(prompt=""):
        prompts.append(prompt)
        if answer is None:
            raise AssertionError("The CLI asked without a terminal")
        if isinstance(answer, BaseException):
            raise answer
        return answer

    monkeypatch.setattr(sys, "stdin", Terminal(tty))
    monkeypatch.setattr("builtins.input", ask)
    monkeypatch.setattr(sys, "argv", ["amazonia", "covered-route", *argv, "--state", str(state)])
    code = cli.main()
    out, err = capsys.readouterr()
    return code, out, err, prompts


def stored(state):
    return Store(state).get(covered_routes.TABLE, covered_routes.KEY)


def test_cli_declare_requires_a_terminal_or_yes(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, "declare", REMOTE_ROUTE,
                                      "--max-steps", "20", "--max-hours", "2")
    assert code == 1 and "interactive terminal" in err and "--yes" in err
    assert prompts == [] and stored(state) is None
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, "declare", REMOTE_ROUTE,
                                      "--max-steps", "20", "--max-hours", "2", "--yes")
    assert code == 0 and prompts == [] and "money or credits" in out
    assert len(stored(state)["routes"]) == 1


def test_cli_confirmation_names_route_caps_and_spending(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    args = ("declare", REMOTE_ROUTE, "--max-steps", "20", "--max-hours", "2")
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, *args, tty=True, answer="n")
    assert code == 1 and "Not declared" in out and stored(state) is None
    for text in (REMOTE_ROUTE, "ollama.com", "20 steps and 2 hours", "money or credits",
                 "Spending is limited only by step and hour counts, not by tokens or price.",
                 "Revoke it with: amazonia covered-route revoke " + covered_routes.route_id(REMOTE_ROUTE)):
        assert text in out
    assert prompts == ["Declare this route covered? [y/N]: "]
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, *args, tty=True, answer="y")
    assert code == 0, err
    entry = next(iter(stored(state)["routes"].values()))
    assert {k: entry[k] for k in ("declared_from", "model", "endpoint_host", "max_steps", "max_hours")} == {
        "declared_from": "terminal", "model": REMOTE_ROUTE, "endpoint_host": "ollama.com",
        "max_steps": 20, "max_hours": 2}
    assert entry["declared_at"] > 0
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "show")
    shown = json.loads(out)["routes"][0]
    assert code == 0 and shown["model"] == REMOTE_ROUTE and shown["id"] == covered_routes.route_id(REMOTE_ROUTE)
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ \(\d+s ago\)", shown["declared_at"])
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, "revoke", REMOTE_ROUTE)
    assert code == 0 and json.loads(out)["revoked"][0]["model"] == REMOTE_ROUTE and prompts == []
    assert stored(state)["routes"] == {}


def test_cli_says_one_hour_and_one_step(tmp_path, monkeypatch, capsys):
    code, out, err, _ = run_cli(monkeypatch, capsys, tmp_path / "state", "declare", REMOTE_ROUTE,
                                "--max-steps", "1", "--max-hours", "1", "--yes")
    assert code == 0 and "at most 1 step and 1 hour for" in out and "1 hours" not in out


def test_cli_revokes_a_byok_route_by_the_id_show_prints(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    run_cli(monkeypatch, capsys, state, "declare", BYOK_ROUTE, "--max-steps", "5", "--max-hours", "1", "--yes")
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "show")
    (shown,) = json.loads(out)["routes"]
    assert shown["id"] == covered_routes.route_id(BYOK_ROUTE)
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "revoke", shown["model"])
    assert code == 1 and json.loads(out)["revoked"] == []
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "revoke", shown["id"])
    assert code == 0 and json.loads(out)["revoked"] == [{"id": shown["id"], "model": shown["model"]}]
    assert stored(state)["routes"] == {}
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "revoke", shown["id"])
    assert code == 1 and json.loads(out)["revoked"] == []


def test_cli_revoke_all_and_argument_rules(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    for model in (REMOTE_ROUTE, BYOK_ROUTE):
        run_cli(monkeypatch, capsys, state, "declare", model, "--max-steps", "5", "--max-hours", "1", "--yes")
    for argv in (("revoke",), ("revoke", REMOTE_ROUTE, "--all"), ("revoke", REMOTE_ROUTE, "--yes")):
        assert run_cli(monkeypatch, capsys, state, *argv)[0] == 1
    assert len(stored(state)["routes"]) == 2
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "revoke", "--all")
    assert code == 0 and len(json.loads(out)["revoked"]) == 2 and stored(state)["routes"] == {}
    assert run_cli(monkeypatch, capsys, state, "revoke", "--all")[0] == 1


def test_cli_an_empty_terminal_stream_never_confirms(tmp_path, monkeypatch, capsys):
    """Windows reports NUL as a terminal; reading it ends the stream without a yes."""
    state = tmp_path / "state"
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, "declare", REMOTE_ROUTE, "--max-steps",
                                      "20", "--max-hours", "2", tty=True, answer=EOFError())
    assert code == 1 and "Not declared" in out and len(prompts) == 1 and stored(state) is None


@pytest.mark.parametrize("steps,hours", [("0", "2"), ("10001", "2"), ("20", "0"), ("20", "25")])
def test_cli_refuses_caps_out_of_bounds_before_asking(tmp_path, monkeypatch, capsys, steps, hours):
    state = tmp_path / "state"
    code, out, err, prompts = run_cli(monkeypatch, capsys, state, "declare", REMOTE_ROUTE, "--max-steps",
                                      steps, "--max-hours", hours, tty=True, answer="y")
    assert code == 1 and "1-10000 steps and 1-24 hours" in err
    assert prompts == [] and stored(state) is None


def test_cli_and_record_show_the_endpoint_host_only(tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    code, out, err, _ = run_cli(monkeypatch, capsys, state, "declare", BYOK_ROUTE,
                                "--max-steps", "5", "--max-hours", "1", "--yes")
    assert code == 0, err
    code, shown, err, _ = run_cli(monkeypatch, capsys, state, "show")
    record = json.dumps(stored(state))
    for text in (out, shown, record):
        assert "gateway.example" in text
        assert "tenant-abc123" not in text and "https://" not in text and "/v1" not in text
    entry = covered_routes.declaration(Store(state), BYOK_ROUTE)
    assert entry["model"] == "byok:chat-completions:gateway.example|model-x"


# The model surface -----------------------------------------------------------

def imports(module):
    """Every amazonia module `module` imports, including deferred function-level imports."""
    found = set()
    for node in ast.walk(ast.parse((SRC / (module + ".py")).read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            found.update([node.module.split(".")[0]] if node.module else [a.name for a in node.names])
    return {name for name in found if (SRC / (name + ".py")).is_file()}


def test_capability_code_paths_cannot_reach_the_declaration_store():
    roots = ["core_tools", "actions", "action_dispatch", "egin_bridge", "egin_runtime", "home"]
    closure, pending = set(), list(roots)
    while pending:
        module = pending.pop()
        if module not in closure:
            closure.add(module)
            pending.extend(imports(module))
    # The terminal CLI, the queue and the declaration module are outside every capability path.
    assert not closure & {"covered_routes", "turn_queue", "cli", "turn_continuation"}
    for module in sorted(closure):
        tree = ast.parse((SRC / (module + ".py")).read_text(encoding="utf-8-sig"))
        literals = {node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        assert covered_routes.TABLE not in literals, module
        constants = {target.id for node in tree.body if isinstance(node, ast.Assign)
                     and isinstance(node.value, ast.Constant) for target in node.targets
                     if isinstance(target, ast.Name)}
        for node in ast.walk(tree):
            # Every store write in a capability path names a fixed table, never a computed one.
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "put" and node.args):
                table = node.args[0]
                assert (isinstance(table, ast.Constant)
                        or (isinstance(table, ast.Name) and table.id in constants)), (module, node.lineno)
    # The terminal command name appears only where the terminal parses and documents it.
    for path in SRC.rglob("*.py"):
        if path.name not in {"cli.py", "covered_routes.py"}:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            assert not [node for node in ast.walk(tree)
                        if isinstance(node, ast.Constant) and node.value == "covered-route"], path
    # Only the module's own terminal command calls its writers.
    writers = {"declare", "revoke", "_save"}
    for path in SRC.rglob("*.py"):
        if path.stem == "covered_routes":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("covered_routes"):
                assert not {a.name for a in node.names} & writers, path
            if isinstance(node, ast.Attribute) and node.attr in writers:
                assert not (isinstance(node.value, ast.Name) and node.value.id == "covered_routes"), path
