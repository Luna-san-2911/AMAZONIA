"""Context pressure, advisory learning and concurrent candidate verification."""
import json
import os
from pathlib import Path
from threading import Barrier

import pytest

from amazonia import egin_runtime, investigations, project_worker
from amazonia.actions import Actions
from amazonia.code import register_project
from amazonia.context_window import limits, prepare_step, recall, switch_scope
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.investigation_plan import cancel
from amazonia.investigation_review import summarize
from amazonia.learning import guidance, scoped_instincts
from amazonia.memory_relevance import workflow_drafts
from amazonia.presentation import describe
from amazonia.process import Result
from amazonia.storage import Blocked, Store, canonical, digest


def test_context_survives_repeated_pressure_and_switches(tmp_path):
    store = Store(tmp_path)
    state = {"id": "one", "binding": "pin", "context_project": "apple", "events": [], "stats": {},
             "task": {"pending": ["test"], "evidence": ["saved-patch"]},
             "messages": [{"role": "system", "content": "keep permissions"},
                          {"role": "user", "content": "Original objective"},
                          {"role": "user", "content": "Correction: never edit report.md"}]}
    store.put("runtime", "context_limits", {"tiny": {"tokens": 4096, "reply_tokens": 600}})
    window = limits(store, "tiny", {}, [])
    assert window[0] == 4096 and limits(store, "other", {}, [])[0] == 32768
    for i in range(5):
        state["messages"].extend([
            {"role": "user", "content": "Resume"},
            {"role": "assistant", "content": "", "tool_calls": [
                {"id": str(i), "function": {"name": "amazonia__read_code_range"}}]},
            {"role": "tool", "tool_call_id": str(i),
             "content": "x" * 15000 + "\nverified src/parser.py:25\n" + "z" * 80}])
        step = prepare_step(store, "session", state, window, "sys")
        assert len(canonical(step["messages"])) < window[1]
        assert step["messages"][0]["content"] == "keep permissions"
        for item in ("Original objective", "never edit report.md", "saved-patch", "test", "src/parser.py:25"):
            assert item in str(step["messages"])
        assert step["messages"][-1]["tool_call_id"] == step["messages"][-2]["tool_calls"][0]["id"]
    assert state["context_usage"]["compactions"] == 5
    store.put("egin_sessions", "session", state)
    key = state["archives"][-1]
    assert "Original objective" in recall(store, "session", "apple", key)["text"]
    with pytest.raises(Blocked):
        recall(store, "session", "other", key)
    state["events"].append({"text": "private apple event"})
    switch_scope(store, "session", state, "pear")
    state["messages"] = [{"role": "user", "content": "private pear request"}]
    assert "apple" not in str(prepare_step(store, "session", state, window, "sys"))
    switch_scope(store, "session", state, "apple")
    assert "Original objective" in str(state["messages"]) and "pear request" not in str(state["messages"])
    state["pending_message"] = "x" * 80000
    with pytest.raises(Blocked, match="budget"):
        prepare_step(store, "session", state, window, "sys")


def test_native_context_keeps_corrections_across_windows(tmp_path, monkeypatch, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Installed Egin required")
    store = Store(tmp_path / "state")
    store.put("runtime", "egin", Store(Path(source)).get("runtime", "egin"))
    model = "ollama-local:test"
    store.put("runtime", "context_limits", {model: {"tokens": 4096}})
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    calls = []
    def inspect_fixture(part: str) -> str:
        """Read a synthetic large source."""
        calls.append(part)
        return "large-output " * 1200 + "\nverified source.py:12"
    agent = egin_runtime.EginSession(store, "windows", model, "", [inspect_fixture], local_session=True)
    agent.context_project = "one"
    for i, request in enumerate(("Original objective", "Correction: keep the old API", "Finish verifying")):
        mock_provider.replies.extend([("amazonia__inspect_fixture", {"part": str(i)}), "checked"])
        assert agent.turn(request, max_steps=3, timeout=40)["text"] == "checked"
    checkpoint = store.get("egin_sessions", "windows")
    assert checkpoint["context_usage"]["compactions"] >= 2
    assert calls == ["0", "1", "2"]
    last = str(mock_provider.requests[-1]["messages"])
    assert "Original objective" in last and "keep the old API" in last and "source.py:12" in last
    with pytest.raises(Blocked, match="budget"):
        agent.turn("x" * 80000, timeout=30)
    assert store.get("egin_sessions", "windows") == checkpoint
    agent.context_project = "two"
    mock_provider.replies.append("other")
    agent.turn("Different project", timeout=30)
    assert "Original objective" not in str(mock_provider.requests[-1]["messages"])


def test_hybrid_memory_and_contradictory_advice(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    store = home.store
    store.put("projects", "p", {"id": "p"})
    notes = home.vault.note_path("Projects/p/Notes")
    notes.mkdir(parents=True)
    for name in ("a", "b"):
        (notes / (name + ".md")).write_text("# Profiling\nTrack throughput inside the loop.")
    (notes / "old.md").write_text("Status: superseded\nLatency historically")
    assert home.vault.retrieve("p", "rank:latency").count("Track throughput") == 1
    refs = home.vault.related_sources("p", "performance")
    assert len(json.loads(refs)) == 1 and "throughput" not in refs and "old.md" not in refs
    assert not home.vault.related_sources("other", "latency")
    actions = Actions(home)
    for name, advice in [("one", "Choose option A"), ("two", "Choose option B")]:
        proposal = actions.propose("learn_instinct", {
            "name": name, "role": "code", "source": "feedback", "project": "p", "trigger": "portable paths",
            "action": advice, "expected_revision": "", "operation": "record", "evidence": []}, "s")
        actions.execute(proposal["id"], "s", proposal["fingerprint"])
    rows = scoped_instincts(store, "p", "code", "rank:windows")
    assert len(rows) == 2 and all(r["conflict"] for r in rows)
    assert "Choose option" not in guidance(store, "code", "p", "portable paths")
    retire = actions.propose("learn_instinct", {"project": "p", "name": rows[0]["name"], "role": "code",
                             "operation": "retire", "expected_revision": rows[0]["revision"]}, "s")
    actions.execute(retire["id"], "s", retire["fingerprint"])
    assert rows[1]["action"] in guidance(store, "code", "p", "portable paths")


def test_workflow_draft_requires_distinct_verified_inputs(tmp_path):
    store = Store(tmp_path)
    refs = []
    for name, sha in (("a", "first"), ("b", "first"), ("c", "second")):
        result = {"preflight": {"worktree_sha256": sha, "passed": True}}
        store.put("proposals", name, {"status": "completed", "action": "code_task", "result": result,
                  "parameters": {"project": "one", "preflight_tests": [["test", "private-value"]]},
                  "verification": {"status": "verified", "result_sha256": digest(result)}})
        refs.append({"id": "proposal:" + name, "type": "verified_outcome"})
    assert workflow_drafts(store, "one", refs[:2]) == [] and workflow_drafts(store, "two", refs) == []
    draft, = workflow_drafts(store, "one", refs)
    assert "private-value" not in str(draft) and not store.items("instincts")
    assert draft["evidence"] == ["proposal:b", "proposal:c"]
    store.put("instincts", "previous", {**draft, "active": False})
    assert workflow_drafts(store, "one", refs) == []


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    (path / "compute.py").write_bytes(b"value = 0\n")
    (path / "verify.py").write_bytes(b"assert True\n")
    git(path, "init")
    git(path, "add", ".")
    git(path, "-c", "user.name=Fixture", "-c", "user.email=a@example.invalid", "commit", "-m", "base")
    home = Home(tmp_path / "state", tmp_path / "vault")
    register_project(home.store, "repo", str(path))
    return home, Actions(home), path


def test_component_planning_and_cancellation(repo, monkeypatch):
    home, actions, path = repo
    request = {"project": "repo", "model": "ollama-local:test", "batch_id": "split",
               "objective": "Find failure paths", "components": ["src", "src/sub", "tests", "src"]}
    with pytest.raises(ValueError, match="budget"):
        actions.propose("investigate_code", {**request, "max_worker_seconds": 60}, "s")
    proposal = actions.propose("investigate_code", request, "s")
    plan = proposal["parameters"]
    assert plan["parallel"] == 2 and len(plan["tasks"]) == 3
    assert plan["tasks"][-1]["depends_on"] == ["source-1", "source-2"]
    with pytest.raises(Blocked):
        cancel(home.store, "s", proposal["id"])
    class Session:
        def __init__(self, *args, **kwargs):
            pass
        def turn(self, *args, **kwargs):
            cancel(home.store, "s", proposal["id"])
            return {"text": "ignored after cancel"}
    monkeypatch.setattr(investigations, "EginSession", Session)
    result = actions.execute(proposal["id"], "s", proposal["fingerprint"])
    assert result["status"] == "cancelled" and result["findings"]["synthesis"]["status"] == "cancelled"
    assert not git(path, "status", "--porcelain")


@pytest.mark.parametrize("inspect_both,output", [(True, "passed"), (False, "passed"), (True, "Ran 0 tests")])
def test_parallel_candidates_require_review_of_exact_patches(repo, monkeypatch, inspect_both, output):
    home, actions, path = repo
    barrier = Barrier(2, timeout=12)
    calls = []
    class Worker:
        def __init__(self, store, session, selection, instructions, tools):
            self.tools = {fn.__name__: fn for fn in tools}
        def turn(self, prompt, **kwargs):
            barrier.wait()
            text = "value = 1\n" if "first" in prompt else "value = 1 + 0\n"
            self.tools["write_code"]("compute.py", text)
            return {"text": "implemented", "turn_events": [], "stats": {}}
    class Reviewer:
        def __init__(self, store, session, model, instructions, tools, **kwargs):
            self.tools = {fn.__name__: fn for fn in tools}
            assert "write_code" not in self.tools
        def turn(self, *args, **kwargs):
            diff = self.tools["candidate_evidence"]
            assert "+value = 1" in diff("one")["patch"]
            if inspect_both:
                assert "+value = 1 + 0" in diff("two")["patch"]
            return {"text": "Shorter expression.\nRECOMMEND one"}
    def check(store, root, command, **kwargs):
        calls.append(root)
        assert (root / "compute.py").read_bytes().replace(b"\r\n", b"\n") in {b"value = 1\n", b"value = 1 + 0\n"}
        return Result(0, output, "")
    monkeypatch.setattr(project_worker, "EginSession", Worker)
    monkeypatch.setattr(investigations, "EginSession", Reviewer)
    monkeypatch.setattr(project_worker, "test_runtime_available", lambda store: True)
    monkeypatch.setattr(project_worker, "verified_binary", lambda store: None)
    monkeypatch.setattr(project_worker, "approved_test", check)
    tasks = [{"id": "one", "role": "implementer", "objective": "first approach"},
             {"id": "two", "role": "implementer", "objective": "second approach"}]
    request = {"project": "repo", "batch_id": "options", "model": "ollama-local:test", "tasks": tasks}
    with pytest.raises(ValueError, match="acceptance"):
        actions.propose("investigate_code", request, "s")
    proposal = actions.propose("investigate_code", {**request, "acceptance": {
        "preflight_tests": [["python", "verify.py"]]}}, "s")
    assert "WRITABLE" in describe(proposal) and "verify.py" in describe(proposal) and not calls
    result = actions.execute(proposal["id"], "s", proposal["fingerprint"])
    summary = result["synthesis"]
    if output == "Ran 0 tests":
        assert result["status"] == "partial" and summary["recommended"] is None
        assert "nonempty test coverage" in result["findings"]["one"]["reason"]
        with pytest.raises(Blocked, match="finished"):
            cancel(home.store, "s", proposal["id"])
        return
    assert not summary["failed"], result
    assert len(set(calls)) == 2 and summary["overlapping_edits"] == {"compute.py": ["one", "two"]}
    assert summary["recommended"] == ("one" if inspect_both else None)
    assert not git(path, "status", "--porcelain") and (path / "compute.py").read_bytes() == b"value = 0\n"
    (calls[0] / "compute.py").write_bytes(b"changed\n")
    assert summarize(home.store, proposal["parameters"], result["findings"])["recommended"] is None
    receipt = actions.receipt(proposal["id"], "s")
    assert receipt["result"]["synthesis"]["recommended"] is None
    assert receipt["verification"]["status"] == "unverified"


def test_native_candidate_tools_deliver_reviewable_patches(repo, monkeypatch, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Installed Egin required")
    home, actions, path = repo
    home.store.put("runtime", "egin", Store(Path(source)).get("runtime", "egin"))
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", mock_provider.url)
    # Keep the native capability bridge and verification machinery. The fixture checks
    # known file bytes without ever executing worker-supplied code on the host.
    def check(store, root, argv, **kwargs):
        assert argv == ["python", "verify.py"]
        observed = (root / "compute.py").read_bytes().replace(b"\r\n", b"\n")
        passed = observed in {b"value = 1\n", b"value = 1 + 0\n"}
        return Result(0 if passed else 1, "one check", "")
    monkeypatch.setattr(project_worker, "test_runtime_available", lambda store: True)
    monkeypatch.setattr(project_worker, "approved_test", check)
    for body in ("value = 1\n", "value = 1 + 0\n"):
        mock_provider.replies.extend([("amazonia__write_code", {"path": "compute.py", "content": body}), "done"])
    mock_provider.replies.extend([("amazonia__prerequisite_findings", {}),
                                  ("amazonia__candidate_evidence", {"task": "simple"}),
                                  ("amazonia__candidate_evidence", {"task": "sum"}),
                                  "Both pass. Prefer the shorter implementation.\nRECOMMEND simple"])
    # One slot makes the scripted provider's order deterministic.
    proposal = actions.propose("investigate_code", {
        "project": "repo", "batch_id": "review", "model": "ollama-local:test", "parallel": 1,
        "tasks": [{"id": "simple", "role": "implementer", "objective": "Set a constant"},
                  {"id": "sum", "role": "implementer", "objective": "Use addition"}],
        "acceptance": {"preflight_tests": [["python", "verify.py"]]}}, "s")
    result = actions.execute(proposal["id"], "s", proposal["fingerprint"])
    assert result["synthesis"]["recommended"] == "simple", result["findings"]
    assert actions.receipt(proposal["id"], "s")["verification"]["status"] == "verified"
    review = mock_provider.requests[-1]
    assert "write_code" not in str(review["tools"])
    assert "+value = 1 + 0" in str(review["messages"])
    for task in ("simple", "sum"):
        assert result["findings"][task]["patch_sha256"] in str(review["messages"])
    assert not git(path, "status", "--porcelain")



def test_oversized_exchange_retains_the_user_role_and_discards_only_known_suffix(tmp_path):
    store = Store(tmp_path)
    user = "Continue checking, and keep the existing interface"
    decorated = user + "\n" + "reference " * 1000
    state = {"id": "compacted", "events": [], "stats": {}, "user_inputs": {digest(decorated): user},
             "messages": [{"role": "system", "content": "original"},
                          {"role": "user", "content": "Make the parser faster"},
                          {"role": "user", "content": decorated},
                          {"role": "assistant", "tool_calls": [{"id": "a", "function": {"name": "read_source"}}]},
                          {"role": "tool", "tool_call_id": "a", "content": "verified lib.py:20"}]}
    exchange = state["messages"][3:]
    frame = prepare_step(store, "one", state, (2048, 3000), "")
    # R38 P1.4: the latest tool exchange stays after the request instead of being dropped with it.
    assert frame["messages"][-3:] == [{"role": "user", "content": user}, *exchange]
    assert "Make the parser faster" in str(frame) and "verified lib.py:20" in str(frame)
    assert "reference reference" not in str(frame)
    assert store.get("context_archives", state["archives"][-1])["messages"][2]["content"] == decorated
