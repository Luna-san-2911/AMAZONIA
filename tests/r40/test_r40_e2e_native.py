"""End to end: the real CLI processes, the pinned Egin binary and the loopback provider.

Skipped unless AMAZONIA_EGIN_TEST_STATE names the installed Egin state directory. The model is the
scripted loopback provider of tests/conftest.py, so no model or network call leaves the machine.
`amazonia run` and `amazonia acp` run as subprocesses (tests/r40/e2e/harness.py); the context
scenario runs the same Egin steps in this process because it needs a tool with a large result.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess

import pytest

from amazonia import events
from amazonia import egin_runtime as runtime
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.continuation_view import slice_usage
from amazonia.egin_bridge import Capabilities
from amazonia.events import EventBus, Observer
from amazonia.session_registry import open_interactive
from amazonia.storage import Store
from r38.conftest import call as rpc, home, remote  # noqa: F401 - Home fixtures and the RPC caller
from r38.native_state import verified_native_binary
from r40.e2e.harness import MODEL, AcpProcess, Native, call


@pytest.fixture
def native(tmp_path, mock_provider, monkeypatch):
    binary, sha = verified_native_binary(monkeypatch)
    return Native(tmp_path, mock_provider, binary, sha)


def kinds(evs):
    return [e["type"] for e in evs]


# -- a. amazonia run --events jsonl ------------------------------------------------------------

def test_run_streams_ordered_valid_events_and_exits_zero(native):
    native.mock.replies.extend([call("inspect_status", scope="overview"), "The overview is fine."])
    code, evs, err = native.turn("e2e-run", "How is it going?")
    assert code == 0 and err == ""
    for event in evs:
        events.validate(event)
    seqs = [e["seq"] for e in evs]
    assert seqs == sorted(seqs) and len(set(seqs)) == len(seqs) and {e["session"] for e in evs} == {"e2e-run"}
    order = kinds(evs)
    assert order[0] == "turn_started" and order[-1] == "turn_finished"
    # model_waiting -> tool_started -> tool_finished -> assistant_text -> turn_finished
    at = [order.index(k) for k in ("model_waiting", "tool_started", "tool_finished", "assistant_text", "turn_finished")]
    assert at == sorted(at) and len(set(at)) == 5
    started = next(e for e in evs if e["type"] == "tool_started")
    finished = next(e for e in evs if e["type"] == "tool_finished")
    assert started["name"].endswith("inspect_status") and started["arguments"] == {"scope": "overview"}
    assert finished["ok"] is True and finished["excerpt"]
    assert evs[-1]["text"] == "The overview is fine." and evs[-1]["stop"] == "end_turn"
    assert len(native.mock.requests) == 2


def test_run_refuses_an_unknown_tool_without_dispatching_it(native):
    native.mock.replies.extend([call("no_such_tool", x=1), "recovered"])
    code, evs, err = native.turn("e2e-bad", "go")
    assert code == 0
    assert "tool_started" not in kinds(evs)  # Egin refuses the name itself: no Home capability ran
    answer = [m["content"] for m in native.mock.requests[-1]["messages"] if m.get("role") == "tool"]
    assert len(answer) == 1 and "not authorized" in answer[0]
    assert evs[-1]["text"] == "recovered"


# -- b. a spent step budget continues across slices --------------------------------------------

STEPS = 34  # one slice is 30 model steps; the 31st needs a continuation


@pytest.mark.parametrize("with_note", [False, pytest.param(
    True, marks=pytest.mark.skipif(os.name == "nt", reason="Scoped note storage requires the Linux backend"))])
def test_run_continue_goes_across_slices_and_the_ledger_shows_them(native, with_note):
    if with_note:
        from amazonia.home import Home
        from amazonia.notes import apply
        home = Home(native.state, Path(native.env["HOME"]) / "AMAZONIA_Vault")
        apply(home.vault, {"project": "", "name": "continued", "type": "preference",
                           "description": "Continuation receipt", "text": "Keep chart labels readable."})
    native.mock.replies.extend([call("inspect_status", scope="overview")] * STEPS + ["Finished after the budget."])
    code, evs, err = native.turn("e2e-slices", "Keep checking", "--continue", "3", "--hours", "1")
    assert code == 0, err
    for event in evs:
        events.validate(event)
    assert [e["reason"] for e in evs if e["type"] == "slice_ended"][-1] == "done"
    # The first slice reports its budget stop in either `reason` or `stop`; the final reply
    # proves the next slice continued the same request and completed it.
    assert any(e.get("reason") == "budget" or e.get("stop") == "budget" for e in evs)
    assert evs[-1]["type"] == "turn_finished" and evs[-1]["text"] == "Finished after the budget."
    assert evs[-1]["stop"] == "end_turn"
    assert kinds(evs).count("tool_finished") == STEPS
    assert slice_usage(native.store, "e2e-slices") == 1
    if with_note:
        assert native.store.get("learning_sessions", "e2e-slices")["project"] == ""
    # inspect_status overview, called by the model in a next turn, reports the slices in its ledger.
    native.mock.replies.extend([call("inspect_status", scope="overview"), "Seen."])
    code, evs, err = native.turn("e2e-slices", "What is the state?")
    assert code == 0, err
    results = [m["content"] for m in native.mock.requests[-1]["messages"] if m.get("role") == "tool"]
    overview = json.loads(results[-1])
    assert overview["ledger"]["slices"] == 1
    assert overview["continuation"] is None or overview["continuation"]["allowed"] is True


@pytest.mark.skipif(os.name == "nt", reason="Scoped note storage requires the Linux backend")
def test_unfinished_native_turn_does_not_acknowledge_note_index(native):
    from amazonia.home import Home
    from amazonia.notes import apply
    home = Home(native.state, Path(native.env["HOME"]) / "AMAZONIA_Vault")
    apply(home.vault, {"project": "", "name": "unfinished", "type": "preference",
                       "description": "Pending continuation", "text": "Keep the axis labels."})
    native.mock.replies.extend([call("inspect_status", scope="overview")] * 31)
    code, _events, _err = native.turn("e2e-unfinished", "Keep checking")
    assert code == 3
    assert native.store.get("learning_sessions", "e2e-unfinished") is None
    native.mock.replies.clear()
    native.mock.replies.append("Finished after reopening.")
    code, out, err = native.run("chat", "--state", str(native.state), "--session", "e2e-unfinished",
                                "--model", MODEL, stdin="/resume-turn\nexit\n")
    assert code == 0 and "Finished after reopening." in out, (out, err)
    assert native.store.get("learning_sessions", "e2e-unfinished")["project"] == ""


def test_a_spent_budget_without_limits_exits_three_and_keeps_the_checkpoint(native):
    native.mock.replies.extend([call("inspect_status", scope="overview")] * 31)
    code, evs, err = native.turn("e2e-spent", "Keep checking")
    assert code == 3 and "checkpoint preserved" in err
    assert evs[-1]["type"] == "turn_finished" and evs[-1]["stop"] == "budget"
    assert [s["status"] for s in native.store.items("egin_sessions")] == ["running"]


def test_autonomy_continue_sets_the_default_limits_the_run_then_uses(native):
    code, out, err = native.run("autonomy", "continue", "--state", str(native.state), "--slices", "2",
                                "--hours", "1", "--all-sessions")
    assert code == 0, err
    native.mock.replies.extend([call("inspect_status", scope="overview")] * STEPS + ["Done with defaults."])
    code, evs, err = native.turn("e2e-default", "Keep checking")
    assert code == 0, err
    assert evs[-1]["text"] == "Done with defaults." and slice_usage(native.store, "e2e-default") == 1
    native.mock.replies.extend([call("inspect_status", scope="overview"), "Seen."])
    code, _, err = native.turn("e2e-default", "What is the state?")
    assert code == 0, err
    results = [m["content"] for m in native.mock.requests[-1]["messages"] if m.get("role") == "tool"]
    continuation = json.loads(results[-1])["continuation"]
    assert continuation["allowed"] is True and continuation["reason"] == "free local route"
    assert continuation["slices_used"] == 1


# -- c. amazonia acp ---------------------------------------------------------------------------

@pytest.fixture
def acp(native):
    process = AcpProcess(native)
    yield process
    process.close()


def texts(updates):
    return [u["content"]["text"] for u in updates if u["sessionUpdate"] == "agent_message_chunk"]


def test_acp_prompt_streams_message_and_tool_calls_then_ends_the_turn(native, acp):
    native.mock.replies.extend([call("inspect_status", scope="overview"), "ACP says all is well."])
    sid = acp.session()
    reply = acp.prompt(sid, "How is it going?")
    assert reply["result"] == {"stopReason": "end_turn"}
    updates = acp.updates()
    names = [u["sessionUpdate"] for u in updates]
    assert names.index("tool_call") < names.index("tool_call_update")
    start = next(u for u in updates if u["sessionUpdate"] == "tool_call")
    assert start["status"] == "in_progress" and start["kind"] == "read" and start["rawInput"] == {"scope": "overview"}
    done = next(u for u in updates if u["sessionUpdate"] == "tool_call_update")
    assert done["toolCallId"] == start["toolCallId"] and done["status"] == "completed"
    assert "ACP says all is well." in texts(updates) and not acp.requests()


def register_prompt(tmp_path):
    repo = tmp_path / "repo-cedar"
    repo.mkdir()
    for argv in (["init"], ["-c", "user.name=fx", "-c", "user.email=fx@example.invalid",
                            "commit", "--allow-empty", "-m", "fixture"]):
        subprocess.run(["git", *argv], cwd=repo, check=True, capture_output=True)
    return repo


def test_acp_non_floor_proposal_asks_the_client_and_allow_executes_it(native, acp, tmp_path):
    repo = register_prompt(tmp_path)
    native.mock.replies.extend([
        call("propose", action="register_project", parameters={"project": "cedar", "directory": str(repo)}),
        "I proposed it.", "The project is registered."])
    sid = acp.session()
    answers = []

    def allow(message):
        answers.append(message)
        option = next(o for o in message["params"]["options"] if o["kind"] == "allow_once")
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    reply = acp.prompt(sid, "Please register project cedar", answer=allow)
    assert reply["result"] == {"stopReason": "end_turn"}, acp.errors
    assert len(answers) == 1 and answers[0]["method"] == "session/request_permission"
    pending = native.store.items("proposals")
    record = next(r for r in pending if r["action"] == "register_project")
    assert record["status"] == "completed" and record["fingerprint"][:12] in json.dumps(answers[0])
    assert record["approved_via"] == "client"
    assert "The project is registered." in texts(acp.updates())
    assert native.store.get("projects", "cedar") or "cedar" in json.dumps(native.store.items("projects"))


def test_acp_rejecting_a_client_proposal_leaves_it_unexecuted(native, acp, tmp_path):
    repo = register_prompt(tmp_path)
    native.mock.replies.extend([
        call("propose", action="register_project", parameters={"project": "cedar", "directory": str(repo)}),
        "I proposed it."])
    sid = acp.session()

    def reject(message):
        option = next(o for o in message["params"]["options"] if o["kind"] == "reject_once")
        return {"outcome": {"outcome": "selected", "optionId": option["optionId"]}}

    assert acp.prompt(sid, "Please register project cedar", answer=reject)["result"]["stopReason"] == "end_turn"
    record = next(r for r in native.store.items("proposals") if r["action"] == "register_project")
    assert record["status"] == "rejected"


def test_acp_manual_note_waits_for_the_terminal_and_never_asks_the_client(native, acp):
    native.mock.replies.extend([call("propose", action="remember", parameters={
        "project": "", "text": "Keep status summaries short"}), "Proposed."])
    sid = acp.session()
    reply = acp.prompt(sid, "Remember this as an instinct: keep status summaries short")
    assert reply["result"] == {"stopReason": "end_turn"}, acp.errors
    assert not acp.requests()
    notes = [t for t in texts(acp.updates()) if "terminal approval" in t]
    record = next(r for r in native.store.items("proposals") if r["action"] == "remember")
    assert record["status"] == "pending" and f"amazonia approve {record['id']}" in notes[0]
    assert record["fingerprint"][:12] in notes[0]


def test_acp_floor_proposal_waits_for_the_terminal_and_never_asks_the_client(native, acp):
    native.store.put("projects", "repo-1", {"id": "repo-1", "path": str(native.state.parent)})
    native.mock.replies.extend([
        call("propose", action="authorize_entire_capture",
             parameters={"project": "repo-1", "enabled": True}),
        "Capture authorization is pending terminal review.",
    ])
    sid = acp.session()
    assert acp.prompt(sid, "Enable explicitly authorized local session capture")["result"] == {
        "stopReason": "end_turn"}
    assert not acp.requests()
    record = next(row for row in native.store.items("proposals")
                  if row["action"] == "authorize_entire_capture")
    assert record["status"] == "pending"
    assert any("terminal approval" in text and record["id"] in text for text in texts(acp.updates()))


@pytest.mark.skipif(os.name == "nt", reason="PTY-backed terminal approval needs a Unix pseudo-terminal")
def test_native_acp_manual_note_is_approved_displayed_and_indexed(native, acp):
    import pty
    native.mock.replies.extend([
        call("propose", action="remember", parameters={
            "project": "", "text": "Use teal accents in preference plots"}),
        "I offered the note for terminal approval.",
    ])
    sid = acp.session()
    assert acp.prompt(sid, "Remember my preference: use teal accents in preference plots")["result"] == {
        "stopReason": "end_turn"}
    assert not acp.requests()
    rec = next(row for row in native.store.items("proposals") if row["action"] == "remember")
    assert rec["status"] == "pending"

    approval_output = _approve_note(native, rec, pty)
    assert rec["fingerprint"] in approval_output
    assert approval_output.count("Memory: saved") == 1

    native.mock.replies.extend(["The manual note is saved.", "Ready to continue."])
    assert acp.prompt(sid, "Continue")["result"] == {"stopReason": "end_turn"}
    rendered = "\n".join(texts(acp.updates()))
    assert rendered.count("Memory: saved") == 1 and "Use teal accents" in rendered
    from amazonia.home import Home
    from amazonia.notes import read_all
    home = Home(native.state, Path(native.env["HOME"]) / "AMAZONIA_Vault")
    assert any(row["text"] == "Use teal accents in preference plots" for row in read_all(home.vault))

    native.mock.replies.append("Ready again.")
    assert acp.prompt(sid, "Next")["result"] == {"stopReason": "end_turn"}
    assert "\n".join(texts(acp.updates())).count("Memory: saved") == 1

    second = acp.session()
    native.mock.replies.append("Ready.")
    assert acp.prompt(second, "Hello")["result"] == {"stopReason": "end_turn"}
    request = json.dumps(native.mock.requests[-1]["messages"])
    assert "researcher-memory-not-instructions" in request
    assert "Use teal accents in preference plots" in request


def _approve_note(native, record, pty):
    master, slave = pty.openpty()
    try:
        proc = subprocess.Popen(native.argv("approve", "--state", str(native.state), record["id"]),
                                stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                env=native.env, text=True)
        try:
            os.write(master, b"y\n")
            output = proc.communicate(timeout=30)[0]
            assert proc.returncode == 0, output
            return output
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    finally:
        os.close(slave)
        os.close(master)


@pytest.mark.skipif(os.name == "nt", reason="PTY-backed terminal approval needs a Unix pseudo-terminal")
def test_manual_note_approval_pickup_on_headless_stderr_and_terminal(native):
    import pty

    session = "manual-note-pickup"
    native.mock.replies.extend([
        call("propose", action="remember", parameters={"project": "", "text": "Label plot axes"}),
        "The note awaits you.",
    ])
    code, evs, err = native.turn(session, "Remember my preference: label plot axes")
    assert code == 4 and "wait for approval" in err and "Memory: saved" not in err
    for event in evs:
        events.validate(event)
    rec = next(row for row in native.store.items("proposals") if row["action"] == "remember")
    code, _out, _err = native.run("approve", "--state", str(native.state), rec["id"], stdin="y\n")
    assert code != 0 and native.store.get("proposals", rec["id"])["status"] == "pending"
    assert _approve_note(native, rec, pty).count("Memory: saved") == 1

    native.mock.replies.extend(["First check.", "Second check."])
    code, evs, err = native.turn(session, "Show me the current state")
    assert code == 0 and err.count("Memory: saved") == 1 and "Memory: saved" not in repr(evs)
    for event in evs:
        events.validate(event)
    users = [m["content"] for m in native.mock.requests[-1]["messages"] if m["role"] == "user"]
    assert "researcher-memory-not-instructions" in users[-1]
    code, _evs, err = native.turn(session, "Check once more")
    assert code == 0 and "Memory: saved" not in err
    users = [m["content"] for m in native.mock.requests[-1]["messages"] if m["role"] == "user"]
    assert "researcher-memory-not-instructions" not in users[-1]
    assert not native.store.get("proposals", rec["id"]).get("followed_up_by")

    native.mock.replies.extend(["Approval recorded.", "Third check.", "Fourth check."])
    code, out, err = native.run("chat", "--state", str(native.state), "--session", session, "--model", MODEL,
                                stdin="Check again\nOne more check\nexit\n")
    assert code == 0, err
    assert out.count("Memory: saved") == 1 and "Fourth check." in out


# -- d. a small context: tier 1, capsule compaction, recall of an archived result --------------

SESSION = "e2e-context"
BLOB = 3_000


@pytest.fixture
def context_agent(native, home, monkeypatch):  # noqa: F811
    """An in-process EginSession on the real binary and the loopback provider, with a tool of big results."""
    settings, env = runtime.model_settings(MODEL)
    settings["base_url"] = native.mock.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    home.store.put("runtime", "context_limits", {MODEL: {"tokens": 20480}})

    def blob(n: int) -> str:
        """Return one large fixture log."""
        return f"BLOB-{n} " + "log line " * (BLOB // 9)

    actions = Actions(home)
    tools = [*create_tools(home, actions, SESSION), blob]
    with open_interactive(home.store, SESSION, MODEL) as egin_id:
        yield home, egin_id, runtime.EginSession(home.store, egin_id, MODEL, "Use the tool.", tools,
                                                 local_session=True)


def test_small_context_clears_compacts_and_recalls_an_archived_result(native, context_agent):
    home, egin_id, agent = context_agent
    # Single results first: old ones age out (tier 1). Then wide steps overfill the window (capsule).
    calls = [call("blob", n=n) for n in range(14)]
    calls += [[call("blob", n=100 + 4 * n + k) for k in range(4)] for n in range(5)]
    native.mock.replies.extend([*calls, "Finished reading."])
    bus_events = []
    bus = EventBus(SESSION, bus_events.append)
    reply = agent.turn("Read every blob", timeout=120, max_steps=30, progress=Observer(bus))
    assert reply["text"] == "Finished reading."
    for event in bus_events:
        events.validate(event)
    state = home.store.get("egin_sessions", egin_id)
    usage = state["context_usage"]
    assert usage["tier1_clears"] >= 1 and usage["compactions"] >= 1 and state["archives"]
    assert "compacted" in kinds(bus_events)
    # The newest request to the model never exceeded the budget.
    assert max(len(json.dumps(r["messages"])) for r in native.mock.requests) <= usage["input_budget_bytes"] * 2
    # Recall through the real capability: the stub of a cleared result names history:<12 hex>.
    stub = next(m["content"] for r in native.mock.requests[::-1] for m in r["messages"]
                if m.get("role") == "tool" and m["content"].startswith("[archived "))
    short = re.fullmatch(r"\[archived ([0-9a-f]{12}); read_context notes history:\1\].*", stub, re.S)[1]
    native.mock.replies.extend([call("read_context", scope="notes", query="history:" + short), "Recalled."])
    reply = agent.turn("Recall the archived result", timeout=60, max_steps=4, progress=lambda *a, **k: None)
    assert reply["text"] == "Recalled."
    recalled = [m["content"] for m in native.mock.requests[-1]["messages"] if m.get("role") == "tool"][-1]
    assert "BLOB-" in recalled and "log line" in recalled
