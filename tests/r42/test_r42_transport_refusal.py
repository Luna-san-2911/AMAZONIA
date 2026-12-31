"""Artifact provenance and content-free legacy replay refusal."""
from __future__ import annotations

import base64
import json

import pytest

from amazonia import egin_runtime
from amazonia.egin_history_guard import REFUSAL, refuse_legacy_candidate_history
from amazonia.egin_install import transport_patchset
from amazonia.storage import Blocked, Store, checksum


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


def test_ordinary_pair_is_allowed_and_retained_archives_are_scanned(tmp_path):
    store = Store(tmp_path / "state")
    ordinary = {"messages": [
        {"role": "assistant", "tool_calls": [{"id": "ordinary", "type": "function",
         "function": {"name": "amazonia__propose", "arguments":
                      '{"action":"register_project","parameters":{"name":"x"}}'}}]},
        {"role": "tool", "tool_call_id": "ordinary", "content": "Approved for review."}],
        "events": [], "archives": []}
    refuse_legacy_candidate_history(store, "session", ordinary)

    payload = {"messages": [{"role": "assistant", "content": "memory_candidate"}]}
    archived = {"session": "session", "records": {"egin_sessions": {
        "raw": base64.b64encode(json.dumps(payload).encode()).decode()}}}
    store.put("archived_sessions", "archive-1", archived)
    with pytest.raises(Blocked, match="Saved Egin history"):
        refuse_legacy_candidate_history(store, "session", ordinary)

    store.put("context_scopes", "opaque-scope-key", {
        "messages": [], "archives": ["opaque-context-archive"]})
    store.put("context_archives", "opaque-context-archive", {
        "messages": [{"role": "tool", "content": "memory_candidate"}]})
    with pytest.raises(Blocked, match="Saved Egin history"):
        refuse_legacy_candidate_history(store, "session", ordinary)


def test_protected_turn_refuses_before_native_runner_or_progress_and_preserves_state(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    binary = store.root / "runtime" / "egin" / "egin"
    binary.parent.mkdir(parents=True)
    binary.write_bytes(b"reviewed artifact bytes")
    _receipt(store, binary, patched=True)
    original = {"id": "session", "messages": [{"role": "assistant", "content":
                '{"action":"memory_candidate","parameters":{"excerpt":"SYNTHETIC"}'}],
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
