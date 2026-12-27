"""R38 P4.2: guided setup steps, the summary after verification, and the terminal-only /mode.

No Docker, SSH, network or model calls: Docker readiness, the SSH flow and runtime
verification are replaced by fakes, and every answer is typed through a mocked input().
"""
import ast
import io
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import account_setup, autonomy, chat_steering, egin_runtime, managed_code
from amazonia.actions import ACTIONS
from amazonia.chat import chat
from amazonia.chat_commands import _command
from amazonia.context_window import limits
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home
from amazonia.hub import queue_steering
from amazonia.onboarding import config_path
from amazonia.session_registry import open_interactive
from amazonia.skill_assets import AGENT
from amazonia.storage import Blocked, Store, write_json

LOCAL = "ollama-local:fixture"
PAID = "ollama-cloud:glm-5.3-flash"
STEPS = ["[1/9] AI provider", "[2/9] Obsidian", "[3/9] GitHub", "[4/9] Entire",
         "[5/9] Offline test sandbox", "[6/9] Autonomy", "[7/9] HPC Remote (SSH)",
         "[8/9] Context", "[9/9] Runtime verification", "Setup summary"]
ROWS = ["AI provider", "Obsidian", "GitHub", "Entire", "Sandbox", "Autonomy", "SSH Remote",
        "Context", "Verification"]


class Terminal(io.StringIO):
    def isatty(self):
        return True


def _answers(monkeypatch, *answers):
    """Feed typed answers to input(); record every prompt."""
    queue, prompts = list(answers), []

    def answer(prompt=""):
        prompts.append(prompt)
        if not queue:
            raise AssertionError("unexpected prompt: " + prompt)
        return queue.pop(0)

    monkeypatch.setattr("builtins.input", answer)
    return prompts


@pytest.fixture
def offline(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("setup steps must not open a network connection or start a process")

    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(subprocess, "check_output", refuse)


@pytest.fixture
def guided(tmp_path, monkeypatch, offline):
    """A configured local model; account steps and runtime verification are fakes."""
    monkeypatch.setattr(sys, "stdin", Terminal())
    write_json(config_path(tmp_path), {"model": LOCAL})
    for name in ("obsidian", "github", "entire"):
        monkeypatch.setattr(account_setup, name, lambda state, interactive, n=name: "skipped")
    verified = []

    def verify(state, probe_provider=True):
        verified.append(state)
        print("PASS  AMAZONIA runtime ready. No billable model inference was sent.")
        return 0

    monkeypatch.setattr("amazonia.onboarding.verify_runtime", verify)
    monkeypatch.setattr("amazonia.ssh_onboarding.setup_remote",
                        lambda *a, **kw: pytest.fail("SSH needs an explicit yes"))
    monkeypatch.setattr(managed_code, "provision_tests",
                        lambda store: pytest.fail("the sandbox needs an explicit yes"))
    return verified


def _summary(text):
    """The summary table rows, keyed by step name."""
    table = text[text.rindex("Setup summary"):].splitlines()[1:]
    rows = {}
    for line in table:
        for name in ROWS:
            if line.startswith("  " + name + "  "):
                rows[name] = line[2:].split(None, len(name.split()))[-1].strip()
    return rows


def test_setup_runs_new_steps_and_prints_the_summary_last(tmp_path, guided, monkeypatch, capsys):
    # Change model? no; sandbox, autonomy, SSH: default (Enter) skips each.
    prompts = _answers(monkeypatch, "", "", "", "")
    assert account_setup.all_accounts(tmp_path) == 0
    text = capsys.readouterr().out
    positions = [text.index(step) for step in STEPS]
    assert positions == sorted(positions)
    assert text.index("PASS  AMAZONIA runtime ready") < text.index("Setup summary")
    assert "Setup summary" not in text[:text.index("[9/9] Runtime verification")]
    rows = _summary(text)
    assert list(rows) == ROWS
    assert rows["Sandbox"] == "skipped" and rows["SSH Remote"] == "skipped"
    assert rows["Autonomy"].startswith("skipped") and rows["Verification"] == "done"
    assert rows["Context"].startswith("done")
    # One aligned column: every status starts at the same offset.
    lines = [line for line in text[text.rindex("Setup summary"):].splitlines()
             if any(line.startswith("  " + name + "  ") for name in ROWS)]
    width = max(len(name) for name in ROWS)
    assert all(line[2 + width:4 + width] == "  " and line[4 + width] != " " for line in lines)
    assert text.rstrip().splitlines()[-1] == "Next: amazonia chat --state <dir>"
    assert len(prompts) == 4 and autonomy.workspace_grant(Store(tmp_path)) is None
    assert "Optional steps ask before changing anything; press Enter to skip one." in text
    assert "The context and verification steps only check." in text
    assert "Setup complete. Steps marked pending" in text and "except" not in text


def test_failed_verification_is_reported_in_the_final_summary(tmp_path, guided, monkeypatch, capsys):
    monkeypatch.setattr("amazonia.onboarding.verify_runtime", lambda *a, **kw: 1)
    _answers(monkeypatch, "", "", "", "")
    assert account_setup.all_accounts(tmp_path) == 1
    text = capsys.readouterr().out
    assert _summary(text)["Verification"].startswith("failed: ")
    assert "Setup needs attention: Verification failed." in text[text.rindex("Setup summary"):]
    assert text.rstrip().splitlines()[-1].endswith("then amazonia chat --state <dir>")


def test_final_message_names_failed_optional_steps(tmp_path, guided, monkeypatch, capsys):
    monkeypatch.setattr("amazonia.ssh_onboarding.setup_remote", lambda state, python=None: 2)
    _answers(monkeypatch, "", "", "", "y")
    assert account_setup.all_accounts(tmp_path) == 0
    text = capsys.readouterr().out
    assert _summary(text)["SSH Remote"].startswith("failed: amazonia ssh exited with 2")
    assert "Setup complete except: SSH Remote failed; retry with amazonia setup --state <dir>." in text
    assert text.rstrip().splitlines()[-1] == "Next: amazonia chat --state <dir>"


def test_setup_still_refuses_a_non_terminal(tmp_path, monkeypatch, offline):
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    monkeypatch.setattr(account_setup, "_yes", lambda *a, **kw: pytest.fail("no prompt without a terminal"))
    with pytest.raises(Blocked, match="human-operated terminal"):
        account_setup.all_accounts(tmp_path)
    assert not (tmp_path / "autonomy").exists()


# Sandbox

@pytest.mark.parametrize("answer", ["", "n", "no"])
def test_sandbox_step_skips_without_a_yes(tmp_path, monkeypatch, offline, answer, capsys):
    from amazonia.setup_steps import sandbox_step
    monkeypatch.setattr(managed_code, "provision_tests", lambda store: pytest.fail("not without a yes"))
    _answers(monkeypatch, answer)
    assert sandbox_step(Store(tmp_path), account_setup._yes) == "skipped"
    text = capsys.readouterr().out
    assert "free" in text and "network" in text and "amazonia setup sandbox" in text


def test_sandbox_step_prepares_the_sandbox_on_yes(tmp_path, monkeypatch, offline, capsys):
    from amazonia.setup_steps import sandbox_step
    calls = []
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(managed_code, "provision_tests", lambda store: calls.append(store.root) or True)
    _answers(monkeypatch, "y")
    assert sandbox_step(Store(tmp_path), account_setup._yes) == "done"
    assert calls == [Store(tmp_path).root]
    assert "Offline test sandbox prepared" in capsys.readouterr().out


def test_docker_not_running_leaves_the_sandbox_pending_without_starting_docker(
        tmp_path, monkeypatch, offline, capsys):
    from amazonia.setup_steps import sandbox_step
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    probes = []
    monkeypatch.setattr(managed_code, "docker_available", lambda endpoint=None: probes.append(1) or False)
    prompts = _answers(monkeypatch, "yes")
    status = sandbox_step(Store(tmp_path), account_setup._yes)
    assert status == "pending: no Linux Docker engine answered"
    assert probes == [1]
    text = capsys.readouterr().out
    assert "No Linux Docker engine answered" in text and "Start Docker Desktop" in text
    assert "amazonia setup sandbox" in text
    assert "python:3.12-slim and pytest from PyPI" in prompts[0] and "10 minutes" in prompts[0]
    assert Store(tmp_path).get("runtime", "test_image") is None


def test_sandbox_without_docker_installed_is_pending(tmp_path, monkeypatch, offline):
    from amazonia.setup_steps import sandbox_step
    monkeypatch.setattr("shutil.which", lambda name: None)
    _answers(monkeypatch, "y")
    assert sandbox_step(Store(tmp_path), account_setup._yes) == "pending: Docker not installed"


def test_sandbox_failure_is_reported_and_rerun_keeps_a_verified_image(tmp_path, monkeypatch, offline):
    from amazonia.setup_steps import sandbox_step
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(managed_code, "provision_tests",
                        lambda store: (_ for _ in ()).throw(Blocked("Managed test sandbox smoke test failed")))
    _answers(monkeypatch, "y")
    store = Store(tmp_path)
    assert sandbox_step(store, account_setup._yes) == "failed: Managed test sandbox smoke test failed"
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    prompts = _answers(monkeypatch, "")
    assert sandbox_step(store, account_setup._yes) == "done: verified earlier"
    assert "Rebuild" in prompts[0]


def test_cli_setup_sandbox_uses_the_same_path(tmp_path, monkeypatch, capsys):
    from amazonia import cli
    monkeypatch.setattr(managed_code, "provision_tests", lambda store: False)
    monkeypatch.setattr(sys, "argv", ["amazonia", "setup", "sandbox", "--state", str(tmp_path)])
    assert cli.main() == 1
    assert "Start a Linux Docker engine" in capsys.readouterr().err
    monkeypatch.setattr(managed_code, "provision_tests", lambda store: True)
    assert cli.main() == 0
    assert "Offline test sandbox prepared" in capsys.readouterr().out


# Autonomy

def _cli_grant(state, monkeypatch):
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "autonomy", "grant", "--state", str(state)])
    assert cli.main() == 0
    return Store(state).get("autonomy", "workspace")


@pytest.mark.parametrize("answers", [[""], ["n"], ["y"], ["yes"], ["autonomy please"]])
def test_autonomy_step_never_grants_without_the_typed_word(tmp_path, monkeypatch, offline, answers, capsys):
    from amazonia.setup_steps import autonomy_step
    prompts = _answers(monkeypatch, *answers)
    status = autonomy_step(Store(tmp_path), PAID, account_setup._yes)
    assert status == "skipped: supervised"
    assert Store(tmp_path).get("autonomy", "workspace") is None
    text = capsys.readouterr().out
    # The plain-words explanation and the banner's own Mode rows, with limits from autonomy.py.
    assert "Supervised mode" in text and "Workspace autonomy" in text
    more, base = autonomy.AUTONOMOUS, autonomy.SUPERVISED
    assert f"up to {base.experiments} experiments x {base.experiment_seconds} s" in text
    assert f"{more.experiments} x {more.experiment_seconds} s" in text
    assert "free" in text and "offline" in text and "still cost" in text
    assert len(prompts) == 1 and "Type autonomy" in prompts[0]
    assert ("Autonomy does not change the approvals for coding tasks, cluster jobs, research data\n"
            "access or publication. Model calls on a paid route still cost.") in text
    assert "independent check fails with identical output twice in a row" in text
    assert "approved tests run\nthere or in your configured test wrapper" in text
    assert "paid model calls and publication" not in text


def test_autonomy_step_declines_at_end_of_input(tmp_path, monkeypatch, offline):
    from amazonia.setup_steps import autonomy_step
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    assert autonomy_step(Store(tmp_path), LOCAL, account_setup._yes) == "skipped: supervised"
    assert Store(tmp_path).get("autonomy", "workspace") is None


def test_autonomy_step_grant_on_the_typed_word_matches_the_cli_record(tmp_path, monkeypatch, offline, capsys):
    from amazonia.setup_steps import autonomy_step
    monkeypatch.setattr(autonomy.time, "time", lambda: 1_700_000_000.5)
    _answers(monkeypatch, " Autonomy ")
    assert autonomy_step(Store(tmp_path / "setup"), LOCAL, account_setup._yes) == "done: workspace autonomy on"
    granted = Store(tmp_path / "setup").get("autonomy", "workspace")
    assert granted == _cli_grant(tmp_path / "cli", monkeypatch)
    assert autonomy.workspace_limits(Store(tmp_path / "setup")) == (autonomy.AUTONOMOUS, granted["digest"])
    assert "amazonia autonomy revoke --state <dir>." in capsys.readouterr().out


def test_autonomy_step_rerun_keeps_an_existing_grant_by_default(tmp_path, monkeypatch, offline):
    from amazonia.setup_steps import autonomy_step
    store = Store(tmp_path)
    granted = autonomy.set_workspace(store, True)
    prompts = _answers(monkeypatch, "")
    assert autonomy_step(store, LOCAL, account_setup._yes) == "done: workspace autonomy on"
    assert store.get("autonomy", "workspace") == granted
    assert "supervised" in prompts[0]
    _answers(monkeypatch, "y")
    assert autonomy_step(store, LOCAL, account_setup._yes) == "done: supervised"
    assert autonomy.workspace_grant(store) is None


def test_autonomy_step_names_a_free_route_as_free(tmp_path, monkeypatch, offline, capsys):
    from amazonia.setup_steps import autonomy_step
    _answers(monkeypatch, "")
    autonomy_step(Store(tmp_path), LOCAL, account_setup._yes)
    text = capsys.readouterr().out
    assert "This route is free" in text


# SSH

@pytest.mark.parametrize("answer", ["", "n"])
def test_ssh_step_skips_without_a_yes(tmp_path, monkeypatch, offline, answer, capsys):
    from amazonia.setup_steps import ssh_step
    monkeypatch.setattr("amazonia.ssh_onboarding.setup_remote", lambda *a, **kw: pytest.fail("no SSH"))
    _answers(monkeypatch, answer)
    assert ssh_step(tmp_path, Store(tmp_path), account_setup._yes) == "skipped"
    text = capsys.readouterr().out
    assert ("amazonia ssh uses SSH keys only; clusters that require Duo or a password\n"
            "at login are not supported yet.") in text


HINT = "; check with amazonia ssh --check {} before retrying"


@pytest.mark.parametrize(("result", "writes", "status"), [
    (0, ("profile", "host"), "done"),
    (0, ("profile",), "done: SSH saved; Remote not installed"),
    (0, (), "done: SSH saved; Remote not installed"),
    (1, ("profile",), "failed: amazonia ssh exited with 1" + HINT.format("hpc")),
    (1, (), "failed: amazonia ssh exited with 1" + HINT.format("<alias>")),
    (Blocked("Host key is not in known_hosts"), ("profile",),
     "failed: Host key is not in known_hosts" + HINT.format("hpc")),
    (KeyboardInterrupt(), ("profile",), "skipped: interrupted"),
    (KeyboardInterrupt(), (), "skipped: interrupted")])
def test_ssh_step_runs_setup_remote_only_after_yes(tmp_path, monkeypatch, offline, result, writes, status,
                                                   capsys):
    from amazonia.setup_steps import ssh_step
    store, calls = Store(tmp_path), []
    store.put("ssh_profiles", "old", {"alias": "old", "hostname": "old.example"})

    def setup_remote(state, *, python=None):
        calls.append((Path(state), python))
        if "profile" in writes:
            store.put("ssh_profiles", "hpc", {"alias": "hpc", "hostname": "login.example"})
        if "host" in writes:
            store.put("hosts", "hpc", {"host": {"id": "hpc", "ssh_alias": "hpc"}})
        if isinstance(result, BaseException):
            raise result
        return result

    monkeypatch.setattr("amazonia.ssh_onboarding.setup_remote", setup_remote)
    _answers(monkeypatch, "y")
    assert ssh_step(tmp_path, store, account_setup._yes) == status
    assert calls == [(tmp_path, None)]
    text = capsys.readouterr().out
    assert "Saved SSH profiles: 1" in text
    if status.startswith("failed") or (status == "skipped: interrupted" and writes):
        alias = "hpc" if writes else "<alias>"
        assert f"amazonia ssh --state <dir> --check {alias} before retrying" in text


# Context

def _snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in Path(root).rglob("*") if p.is_file()}


def test_context_step_is_read_only_and_shows_the_route_budget(tmp_path, monkeypatch, offline, capsys):
    import tomllib
    from amazonia.setup_steps import context_step
    store = Store(tmp_path)
    store.put("runtime", "context_limits", {LOCAL: {"tokens": 16384}})
    before = _snapshot(tmp_path)
    assert context_step(store, LOCAL) == "done: 16,384-token limit"
    assert _snapshot(tmp_path) == before
    settings = tomllib.loads(AGENT.joinpath("agent.toml").read_text(encoding="utf-8"))
    limit, budget = limits(store, LOCAL, settings, Capabilities(create_tools(None, None, "x")).specs)
    text = capsys.readouterr().out
    assert limit == 16384 and f"{budget:,} bytes" in text
    assert "AMAZONIA uses up to 16,384 tokens of context on this route (the model may support more)." in text
    assert "88%" in text and "short summary of your requests" in text and "archived" in text
    assert "amazonia trace <session> --state <dir>" in text
    assert "Ollama (local)" in text


def test_context_step_without_a_model_is_skipped(tmp_path, offline):
    from amazonia.setup_steps import context_step
    assert context_step(Store(tmp_path), None) == "skipped: no model configured"


def test_guided_setup_shows_and_grants_through_typed_answers(tmp_path, guided, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr("amazonia.ssh_onboarding.setup_remote",
                        lambda state, python=None: calls.append("ssh") or 0)
    # Docker is installed but its engine is not running.
    monkeypatch.setattr(managed_code, "provision_tests", lambda store: False)
    monkeypatch.setattr("shutil.which", lambda name: "/usr/bin/" + name)
    _answers(monkeypatch, "n", "y", "autonomy", "y")
    assert account_setup.all_accounts(tmp_path) == 0
    rows = _summary(capsys.readouterr().out)
    assert rows["Sandbox"] == "pending: no Linux Docker engine answered"
    assert rows["Autonomy"] == "done: workspace autonomy on"
    assert rows["SSH Remote"] == "done: SSH saved; Remote not installed" and calls == ["ssh"]
    assert autonomy.workspace_grant(Store(tmp_path)) is not None


# /mode

class Recorder:
    def __init__(self):
        self.lines = []

    def line(self, value="", *, style=None):
        self.lines.append(str(value))

    def text(self):
        return "\n".join(self.lines)


def _mode(home, user, model=LOCAL):
    terminal = Recorder()
    handled = _command(user, home, "s-mode", None, terminal, None, SimpleNamespace(selection=model))
    return handled, terminal.text()


@pytest.fixture
def home(tmp_path, offline, monkeypatch):
    monkeypatch.setattr(sys, "stdin", Terminal())
    home = Home(tmp_path / "state", tmp_path / "vault")
    yield home
    home.ssh_sessions.close()


def test_mode_shows_the_banner_mode_row(home, monkeypatch):
    _answers(monkeypatch)
    handled, text = _mode(home, "/mode")
    assert handled
    assert text.splitlines()[0].startswith("  Mode       Supervised: up to 8 experiments x 40 s")
    assert "/mode autonomy" in text and "/mode supervised" in text
    autonomy.set_workspace(home.store, True)
    assert "Workspace autonomy ON" in _mode(home, "/mode", PAID)[1]
    assert "model calls on a paid route still cost" in _mode(home, "/mode", PAID)[1]


@pytest.mark.parametrize("answer", ["", "n", "y", "yes", "sure", "auto nomy"])
def test_mode_autonomy_needs_the_typed_word(home, monkeypatch, answer):
    prompts = _answers(monkeypatch, answer)
    handled, text = _mode(home, "/mode autonomy")
    assert handled and autonomy.workspace_grant(home.store) is None
    assert len(prompts) == 1 and "Type autonomy" in prompts[0]
    assert "not granted" in text


def test_mode_autonomy_declines_at_end_of_input(home, monkeypatch):
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    handled, text = _mode(home, "/mode autonomy")
    assert handled and "not granted" in text
    assert home.store.get("autonomy", "workspace") is None


def test_mode_autonomy_refuses_piped_stdin_without_a_prompt(home, monkeypatch):
    monkeypatch.setattr(sys, "stdin", io.StringIO("autonomy\n"))
    _answers(monkeypatch)
    with pytest.raises(Blocked, match="your own interactive terminal"):
        _mode(home, "/mode autonomy")
    assert home.store.get("autonomy", "workspace") is None
    # Showing and revoking stay available.
    assert _mode(home, "/mode")[0] and _mode(home, "/mode supervised")[0]


def test_mode_autonomy_grants_the_cli_record_and_supervised_revokes(home, tmp_path, monkeypatch):
    monkeypatch.setattr(autonomy.time, "time", lambda: 1_700_000_000.5)
    _answers(monkeypatch, "autonomy")
    handled, text = _mode(home, "/mode autonomy")
    assert handled and "Workspace autonomy ON" in text
    assert "amazonia autonomy revoke --state <dir>." in text
    granted = home.store.get("autonomy", "workspace")
    assert granted == _cli_grant(tmp_path / "cli", monkeypatch)
    _answers(monkeypatch)
    assert "already on" in _mode(home, "/mode autonomy")[1]
    assert home.store.get("autonomy", "workspace") == granted
    handled, text = _mode(home, "/mode supervised")
    assert handled and autonomy.workspace_grant(home.store) is None
    assert "Supervised: up to 8" in text
    assert home.store.get("autonomy", "workspace") == {"mode": "supervised"}


def test_mode_rejects_unknown_arguments_and_leaves_other_commands(home, monkeypatch):
    _answers(monkeypatch)
    handled, text = _mode(home, "/mode turbo")
    assert handled and "Use /mode, /mode autonomy or /mode supervised" in text
    assert autonomy.workspace_grant(home.store) is None
    assert _mode(home, "/models")[0] is False
    shown = _mode(home, "/help")[1]
    assert "/mode autonomy                Turn on workspace autonomy (type autonomy to confirm)" in shown
    assert "/mode supervised              Turn off workspace autonomy" in shown


def test_hub_message_cannot_trigger_mode(home, monkeypatch):
    """A Hub text reaches the model path only; an operator's /mode stays a local command."""
    with open_interactive(home.store, "fixture", "ollama-local:test"):
        pass
    queue_steering(home.store, "fixture", "/mode autonomy")
    inbox = home.store.get("hub_steering", "fixture")["id"]
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)
    prompts_seen = []

    def turn(self, prompt, *, progress, steering_id=None):
        prompts_seen.append((prompt, steering_id))
        return {"text": "Noted", "turn_events": []}

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    # The operator's /mode is local; the reviewed Hub text then goes to the model, with a "y"
    # typed for the Hub review only. No grant confirmation is ever asked.
    prompts = _answers(monkeypatch, "/mode", "/hub-inbox", "y", "exit")
    assert chat(home, model="ollama-local:test", session="fixture", plain=True) == 0
    assert [steering for _, steering in prompts_seen] == [inbox]
    assert prompts_seen[0][0].startswith("/mode autonomy")
    assert not any("workspace autonomy" in prompt.lower() for prompt in prompts)
    assert autonomy.workspace_grant(home.store) is None
    assert home.store.get("autonomy", "workspace") is None


def test_steering_review_sends_a_mode_text_to_the_model_only(home, monkeypatch):
    with open_interactive(home.store, "fixture", "ollama-local:test"):
        pass
    review = chat_steering._steering_review(home.store, "fixture", Recorder())
    queue_steering(home.store, "fixture", "/mode autonomy")
    _answers(monkeypatch, "y")
    steering_id, text, _ = review(None)
    assert text == "/mode autonomy"
    assert home.store.get("autonomy", "workspace") is None


def test_model_reply_cannot_trigger_mode(home, monkeypatch):
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)

    def turn(self, prompt, *, progress, steering_id=None):
        return {"text": "/mode autonomy\nyes", "turn_events": []}

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    prompts = _answers(monkeypatch, "hello", "exit")
    assert chat(home, model="ollama-local:test", session="fixture", plain=True) == 0
    assert len(prompts) == 2 and home.store.get("autonomy", "workspace") is None
    # No model-proposable action changes the mode.
    assert not any("autonomy" in action or "workspace_mode" in action for action in ACTIONS)


def _touches_autonomy(node):
    """A reference to set_workspace in any form, or a direct write of the autonomy record."""
    if isinstance(node, ast.Attribute) and node.attr == "set_workspace":
        return True
    if isinstance(node, ast.Name) and node.id == "set_workspace":
        return True
    if isinstance(node, ast.ImportFrom) and any(alias.name == "set_workspace" for alias in node.names):
        return True
    if isinstance(node, ast.Constant) and node.value == "set_workspace":
        return True
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "put"
            and bool(node.args) and isinstance(node.args[0], ast.Constant) and node.args[0].value == "autonomy")


def test_only_terminal_modules_install_workspace_autonomy():
    root = Path(__file__).resolve().parents[2] / "src" / "amazonia"
    callers = set()
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        if any(_touches_autonomy(node) for node in ast.walk(tree)):
            callers.add(path.stem)
    assert callers == {"autonomy", "cli", "workspace_mode", "setup_steps"}


@pytest.mark.parametrize("source", [
    "from .autonomy import set_workspace as grant\n",
    "set_workspace(store, True)\n",
    "getattr(autonomy, 'set_workspace')(store, True)\n",
    "store.put('autonomy', 'workspace', {})\n",
    "autonomy.set_workspace(store, True)\n"])
def test_autonomy_guard_sees_every_form(source):
    assert any(_touches_autonomy(node) for node in ast.walk(ast.parse(source)))
