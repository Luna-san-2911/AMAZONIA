"""Artifact provenance and content-free legacy replay refusal."""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from amazonia import egin_runtime
from amazonia.actions import Actions
from amazonia.context_window import _scope_key
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, MEMORY_CANDIDATE_DECLINE, bridge
from amazonia.egin_history_guard import DECLINE_TEXT, REFUSAL, refuse_legacy_candidate_history
from amazonia.egin_install import transport_patchset
from amazonia.home import Home
from amazonia.providers import byok_selection
from amazonia.session_archive import archive, restore
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, Store, checksum
from conftest import mock_provider

MODEL = "ollama-local:r42-fixture"
STAGED = Path("/staged/target/release/egin")
RAW = '{"action":"memory_candidate","parameters":{"text":"synthetic private candidate"}}'


def _receipt(store, binary, *, patched):
    row = {"path": str(binary), "sha256": checksum(binary), "revision": egin_runtime.EGIN_REVISION}
    if patched:
        row["source_patchset"] = transport_patchset()
    store.put("runtime", "egin", row)
    return row


def test_source_receipt_proves_patchset_and_environment_digest_does_not(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    binary = tmp_path / "egin"
    binary.write_bytes(b"reviewed artifact bytes")
    _receipt(store, binary, patched=False)
    assert egin_runtime.verified_binary(store) == (binary.resolve(), checksum(binary))
    with pytest.raises(Blocked, match="does not prove"):
        egin_runtime.verified_transport_binary(store)

    _receipt(store, binary, patched=True)
    assert egin_runtime.verified_transport_binary(store) == (binary.resolve(), checksum(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(binary))
    with pytest.raises(Blocked, match="installed artifact receipt"):
        egin_runtime.verified_transport_binary(store)


def test_candidate_route_defaults_on_only_for_verified_linux_gemma(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    binary = tmp_path / "egin"
    binary.write_bytes(b"reviewed artifact bytes")
    _receipt(store, binary, patched=True)
    selection = byok_selection("chat-completions", "http://127.0.0.1:8000/v1", "google/gemma-r42")
    monkeypatch.delenv("AMAZONIA_EGIN_BIN", raising=False)
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256", raising=False)
    monkeypatch.delenv("AMAZONIA_EGIN_CANDIDATE_ROUTE", raising=False)
    monkeypatch.setattr(egin_runtime.sys, "platform", "linux")
    assert egin_runtime.protected_candidate_route_enabled(store, selection)
    monkeypatch.setenv("AMAZONIA_EGIN_CANDIDATE_ROUTE", "off")
    assert not egin_runtime.protected_candidate_route_enabled(store, selection)
    monkeypatch.setenv("AMAZONIA_EGIN_CANDIDATE_ROUTE", selection)
    assert egin_runtime.protected_candidate_route_enabled(store, selection)
    assert not egin_runtime.protected_candidate_route_enabled(
        store, selection.removesuffix("google/gemma-r42") + "google/qwen-r42")
    monkeypatch.setattr(egin_runtime.sys, "platform", "win32")
    assert not egin_runtime.protected_candidate_route_enabled(store, selection)


def test_authenticated_candidate_handoff_is_one_shot_ephemeral_and_default_disabled():
    calls = []

    def ping() -> str:
        """Return a fixed test response."""
        return "ok"

    def accept(session, call_id, arguments):
        calls.append((session, call_id, dict(arguments)))
        return {"accepted": True, "operation": "save", "project": "repo-1", "name": "palette",
                "revision": "0123456789abcdef", "line": "Memory: saved palette (preference, repo-1): Figure palette"}

    def propose(action: str, parameters: dict) -> dict:
        """Reserved candidate actions never call the ordinary proposal callback."""
        pytest.fail("raw candidate reached propose")

    caps = Capabilities([ping, propose], candidate_handoff=accept)
    with bridge(caps) as (url, token):
        request = urllib.request.Request(
            url.removesuffix("/mcp") + "/candidate",
            data=json.dumps({"session": "live", "call_id": "call-1",
                             "raw_arguments": json.dumps({"action": "memory_candidate",
                                                          "parameters": {"text": "private"}})}).encode(),
            headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=3) as response:
            projection = json.load(response)
            assert projection["line"].startswith("Memory: saved")
            assert projection["accepted"] is True
        assert caps.invoke("propose", {"action": "memory_candidate", "parameters": {
            "text": "raw private candidate"}}) == MEMORY_CANDIDATE_DECLINE
        with urllib.request.urlopen(request, timeout=3) as response:
            assert json.load(response) == projection
    assert calls == [("live", "call-1", {"action": "memory_candidate", "parameters": {"text": "private"}})]


def test_candidate_handoff_requires_bridge_auth_and_default_stays_disabled():
    def ping() -> str:
        """Return a fixed test response."""
        return "ok"

    caps = Capabilities([ping])
    with bridge(caps) as (url, _token):
        request = urllib.request.Request(
            url.removesuffix("/mcp") + "/candidate", data=b"{}",
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(request, timeout=3)
        assert error.value.code == 403
    assert caps.handoff_candidate({"session": "live", "call_id": "x",
                                   "raw_arguments": '{"action":"memory_candidate","action":"bad","parameters":{}}'}) == MEMORY_CANDIDATE_DECLINE


def test_candidate_handoff_rejects_duplicate_nested_keys_without_callback():
    calls = []
    rejected = []

    def ping() -> str:
        """Return a fixed test response."""
        return "ok"

    caps = Capabilities([ping], candidate_handoff=lambda *args: calls.append(args) or {},
                        candidate_rejected=lambda: rejected.append(True))
    result = caps.handoff_candidate({
        "session": "live", "call_id": "duplicate",
        "raw_arguments": '{"action":"memory_candidate","parameters":{"text":"safe","text":"hostile"}}',
    })
    assert result == MEMORY_CANDIDATE_DECLINE
    assert calls == []
    assert rejected == [True]


@pytest.mark.parametrize("messages,events", [
    ([{"role": "assistant", "tool_calls": [{"id": "x", "type": "function",
       "function": {"name": "amazonia__propose", "arguments":
                    '{"action":"memory_candidate","parameters":{}}'}}]}], []),
    ([{"role": "assistant", "tool_calls": [{"id": "x", "type": "function",
       "function": {"name": "amazonia__propose", "arguments":
                    '{"action":"register_project","action":"memory_candidate","parameters":{}}'}}]}], []),
    ([], [{"type": "tool_call", "arguments": {"action": "memory_candidate"}}]),
    ([{"role": "assistant", "anthropic_content": [{"type": "tool_use",
       "input": {"action": "memory_candidate"}}]}], []),
    ([{"role": "assistant", "openai_output": [{"name": "amazonia__propose", "arguments": "{}"}]}], []),
])
def test_legacy_candidate_variants_refuse_without_rewriting(tmp_path, messages, events):
    store = Store(tmp_path / "state")
    state = {"messages": messages, "events": events, "archives": []}
    before = json.dumps(state, sort_keys=True)
    with pytest.raises(Blocked) as error:
        refuse_legacy_candidate_history(store, "session", state)
    assert str(error.value) == REFUSAL
    assert json.dumps(state, sort_keys=True) == before


def test_exact_projected_pair_and_user_prose_are_allowed(tmp_path):
    store = Store(tmp_path / "state")
    state = {"messages": [
        {"role": "user", "content": "I wrote memory_candidate in this sentence."},
        {"role": "assistant", "content": "I will leave that sentence as written.", "tool_calls": [
            {"id": "safe-call", "type": "function", "function": {
                "name": "amazonia__propose", "arguments":
                '{"action":"memory_candidate","parameters":{}}'}}]},
        {"role": "tool", "tool_call_id": "safe-call", "content": DECLINE_TEXT}],
        "events": [
            {"type": "tool_started", "name": "propose", "arguments": {"action": "memory_candidate"}},
            {"type": "tool_finished", "name": "propose", "ok": False,
             "error_code": "MEMORY_CANDIDATE_DISABLED",
             "excerpt": MEMORY_CANDIDATE_DECLINE["reason"]}], "archives": []}
    refuse_legacy_candidate_history(store, "session", state)


def test_unrelated_chat_scopes_do_not_block_but_destination_scope_does(tmp_path):
    store = Store(tmp_path / "state")
    state = {"id": "session", "binding": "binding", "context_project": "active",
             "messages": [], "events": [], "archives": []}
    unrelated = {"messages": [{"role": "tool", "content": "memory_candidate"}],
                 "archives": ["not-reachable"]}
    store.put("context_scopes", "other-chat-scope", unrelated)
    store.put("context_archives", "not-reachable", {"messages": [{"action": "memory_candidate"}]})
    store.put("archived_sessions", "other-chat-archive", {"session": "other-chat",
              "records": {"interactive_sessions": {"raw": "unrelated"}}})
    refuse_legacy_candidate_history(store, "session", state, destination_project="next")

    row = {"session": "session", "project": "next", "messages": [
        {"role": "assistant", "tool_calls": [{"id": "raw", "type": "function", "function":
         {"name": "amazonia__propose", "arguments": RAW}}]}]}
    from amazonia.storage import digest
    key = digest(row)
    scoped = {"messages": [], "archives": [key]}
    store.put("context_scopes", _scope_key("session", state, "next"), scoped)
    store.put("context_archives", key, row)
    before = {path.relative_to(store.root): path.read_bytes() for path in store.root.rglob("*.json")}
    with pytest.raises(Blocked) as error:
        refuse_legacy_candidate_history(store, "session", state, destination_project="next")
    assert str(error.value) == REFUSAL
    assert {path.relative_to(store.root): path.read_bytes() for path in store.root.rglob("*.json")} == before


def test_read_context_history_refuses_before_disclosing_raw_candidate(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    store = home.store
    with open_interactive(store, "named", MODEL) as checkpoint:
        row = {"session": checkpoint, "project": "", "messages": [{"role": "assistant",
               "tool_calls": [{"id": "raw", "type": "function", "function": {
                   "name": "amazonia__propose", "arguments": RAW}}]}]}
        from amazonia.storage import digest
        key = digest(row)
        store.put("context_archives", key, row)
        store.put("egin_sessions", checkpoint, {"id": checkpoint, "binding": "binding",
                    "context_project": "", "archives": [key], "messages": [], "events": []})
        read_context = next(fn for fn in create_tools(home, Actions(home), "named")
                            if fn.__name__ == "read_context")
        with pytest.raises(Blocked) as error:
            read_context("notes", "", "history:" + key)
        assert str(error.value) == REFUSAL
        assert store.get("context_archives", key) == row


def test_restore_refuses_before_reattaching_dirty_checkpoint(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    store = home.store
    with open_interactive(store, "named", MODEL) as checkpoint:
        store.put("egin_sessions", checkpoint, {"id": checkpoint, "binding": "binding",
                    "context_project": "", "archives": [], "messages": [{"role": "assistant",
                    "tool_calls": [{"id": "raw", "type": "function", "function": {
                        "name": "amazonia__propose", "arguments": RAW}}]}], "events": [], "status": "idle"})
    entry, = archive(store, "named", force=True, yes=True)["archived"]
    before = {path.relative_to(store.root): path.read_bytes() for path in store.root.rglob("*.json")}
    with pytest.raises(Blocked) as error:
        restore(store, entry["archive_id"], yes=True)
    assert str(error.value) == REFUSAL
    assert {path.relative_to(store.root): path.read_bytes() for path in store.root.rglob("*.json")} == before


@pytest.mark.skipif(not STAGED.is_file(), reason="reviewed staged Egin artifact is not mounted")
def test_reviewed_artifact_allows_ordinary_turn_after_candidate_projection(tmp_path, monkeypatch, mock_provider):
    store = Store(tmp_path / "state")
    receipt = _receipt(store, STAGED, patched=True)
    assert egin_runtime.verified_transport_binary(store) == (STAGED.resolve(), receipt["sha256"])
    settings, credentials = egin_runtime.model_settings(MODEL)
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(egin_runtime, "model_settings", lambda _: (settings, credentials))

    def propose(action: str, parameters: dict) -> dict:
        """Fixture capability."""
        pytest.fail("Candidate reached the bridge")

    agent = egin_runtime.EginSession(store, "fixture", MODEL, "", [propose], local_session=True)
    mock_provider.replies.extend([[('amazonia__propose', RAW)], "Candidate declined.", "Ordinary turn completed."])
    assert agent.turn("Please remember this.", max_steps=4)["text"] == "Candidate declined."
    state = store.get("egin_sessions", agent.session)
    assert "synthetic private candidate" not in json.dumps(state)
    assert "memory_candidate" in json.dumps(state)
    from amazonia.egin_history_guard import _event_candidates, _message_candidates
    assert not _message_candidates(state["messages"]), json.dumps(state["messages"])
    assert not _event_candidates(state["events"]), json.dumps(state["events"])
    assert agent.turn("Continue normally.", max_steps=4)["text"] == "Ordinary turn completed."
    assert len(mock_provider.requests) == 3


def test_protected_turn_refuses_before_native_runner_or_progress_and_preserves_state(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    binary = store.root / "runtime" / "egin" / "egin"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"reviewed artifact bytes")
    _receipt(store, binary, patched=True)
    original = {"id": "session", "messages": [{"role": "assistant", "tool_calls": [
                {"id": "legacy-call", "type": "function", "function": {"name": "amazonia__propose",
                 "arguments": RAW}}]}],
                "events": [], "status": "idle", "archives": []}
    store.put("egin_sessions", "session", original)
    before = store.path("egin_sessions", "session").read_bytes()
    monkeypatch.setattr(egin_runtime, "model_settings", lambda _: ({"model": "fixture"}, {}))
    calls = []
    progress = []

    def ping() -> str:
        """Fixture capability."""
        return "pong"

    session = egin_runtime.EginSession(store, "session", "ollama-local:fixture", "", [ping],
                                        runner=lambda *args, **kwargs: calls.append(args))
    with pytest.raises(Blocked) as error:
        session.turn("continue", progress=lambda *args: progress.append(args))
    assert str(error.value) == REFUSAL
    assert calls == [] and progress == []
    assert store.path("egin_sessions", "session").read_bytes() == before
