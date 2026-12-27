"""Unified setup tests: provider authentication stays in trusted CLIs."""
import io
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import account_setup
from amazonia.storage import Store, write_json
from amazonia.onboarding import config_path


class Terminal(io.StringIO):
    def isatty(self):
        return True


@pytest.fixture
def terminal(monkeypatch):
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr(account_setup, "_healthy_client", lambda command, name: True)
    # Most account tests exercise prompts, not paid/network or runtime probes.
    monkeypatch.setattr("amazonia.onboarding.verify_runtime", lambda *a, **kw: 0)


def test_existing_model_skips_reconfiguration_and_runs_remaining_steps(
        tmp_path, monkeypatch, terminal):
    write_json(config_path(tmp_path), {"model": "ollama-cloud:glm-5.3-flash"})
    monkeypatch.setattr("amazonia.providers.read_credential", lambda provider: "existing-secret")
    prompts = []
    monkeypatch.setattr(account_setup, "_yes", lambda prompt, default=False: (
        prompts.append(prompt) or False))
    monkeypatch.setattr("amazonia.onboarding.setup",
                        lambda state: pytest.fail("existing model should be preserved"))
    calls = []
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name, lambda state, interactive, n=name:
                            calls.append(n) or "skipped")
    assert account_setup.all_accounts(tmp_path) == 0
    assert calls == ["obsidian", "github", "entire"]
    # The autonomy grant reads its typed word directly; end of input declines it.
    assert [prompt.split(" (")[0] for prompt in prompts] == [
        "Change the AI provider/model?", "Prepare the offline Docker test sandbox now",
        "Configure an HPC Remote now"]


def test_first_run_configures_model_then_accounts(tmp_path, monkeypatch, terminal):
    calls = []
    def configure(state):
        calls.append("model")
        write_json(config_path(state), {"model": "ollama-local:llama3.2"})
    monkeypatch.setattr("amazonia.onboarding.setup", configure)
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name, lambda state, interactive, n=name:
                            calls.append(n) or "skipped")
    assert account_setup.all_accounts(tmp_path) == 0
    assert calls == ["model", "obsidian", "github", "entire"]


def test_no_gh_does_not_block_remaining_setup(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: None)
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kw: False)
    assert account_setup.github(tmp_path).startswith("pending")
    assert account_setup.entire(tmp_path).startswith("pending")
    assert not (tmp_path / "home-config.json").exists()


def test_github_uses_browser_login_and_verifies_status(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: "/bin/gh")
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kwargs: True)
    calls = []
    def run(args, *, timeout=600, quiet=False):
        calls.append((args, quiet))
        return len(calls) > 1
    monkeypatch.setattr(account_setup, "_run", run)
    assert account_setup.github(tmp_path) == "connected"
    assert calls == [(["/bin/gh", "auth", "status"], True),
                     (["/bin/gh", "auth", "login", "--web"], False),
                     (["/bin/gh", "auth", "status"], True)]


def test_github_does_not_invoke_login_without_opt_in(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: "/bin/gh")
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kwargs: False)
    commands = []
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kw: commands.append(argv) or False)
    assert account_setup.github(tmp_path) == "not connected"
    assert commands == [["/bin/gh", "auth", "status"]]


def test_obsidian_local_mode_without_account(tmp_path, monkeypatch, terminal):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: vault)
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kw: False)
    monkeypatch.setattr(account_setup, "_available",
                        lambda name: pytest.fail("local notes do not need ob"))
    assert account_setup.obsidian(tmp_path) == "local-only"


def test_obsidian_login_does_not_enable_sync(tmp_path, monkeypatch, terminal):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: vault)
    choices = iter([False, True])
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kw: next(choices))
    monkeypatch.setattr(account_setup, "_available", lambda name: "/usr/bin/ob")
    calls = []
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kw: calls.append(argv) or True)
    assert account_setup.obsidian(tmp_path) == "connected: sync not enabled"
    assert calls == [["/usr/bin/ob", "login"], ["/usr/bin/ob", "sync-list-remote"]]


def test_entire_only_logs_in_if_explicitly_approved(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: "/usr/bin/entire")
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kw: True)
    calls = []
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kw: calls.append(argv) or True)
    assert account_setup.entire(tmp_path) == "login completed; project not enabled"
    assert calls == [["/usr/bin/entire", "login"]]


def test_external_process_never_uses_shell_or_captures_secrets(monkeypatch):
    calls = []
    monkeypatch.setattr(account_setup.subprocess, "run",
                        lambda argv, **kw: calls.append((argv, kw))
                        or SimpleNamespace(returncode=0))
    assert account_setup._run(["gh", "auth", "login", "--web"])
    assert calls[0][1]["check"] is False
    assert "shell" not in calls[0][1]
    assert "capture_output" not in calls[0][1]
    assert "input" not in calls[0][1]


def test_cli_dispatches_unified_and_individual_setup(tmp_path, monkeypatch):
    from amazonia import cli
    calls = []
    monkeypatch.setattr(account_setup, "all_accounts",
                        lambda state: calls.append("all") or 0)
    monkeypatch.setattr(account_setup, "github",
                        lambda state: calls.append("github") or "connected")
    for extra, expected in (("", "all"), (" github", "github")):
        monkeypatch.setattr(sys, "argv", ["amazonia", "setup", *extra.strip().split()] if extra else
                            ["amazonia", "setup"])
        assert cli.main() == 0
        assert calls.pop() == expected


def test_missing_github_cli_offers_install_and_then_login(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: None)
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    approvals = iter([True, True])
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: next(approvals))
    installed = []
    monkeypatch.setattr(account_setup, "install_client", lambda state, name:
                        installed.append(name) or ["/managed/gh"])
    logins = []
    def execute(argv, **kw):
        logins.append(argv)
        return len(logins) > 1
    monkeypatch.setattr(account_setup, "_run", execute)
    assert account_setup.github(tmp_path) == "connected"
    assert installed == ["gh"]
    assert logins == [["/managed/gh", "auth", "status"],
                      ["/managed/gh", "auth", "login", "--web"],
                      ["/managed/gh", "auth", "status"]]


def test_missing_cli_never_installs_without_explicit_consent(tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: None)
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: False)
    monkeypatch.setattr(account_setup, "install_client",
                        lambda *a: pytest.fail("unapproved installation"))
    assert account_setup.github(tmp_path).startswith("pending")
    assert account_setup.entire(tmp_path).startswith("pending")


def test_obsidian_installs_managed_client_and_does_not_start_sync(
        tmp_path, monkeypatch, terminal):
    vault = tmp_path / "vault"
    vault.mkdir()
    monkeypatch.setattr("amazonia.installation.vault_path", lambda state: vault)
    monkeypatch.setattr(account_setup, "_available", lambda name: None)
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    decisions = iter([False, True, True])
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: next(decisions))
    monkeypatch.setattr(account_setup, "install_client",
                        lambda state, name: ["/node", "/managed/ob.js"])
    commands = []
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kw: commands.append(argv) or True)
    assert account_setup.obsidian(tmp_path) == "connected: sync not enabled"
    assert commands == [["/node", "/managed/ob.js", "login"],
                        ["/node", "/managed/ob.js", "sync-list-remote"]]


def test_entire_installed_only_with_consent_and_login_does_not_enable_capture(
        tmp_path, monkeypatch, terminal):
    monkeypatch.setattr(account_setup, "_available", lambda name: None)
    monkeypatch.setattr(account_setup, "client_command", lambda state, name: None)
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: True)
    monkeypatch.setattr(account_setup, "install_client",
                        lambda state, name: ["/managed/entire"])
    commands = []
    monkeypatch.setattr(account_setup, "_run",
                        lambda argv, **kw: commands.append(argv) or True)
    assert account_setup.entire(tmp_path) == "login completed; project not enabled"
    assert commands == [["/managed/entire", "login"]]



def test_obsidian_shows_existing_path_before_asking_and_preserves_it(
        tmp_path, monkeypatch, terminal, capsys):
    from amazonia.installation import vault_path
    existing = tmp_path / "AMAZONIA" / "y"
    existing.mkdir(parents=True)
    (existing / "original.md").write_text("Keep scientific notes")
    Store(tmp_path / "state").put("runtime", "vault", {"path": str(existing)})
    asks = []
    monkeypatch.setattr(account_setup, "_yes",
                        lambda question, **kw: asks.append(question) or False)
    assert account_setup.obsidian(tmp_path / "state") == "local-only"
    output = capsys.readouterr().out
    assert "Current Obsidian vault directory: " + str(existing) in output
    assert asks == ["Change this vault directory?", "Connect an Obsidian account for optional Sync?"]
    assert vault_path(tmp_path / "state") == existing
    assert (existing / "original.md").read_text() == "Keep scientific notes"


def test_obsidian_yes_allows_new_path_without_moving_existing_vault(
        tmp_path, monkeypatch, terminal, capsys):
    from amazonia.installation import vault_path
    state = tmp_path / "state"
    old = tmp_path / "AMAZONIA" / "y"
    new = tmp_path / "AMAZONIA_Vault"
    old.mkdir(parents=True)
    (old / "keep.md").write_text("Prior data")
    Store(state).put("runtime", "vault", {"path": str(old)})
    decisions = iter([True, False])
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: next(decisions))
    answers = iter([str(new), "yes"])
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    assert account_setup.obsidian(state) == "local-only"
    assert vault_path(state) == new
    assert new.is_dir()
    assert (old / "keep.md").read_text() == "Prior data"
    text = capsys.readouterr().out
    assert "Current Obsidian vault directory: " + str(old) in text
    assert "Previous vault was not deleted or moved" in text


def test_guided_setup_runs_runtime_verification_as_final_step(
        tmp_path, monkeypatch, terminal, capsys):
    write_json(config_path(tmp_path), {"model": "ollama-local:example"})
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name, lambda *a, **kw: "skipped")
    calls = []
    monkeypatch.setattr("amazonia.onboarding.verify_runtime",
                        lambda state, probe_provider=True:
                        calls.append((state, probe_provider)) or 0)
    assert account_setup.all_accounts(tmp_path) == 0
    assert calls == [(tmp_path, True)]
    output = capsys.readouterr().out
    assert "[9/9] Runtime verification" in output
    assert "Setup complete" in output
    assert "amazonia check" not in output


def test_guided_setup_reports_failed_runtime_without_removing_saved_state(
        tmp_path, monkeypatch, terminal, capsys):
    write_json(config_path(tmp_path), {"model": "ollama-local:example"})
    monkeypatch.setattr(account_setup, "_yes", lambda question, **kw: False)
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name, lambda *a, **kw: "skipped")
    monkeypatch.setattr("amazonia.onboarding.verify_runtime",
                        lambda *a, **kw: 1)
    assert account_setup.all_accounts(tmp_path) == 1
    assert "Setup needs attention" in capsys.readouterr().out
    assert (tmp_path / "home-config.json").is_file()
