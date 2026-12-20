"""Recovery, repository intelligence and independently verified output contracts."""
from pathlib import Path

import pytest

from amazonia import edit_journal, project_worker
from amazonia.acceptance import inspect_outputs, requirements, scoped_protection
from amazonia.edit_journal import EditJournal
from amazonia.git_worktrees import git
from amazonia.managed_code import worker_tools
from amazonia.outcomes import assess, campaign_record, software_record, ssh_record
from amazonia.patch_review import require_patch, review_patch
from amazonia.storage import Blocked, Store, checksum, digest
from amazonia.workspace_paths import verification_protection


def fixture(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_bytes(b"def someValue():\n    return 3\n")
    (root / "b.py").write_bytes(b"from a import someValue\ndef call():\n    return someValue()\n")
    (root / "AGENTS.md").write_bytes(b"Keep tests.")
    (root / "pyproject.toml").write_bytes(b"[project]\n")
    folder = tmp_path / "changes"
    tools = worker_tools(root, True, protected=verification_protection(root, [], []), journal=folder)
    return root, folder, {f.__name__: f for f in tools}


def test_repo_queries_and_protected_batch(tmp_path):
    root, _, tools = fixture(tmp_path)
    query = tools["repository_context"]
    assert query("call", "someValue")["items"][0]["scope"] == "call"
    assert query("callees", "call")["items"][0]["name"] == "someValue"
    assert query("dependency")["items"][0]["name"] == "a"
    assert query("definition", "someValue")["items"][0]["path"] == "a.py"
    assert query("reference", "someValue")["items"][0]["path"] == "b.py"
    assert query("search", "some value")["items"][0]["line"] == 1
    assert {"python", "instructions"} <= {r["kind"] for r in query("map")["items"]}
    before = checksum(root / "a.py")
    edit = {"path": "a.py", "sha256": before, "content": "n = 2\n"}
    for name, text, failure in [("tests/test_bad.py", "pass", Blocked), ("new.py", "x =", Blocked),
                                ("../out.py", "pass", Blocked), ("b.py", "", Blocked)]:
        with pytest.raises(failure):
            tools["apply_patch"]([edit, {"path": name, "content": text, "sha256": ""}])
        assert checksum(root / "a.py") == before
    batch = tools["apply_patch"]([edit, {"path": "out.json", "content": "[1]", "sha256": ""}], True)
    assert (root / "out.json").read_bytes() == b"[\n  1\n]\n"
    tools["rollback_change"](batch["change"])
    assert checksum(root / "a.py") == before and not (root / "out.json").exists()
    change = tools["edit_code"]("a.py", "return 3", "return 4").split()[-1]
    (root / "a.py").write_bytes(b"human edit")
    with pytest.raises(Blocked, match="conflict"):
        tools["rollback_change"](change)
    assert (root / "a.py").read_bytes() == b"human edit"


@pytest.mark.parametrize("stop", [KeyboardInterrupt, OSError])
def test_power_loss_and_storage_error(tmp_path, monkeypatch, stop):
    root, folder, tools = fixture(tmp_path)
    initial = {p: checksum(root / p) for p in ("a.py", "b.py")}
    write = edit_journal._write
    def fail_second(path, text, mode):
        if path.name == "b.py":
            raise stop()
        write(path, text, mode)
    monkeypatch.setattr(edit_journal, "_write", fail_second)
    with pytest.raises(stop):
        tools["apply_patch"]([{"path": p, "sha256": h, "content": "pass\n"} for p, h in initial.items()])
    monkeypatch.setattr(edit_journal, "_write", write)
    EditJournal(root, folder, lambda name: None).recover()
    assert initial == {p: checksum(root / p) for p in initial}


def test_regression_scope_and_output_validation(tmp_path):
    root, _, _ = fixture(tmp_path)
    source = root / "data.json"
    source.write_bytes(b"[1, 2, 3]")
    paths, outputs = requirements(True, [["pytest", "tests/test_new.py"]], ["tests/test_new.py"],
                                  [{"path": "result.json", "format": "json", "sum_from": "data.json"}])
    protected = scoped_protection(root, verification_protection(root, [], ["data.json"]), paths, new=True)
    assert protected("data.json") and protected("tests/test_old.py") and not protected(paths[0])
    assert not any(i["passed"] for i in inspect_outputs(root, paths, outputs))
    (root / "tests").mkdir()
    (root / paths[0]).write_bytes(b"def test_sum():\n    assert 3 + 3 == 6\n")
    (root / "result.json").write_bytes(b"6")
    assert all(i["passed"] for i in inspect_outputs(root, paths, outputs))
    (root / "result.json").write_bytes(b"5")
    assert not inspect_outputs(root, [], outputs)[0]["passed"]
    with pytest.raises(Blocked):
        scoped_protection(root, protected, paths, new=True)
    with pytest.raises(ValueError):
        requirements(True, [["pytest"]], ["tests/conftest.py"])


def test_index_independent_review_and_tamper_detection(tmp_path):
    root, _, _ = fixture(tmp_path)
    git(root, "init")
    git(root, "add", ".")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=a@example.invalid", "commit", "-m", "base")
    base = git(root, "rev-parse", "HEAD")
    assert review_patch(root, tmp_path, base) is None
    (root / "a.py").write_bytes(b"a = 1\n")
    git(root, "add", "a.py")
    staged = git(root, "diff", "--cached")
    (root / "a.py").write_bytes(b"a = 2\n")
    (root / "b.py").unlink()
    (root / "new file.py").write_bytes(b"value = 7\n")
    patch = review_patch(root, tmp_path, base)
    assert set(patch["files"]) == {"a.py", "b.py", "new file.py"}
    assert patch["replayed"] and git(root, "diff", "--cached") == staged
    assert "+a = 2" in Path(patch["path"]).read_text()
    Path(patch["path"]).write_bytes(b"wrong")
    with pytest.raises(Blocked, match="stale"):
        require_patch({"patch": patch})
    (root / ".env").write_bytes(b"excluded")
    with pytest.raises(Blocked):
        review_patch(root, tmp_path, base)


def test_domain_verification_requires_actual_evidence(tmp_path):
    rec = {"action": "code_task", "parameters": {"write": True, "objective": "fix a bug"}, "fingerprint": "p"}
    outcome = assess(rec, {"summary": "all done"})
    assert outcome["status"] == "unverified" and "reproduction" in outcome["next_step"]
    rec.update(action="unknown")
    assert assess(rec, {})["status"] == "unverified"
    assert assess(rec, error=OSError())["failure"] == "infrastructure"
    ssh = {"last_verified_stage": "remote_readiness", "hosts": [
        {"ready": True, "expected_revision": "abc", "verified_revision": "abc"}]}
    assert ssh_record(ssh)["status"] == "verified"
    ssh["hosts"][0]["verified_revision"] = "other"
    assert ssh_record(ssh)["status"] == "unverified"
    software = {"resolved_fingerprint": "abc", "recipe": {"tests": [["cli", "--version"]]},
                "tests": [{"argv": ["cli", "--version"], "stdout_sha256": "abc", "exit_code": 0}]}
    assert software_record(software)["status"] == "unverified"
    software["recipe"]["tests"].append(["cli", "smoke"])
    software["tests"].append({"argv": ["cli", "smoke"], "stdout_sha256": "123", "exit_code": 0})
    assert software_record(software)["status"] == "verified"
    store = Store(tmp_path / "state")
    store.put("states", "c", {"fingerprint": "abc", "status": "technical_complete",
                              "artifacts": [{"id": "out", "sha256": "x"}]})
    store.put("artifacts", "out", {"sha256": "x"})
    qc = {"passed": True, "artifacts": {"out": "x"}}
    store.put("qc_receipts", "c", qc)
    assert campaign_record(store, "c")["status"] == "unverified"
    store.put("acceptances", "c", {"fingerprint": "abc", "qc_receipt_sha256": digest(qc)})
    assert campaign_record(store, "c")["status"] == "verified"
    store.put("artifacts", "out", {"sha256": "other"})
    assert campaign_record(store, "c")["status"] == "unverified"


def test_lost_completed_check_never_repeats_an_effect(tmp_path, monkeypatch):
    from test_code_preflight import mock_worker, run
    store, calls = mock_worker(tmp_path, monkeypatch, [0])
    tests = [["python", "-m", "pytest"]]
    complete = project_worker._complete
    def stop(*args):
        raise KeyboardInterrupt()
    monkeypatch.setattr(project_worker, "_complete", stop)
    with pytest.raises(KeyboardInterrupt):
        run(store, tests)
    monkeypatch.setattr(project_worker, "_complete", complete)
    assert run(store, tests)["preflight"]["passed"]
    assert [item[0] for item in calls] == ["turn", "test"]


def test_interactive_streaming_lsp_and_cancel(tmp_path):
    import os
    import sys
    import time
    from amazonia.diagnostic_process import Diagnostic, lsp_frame
    from amazonia.storage import read_json

    message = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}}
    framed = lsp_frame(message)
    assert int(framed.split(b": ")[1].split(b"\r")[0]) == len(framed.split(b"\r\n\r\n")[1])
    argv = [sys.executable, "-u", "-c",
            "import time,sys; print('ready'); print(sys.stdin.readline().strip()); time.sleep(15)"]
    diag = Diagnostic()
    path = tmp_path / "process.json"
    diag.start(lambda execute: execute(argv, timeout=10, limit=1000, env=dict(os.environ)), path, argv, 10)
    def wait_for(value):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            result = diag.control("poll", 0)
            if value in result["output"]:
                return result
            time.sleep(.05)
        pytest.fail(str(diag.read(0)))
    try:
        offset = wait_for("ready")["next_offset"]
        diag.control("lsp", offset, message=message)
        wait_for("Content-Length")
        assert "ready" not in diag.read(offset)["output"]
        assert diag.control("cancel", offset)["status"] == "cancelled"
        assert read_json(path)["status"] == "cancelled"
    finally:
        diag.close()


def test_model_result_recovery_is_bound_to_attempt(tmp_path):
    from amazonia.worker_recovery import worker_turn
    from types import SimpleNamespace
    store = Store(tmp_path)
    cursor = {"status": "model_turn", "turn_id": "current"}
    agent = SimpleNamespace(turn=lambda *a, **k: pytest.fail("committed model step replayed"))
    row = {"worker_turn_id": "prior", "status": "done", "turn_event_start": 1, "stats": {},
           "events": [{"type": "done", "text": "stale"}, {"type": "done", "text": "right"}]}
    store.put("egin_sessions", "test", row)
    with pytest.raises(Blocked, match="matching model"):
        worker_turn(store, "test", cursor, agent, "task", 10)
    store.put("egin_sessions", "test", {**row, "worker_turn_id": "current"})
    assert worker_turn(store, "test", cursor, agent, "task", 10)["text"] == "right"


def test_operator_can_review_exact_new_test_scope(tmp_path):
    from amazonia.actions import Actions
    from amazonia.home import Home
    from amazonia.presentation import describe
    actions = Actions(Home(tmp_path / "state", tmp_path / "vault"))
    params = {"project": "repo", "task_id": "scope", "objective": "Add coverage", "write": True,
              "regression_paths": ["tests/test_new.py"], "preflight_tests": [["pytest", "tests/test_new.py"]],
              "output_checks": [{"path": "summary.json", "format": "json", "equals": {"count": 2}}]}
    proposal = actions.propose("code_task", params, "session")
    assert "tests/test_new.py" in describe(proposal) and "summary.json" in describe(proposal)
    with pytest.raises(ValueError):
        actions.propose("code_task", {**params, "preflight_tests": [["pytest"]]}, "session")


def test_each_model_tool_gets_an_opaque_receipt(tmp_path):
    from amazonia.egin_runtime import EginSession
    from amazonia.egin_bridge import Capabilities
    def inspect_fixture(path: str) -> dict:
        """Read a fixture."""
        return {"fixture": path}
    store = Store(tmp_path)
    session = EginSession(store, "unit", "ollama-local:test", "check", [inspect_fixture])
    caps = Capabilities([inspect_fixture])
    caps.receipt = session._tool_receipt
    assert caps.invoke("inspect_fixture", {"path": "private-example"})["fixture"] == "private-example"
    receipt, = store.items("tool_receipts")
    assert receipt["status"] == "returned" and "private-example" not in str(receipt)



def test_browser_claim_and_zero_tests_do_not_prove_outcome():
    rec = {"action": "code_task", "parameters": {"objective": "check the web app",
           "preflight_tests": [["pytest", "test_browser.py"]]}, "fingerprint": "f"}
    check = {"passed": True, "argv": ["pytest", "test_browser.py"], "stdout": "collected 0 items"}
    result = {"preflight": {"passed": True, "worktree_unchanged_during_tests": True, "checks": [check]}}
    assert assess(rec, result)["status"] == "unverified"
    check["stdout"] = "1 passed"
    assert assess(rec, result)["status"] == "unverified"
    check["stdout"] += '\nAMAZONIA_BROWSER {"rendered":true,"interaction_passed":true,"functional_passed":true}'
    assert assess(rec, result)["status"] == "verified"


def test_supervision_reconnects_reads_but_never_replays_unknown_effect(tmp_path, campaign_factory):
    from types import SimpleNamespace
    from amazonia.campaign_watch import supervise
    from amazonia.ssh_sessions import SSHCheckFailed
    store = Store(tmp_path / "home")
    contract = campaign_factory()
    row = {"contract": contract.record(), "fingerprint": contract.fingerprint, "status": "dispatch_intent"}
    store.put("delegations", contract.id, row)
    calls, connected = [], []
    def request(operation, **kwargs):
        calls.append(operation)
        if len(calls) == 1 or operation == "supervise_campaign":
            raise SSHCheckFailed("connection", "channel_unconfirmed", "unavailable")
        return {}
    home = SimpleNamespace(store=store, host=lambda key: SimpleNamespace(ssh_alias="test"),
                           ssh_sessions=SimpleNamespace(connect=connected.append),
                           remote_factory=lambda host: SimpleNamespace(request=request))
    with pytest.raises(SSHCheckFailed):
        supervise(home, contract.id, 2)
    assert calls == ["status", "status", "supervise_campaign"] and connected == ["test", "test"]
    assert store.get("delegations", contract.id) == row


def test_ignored_file_cannot_make_patch_look_verified(tmp_path):
    root, _, _ = fixture(tmp_path)
    (root / ".gitignore").write_bytes(b"helper.py\n")
    git(root, "init")
    git(root, "add", ".")
    git(root, "-c", "user.name=Fixture", "-c", "user.email=a@example.invalid", "commit", "-m", "base")
    (root / "helper.py").write_bytes(b"print('local only')\n")
    with pytest.raises(Blocked, match="ignored"):
        review_patch(root, tmp_path, git(root, "rev-parse", "HEAD"))



def test_invalid_syntax_is_a_recoverable_bridge_result(tmp_path):
    import json
    from amazonia.egin_bridge import Capabilities, rpc
    root, _, tools = fixture(tmp_path)
    caps = Capabilities([tools["apply_patch"]])
    change = {"path": "new.py", "sha256": "", "content": "value =\n"}
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "apply_patch", "arguments": {"changes": [change]}}}
    result = rpc(caps, request)["result"]
    error = json.loads(result["content"][0]["text"])["error"]
    assert result["isError"] and error["code"] == "INVALID_PATCH_SYNTAX"
    assert error["retryable"] and error["line"] == 1 and not (root / "new.py").exists()
    change["content"] = "value = 3\n"
    assert rpc(caps, request)["result"]["isError"] is False
    assert (root / "new.py").read_bytes() == b"value = 3\n"
