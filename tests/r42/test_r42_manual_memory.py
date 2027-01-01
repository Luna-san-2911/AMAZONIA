"""Manual memory approval compatibility and bounded scoped reads."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.events import EventBus, Observer
from amazonia.home import Home
from amazonia.notes import apply
from amazonia.scoped_files import BackendUnavailable, ScopedDirectory
from amazonia.storage import Blocked, digest
from amazonia.tool_errors import ToolError
from amazonia.user_turn import OUTSIDE_RESULTS, record_user_turn


def _home(tmp_path):
    return Home(tmp_path / "state", tmp_path / "vault")


def _unavailable(*args, **kwargs):
    raise BackendUnavailable("Memory storage is unavailable")


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "signed-legacy"])
def test_remember_uses_exact_unavailable_fallback_and_keeps_approval(legacy, tmp_path, monkeypatch):
    from amazonia import notes
    from amazonia.presentation import describe

    home = _home(tmp_path)
    actions = Actions(home)
    signed = json.loads((Path(__file__).parents[1] / "r41" / "fixtures" / "signed_proposals.json")
                        .read_text(encoding="utf-8"))["remember/standard"]
    parameters = signed["parameters"]
    monkeypatch.setattr(notes, "ScopedDirectory", _unavailable)
    if legacy:
        proposal = {**signed, "id": "p-signed-legacy", "fingerprint": digest(signed),
                    "status": "pending", "created_at": time.time()}
        home.store.put("proposals", proposal["id"], proposal)
    else:
        record_user_turn(home.store, "replay", "Please remember the established inputs.")
        proposal = actions.propose("remember", parameters, "replay")
    captured = json.loads((Path(__file__).parents[1] / "r41" / "fixtures" / "action_summaries.json")
                          .read_text(encoding="utf-8"))["remember/standard"]["full"]
    expected_display = captured.replace("p-example", proposal["id"]).replace(
        "f" * 20, proposal["fingerprint"][:20])
    assert describe(proposal) == expected_display
    assert proposal["parameters"] == parameters
    assert proposal["fingerprint"] == digest(signed)
    result = actions.execute(proposal["id"], "replay", proposal["fingerprint"])
    assert result["id"].startswith("user-")
    stored = home.store.get("proposals", proposal["id"])
    assert stored["status"] == "completed" and stored["parameters"] == parameters
    assert stored["fingerprint"] == proposal["fingerprint"]
    assert "Remember the established inputs." in home.vault.retrieve("repo-1")


@pytest.mark.parametrize("details", [{}, {"availability": "unsafe"}])
def test_remember_scope_refusal_never_uses_legacy_fallback(details, tmp_path, monkeypatch):
    from amazonia import notes

    home = _home(tmp_path)
    actions = Actions(home)
    monkeypatch.setattr(notes, "check", lambda *a, **k: None)
    p = actions.propose("remember", {"project": "repo-1", "text": "Safe note"}, "s")
    monkeypatch.setattr(notes, "apply", lambda *a, **k: (_ for _ in ()).throw(
        ToolError("OPERATION_BLOCKED", "Scoped memory refused", **details)))
    monkeypatch.setattr(home, "remember", lambda *a: pytest.fail("legacy fallback ran"))
    with pytest.raises(ToolError, match="Scoped memory refused"):
        actions.execute(p["id"], "s", p["fingerprint"])


def test_remember_uncertain_write_never_uses_legacy_fallback(tmp_path, monkeypatch):
    from amazonia import notes

    home = _home(tmp_path)
    actions = Actions(home)
    monkeypatch.setattr(notes, "check", lambda *a, **k: None)
    p = actions.propose("remember", {"project": "repo-1", "text": "Safe note"}, "s")
    monkeypatch.setattr(notes, "apply", lambda *a, **k: (_ for _ in ()).throw(
        ToolError("OPERATION_BLOCKED", "Memory write needs reconciliation")))
    monkeypatch.setattr(home, "remember", lambda *a: pytest.fail("legacy fallback ran"))
    with pytest.raises(ToolError, match="needs reconciliation"):
        actions.execute(p["id"], "s", p["fingerprint"])


@pytest.fixture
def scoped_backend(tmp_path):
    try:
        scope = ScopedDirectory(tmp_path, ())
    except BackendUnavailable as exc:
        pytest.skip(str(exc))
    else:
        scope.close()


def test_scoped_memory_reads_index_exact_revision_rank_and_links(tmp_path, scoped_backend):
    home = _home(tmp_path)
    record_user_turn(home.store, "read-session", "Read the scoped notes.")
    saved = apply(home.vault, {"project": "repo-1", "name": "palette", "type": "preference",
                               "description": "Figure palette",
                               "text": "Use viridis for figures. [[legend]] [[palette]]"})
    legend = apply(home.vault, {"project": "repo-1", "name": "legend", "type": "project",
                                "description": "Figure legend", "text": "Label each group."})
    figures = apply(home.vault, {"project": "repo-1", "name": "figures", "type": "project",
                                 "description": "Figure notes", "text": "See [[palette|colors]]."})
    apply(home.vault, {"project": "other", "name": "palette", "type": "preference",
                       "description": "Other palette", "text": "Use cividis for figures. [[palette]]"})
    read_context = next(fn for fn in create_tools(home, Actions(home), "read-session")
                        if fn.__name__ == "read_context")
    index = read_context("notes", "repo-1", "memory:index")
    assert home.store.get(OUTSIDE_RESULTS, "read-session")["source"] == "user_note"
    assert f"palette@{saved['revision']} (preference)" in index["index"]
    assert index["unreadable"] == [] and index["unreadable_omitted"] == 0
    exact = read_context("notes", "repo-1", f"memory:palette@{saved['revision']}")
    assert exact["text"] == "Use viridis for figures. [[legend]] [[palette]]"
    assert exact["revision"] == saved["revision"]
    ranked = read_context("notes", "repo-1", "memory:rank:viridis")
    assert "Use viridis" in ranked and "Use cividis" not in ranked
    with pytest.raises(ToolError):
        read_context("notes", "repo-1", f"memory:palette@{'0' * 64}")
    assert read_context("notes", "repo-1", "memory:links:" + saved["path"]).splitlines() == [
        "Source: " + saved["path"], "Outgoing links", legend["path"], "Backlinks", figures["path"],
    ]
    with pytest.raises(ToolError):
        read_context("notes", "repo-1", "memory:links:Projects/other/_AMAZONIA/Memory/palette.md")

    shared = apply(home.vault, {"project": "", "name": "shared-style", "type": "preference",
                                "description": "Shared style", "text": "Use a restrained palette."})
    shared_read = read_context("notes", "", "memory:rank:restrained")
    assert "shared-style@" + shared["revision"] in shared_read


def test_legacy_queries_and_related_sources_exclude_managed_memory(tmp_path, scoped_backend):
    home = _home(tmp_path)
    record_user_turn(home.store, "read-session", "Read the scoped notes.")
    legacy = home.remember("repo-1", "historical memory [[field-notes]]")
    legacy_path = Path(legacy["note"]).as_posix()
    (home.vault.root / "Projects/repo-1/Observations/field-notes.md").write_text("field protocol")
    project_note = apply(home.vault, {"project": "repo-1", "text": "PRIVATEPROJECT"})
    shared_note = apply(home.vault, {"project": "", "text": "PRIVATESHARED"})
    read_context = next(fn for fn in create_tools(home, Actions(home), "read-session")
                        if fn.__name__ == "read_context")

    for query in ("memory", "catalog", "search:0:historical", "rank:historical", "path:" + legacy_path):
        assert legacy_path in read_context("notes", "repo-1", query)
    assert "field-notes.md" in read_context("notes", "repo-1", "links:" + legacy_path)
    for project, marker, note in (("repo-1", "PRIVATEPROJECT", project_note), ("", "PRIVATESHARED", shared_note)):
        for query in ("catalog", "search:0:" + marker, "rank:" + marker):
            assert marker not in read_context("notes", project, query)
        with pytest.raises(Blocked):
            read_context("notes", project, "path:" + note["path"])
        assert home.vault.related_sources(project, marker) == ""
        assert marker in read_context("notes", project, f"memory:{note['name']}@{note['revision']}")["text"]
    legacy_links = read_context("notes", "repo-1", "links:" + project_note["path"])
    assert "outside the current active link index" in legacy_links


def _staged_binary(tmp_path):
    import os
    from amazonia import egin_runtime as runtime
    from amazonia.storage import Store

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    try:
        return runtime.verified_transport_binary(Store(Path(source)))
    except Blocked:
        if os.environ.get("AMAZONIA_REQUIRE_TRANSPORT_PROOF") == "1":
            raise
        pytest.skip("verified source-built Egin transport artifact is required")


def _register_transport(store, binary, sha):
    from amazonia import egin_runtime as runtime
    from amazonia.egin_patch_identity import TRANSPORT_PATCHSET

    store.put("runtime", "egin", {"path": str(binary), "sha256": sha,
                                   "revision": runtime.EGIN_REVISION,
                                   "source_patchset": TRANSPORT_PATCHSET})


@pytest.mark.parametrize("encoding", ["candidate", "partial", "duplicate-action"],
                         ids=["split-valid-arguments", "partial-json", "duplicate-action"])
def test_native_candidate_arguments_are_quarantined_before_checkpoint_and_replay(tmp_path, monkeypatch,
                                                                                mock_provider, encoding):
    from amazonia import egin_runtime as runtime

    binary, sha = _staged_binary(tmp_path)
    settings, credentials = runtime.model_settings("ollama-local:r42-fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, credentials))

    quote = "SYNTHETIC-R42-QUOTE-do-not-retain-this-fragment"
    credential = "sk-r42SyntheticCredentialSentinel000000000000"
    arguments = {"action": "memory_candidate", "parameters": {
        "project": "repo-1", "name": "palette", "type": "preference",
        "description": "The lab prefers viridis.", "text": "The lab prefers viridis.",
        "why": "Supported by " + quote, "support": {"start": 0, "end": 8},
        "unexpected": credential,
    }}
    raw = json.dumps(arguments)
    malformed = encoding != "candidate"
    if encoding == "partial":
        raw = raw[:-1]
    elif encoding == "duplicate-action":
        raw = raw[:-1] + ', "action": "remember"}'
    mock_provider.replies.extend([[("amazonia__propose", raw),
                                   ("amazonia__inspect_status", {"scope": "overview"})],
                                  "Candidate refused."])
    home = _home(tmp_path)
    _register_transport(home.store, binary, sha)
    session = runtime.EginSession(home.store, "native-candidate", "ollama-local:r42-fixture", "",
                                  create_tools(home, Actions(home), "native-candidate"))
    displayed = []
    from amazonia.process import run
    spooled = []

    def capture(*args, **kwargs):
        response = run(*args, **kwargs)
        spooled.extend((response.stdout, response.stderr))
        return response

    session.runner = capture
    reply = session.turn("Use a synthetic preference for this test.", timeout=60, max_steps=4,
                         progress=Observer(EventBus("native-candidate", displayed.append)))
    checkpoint = home.store.get("egin_sessions", "native-candidate")
    retained = json.dumps(checkpoint["messages"], ensure_ascii=False)
    native_events = json.dumps(checkpoint["events"], ensure_ascii=False)
    assert reply["text"] == "Candidate refused."
    assert quote not in retained and credential not in retained
    assert quote not in native_events and credential not in native_events
    assert quote not in "".join(spooled) and credential not in "".join(spooled)
    outbound = json.dumps(mock_provider.requests[1]["messages"], ensure_ascii=False)
    assert quote not in outbound and credential not in outbound
    expected = {"action": "__invalid_arguments__" if malformed else "memory_candidate", "parameters": {}}
    assert expected["action"] in json.dumps(checkpoint["events"])
    assert quote not in json.dumps(displayed) and credential not in json.dumps(displayed)
    assert not any(event.get("type") == "tool_started" and event.get("name") == "propose"
                   for event in displayed)
    assert quote not in json.dumps(home.store.items("tool_receipts"))
    assert credential not in json.dumps(home.store.items("tool_receipts"))
    assistant = next(message for message in checkpoint["messages"]
                     if message.get("role") == "assistant" and message.get("tool_calls"))
    calls = assistant["tool_calls"]
    assert len(calls) == 2 and calls[0]["id"] != calls[1]["id"]
    results = [message for message in checkpoint["messages"] if message.get("role") == "tool"]
    assert {message["tool_call_id"] for message in results} == {call["id"] for call in calls}
    assert all("memory_candidate" not in result["content"] for result in results)
    assert not list(home.store.items("proposals"))
    assert not (home.vault.root / "Projects" / "repo-1" / "_AMAZONIA" / "Memory").exists()
    traces = json.dumps(home.store.items("egin_step_log"), ensure_ascii=False)
    assert quote not in traces and credential not in traces


def test_authenticated_live_candidate_handoff_is_ephemeral_and_scrubbed(tmp_path, monkeypatch,
                                                                       mock_provider):
    from amazonia import egin_bridge, egin_runtime as runtime
    from amazonia.process import run

    binary, sha = _staged_binary(tmp_path)
    settings, credentials = runtime.model_settings("ollama-local:r42-fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, credentials))

    quote = "SYNTHETIC-R42-LIVE-QUOTE-do-not-retain-this-fragment"
    credential = "sk-r42LiveSyntheticCredential000000000000000"
    raw = json.dumps({"action": "memory_candidate", "parameters": {
        "project": "repo-1", "name": "palette", "type": "preference",
        "description": "The lab prefers viridis.", "text": "The lab prefers viridis.",
        "why": "Supported by " + quote, "support": {"start": 0, "end": 8},
        "extra": credential,
    }})
    mock_provider.replies.extend([[('amazonia__propose', raw)], "Candidate saved."])
    home = _home(tmp_path)
    _register_transport(home.store, binary, sha)
    received = []
    original_init = egin_bridge.Capabilities.__init__

    def candidate_handoff(session, call_id, arguments):
        received.append((session, call_id, json.loads(json.dumps(arguments))))
        return {"accepted": True, "operation": "save", "project": "repo-1", "name": "palette",
                "revision": "0123456789abcdef", "line": "Memory: saved palette (preference, repo-1): Figure palette"}

    def init_with_candidate(self, functions, **kwargs):
        kwargs["candidate_handoff"] = candidate_handoff
        original_init(self, functions, **kwargs)

    monkeypatch.setattr(egin_bridge.Capabilities, "__init__", init_with_candidate)
    session = runtime.EginSession(home.store, "native-live-handoff", "ollama-local:r42-fixture", "",
                                  create_tools(home, Actions(home), "native-live-handoff"))
    spooled = []
    original_run = run

    def capture(*args, **kwargs):
        response = original_run(*args, **kwargs)
        spooled.extend((response.stdout, response.stderr))
        return response

    session.runner = capture
    displayed = []
    reply = session.turn("Use a synthetic preference for this test.", timeout=60, max_steps=4,
                         progress=Observer(EventBus("native-live-handoff", displayed.append)))
    checkpoint = home.store.get("egin_sessions", "native-live-handoff")
    persisted = json.dumps(checkpoint, ensure_ascii=False)
    assert reply["text"] == "Candidate saved."
    assert len(received) == 1
    assert received[0][0] == checkpoint["id"]
    assert received[0][1]
    assert received[0][2]["parameters"]["why"] == "Supported by " + quote
    assert received[0][2]["parameters"]["extra"] == credential
    for data in (persisted, "".join(spooled), json.dumps(displayed),
                 json.dumps(home.store.items("tool_receipts")),
                 json.dumps(home.store.items("egin_step_log")),
                 json.dumps(mock_provider.requests[1]["messages"])):
        assert quote not in data and credential not in data
    assert "Memory: saved palette" in persisted
    assert not list(home.store.items("proposals"))


def test_native_protected_route_writes_one_grounded_note_and_refuses_replay_without_retention(
        tmp_path, monkeypatch, mock_provider):
    from amazonia import egin_runtime as runtime
    from amazonia.chat_engine import ChatEngine
    from amazonia.process import run
    from amazonia.providers import byok_selection
    from amazonia.notes import read_all

    binary, sha = _staged_binary(tmp_path)
    selection = byok_selection("chat-completions", mock_provider.url + "/v1", "google/gemma-r42")
    settings, credentials = runtime.model_settings("ollama-local:r42-fixture")
    settings["provider"] = "gateway"
    settings["model"] = "google/gemma-r42"
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda model: (settings, credentials))
    monkeypatch.delenv("AMAZONIA_EGIN_CANDIDATE_ROUTE", raising=False)

    raw_input = "I prefer viridis palette for figures."
    quote = "SYNTHETIC-R42-QUOTE-do-not-retain-this-fragment"
    credential = "sk-r42SyntheticCredentialSentinel000000000000"
    good = {"action": "memory_candidate", "parameters": {
        "project": "repo-1", "name": "plot-palette", "type": "preference",
        "description": "Viridis palette for figures", "text": "Use viridis palette for figures.",
        "support": {"start": 0, "end": len(raw_input)},
    }}
    hostile = {"action": "memory_candidate", "parameters": {
        **good["parameters"], "why": "quoted evidence " + quote, "extra": credential,
    }}
    mock_provider.replies.extend([[('amazonia__propose', json.dumps(good)),
                                   ('amazonia__propose', json.dumps(hostile))], "Saved the preference."])
    home = _home(tmp_path)
    _register_transport(home.store, binary, sha)
    home.store.put("projects", "repo-1", {"id": "repo-1", "path": str(tmp_path)})
    home.store.put("session_focus", "native-live", {"project": "repo-1"})
    actions = Actions(home)
    session = runtime.EginSession(home.store, "native-live", selection, "",
                                  create_tools(home, actions, "native-live"), local_session=True)
    displayed, spooled = [], []
    original_run = run

    def capture(*args, **kwargs):
        response = original_run(*args, **kwargs)
        spooled.extend((response.stdout, response.stderr))
        return response

    session.runner = capture
    engine = ChatEngine(home, session, actions, "native-live")
    outcome = engine.run_turn(raw_input, EventBus("native-live", displayed.append))
    checkpoint = home.store.get("egin_sessions", "native-live")
    saved = read_all(home.vault, "repo-1")
    assert outcome.reply["text"] == "Saved the preference."
    assert len(saved) == 1 and saved[0]["name"] == "plot-palette"
    assert saved[0]["text"] == "Use viridis palette for figures."
    assert home.store.get("user_turns", "native-live")["auto_runs"] == 1
    assert not list(home.store.items("proposals"))
    assert not list(home.store.items("tool_receipts"))
    assert session._live_candidate_context is None
    native_results = [json.loads(message["content"]) for message in checkpoint["messages"]
                      if message.get("role") == "tool"]
    assert sum(result.get("accepted") is True for result in native_results) == 1
    assert sum(result.get("reason") == "candidate_refused" for result in native_results) == 1
    for data in (json.dumps(checkpoint, ensure_ascii=False), "".join(spooled), json.dumps(displayed),
                 json.dumps(home.store.items("egin_step_log"), ensure_ascii=False),
                 json.dumps(mock_provider.requests, ensure_ascii=False)):
        assert quote not in data and credential not in data
    assert raw_input in json.dumps(checkpoint["messages"], ensure_ascii=False)
    mock_provider.replies.append("Continuing with the saved note.")
    next_turn = engine.run_turn("Keep going from the previous note.")
    assert next_turn.reply["text"] == "Continuing with the saved note."
    assert len(mock_provider.requests) == 3
    assert home.note_lines["native-live"] == [
        "Memory: saved plot-palette (preference, repo-1): Viridis palette for figures"]
    assert "zero-based Unicode character offsets" in json.dumps(mock_provider.requests[0]["messages"])
    assert "zero-based Unicode character offsets" not in json.dumps(mock_provider.requests[-1]["messages"][-1:])
    assert "__handoff_result" not in json.dumps(mock_provider.requests)
    assert len(read_all(home.vault, "repo-1")) == 1


def test_default_native_artifact_retains_invalid_candidate_arguments_before_refusal(tmp_path, monkeypatch,
                                                                                    mock_provider):
    import os
    from amazonia import egin_runtime as runtime
    from amazonia.storage import Store

    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    if sha != "03cf8a07a6f13d11bdde82dc2bf985ebaed7a99a0d9fd2e487af5855ed9235ec":
        pytest.skip("legacy pinned Egin artifact is required")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    settings, credentials = runtime.model_settings("ollama-local:r42-fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, credentials))

    quote = "SYNTHETIC-R42-QUOTE-do-not-retain-this-fragment"
    credential = "sk-r42SyntheticCredentialSentinel000000000000"
    arguments = {"action": "memory_candidate", "parameters": {
        "project": "repo-1", "name": "palette", "type": "preference",
        "description": "The lab prefers viridis.", "text": "The lab prefers viridis.",
        "why": "Supported by " + quote, "support": {"start": 0, "end": 8},
        "unexpected": credential,
    }}
    mock_provider.replies.extend([("amazonia__propose", arguments), "Candidate refused."])
    home = _home(tmp_path)
    session = runtime.EginSession(home.store, "native-candidate", "ollama-local:r42-fixture", "",
                                  create_tools(home, Actions(home), "native-candidate"))
    reply = session.turn("Use a synthetic preference for this test.", timeout=60, max_steps=4)
    checkpoint = home.store.get("egin_sessions", "native-candidate")
    retained = json.dumps(checkpoint["messages"], ensure_ascii=False)
    native_events = json.dumps(checkpoint["events"], ensure_ascii=False)
    assert reply["text"] == "Candidate refused."
    assert quote in retained and credential in retained
    assert quote in native_events and credential in native_events
    assert not list(home.store.items("proposals"))
    assert not (home.vault.root / "Projects" / "repo-1" / "_AMAZONIA" / "Memory").exists()


def test_native_candidate_placeholder_replay_without_result_settles_without_callback(tmp_path, monkeypatch,
                                                                                     mock_provider):
    from amazonia import egin_runtime as runtime
    from amazonia.egin_bridge import Capabilities, bridge
    from amazonia.egin_step import _parse_step, step_environment
    from amazonia.process import run

    binary, sha = _staged_binary(tmp_path)
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    settings, credentials = runtime.model_settings("ollama-local:r42-fixture")
    settings["base_url"] = mock_provider.url + "/v1"
    runtime._agent_folder(tmp_path, settings, "Fixture instructions.")
    mock_provider.replies.append("No mutation.")
    dispatched = []

    def propose(action: str, parameters: dict) -> dict:
        """Record any replayed capability callback."""
        dispatched.append(action)
        return {}

    safe = json.dumps({"action": "memory_candidate", "parameters": {}})
    calls = [{"id": call_id, "type": "function",
              "function": {"name": "amazonia__propose", "arguments": safe}}
             for call_id in ("completed", "pending")]
    messages = [
        {"role": "user", "content": "Fixture user message."},
        {"role": "assistant", "content": "", "tool_calls": calls},
        {"role": "tool", "tool_call_id": "completed", "content": "Previous result."},
    ]
    caps = Capabilities([propose], allowed_calls=set())
    with bridge(caps) as (url, token):
        response = run([str(binary), "step", str(tmp_path)], cwd=tmp_path,
                       env=step_environment(credentials, url, token),
                       data=json.dumps({"id": "candidate-replay", "messages": messages, "calls": 1}) + "\n",
                       timeout=30)
    assert caps.dispatch_counts == (0, 0) and not dispatched
    result = _parse_step(response)
    assert result["status"] == "done"
    expected = {"status": "declined", "reason": "Automatic memory candidates are disabled."}
    for history in (result["messages"], mock_provider.requests[0]["messages"]):
        tools = [m for m in history if m["role"] == "tool"]
        assert [m["tool_call_id"] for m in tools] == ["completed", "pending"]
        assert tools[0]["content"] == "Previous result."
        assert json.loads(tools[1]["content"]) == expected
