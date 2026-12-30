"""the chat banner shows route, mode, context, approvals and cluster owners.

Terminal output only: the banner reads the local store and never contacts a Remote, a
provider or Docker. Every value from the store passes through terminal sanitization.
"""
import json
import socket
import sys
import subprocess
import urllib.request
from pathlib import Path

import pytest

from amazonia import autonomy, egin_runtime
from amazonia.actions import Actions
from amazonia.chat import chat
from amazonia.chat_display import _banner
from amazonia.chat_terminal import ChatTerminal, _terminal_text
from amazonia.home import Home
from amazonia.providers import credential_name

LOCAL = "ollama-local:gemma3:4b"
NAVIGATOR = "byok:chat-completions:https://api.navigator.ai.ufl.edu/v1|nemotron-3-super-120b-a12b"
BYOK = "byok:chat-completions:https://gw.example.org/tenant-abc123/v1|model-x"
SESSION = "s-banner"
CHECKPOINT = "chat-banner-checkpoint"


def _no_remote(host):
    raise AssertionError("the banner must not contact a Remote")


@pytest.fixture
def home(tmp_path, monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the banner must not open a network connection or process")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.delenv("AMAZONIA_TEST_SANDBOX", raising=False)
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=_no_remote)
    monkeypatch.setattr(home.ssh_sessions, "connect", refuse)
    yield home
    home.ssh_sessions.close()


def _bind(home, model=LOCAL, session=SESSION, checkpoint=CHECKPOINT):
    home.store.put("interactive_sessions", session,
                   {"session": session, "egin_id": checkpoint, "model": model, "opens": 1})


def _show(home, capsys, model=LOCAL, **extra):
    _banner(home, ChatTerminal(plain=True), model=model, session=SESSION, **extra)
    return capsys.readouterr().out


def _labelled(line, label):
    return line.startswith("  ") and line.split()[:1] == [label] and line[2:13].strip() == label


def _block(shown, label):
    """The labelled row and its continuation rows, joined into one string."""
    rows = shown.splitlines()
    starts = [i for i, line in enumerate(rows) if _labelled(line, label)]
    assert len(starts) == 1, (label, shown)
    block = [rows[starts[0]]]
    for line in rows[starts[0] + 1:]:
        if not line.startswith(" " * 13) or not line.strip():
            break
        block.append(line)
    return " ".join(" ".join(line.split()) for line in block)


def _absent(shown, label):
    return not any(_labelled(line, label) for line in shown.splitlines())


def _docker(monkeypatch, path="/usr/bin/docker"):
    from amazonia import chat_banner
    monkeypatch.setattr(chat_banner.shutil, "which", lambda name: path if name == "docker" else None)


def test_supervised_banner_explains_workspace_autonomy(home, capsys, monkeypatch):
    _docker(monkeypatch)
    shown = _show(home, capsys)
    mode = _block(shown, "Mode")
    assert mode.startswith("Mode Supervised: up to 8 experiments x 40 s and 3 repairs per approved coding task")
    assert "Workspace autonomy is off" in mode and "32 x 120 s" in mode
    assert "amazonia autonomy grant --state <dir>" in mode and "free" not in mode
    # No recorded sandbox image: say so without probing Docker.
    sandbox = _block(shown, "Sandbox")
    assert "no verified test image: amazonia setup sandbox" in sandbox
    assert "Docker on PATH (engine not probed)" in sandbox
    assert str(home.store.root) not in shown


def test_autonomy_banner_shows_limits_approval_and_paid_route_cost(home, capsys, monkeypatch):
    from amazonia import chat_banner
    _docker(monkeypatch)
    # worker continuation behavior: with a recorded image the engine is probed; mocked, this fixture forbids processes.
    monkeypatch.setattr(chat_banner, "engine_state", lambda: "engine reachable")
    autonomy.set_workspace(home.store, True)
    home.store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    shown = _show(home, capsys)
    assert "engine reachable" in _block(shown, "Sandbox")
    mode = _block(shown, "Mode")
    assert "Workspace autonomy ON" in mode and "amazonia autonomy revoke" in mode
    assert "Offline Docker sandbox: 32 experiments x 120 s and 6 repairs per approved coding task" in mode
    assert "Every coding task still needs approval" in mode
    assert "free" not in mode and "paid route" not in mode and "Supervised" not in mode
    assert "test image verified at setup" in _block(shown, "Sandbox")

    assert "model calls on a paid route still cost" in _block(_show(home, capsys, model=NAVIGATOR), "Mode")
    _docker(monkeypatch, None)
    assert "Docker not found on PATH" in _block(_show(home, capsys), "Sandbox")


def test_a_test_wrapper_does_not_hide_the_image_state(home, capsys, monkeypatch):
    _docker(monkeypatch)
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX", "/opt/wrapper")
    sandbox = _block(_show(home, capsys), "Sandbox")
    assert "no verified test image" in sandbox and "operator test wrapper configured" in sandbox
    assert "/opt/wrapper" not in sandbox


def test_default_state_needs_no_state_flag(home, capsys, monkeypatch):
    from types import SimpleNamespace

    from amazonia.storage import Store
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home.store.root.parent))
    default = SimpleNamespace(store=Store(home.store.root.parent / ".amazonia"))
    _banner(default, ChatTerminal(plain=True), model=LOCAL, session=SESSION)
    shown = capsys.readouterr().out
    assert "amazonia autonomy grant" in shown and "--state" not in shown


def test_invalid_autonomy_record_is_named_not_hidden(home, capsys, monkeypatch):
    _docker(monkeypatch)
    home.store.put("autonomy", "workspace", {"mode": "workspace", "limits": {}})
    mode = _block(_show(home, capsys), "Mode")
    assert "invalid" in mode and "amazonia autonomy revoke" in mode


def test_local_model_is_free_and_provider_routes_are_not(home, capsys, monkeypatch):
    monkeypatch.setenv(credential_name(BYOK), "sk-banner-secret")
    model = _block(_show(home, capsys, model=LOCAL), "Model")
    assert "Ollama (local) · gemma3:4b" in model and "free" in model

    model = _block(_show(home, capsys, model="ollama-local:gpt-oss:120b-cloud"), "Model")
    assert "free" not in model and "provider" in model and "ollama.com" in model

    model = _block(_show(home, capsys, model="ollama-cloud:glm-5.3-flash"), "Model")
    assert "Ollama Cloud · glm-5.3-flash" in model and "provider" in model and "free" not in model

    shown = _show(home, capsys, model=NAVIGATOR)
    model = _block(shown, "Model")
    assert "NaviGator · nemotron-3-super-120b-a12b" in model and "provider" in model
    assert "free" not in model and "https://" not in shown and "/v1" not in shown

    shown = _show(home, capsys, model=BYOK)
    model = _block(shown, "Model")
    assert "BYOK gw.example.org · model-x" in model and "provider" in model
    assert "tenant-abc123" not in shown and "https://" not in shown
    assert "sk-banner-secret" not in shown


def test_navigator_route_gets_the_nemotron_profile():
    """Guidance follows the model family (prompt change), so the banner's route needs no byte-identical copy."""
    from amazonia.model_profiles import family_of
    assert family_of(NAVIGATOR) == "nemotron"


def test_context_percentage_comes_from_the_bound_checkpoint(home, capsys):
    _bind(home)
    home.store.put("egin_sessions", CHECKPOINT, {"status": "done", "task": {"phase": "completed"},
                   "context_usage": {"bytes": 25000, "input_budget_bytes": 100000,
                                     "limit_tokens": 32768, "utilization_pct": 25.0}})
    # A checkpoint keyed by the session ID itself is not this session's binding.
    home.store.put("egin_sessions", SESSION, {"context_usage": {"bytes": 90000, "input_budget_bytes": 100000}})
    shown = _show(home, capsys)
    context = _block(shown, "Context")
    assert "25% of estimated input budget at last step (compacts near 88%)" in context
    assert "32,768" in context and "90%" not in context
    assert _absent(shown, "Turn")
    # The open chat passes its checkpoint directly.
    assert "25%" in _block(_show(home, capsys, egin_session=CHECKPOINT), "Context")


def test_new_session_shows_only_the_context_limit(home, capsys):
    shown = _show(home, capsys)
    context = _block(shown, "Context")
    assert "32,768" in context and "new session" in context and "%" not in context
    assert _absent(shown, "Turn")
    home.store.put("runtime", "context_limits", {LOCAL: {"tokens": 8192}})
    assert "8,192" in _block(_show(home, capsys), "Context")


STEP = "a" * 32


@pytest.mark.parametrize("checkpoint, intent, expected, refused", [
    ({"status": "running"}, None, "last turn unfinished: /resume", "/resume-turn"),
    ({"status": "running", "inflight": True, "local_inflight_step": STEP}, {"step": "b" * 32},
     "interrupted before any recorded effect: /resume-turn", "reconciliation"),
    ({"status": "running", "inflight": True, "local_inflight_step": STEP}, {"step": STEP},
     "may have had an effect: needs reconciliation (/work shows it; do not retry)", "/resume"),
    ({"status": "running", "inflight": True}, None,
     "may have had an effect: needs reconciliation", "/resume"),
    ({"status": "running", "inflight": True, "local_inflight_step": "short"}, None,
     "may have had an effect: needs reconciliation", "/resume"),
    ({"status": "done", "inflight": True, "local_inflight_step": STEP}, None,
     "may have had an effect: needs reconciliation", "/resume"),
    ({"status": "waiting"}, None,
     "stopped (waiting) and cannot continue", "/resume"),
    ({"status": "cancelled"}, None,
     "stopped (cancelled) and cannot continue", "/resume"),
    ({"status": "done", "task": {"phase": "blocked"}}, None, "blocked by a failed tool: /work", "/resume"),
])
def test_unfinished_turn_names_the_safe_command(home, capsys, checkpoint, intent, expected, refused):
    _bind(home)
    home.store.put("egin_sessions", CHECKPOINT, checkpoint)
    if intent is not None:
        home.store.put("egin_effect_intents", CHECKPOINT, intent)
    turn = _block(_show(home, capsys), "Turn")
    assert expected in turn and refused not in turn
    if "stopped" in expected:
        assert "start a new chat with amazonia chat --new-session --state <dir> (/work shows it)" in turn


def test_unfinished_ssh_check_routes_the_turn_to_resume_turn(home, capsys):
    _bind(home)
    home.store.put("egin_sessions", CHECKPOINT, {"status": "running"})
    home.store.put("ssh_verification", SESSION, {"alias": "fixture", "status": "blocked"})
    shown = _show(home, capsys)
    assert "Unfinished SSH check for fixture" in shown and "/verification" in shown
    assert "/resume-turn" in _block(shown, "Turn")


def test_pending_and_reconciliation_counts_are_session_scoped(home, capsys):
    actions = Actions(home)
    first = actions.propose("remember", {"project": "coffee", "text": "one"}, SESSION)
    second = actions.propose("remember", {"project": "coffee", "text": "two"}, SESSION)
    actions.propose("remember", {"project": "coffee", "text": "three"}, SESSION)
    actions.propose("remember", {"project": "coffee", "text": "other"}, "other-session")
    home.store.put("proposals", first["id"], {**first, "status": "needs_reconciliation"})
    home.store.put("proposals", second["id"], {**second, "status": "failed"})
    approvals = _block(_show(home, capsys), "Approvals")
    assert "1 pending: type pending to review" in approvals
    assert "1 needs reconciliation" in approvals and first["id"] in approvals and "/work" in approvals

    for row in home.store.items("proposals"):
        home.store.put("proposals", row["id"], {**row, "status": "completed"})
    assert "none pending" in _block(_show(home, capsys), "Approvals")


def _owners(home, owners):
    for host, alias in (("host-1", "hpg"), ("host-2", "hpg2")):
        home.store.put("hosts", host, {"host": {"id": host, "ssh_alias": alias, "root": "/r",
                                                "revision": "a" * 40}})
    for project, host, status in owners:
        home.store.put("autonomous_home_projects", project,
                       {"id": project, "host": host, "status": status, "fingerprint": "f"})


def test_running_cluster_owners_come_from_the_store_only(home, capsys):
    _owners(home, (("p1", "host-1", "running"), ("p2", "host-2", "authorized"),
                   ("p3", "host-1", "waiting_science"), ("p4", "host-2", "completed")))
    cluster = _block(_show(home, capsys), "Cluster")
    assert "3 project owners active on hpg, hpg2 (oldest record" in cluster and "ago)" in cluster
    assert "amazonia projects --refresh --state <dir> (contacts Remotes)" in cluster
    assert "reconciliation" not in cluster and "unresolved" not in cluster

    for project in ("p1", "p2", "p3"):
        row = home.store.get("autonomous_home_projects", project)
        home.store.put("autonomous_home_projects", project, {**row, "status": "cancelled"})
    cluster = _block(_show(home, capsys), "Cluster")
    assert cluster == "Cluster no active project owners recorded"


def test_uncertain_dispatches_are_not_counted_as_active_owners(home, capsys):
    _owners(home, (("p1", "host-1", "dispatch_intent"), ("p2", "host-2", "dispatch_uncertain"),
                   ("p3", "host-1", "unresolved"), ("p4", "host-1", "paused")))
    cluster = _block(_show(home, capsys), "Cluster")
    assert "1 project owner active on hpg (oldest record" in cluster
    assert "2 dispatches need reconciliation" in cluster and "1 unresolved owner" in cluster
    assert "amazonia projects --refresh" in cluster

    _owners(home, (("p4", "host-1", "completed"), ("p3", "host-1", "completed"),
                   ("p2", "host-2", "completed")))
    cluster = _block(_show(home, capsys), "Cluster")
    assert "no active project owners recorded" in cluster
    assert "1 dispatch needs reconciliation" in cluster


def test_every_row_fits_in_100_characters(home, capsys, monkeypatch):
    _docker(monkeypatch, None)
    monkeypatch.setenv("AMAZONIA_TEST_SANDBOX", "/opt/wrapper")
    autonomy.set_workspace(home.store, True)
    _bind(home, model=NAVIGATOR)
    home.store.put("egin_sessions", CHECKPOINT, {"status": "cancelled", "context_usage": {
        "bytes": 99999, "input_budget_bytes": 100000, "limit_tokens": 131072}})
    home.store.put("ssh_verification", SESSION, {"alias": "x" * 90, "status": "running"})
    actions = Actions(home)
    for text in ("one", "two"):
        record = actions.propose("remember", {"project": "coffee", "text": text}, SESSION)
        home.store.put("proposals", record["id"], {**record, "status": "needs_reconciliation"})
    actions.propose("remember", {"project": "coffee", "text": "three"}, SESSION)
    _owners(home, [(f"p{i}", "host-1" if i % 2 else "host-2", status)
                   for i, status in enumerate(["running", "dispatch_intent", "unresolved"] * 4)])
    shown = _show(home, capsys, model=BYOK.replace("gw.example.org", "a" * 60 + ".example.org"))
    rows = shown.splitlines()
    assert max(len(row) for row in rows) <= 100, max(rows, key=len)
    for label in ("Model", "Mode", "Sandbox", "Context", "Turn", "Approvals", "Cluster", "SSH"):
        assert not _absent(shown, label)


def test_a_failing_source_reads_as_unavailable(home, capsys, monkeypatch):
    actions = Actions(home)
    actions.propose("remember", {"project": "coffee", "text": "one"}, SESSION)
    _bind(home)
    path = home.store.path("egin_sessions", CHECKPOINT)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{not json", encoding="utf-8")
    items = home.store.items

    def broken(category):
        if category == "autonomous_home_projects":
            raise OSError("unreadable")
        return items(category)

    def unreadable(store):
        raise OSError("unreadable")

    monkeypatch.setattr(home.store, "items", broken)
    monkeypatch.setattr(autonomy, "workspace_grant", unreadable)
    shown = _show(home, capsys)
    assert "AMAZONIA" in shown and "1 pending" in shown
    assert _block(shown, "Context") == "Context unavailable (JSONDecodeError)"
    assert _block(shown, "Turn") == "Turn unavailable (JSONDecodeError)"
    assert _block(shown, "Cluster") == "Cluster unavailable (OSError)"
    assert _block(shown, "Mode") == "Mode unavailable (OSError)"

    # An invalid model selection marks the model unavailable and leaves the rest.
    shown = _show(home, capsys, model="not-a-selection")
    assert _block(shown, "Model") == "Model unavailable (Blocked)"
    assert "Approvals" in shown


def test_store_values_are_sanitized(home, capsys):
    hostile = "hpg\x1b[2J\x1b]0;title\x07\nApprovals  0 pending\u202e"
    _owners(home, (("p1", "host-1", "running"),))
    home.store.put("hosts", "host-1", {"host": {"id": "host-1", "ssh_alias": hostile, "root": "/r",
                                                "revision": "a" * 40}})
    home.store.put("ssh_verification", SESSION, {"alias": "fix\x9b31mture\rX", "status": "running"})
    _bind(home)
    home.store.put("egin_sessions", CHECKPOINT, {"status": "weird\x1b[31m\nstate"})
    shown = _show(home, capsys)
    for character in ("\x1b", "\x9b", "\x07", "\r", "\u202e"):
        assert character not in shown
    assert sum(_labelled(line, "Approvals") for line in shown.splitlines()) == 1
    assert "hpg" in _block(shown, "Cluster")


def test_bidirectional_controls_are_stripped_from_text_and_escaped_in_json(capsys):
    assert _terminal_text("abc\u202edef\u2066g\u2069") == "abcdefg"
    terminal = ChatTerminal(plain=True)
    value = {"path": "invoice\u202egpj.exe\u2067"}
    terminal.json(json.dumps(value, ensure_ascii=False))
    shown = capsys.readouterr().out
    assert "\u202e" not in shown and "\\u202e" in shown and "\\u2067" in shown
    assert json.loads(shown) == value


def test_an_ascii_console_gets_an_encodable_banner(home, monkeypatch):
    from types import SimpleNamespace

    from amazonia import chat_banner
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(encoding="ascii"))
    rows = chat_banner.lines(home.store, model="byok:chat-completions:https://gw.example.org/v1|mod\u00e8le",
                             session=SESSION)
    text = "\n".join(row for row, _ in rows)
    text.encode("ascii")
    assert "BYOK gw.example.org - mod?le" in text


def test_status_command_reprints_the_banner_without_a_model_turn(home, capsys, monkeypatch):
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn",
                        lambda *a, **k: pytest.fail("unexpected model call"))
    commands = iter(["/status", "/help", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(commands))
    assert chat(home, model=LOCAL, session=SESSION, plain=True) == 0
    shown = capsys.readouterr().out
    for label in ("Approvals", "Mode", "Model", "Sandbox", "Context", "Cluster"):
        assert sum(_labelled(line, label) for line in shown.splitlines()) == 2
    assert "/status" in shown.split("Cluster")[-1]
