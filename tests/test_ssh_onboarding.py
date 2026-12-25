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


def prepare(tmp_path, monkeypatch, *, slurm=True, python=True, hard_limits=False):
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
    class FakeTransport:
        def is_active(self):
            return True
        def is_authenticated(self):
            return True
        def close(self):
            pass
    def fake_connect(self, alias):
        connections.append(alias)
        self.sessions[alias] = (self.profile(alias), FakeTransport())
    def fake_request(self, alias, argv, *a, **kw):
        commands.append(list(argv))
        if argv == ["pwd"]:
            return Result(0, "/home/scientist\n", "")
        if argv[:1] == ["sinfo"]:
            if slurm == "missing_path" and not self.profile(alias).slurm_bin:
                return Result(127, "", "bash: sinfo: command not found")
            enabled = slurm is True or (slurm == "missing_path" and
                                        bool(self.profile(alias).slurm_bin))
            return Result(0 if enabled else 1, "cpu*\n" if enabled else "",
                          "" if enabled else "scheduler unavailable")
        if argv == ["tmux", "-V"]:
            return Result(0 if slurm == "tmux" else 127,
                          "tmux 3.3\n" if slurm == "tmux" else "",
                          "" if slurm == "tmux" else "tmux: not found")
        if argv[:1] == ["systemd-run"]:
            return (Result(0, "AMAZONIA_CGROUP_LIMITS_VERIFIED\n", "") if hard_limits else
                    Result(1, "", "User cgroup unavailable"))
        if argv[1:3] == ["-I", "-c"]:
            if argv[0] == "python3":
                return Result(0, '["/usr/bin/python3", [3, 10, 12], true]', "")
            if python and argv[0] in {"python3.12", "/opt/python3.12"}:
                return Result(0, '["/opt/python3.12", [3, 12, 13], true]', "")
            return Result(127, "", "command not found")
        if argv[:2] == ["/opt/python3.12", "-c"]:
            return Result(0, '{"cpus":16,"memory_mb":64000,"gpu_devices":[]}\n', "")
        if argv[:2] == ["test", "-x"]:
            return Result(0 if "/verified/slurm/bin/" in argv[2] else 1, "", "")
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
            "", "", "", "", "/data/scientist/project", # Remote install, partition, account, qos, research project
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
    installation_prompt = next(i for i, p in enumerate(prompts)
                               if "AMAZONIA Remote installation directory" in p)
    partition_prompt = next(i for i, p in enumerate(prompts)
                            if "Partition for Remote installation" in p)
    assert installation_prompt < partition_prompt
    assert not any("duo" in p.lower() or "password" in p.lower() for p in prompts)
    profile = Store(state).get("ssh_profiles", "login.example.edu")
    assert profile["auth"] == "key"
    assert profile["username"] == "scientist"
    assert profile["key"] == str(key)
    assert len(installs) == 1
    host = installs[0]["host"]
    assert host.ssh_alias == "login.example.edu"
    assert host.bootstrap_python == "/opt/python3.12"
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
    assert "installation submitted to slurm" in capsys.readouterr().out.lower()


def test_ssh_stops_before_install_when_remote_python_is_unsupported(tmp_path, monkeypatch, capsys):
    state, _, key, connections, commands, installs = prepare(tmp_path, monkeypatch, python=False)
    entries = iter(answers(key)[:6])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 1
    assert connections == ["login.example.edu"]
    assert any(command[0] == "python3.12" for command in commands)
    assert "requires Python 3.11–3.14" in capsys.readouterr().out
    assert not installs


def test_ssh_uses_requested_absolute_bootstrap_python(tmp_path, monkeypatch):
    state, _, key, _, commands, installs = prepare(tmp_path, monkeypatch)
    entries = iter(answers(key))
    monkeypatch.setattr(sys, "argv", ["amazonia", "ssh", "--state", str(state),
                                      "--python", "/opt/python3.12"])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert cli.main() == 0
    assert [c[0] for c in commands if c[1:3] == ["-I", "-c"]] == ["/opt/python3.12"]
    assert installs[0]["host"].bootstrap_python == "/opt/python3.12"


def test_ssh_can_connect_without_slurm_but_does_not_claim_installation(
        tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm=False)
    entries = iter(answers(key)[:6] + [""])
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
                        lambda state, *, python: calls.append(state) or 0)
    assert cli.main() == 0
    assert len(calls) == 1


def test_saved_ssh_profile_checks_readiness_from_cli_and_chat(tmp_path, monkeypatch, capsys):
    from amazonia import PROTOCOL, __version__, egin_runtime
    from amazonia.chat import chat
    from amazonia.remote import Host

    state, vault, key, connections, _, installs = prepare(tmp_path, monkeypatch)
    entries = iter(answers(key, accept=False))
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 0
    alias = "login.example.edu"
    monkeypatch.setattr(sys, "argv", ["amazonia", "ssh", "--state", str(state), "--check", alias])
    assert cli.main() == 1
    assert "No AMAZONIA Remote is registered" in capsys.readouterr().out

    home = Home(state, vault)
    host = Host("registered-remote", alias, "/home/scientist/.amazonia-remote", "a" * 40)
    home.store.put("hosts", host.id, {"host": host.__dict__, "status": "bootstrap_submitted",
                                      "bootstrap_job_id": "9911"})
    operations = []

    def rpc(self, alias, argv, data=None, **kwargs):
        import json

        assert self.inventory()[0]["connected"]
        assert argv[:4] == [host.python, "-m", "amazonia.cli", "_rpc"]
        operation = json.loads(data)["operation"]
        operations.append(operation)
        return Result(0, json.dumps({"protocol": PROTOCOL, "version": __version__,
                                     "revision": host.revision, "state_schema": 1, "ok": True,
                                     "result": {"profile_observed_at": 1}}), "")

    monkeypatch.setattr("amazonia.ssh_sessions.SSHSessions.request", rpc)
    assert cli.main() == 0
    assert "Remote registered-remote is ready" in capsys.readouterr().out
    assert home.store.get("hosts", host.id)["status"] == "ready"

    monkeypatch.setattr(egin_runtime, "model_settings", lambda model: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda *_: pytest.fail("unexpected model call"))
    entries = iter(["/ssh-connect", f"/ssh-connect {alias}", "exit"])
    assert chat(home, model="ollama-local:fixture", session="ssh-test") == 0
    output = capsys.readouterr().out
    assert "Use /ssh-connect <alias>" in output
    assert "Remote registered-remote is ready" in output
    assert connections == [alias] * 4
    assert operations == ["status", "status"]
    assert not installs


@pytest.mark.parametrize(("initial", "remote_matches"), [
    ("timeout", True), ("timeout", False), ("interrupt", True),
])
def test_chat_resumes_only_saved_ssh_check_after_restart(
        tmp_path, monkeypatch, capsys, initial, remote_matches):
    from dataclasses import asdict
    import json
    from amazonia import PROTOCOL, __version__, egin_runtime
    from amazonia.actions import Actions
    from amazonia.chat import chat
    from amazonia.core_tools import create_tools
    from amazonia.remote import Host
    from amazonia.ssh_sessions import SSHCheckFailed, SSHProfile
    from amazonia.verification import verification_status

    state, vault = tmp_path / "state", tmp_path / "vault"
    home = Home(state, vault)
    host = Host("remote-test", "fixture", "/home/test/remote", "a" * 40)
    profile = SSHProfile(host.ssh_alias, "fixture.example.org", "fixture-user",
                         str(tmp_path / "sensitive-key-path"), "key")
    home.store.put("hosts", host.id, {"host": asdict(host), "status": "ready"})
    home.store.put("ssh_profiles", profile.alias, asdict(profile))
    home.store.put("host_status", host.id, {"profile_observed_at": 10})
    monkeypatch.setattr(egin_runtime, "model_settings", lambda model: None)
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    monkeypatch.setattr(egin_runtime.EginSession, "turn", lambda *a, **k: pytest.fail("unexpected model call"))

    def fail(_):
        assert verification_status(home, "restart")["status"] == "running"
        if initial == "interrupt":
            raise KeyboardInterrupt
        raise SSHCheckFailed("tcp", "connection_timeout", "fixture failed")

    home.ssh_sessions.opener = fail
    commands = iter(["/ssh-connect fixture", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(commands))
    assert chat(home, model="ollama-local:fixture", session="restart") == (130 if initial == "interrupt" else 0)
    saved = verification_status(home, "restart")
    assert saved["attempts"] == 1 and not saved["connected_now"]
    if initial == "timeout":
        assert (saved["stage"], saved["reason"], saved["last_verified_stage"]) == (
            "tcp", "connection_timeout", "saved_profile")
        assert "VPN" in capsys.readouterr().out
    home.ssh_sessions.close()

    restarted = Home(state, vault)
    seen = []

    def execute(transport, argv, data, timeout, limit):
        if argv == ["whoami"]:
            seen.append("whoami")
            return Result(0, profile.username, "")
        seen.append(json.loads(data)["operation"])
        return Result(0, json.dumps({"protocol": PROTOCOL, "version": __version__,
                                     "revision": host.revision if remote_matches else "b" * 40,
                                     "state_schema": 1, "ok": True,
                                     "result": {"profile_observed_at": 1798192800}}), "")

    restarted.ssh_sessions.opener = lambda _: SimpleNamespace(
        is_active=lambda: True, is_authenticated=lambda: True, close=lambda: None)
    restarted.ssh_sessions.executor = execute
    commands = iter(["/resume", "/verification", "exit"])
    assert chat(restarted, model="ollama-local:fixture", session="restart") == 0
    out = capsys.readouterr().out
    assert seen == ["whoami", "status"]
    assert "Unfinished SSH check for fixture" in out
    assert ("Remote remote-test is ready" in out) == remote_matches
    assert "sensitive-key-path" not in out
    inspect = create_tools(restarted, Actions(restarted), "restart")[0]
    receipt = inspect("activity", key="raw")["ssh_verification"]
    assert receipt["attempts"] == 2 and receipt["connected_now"]
    assert receipt["history"][0]["status"] == ("running" if initial == "interrupt" else "blocked")
    assert receipt["hosts"][0]["ready"] == remote_matches
    if remote_matches:
        assert receipt["status"] == "verified"
        assert receipt["hosts"][0]["verified_revision"] == host.revision
        assert receipt["hosts"][0]["discovery_observed_at"] == 1798192800
        from amazonia import readable_outputs
        monkeypatch.setattr(readable_outputs, "CLOCK", lambda: 1798192800 + 7200)
        shown = inspect("activity")["ssh_verification"]["hosts"][0]
        assert shown["discovery_observed_at"] == "2026-12-25T10:00:00Z"
        assert shown["discovery_observed_age"] == "2h ago"
    else:
        assert receipt["reason"] == "revision_mismatch"
        assert "verified_revision" not in receipt["hosts"][0]
    assert inspect("host", host.id, key="verification")["ready"] == remote_matches
    restarted.ssh_sessions.close()
    assert not verification_status(restarted, "restart")["connected_now"]



def test_hpc_only_architecture_does_not_expose_local_execution(monkeypatch):
    import importlib.util
    from amazonia.actions import ACTIONS
    from amazonia.skills import AGENT

    assert "run_local_script" not in ACTIONS
    assert "run_local_r" not in ACTIONS
    assert importlib.util.find_spec("amazonia.local_scripts") is None
    assert "remote HPC" in AGENT.joinpath("instructions.md").read_text(encoding="utf-8")

    monkeypatch.setattr(sys, "argv", ["amazonia", "chat"])
    parsed = cli.parse()
    assert parsed.command == "chat"
    assert not hasattr(parsed, "workspace")
    assert not hasattr(parsed, "read_only")



def test_missing_slurm_path_is_verified_persisted_and_used_in_followup(
        tmp_path, monkeypatch, capsys):
    from amazonia.ssh_sessions import SSHSessions
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="missing_path")
    given = iter(answers(key)[:6] + ["/verified/slurm/bin"] + answers(key)[6:])
    monkeypatch.setattr("builtins.input", lambda _: next(given))
    assert ssh_onboarding.setup_remote(state) == 0
    assert connections == ["login.example.edu"]
    # PATH discovery is never based on a username or cluster-specific regex.
    assert Store(state).get("ssh_profiles", "login.example.edu")["slurm_bin"] == "/verified/slurm/bin"
    assert ["sinfo", "-h", "-o", "%P"] in commands
    for program in ("sinfo", "sbatch", "squeue", "sacct"):
        assert ["test", "-x", "/verified/slurm/bin/" + program] in commands
    assert len(installs) == 1
    text = capsys.readouterr().out
    assert "command not found" in text
    assert "SLURM available without an interactive login shell" in text
    notes = list((vault / "Projects" / "infrastructure" / "Observations").glob("*.md"))
    assert any("/verified/slurm/bin" in x.read_text() for x in notes)


def test_reuses_recorded_slurm_path_on_rerun_without_new_prompt(
        tmp_path, monkeypatch):
    from dataclasses import asdict
    from amazonia.ssh_sessions import SSHProfile
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="missing_path")
    saved = SSHProfile("login.example.edu", "login.example.edu", "scientist",
                       str(key), "key", 22, "/verified/slurm/bin")
    Store(state).put("ssh_profiles", "login.example.edu", asdict(saved))
    # Existing path means sinfo works immediately; no path prompt.
    given = iter(answers(key))
    monkeypatch.setattr("builtins.input", lambda _: next(given))
    assert ssh_onboarding.setup_remote(state) == 0
    assert len(installs) == 1
    assert Store(state).get("ssh_profiles", "login.example.edu")["slurm_bin"] == "/verified/slurm/bin"
    assert ["test", "-x", "/verified/slurm/bin/sinfo"] not in commands


def test_invalid_slurm_executable_path_does_not_change_profile_or_install(
        tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="missing_path")
    given = iter(answers(key)[:6] + ["/bad/slurm/bin"])
    monkeypatch.setattr("builtins.input", lambda _: next(given))
    assert ssh_onboarding.setup_remote(state) == 1
    assert installs == []
    assert Store(state).get("ssh_profiles", "login.example.edu")["slurm_bin"] == ""


def test_path_injected_for_every_remote_command_and_job_environment(tmp_path):
    from amazonia.ssh_sessions import SSHProfile, SSHSessions
    from dataclasses import asdict
    store = Store(tmp_path / "state")
    profile = SSHProfile("farm", "farm.example.edu", "researcher",
                         str(tmp_path / "key"), "key")
    store.put("ssh_profiles", profile.alias, asdict(profile))
    sent = []
    class Active:
        def is_active(self):
            return True
        def is_authenticated(self):
            return True
        def close(self):
            pass
    def fake_execute(transport, argv, data, timeout, limit):
        sent.append((argv, data))
        return Result(0, "low*\n", "")
    sessions = SSHSessions(store, executor=fake_execute)
    sessions.sessions["farm"] = (profile, Active())
    sessions.set_slurm_bin("farm", "/cvmfs/example/sw/slurm/bin")
    result = sessions.request("farm", ["sinfo", "-h", "-o", "%P"])
    assert result.code == 0
    command, data = sent[-1]
    assert command[:3] == [
        "sh", "-c", 'PATH="$1:$PATH"; export PATH; shift; exec "$@"']
    assert command[3:5] == ["amazonia-path", "/cvmfs/example/sw/slurm/bin"]
    assert command[5:] == ["sinfo", "-h", "-o", "%P"]
    sessions.request("farm", ["sbatch", "--parsable"], "script source")
    assert sent[-1][0][5:] == ["sbatch", "--parsable"]
    assert sent[-1][1] == "script source"
    assert sessions.profile("farm").slurm_bin == "/cvmfs/example/sw/slurm/bin"
    assert sessions.inventory()[0]["slurm_bin"] == "/cvmfs/example/sw/slurm/bin"


def test_slurm_path_is_validated_not_treated_as_shell_code(tmp_path):
    from amazonia.ssh_sessions import SSHProfile
    for bad in ("relative/bin", "/bad/../bin", "/with:separator", "/bad\nvalue", "/"):
        with pytest.raises(ValueError, match="SLURM executable directory"):
            SSHProfile("farm", "farm.example.edu", "researcher",
                       str(tmp_path / "key"), "key", slurm_bin=bad)



def test_remote_installation_path_is_selected_after_ssh_and_used_by_bootstrap(
        tmp_path, monkeypatch, capsys):
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    selected = "/home/scientist/apps/AMAZONIA-Remote"
    entered = answers(key)
    entered[5] = selected
    prompts = []
    given = iter(entered)
    monkeypatch.setattr("builtins.input",
                        lambda message: prompts.append(message) or next(given))
    assert ssh_onboarding.setup_remote(state) == 0
    assert connections == ["login.example.edu"]
    assert len(installs) == 1
    assert installs[0]["host"].root == selected
    assert installs[0]["roots"] == ["/data/scientist/project"]
    assert any("installation directory" in question for question in prompts)
    assert "AMAZONIA Remote installation path: " + selected in capsys.readouterr().out
    notes = list((vault / "Projects" / "infrastructure" / "Observations").glob("*.md"))
    assert any(selected in path.read_text() for path in notes)


def test_research_data_path_cannot_be_remote_installation_path(
        tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    entered = answers(key)
    entered[5] = "/data/scientist/project/amazonia-remote"
    given = iter(entered)
    monkeypatch.setattr("builtins.input", lambda _: next(given))
    assert ssh_onboarding.setup_remote(state) == 1
    assert connections == ["login.example.edu"]
    assert installs == []



def test_repeat_ssh_setup_after_slurm_path_change_has_no_note_collision(
        tmp_path, monkeypatch):
    """Regression: old host/status-only note IDs crashed on a second run."""
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="missing_path")
    first = iter(answers(key)[:6] + ["/verified/slurm/bin"] + answers(key)[6:])
    monkeypatch.setattr("builtins.input", lambda _: next(first))
    assert ssh_onboarding.setup_remote(state) == 0
    # A later run has identical hostname, status=ssh_verified and project,
    # but its note now includes the newly verified SLURM directory.
    second = iter(answers(key, accept=False))
    monkeypatch.setattr("builtins.input", lambda _: next(second))
    assert ssh_onboarding.setup_remote(state) == 0
    assert len(connections) == 2
    assert len(installs) == 1
    notes = list((vault / "Projects" / "infrastructure" / "Observations").glob("*.md"))
    assert len(notes) == 3
    assert any("SLURM executable directory: not separately configured" in p.read_text()
               for p in notes)
    assert any("SLURM executable directory: /verified/slurm/bin" in p.read_text()
               for p in notes)


def test_connection_note_is_idempotent_and_preserves_legacy_id(
        tmp_path):
    from dataclasses import replace
    from amazonia.ssh_sessions import SSHProfile
    from amazonia.storage import digest
    state, vault = tmp_path / "state", tmp_path / "vault"
    home = Home(state, vault)
    profile = SSHProfile("farm", "farm.example.edu", "researcher",
                         str(tmp_path / "id_ed25519"), "key")
    legacy_id = "ssh-" + digest([
        "ssh", profile.alias, profile.hostname, profile.username,
        profile.port, "ssh_verified", "", "", "",
    ])[:40]
    home.vault.import_update({
        "id": legacy_id, "project": "infrastructure",
        "source": "operator_verified_ssh", "text": "older SSH note",
    })
    folder = vault / "Projects" / "infrastructure" / "Observations"
    ssh_onboarding._record_connection(home, profile, status="ssh_verified")
    ssh_onboarding._record_connection(home, profile, status="ssh_verified")
    assert len(list(folder.glob("*.md"))) == 2
    assert (folder / (legacy_id + ".md")).exists()
    assert "older SSH note" in (folder / (legacy_id + ".md")).read_text()
    updated = replace(profile, slurm_bin="/verified/slurm/bin")
    ssh_onboarding._record_connection(home, updated, status="ssh_verified")
    assert len(list(folder.glob("*.md"))) == 3
    assert not any(str(tmp_path / "id_ed25519") in p.read_text()
                   for p in folder.glob("*.md"))


def test_optional_knowledge_note_failure_never_aborts_verified_remote_installation(
        tmp_path, monkeypatch, capsys):
    from amazonia.memory import Vault
    state, vault, key, connections, commands, installs = prepare(tmp_path, monkeypatch)
    def edited_note(self, update):
        raise Blocked("Knowledge ID collision")
    monkeypatch.setattr(Vault, "import_update", edited_note)
    given = iter(answers(key))
    monkeypatch.setattr("builtins.input", lambda _: next(given))
    assert ssh_onboarding.setup_remote(state) == 0
    assert len(connections) == 1
    assert len(installs) == 1
    assert Store(state).get("ssh_profiles", "login.example.edu") is not None
    captured = capsys.readouterr().out
    assert "Infrastructure note could not be saved" in captured
    assert "Remote installation: bootstrap_submitted" in captured
    assert "in your private Obsidian vault" not in captured



def test_registered_ssh_host_prefills_username_key_and_port(tmp_path, monkeypatch):
    from dataclasses import asdict
    from amazonia.ssh_sessions import SSHProfile
    key = tmp_path / "id_ed25519_ucd"
    key.write_text("test private key fixture")
    store = Store(tmp_path / "state")
    saved = SSHProfile("farm.example.edu", "farm.example.edu", "scientist",
                       str(key), "key", 2202)
    store.put("ssh_profiles", saved.alias, asdict(saved))
    provided = iter(["farm.example.edu", "", "", "", ""])
    prompts = []
    monkeypatch.setattr("builtins.input",
                        lambda message: prompts.append(message) or next(provided))
    returned = ssh_onboarding._profile_from_terminal(store)
    assert returned == saved
    assert "SSH username [scientist]" in prompts[1]
    assert "Existing private key file [" + str(key) + "]" in prompts[2]
    assert "SSH port [2202]" in prompts[3]


@pytest.mark.parametrize("hard_limits", [False, True])
def test_tmux_onboarding_requires_approval_and_preserves_slurm_host(
        tmp_path, monkeypatch, hard_limits):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="tmux", hard_limits=hard_limits)
    entries = iter(["direct.example.edu", "scientist", str(key), "", "",
                    "", "tmux", "/data/scientist/project",
                    "4", "8192", "0", "5", "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 0
    assert len(installs) == 1
    host = installs[0]["host"]
    policy = installs[0]["policy"]
    assert host.execution_backend == "tmux"
    assert policy["execution_backend"] == "tmux"
    assert policy["direct_execution_authorized"] is True
    assert policy["unlimited_walltime"] is True
    assert policy["resource_enforcement"] == ("systemd" if hard_limits else "advisory")
    assert policy["partitions"]["direct"]["cpus"] == 4
    assert policy["max_active_steps"] == 5
    assert ["tmux", "-V"] in commands
    assert not any(c and c[0] == "sbatch" for c in commands)


def test_tmux_onboarding_can_be_declined(tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm="tmux")
    entries = iter(["direct.example.edu", "scientist", str(key), "", "",
                    "", "tmux", "/data/scientist/project",
                    "4", "8192", "0", "5", "no"])
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 0
    assert not installs
    assert Store(state).get("ssh_profiles", "direct.example.edu")


def test_tmux_mode_not_offered_when_slurm_is_available(tmp_path, monkeypatch):
    state, vault, key, connections, commands, installs = prepare(
        tmp_path, monkeypatch, slurm=True)
    entries = iter(answers(key))
    monkeypatch.setattr("builtins.input", lambda _: next(entries))
    assert ssh_onboarding.setup_remote(state) == 0
    assert installs[0]["host"].execution_backend == "slurm"
    assert ["tmux", "-V"] not in commands
