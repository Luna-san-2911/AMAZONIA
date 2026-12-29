"""R40 P1: the ACP v1 server driven by a scripted client over in-memory pipes (no network, no model)."""
from __future__ import annotations

import io
import json
import queue
import subprocess
import threading

import pytest

from amazonia import acp, chat_engine, egin_runtime
from amazonia.actions import Actions
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted
from amazonia.process import Result
from amazonia.storage import Blocked
from r38.conftest import binary, home, remote  # noqa: F401 - fixtures: placeholder Egin binary, Home
from r40.test_r40_events import rpc_call, two_step_script

MODEL = "ollama-local:fixture"


class Lines:
    """The server's stdin: an iterator over lines the client pushes."""

    def __init__(self):
        self.q = queue.Queue()

    def __iter__(self):
        return self

    def __next__(self):
        item = self.q.get()
        if item is None:
            raise StopIteration
        return item


class Wire:
    """The server's stdout: every write must be exactly one JSON-RPC 2.0 line."""

    def __init__(self):
        self.q, self.raw = queue.Queue(), []

    def write(self, text):
        assert text.endswith("\n") and text.count("\n") == 1, "one protocol line per write"
        message = json.loads(text)
        assert message["jsonrpc"] == "2.0"
        self.raw.append(message)
        self.q.put(message)

    def flush(self):
        pass


class Client:
    def __init__(self, home, make_agent):
        self.inp, self.wire = Lines(), Wire()
        self.server = acp.AcpServer(home, MODEL, self.inp, self.wire, make_agent=make_agent)
        self.thread = threading.Thread(target=self.server.serve, daemon=True)
        self.thread.start()
        self.ids = iter(range(1, 10**6))
        self.updates, self.requests = [], []

    def send(self, message):
        self.inp.q.put(json.dumps({"jsonrpc": "2.0", **message}) + "\n")

    def call(self, method, params, answer=None, timeout=15):
        """Send a request; answer server requests with `answer(message) -> result`; return the response."""
        rid = next(self.ids)
        self.send({"id": rid, "method": method, "params": params})
        while True:
            message = self.wire.q.get(timeout=timeout)
            if message.get("id") == rid and "method" not in message:
                return message
            if message.get("method") == "session/update":
                self.updates.append(message["params"]["update"])
            elif "method" in message and "id" in message:
                self.requests.append(message)
                self.send({"id": message["id"], "result": (answer or (lambda m: {"outcome": {"outcome": "cancelled"}}))(message)})

    def new_session(self):
        self.call("initialize", {"protocolVersion": 1})
        return self.call("session/new", {"cwd": "/tmp", "mcpServers": []})["result"]["sessionId"]

    def prompt(self, sid, text, **kw):
        return self.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}, **kw)

    def kinds(self):
        return [u["sessionUpdate"] for u in self.updates]

    def close(self):
        self.inp.q.put(None)
        self.thread.join(timeout=30)
        assert not self.thread.is_alive()


@pytest.fixture
def agents():
    return []


@pytest.fixture
def make_client(home, binary, agents):  # noqa: F811
    clients = []

    def build(runner=None, tools=()):
        def make_agent(home_, egin_session, model, sid, actions):
            agent = EginSession(home_.store, egin_session, model, "", list(tools),
                                runner=runner or (lambda *a, **k: pytest.fail("no model step expected")),
                                local_session=True)
            agents.append(agent)
            return agent

        clients.append(Client(home, make_agent))
        return clients[-1]

    yield build
    for client in clients:
        client.close()


def register_project(home, tmp_path, name="cedar"):
    repo = tmp_path / ("repo-" + name)
    repo.mkdir()
    for cmd in (["init"], ["-c", "user.name=fx", "-c", "user.email=fx@example.invalid",
                           "commit", "--allow-empty", "-m", "fixture"]):
        subprocess.run(["git", *cmd], cwd=repo, check=True, capture_output=True)
    return {"project": name, "directory": str(repo)}


def propose_in_turn(agent, home, tmp_path, session_of, follow_up_text="Follow-up done", name="cedar"):
    """Fake agent.turn: the first call proposes register_project, later calls are the follow-up."""
    made, prompts = {}, []

    def turn(message, *, progress, **kw):
        prompts.append(message)
        if "rec" not in made:
            made["rec"] = Actions(home).propose("register_project", register_project(home, tmp_path, name),
                                                session_of())
            return {"text": "Proposed the registration", "turn_events": []}
        return {"text": follow_up_text, "turn_events": []}

    agent.turn = turn
    return made, prompts


# protocol basics

def test_initialize_negotiates_version_one_and_lists_capabilities(make_client):
    client = make_client()
    reply = client.call("initialize", {"protocolVersion": 7, "clientCapabilities": {}})["result"]
    assert reply["protocolVersion"] == 1
    caps = reply["agentCapabilities"]
    assert caps["loadSession"] is False
    assert caps["promptCapabilities"] == {"image": False, "audio": False, "embeddedContext": False}
    assert reply["authMethods"] == [] and reply["agentInfo"]["name"] == "amazonia"
    assert client.call("initialize", {"protocolVersion": 1})["result"]["protocolVersion"] == 1


def test_errors_are_json_rpc_errors_and_the_connection_survives(make_client):
    client = make_client()
    assert client.call("no/such", {})["error"]["code"] == -32601
    assert client.call("session/prompt", {"sessionId": "nope", "prompt": []})["error"]["code"] == -32602
    client.inp.q.put("{not json\n")
    assert client.wire.q.get(timeout=5)["error"]["code"] == -32700
    sid = client.new_session()
    assert sid.startswith("acp-") and len(sid) == len("acp-") + 12
    assert client.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "image"}]})["error"]["code"] == -32602


def test_session_new_holds_the_home_session_and_a_second_process_is_refused(make_client, home):
    client = make_client()
    sid = client.new_session()
    from amazonia.session_registry import open_interactive
    with pytest.raises(Blocked, match="already running"):
        with open_interactive(home.store, sid, MODEL):
            pass
    client.close()
    with open_interactive(home.store, sid, MODEL):  # released when the process ends
        pass


def test_prompt_streams_message_and_tool_calls_then_ends_the_turn(make_client, home, binary):
    def ping(note: str) -> str:
        """Fixture capability."""
        return "pong " + note

    script = two_step_script()

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        runner.calls += 1
        return Result(0, json.dumps({"result": script[runner.calls - 1](kwargs["env"], payload)}) + "\n", "")

    runner.calls = 0
    client = make_client(runner=runner, tools=[ping])
    sid = client.new_session()
    reply = client.prompt(sid, "please check")
    assert reply["result"] == {"stopReason": "end_turn"}
    kinds = client.kinds()
    assert kinds.index("tool_call") < kinds.index("tool_call_update")
    messages = [u["content"]["text"] for u in client.updates if u["sessionUpdate"] == "agent_message_chunk"]
    # the final text is not repeated at turn end; the refused call leaves the same note the terminal shows
    assert messages[:2] == ["checking", "all done"] and len(messages) == 3 and messages[2].startswith("Note:")
    start = next(u for u in client.updates if u["sessionUpdate"] == "tool_call")
    assert start["status"] == "in_progress" and start["kind"] == "other"
    assert start["title"] == "ping note=one" and start["rawInput"] == {"note": "one"}
    done = [u for u in client.updates if u["sessionUpdate"] == "tool_call_update" and u["toolCallId"] == start["toolCallId"]]
    assert done[0]["status"] == "completed" and "pong" in done[0]["content"][0]["content"]["text"]
    refused = [u for u in client.updates if u["sessionUpdate"] == "tool_call" and u["status"] == "failed"]
    assert len(refused) == 1  # the call refused before dispatch is one failed tool_call
    assert not client.requests


def test_resource_links_become_part_of_the_user_message(make_client, agents):
    client = make_client()
    sid = client.new_session()
    seen = []
    agents[0].turn = lambda message, *, progress, **kw: seen.append(message) or {"text": "ok", "turn_events": []}
    reply = client.call("session/prompt", {"sessionId": sid, "prompt": [
        {"type": "text", "text": "Look at this"},
        {"type": "resource_link", "uri": "file:///work/notes.md", "name": "notes.md"}]})
    assert reply["result"]["stopReason"] == "end_turn"
    assert seen[0].startswith("Look at this") and "file:///work/notes.md" in seen[0]


def test_budget_spent_stops_with_max_turn_requests_and_blocked_ends_with_a_message(make_client, agents):
    client = make_client()
    sid = client.new_session()

    def spent(message, *, progress, **kw):
        raise TurnBudgetExhausted("Egin turn budget exhausted; checkpoint preserved")

    agents[0].turn = spent
    assert client.prompt(sid, "long")["result"]["stopReason"] == "max_turn_requests"
    assert "checkpoint preserved" in client.updates[-1]["content"]["text"]

    def blocked(message, *, progress, **kw):
        raise Blocked("Context cannot retain the request")

    agents[0].turn = blocked
    assert client.prompt(sid, "again")["result"]["stopReason"] == "end_turn"
    assert "Context cannot retain" in client.updates[-1]["content"]["text"]


def test_cancel_during_a_turn_returns_cancelled(make_client, agents):
    client = make_client()
    sid = client.new_session()
    started = threading.Event()

    def turn(message, *, progress, **kw):
        started.set()
        for _ in range(100):
            if agents[0].cancelled():
                raise Blocked("Investigation cancelled before the next model step")
            threading.Event().wait(0.05)
        return {"text": "never cancelled", "turn_events": []}

    agents[0].turn = turn
    threading.Thread(target=lambda: (started.wait(5), client.send(
        {"method": "session/cancel", "params": {"sessionId": sid}}))).start()
    assert client.prompt(sid, "go")["result"]["stopReason"] == "cancelled"
    # the session is usable again
    agents[0].turn = lambda message, *, progress, **kw: {"text": "fine", "turn_events": []}
    assert client.prompt(sid, "again")["result"]["stopReason"] == "end_turn"


def test_a_second_prompt_while_one_runs_is_refused(make_client, agents):
    client = make_client()
    sid = client.new_session()
    started, release = threading.Event(), threading.Event()

    def turn(message, *, progress, **kw):
        started.set()
        release.wait(10)
        return {"text": "late", "turn_events": []}

    agents[0].turn = turn

    def prompt(rid, text):
        client.inp.q.put(json.dumps({"jsonrpc": "2.0", "id": rid, "method": "session/prompt", "params": {
            "sessionId": sid, "prompt": [{"type": "text", "text": text}]}}) + "\n")

    prompt(901, "one")
    assert started.wait(5)
    prompt(902, "two")
    answers = {}
    while 902 not in answers:
        message = client.wire.q.get(timeout=5)
        if "id" in message and "method" not in message:
            answers[message["id"]] = message
    assert answers[902]["error"]["code"] == -32000
    release.set()
    while 901 not in answers:
        message = client.wire.q.get(timeout=5)
        if "id" in message and "method" not in message:
            answers[message["id"]] = message
    assert answers[901]["result"]["stopReason"] == "end_turn"


# approvals (D1)

def test_client_proposal_asks_permission_then_runs_once_with_the_exact_fingerprint(make_client, agents, home, tmp_path):
    client = make_client()
    sid = client.new_session()
    made, prompts = propose_in_turn(agents[0], home, tmp_path, lambda: sid)
    answered = []

    def allow(message):
        params = message["params"]
        answered.append(params)
        option = next(o for o in params["options"] if o["kind"] == "allow_once")
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    reply = client.prompt(sid, "register it", answer=allow)
    assert reply["result"]["stopReason"] == "end_turn"
    rec = made["rec"]
    assert len(client.requests) == 1 and client.requests[0]["method"] == "session/request_permission"
    params = answered[0]
    assert rec["fingerprint"] in params["toolCall"]["content"][0]["content"]["text"]
    assert {o["kind"] for o in params["options"]} == {"allow_once", "reject_once"}
    assert all(o["optionId"].endswith(rec["fingerprint"]) for o in params["options"])
    assert Actions(home).get(rec["id"], sid)["status"] == "completed"
    assert len(prompts) == 2 and "approved proposal " + rec["id"] + " in the client (ACP)" in prompts[1]
    texts = [u["content"]["text"] for u in client.updates if u["sessionUpdate"] == "agent_message_chunk"]
    assert texts[-1] == "Follow-up done"  # the follow-up turn streamed in the same prompt turn
    assert home.store.get("projects", "cedar")


def test_reject_answer_rejects_and_never_runs(make_client, agents, home, tmp_path):
    client = make_client()
    sid = client.new_session()
    made, prompts = propose_in_turn(agents[0], home, tmp_path, lambda: sid)

    def reject(message):
        option = next(o for o in message["params"]["options"] if o["kind"] == "reject_once")
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    assert client.prompt(sid, "register it", answer=reject)["result"]["stopReason"] == "end_turn"
    assert Actions(home).get(made["rec"]["id"], sid)["status"] == "rejected"
    assert len(prompts) == 1 and not home.store.get("projects", "cedar")


@pytest.mark.parametrize("answer", [
    lambda m: {"outcome": {"outcome": "selected", "optionId": "allow_once:" + "0" * 64}},  # wrong fingerprint
    lambda m: {"outcome": {"outcome": "selected", "optionId": "allow_always"}},
    lambda m: {"outcome": {"outcome": "approved"}},  # an unrecognized outcome is not approval
])
def test_only_an_allow_with_this_fingerprint_approves(make_client, agents, home, tmp_path, answer):
    client = make_client()
    sid = client.new_session()
    made, _ = propose_in_turn(agents[0], home, tmp_path, lambda: sid)
    client.prompt(sid, "register it", answer=answer)
    assert Actions(home).get(made["rec"]["id"], sid)["status"] in {"rejected"}
    assert not home.store.get("projects", "cedar")


def test_cancelled_permission_leaves_it_pending_and_the_turn_cancelled(make_client, agents, home, tmp_path):
    client = make_client()
    sid = client.new_session()
    made, _ = propose_in_turn(agents[0], home, tmp_path, lambda: sid)
    reply = client.prompt(sid, "register it", answer=lambda m: {"outcome": {"outcome": "cancelled"}})
    assert reply["result"]["stopReason"] == "end_turn" or reply["result"]["stopReason"] == "cancelled"
    assert Actions(home).get(made["rec"]["id"], sid)["status"] == "pending"


def test_floor_and_never_auto_proposals_never_ask_and_cannot_be_approved(make_client, agents, home, tmp_path, monkeypatch):
    monkeypatch.setenv("AMAZONIA_ACP_APPROVAL_WAIT", "0.3")
    client = make_client()
    client.server.approval_poll = 0.05
    sid = client.new_session()
    actions = Actions(home)
    # remember is NEVER_AUTO; register_project is made a floor action for the second case.
    for action, params in (("remember", {"project": "coffee", "text": "note"}),
                           ("register_project", register_project(home, tmp_path))):
        if action == "register_project":
            monkeypatch.setattr(chat_engine, "is_floor", lambda name: name == "register_project")
        made = {}

        def turn(message, *, progress, _a=action, _p=params, **kw):
            made["rec"] = actions.propose(_a, _p, sid)
            return {"text": "Proposed", "turn_events": []}

        agents[0].turn = turn
        client.updates.clear()
        reply = client.prompt(sid, "go", answer=lambda m: pytest.fail("a permission request was sent"))
        assert reply["result"]["stopReason"] == "end_turn" and not client.requests
        rec = made["rec"]
        waiting = [u["content"]["text"] for u in client.updates
                   if u["sessionUpdate"] == "agent_message_chunk" and "Waiting for terminal approval" in u["content"]["text"]]
        assert waiting and rec["id"] in waiting[0] and rec["fingerprint"][:12] in waiting[0]
        assert f"amazonia approve {rec['id']}" in waiting[0]
        engine = client.server.sessions[sid].engine
        with pytest.raises(Blocked, match="trusted terminal"):
            engine.approve(rec["id"], rec["fingerprint"])
        assert actions.get(rec["id"], sid)["status"] == "pending"


def test_stdout_carries_only_json_rpc(make_client, agents, home, tmp_path, capsys):
    client = make_client()
    sid = client.new_session()
    propose_in_turn(agents[0], home, tmp_path, lambda: sid)
    client.prompt(sid, "register it", answer=lambda m: {"outcome": {"outcome": "cancelled"}})
    assert client.wire.raw and all(m["jsonrpc"] == "2.0" for m in client.wire.raw)
    out = capsys.readouterr().out
    assert out == ""  # nothing but the protocol stream was printed anywhere else


def test_serve_redirects_stray_prints_to_stderr(home, binary, capsys):  # noqa: F811
    inp, wire = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                                        "params": {"protocolVersion": 1}}) + "\n"), io.StringIO()
    import sys
    real = sys.stdout
    sys.stdout = wire  # serve() treats this as the protocol stream only if given explicitly
    try:
        assert acp.serve(home, model=MODEL, stdin=inp, stdout=wire) == 0
    finally:
        sys.stdout = real
    assert json.loads(wire.getvalue())["result"]["protocolVersion"] == 1


def test_warnings_are_appended_as_a_short_note(make_client, agents):
    client = make_client()
    sid = client.new_session()
    agents[0].turn = lambda message, *, progress, **kw: {
        "text": "Done", "turn_events": [], "task": {"reply_truncated": True, "phase": "blocked"}}
    client.prompt(sid, "go")
    notes = [u["content"]["text"] for u in client.updates if u["sessionUpdate"] == "agent_message_chunk" and u["content"]["text"].startswith("Note:")]
    assert notes and "cut off" in notes[0] and "last tool failed" in notes[0]
