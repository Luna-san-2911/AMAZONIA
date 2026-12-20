"""Home component contracts, no paid API calls or institutional SSH access."""
import io
import json
import socket
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import managed_code as managed, worker_models
from amazonia.process import Result
from amazonia.ssh_sessions import SSHProfile, SSHSessions, _auth, _execute
from amazonia.storage import Blocked, Store, read_json, write_json


class Terminal(io.StringIO):
    def isatty(self):
        return True


class Transport:
    def __init__(self):
        self.active = True
    def is_active(self):
        return self.active
    def is_authenticated(self):
        return self.active
    def close(self):
        self.active = False


@pytest.mark.parametrize("auth", ["key", "duo"])
def test_reuse_authenticated_transport_and_never_replay(tmp_path, auth):
    store = Store(tmp_path / "state")
    profile = SSHProfile("cluster", "hpc.example.org", "researcher",
                         str(tmp_path / "key"), auth)
    store.put("ssh_profiles", "cluster", asdict(profile))
    connections, commands = [], []
    def opener(profile):
        transport = Transport()
        connections.append(transport)
        return transport
    def execute(t, argv, data, timeout, limit):
        commands.append(argv)
        return Result(0, "researcher\n" if argv == ["whoami"] else "42", "")
    manager = SSHSessions(store, opener=opener, executor=execute)
    with pytest.raises(Blocked, match="unavailable"):
        manager.request("cluster", ["sbatch"])
    manager.connect("cluster")
    manager.connect("cluster")
    assert len(connections) == 1
    assert manager.request("cluster", ["squeue"]).stdout == "42"
    assert manager.inventory()[0]["connected"]
    connections[0].active = False
    with pytest.raises(Blocked, match="unavailable"):
        manager.request("cluster", ["sbatch"])
    assert commands == [["whoami"], ["squeue"]]
    assert len(connections) == 1
    manager.connect("cluster")
    assert len(connections) == 2
    manager.close()
    assert not manager.inventory()[0]["connected"]


@pytest.mark.parametrize(("failure", "message"), [
    (TimeoutError(), "timed out before authentication"),
    (ConnectionRefusedError(), "was refused"),
    (socket.gaierror(), "Cannot resolve the SSH hostname"),
])
def test_ssh_connection_reports_pre_authentication_failure(tmp_path, monkeypatch, failure, message):
    pytest.importorskip("paramiko")
    store = Store(tmp_path / "state")
    profile = SSHProfile("site", "hpc.example.org", "researcher", str(tmp_path / "key"), "key", 2222)
    store.put("ssh_profiles", profile.alias, asdict(profile))
    monkeypatch.setattr(sys, "stdin", Terminal())

    def fail_connection(address, *, timeout):
        assert address == (profile.hostname, profile.port)
        raise failure

    monkeypatch.setattr(socket, "create_connection", fail_connection)
    manager = SSHSessions(store)
    with pytest.raises(Blocked, match=message) as exc:
        manager.connect(profile.alias)
    assert "port 2222" in str(exc.value)
    assert not manager.inventory()[0]["connected"]


def test_ssh_keeps_confirmed_remote_error_when_stdin_closes_early():
    def reject_stdin(_):
        raise OSError("channel closed")

    errors = [b"python: No such file or directory"]
    channel = SimpleNamespace(
        settimeout=lambda _: None, exec_command=lambda _: None, sendall=reject_stdin,
        recv_ready=lambda: False, recv=lambda _: b"", recv_stderr_ready=lambda: bool(errors),
        recv_stderr=lambda _: errors.pop(), exit_status_ready=lambda: True,
        closed=True, recv_exit_status=lambda: 127, close=lambda: None,
    )
    transport = SimpleNamespace(open_session=lambda **_: channel, is_active=lambda: True)
    assert _execute(transport, ["python"], "request", 1, 200) == Result(
        127, "", "python: No such file or directory")


def test_duo_only_after_partial_key_auth(tmp_path):
    class Partial:
        authenticated = False
        calls = []
        def is_authenticated(self):
            return self.authenticated
        def auth_publickey(self, user, key):
            self.calls.append("key")
            return ["keyboard-interactive"]
        def auth_interactive(self, user, handler):
            self.calls.append("mfa")
            self.authenticated = True
    transport = Partial()
    profile = SSHProfile("site", "hpc.example.org", "researcher",
                         str(tmp_path / "key"), "key")
    with pytest.raises(Blocked, match="another authentication"):
        _auth(transport, profile, object(), object())
    assert transport.calls == ["key"]
    profile = SSHProfile("site", "hpc.example.org", "researcher",
                         str(tmp_path / "key"), "duo")
    _auth(transport, profile, object(), object())
    assert transport.calls == ["key", "key", "mfa"]


def test_managed_workspace_rejects_traversal_and_read_only_edits(tmp_path):
    root = tmp_path / "work"
    root.mkdir()
    config = {"workspace": str(root), "write": True}
    assert managed.tool_call(config, "write_code", {"path": "src/main.py", "content": "print(1)"})
    assert managed.tool_call(config, "read_code", {"path": "src/main.py"}) == "print(1)"
    for path in ("../escape", ".git/config", ".env", "/absolute", "foo\\bar", "secret.pem", "NUL.txt"):
        with pytest.raises(Blocked):
            managed.tool_call(config, "write_code", {"path": path, "content": "x"})
    with pytest.raises(Blocked, match="read-only"):
        managed.tool_call({**config, "write": False}, "write_code",
                          {"path": "src/main.py", "content": "x"})
    assert not (tmp_path / "escape").exists()


def test_provider_worker_config_does_not_persist_api_key(tmp_path, monkeypatch):
    from amazonia.egin_runtime import model_settings
    monkeypatch.setenv("OLLAMA_API_KEY", "private-secret")
    config, credentials = model_settings("ollama-cloud:glm-5.3-flash")
    assert config["model"] == "glm-5.3-flash"
    assert "private-secret" not in json.dumps(config)
    assert credentials == {"AMAZONIA_EGIN_MODEL_KEY": "private-secret"}
    model, credentials = worker_models.shinka_model("ollama-cloud:glm-5.3-flash")
    assert model == "local/glm-5.3-flash@https://ollama.com/v1?api_key_env=OLLAMA_API_KEY"
    assert credentials == {"OLLAMA_API_KEY": "private-secret"}

def test_active_model_is_frozen_in_approved_worker_proposal(tmp_path, monkeypatch):
    from amazonia.actions import Actions
    from amazonia.home import Home
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.active_model = "ollama-cloud:glm-5.3-flash"
    action = Actions(home).propose("code_task", {"project": "repo", "task_id": "one",
                                                "objective": "Fix code"}, "s")
    assert action["parameters"]["model"] == home.active_model
    home.active_model = "ollama-local:other"
    assert Actions(home).get(action["id"], "s")["parameters"]["model"] == "ollama-cloud:glm-5.3-flash"




def test_container_cleanup_failure_is_not_silently_ignored(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    root = tmp_path / "work"
    root.mkdir()
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    monkeypatch.setattr(managed, "docker_available", lambda: True)
    monkeypatch.setattr(managed.shutil, "which", lambda name: "docker")
    def fake_run(argv, **kwargs):
        assert "--network=none" in argv
        assert "--read-only" in argv
        assert any("target=/source,readonly" in a for a in argv)
        return Result(0, "", "")
    monkeypatch.setattr(managed, "run", fake_run)
    monkeypatch.setattr(managed.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stderr="daemon unavailable"))
    with pytest.raises(Blocked, match="cleanup unconfirmed"):
        managed.offline_test(store, root, ["python", "-V"], timeout=15)


def test_duo_challenge_requires_explicit_human_selection(monkeypatch, capsys):
    from amazonia.ssh_sessions import _challenge
    prompted = []
    monkeypatch.setattr("builtins.input", lambda prompt: prompted.append(prompt) or "1")
    monkeypatch.setattr("getpass.getpass", lambda prompt: prompted.append(prompt) or "secret")
    assert _challenge("Duo two-factor login", "1. Duo Push" + chr(10) + "2. Phone call",
                      [("Select an option: ", True)]) == ["1"]
    assert "Duo Push" in capsys.readouterr().err
    assert prompted == ["Select an option: "]
    assert _challenge("Duo verification", "Please check your phone", []) == []
    assert _challenge("Duo verification", "Select a method", [("Passcode: ", False)]) == ["secret"]
    assert prompted == ["Select an option: ", "Passcode: "]


def test_duo_challenge_does_not_guess_an_available_option(monkeypatch):
    from amazonia.ssh_sessions import _challenge
    monkeypatch.setattr("builtins.input", lambda prompt: "2")
    assert _challenge("Duo login", "1. Duo Push" + chr(10) + "2. Phone",
                      [("Select an option: ", True)]) == ["2"]


def test_duo_approval_message_and_denial_never_claims_success(tmp_path, capsys):
    from amazonia.ssh_sessions import _auth
    class Pending:
        authenticated = False
        def auth_publickey(self, user, key):
            return ["keyboard-interactive"]
        def is_authenticated(self):
            return self.authenticated
        def auth_interactive(self, user, handler):
            pass  # no server confirmation
    profile = SSHProfile("cluster", "hpc.example.org", "researcher",
                         str(tmp_path / "id_ed25519"), "duo")
    with pytest.raises(Blocked, match="incomplete"):
        _auth(Pending(), profile, object(), lambda *args: [])
    output = capsys.readouterr().err
    assert "Approve the login on your phone" in output
    assert "approval confirmed" not in output
