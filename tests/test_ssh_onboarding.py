"""One guided key-only SSH onboarding path, without live cluster/network calls."""
import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import cli, ssh_onboarding
from amazonia.home import Home
from amazonia.process import Result
from amazonia.storage import Blocked, Store


class Terminal(io.StringIO):
    def isatty(self):
        return True


def prepare(tmp_path, monkeypatch, *, slurm=True):
    state = tmp_path / "state"
    vault = tmp_path / "vault"
    key = tmp_path / "id_ed25519"
    key.write_text("fixture only; not a real private key")
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(ssh_onboarding, "vault_path", lambda state: vault)
    monkeypatch.setattr(ssh_onboarding, "_local_checkout",
                        lambda: (tmp_path, "a" * 40))
    connections = []
    commands = []
    def fake_connect(self, alias):
        connections.append(alias)
    def fake_request(self, alias, argv, *a, **kw):
        commands.append(list(argv))
        if argv == ["pwd"]:
            return Result(0, "/home/scientist\n", "")
        if argv[:1] == ["sinfo"]:
            return Result(0 if slurm else 1, "cpu*\n" if slurm else "", "")
        if argv[:2] == ["test", "-d"]:
            return Result(0, "", "")
        raise AssertionError("unexpected remote command: " + repr(argv))
    monkeypatch.setattr("amazonia.ssh_sessions.SSHSessions.connect", fake_connect)
    monkeypatch.setattr("amazonia.ssh_sessions.SSHSessions.request", fake_request)
    returns = []
    def fake_register(self, host, *, roots, resources, policy):
        returns.append({"host": host, "roots": roots, "resources": resources,
                        "policy": policy})
        return {"status": "bootstrap_submitted", "bootstrap_job_id": "9911"}
    monkeypatch.setattr(Home, "register_host", fake_register)
    return state, vault, key, connections, commands, returns


def answers(key: Path, *, accept=True):
    return ["login.example.edu", "scientist", str(key), "", "", # host,user,key,port,alias
            "", "", "", "/data/scientist/project", "",  # partition, account, qos, project, remote root
            "16", "64000", "360", "0",  # approved ceilings
            "yes" if accept else "no"]


def test_ssh_command_registers_verified_key_connection_and_submits_remote(
        tmp_path, monkeypatch, capsys):
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    items = iter(answers(key))
    prompts = []
    monkeypatch.setattr("builtins.input",
                        lambda prompt: prompts.append(prompt) or next(items))
    assert ssh_onboarding.setup_remote(state) == 0
    assert connections == ["login.example.edu"]
    assert ["pwd"] in commands
    assert ["sinfo", "-h", "-o", "%P"] in commands
    assert ["test", "-d", "/data/scientist/project"] in commands
    assert not any("duo" in p.lower() or "password" in p.lower() for p in prompts)
    profile = Store(state).get("ssh_profiles", "login.example.edu")
    assert profile["auth"] == "key"
    assert profile["username"] == "scientist"
    assert profile["key"] == str(key)
    assert len(installs) == 1
    host = installs[0]["host"]
    assert host.ssh_alias == "login.example.edu"
    assert host.root == "/home/scientist/.amazonia-remote"
    assert host.revision == "a" * 40
    assert installs[0]["policy"]["partitions"]["cpu"]["cpus"] == 16
    assert installs[0]["resources"].minutes == 30
    note_files = list((vault / "Projects" / "infrastructure" / "Observations").glob("*.md"))
    assert len(note_files) == 2
    notes = "\n".join(p.read_text() for p in note_files)
    assert "bootstrap_submitted" in notes
    assert "9911" in notes
    assert "login.example.edu" in notes
    assert "fixture only; not a real private key" not in notes
    assert str(key) not in notes
    assert "installation was submitted, not yet verified" in capsys.readouterr().out.lower()


def test_ssh_can_connect_without_slurm_but_does_not_claim_installation(
        tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm=False)
    entries = iter(answers(key)[:5])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 1
    assert connections == ["login.example.edu"]
    assert installs == []
    assert Store(state).get("ssh_profiles", "login.example.edu") is not None
    notes = list((vault / "Projects" / "infrastructure" / "Observations").glob("*.md"))
    assert len(notes) == 1
    assert "ssh_verified" in notes[0].read_text()


def test_ssh_rejects_unconfirmed_remote_installation(tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    entries = iter(answers(key, accept=False))
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 0
    assert installs == []
    assert Store(state).get("ssh_profiles", "login.example.edu")["auth"] == "key"


def test_ssh_existing_profile_cannot_change_registered_host_without_migration(
        tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    store = Store(state)
    store.put("ssh_profiles", "login.example.edu", {
        "alias": "login.example.edu", "hostname": "old.example.edu",
        "username": "scientist", "key": str(key), "auth": "key", "port": 22,
    })
    store.put("hosts", "remote", {"host": {"ssh_alias": "login.example.edu"}})
    entries = iter(answers(key)[:5])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    with pytest.raises(Blocked, match="migrate explicitly"):
        ssh_onboarding.setup_remote(state)
    assert connections == []
    assert store.get("ssh_profiles", "login.example.edu")["hostname"] == "old.example.edu"


def test_removed_setup_shortcuts_and_new_ssh_cli(monkeypatch):
    for argv in (["setup", "vault"], ["setup", "ssh"]):
        monkeypatch.setattr(sys, "argv", ["amazonia", *argv])
        with pytest.raises(SystemExit) as exc:
            cli.parse()
        assert exc.value.code == 2
    monkeypatch.setattr(sys, "argv", ["amazonia", "ssh"])
    parsed = cli.parse()
    assert parsed.command == "ssh"
    calls = []
    monkeypatch.setattr(ssh_onboarding, "setup_remote",
                        lambda state: calls.append(state) or 0)
    assert cli.main() == 0
    assert len(calls) == 1



def test_hpc_only_architecture_does_not_expose_local_execution(monkeypatch):
    import importlib.util
    from amazonia.actions import ACTIONS
    from amazonia.chat import SYSTEM

    assert "run_local_script" not in ACTIONS
    assert "run_local_r" not in ACTIONS
    assert importlib.util.find_spec("amazonia.local_scripts") is None
    assert "remote HPC" in SYSTEM

    monkeypatch.setattr(sys, "argv", ["amazonia", "chat"])
    parsed = cli.parse()
    assert parsed.command == "chat"
    assert not hasattr(parsed, "workspace")
    assert not hasattr(parsed, "read_only")
