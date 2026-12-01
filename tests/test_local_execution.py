"""Local R execution is a single approved action, not an unrestricted Core shell."""
from pathlib import Path

import pytest

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia import local_scripts
from amazonia.process import Result
from amazonia.storage import Blocked, checksum
from amazonia.presentation import describe


def fixture(tmp_path, monkeypatch):
    home = Home(tmp_path / "home", tmp_path / "vault")
    script = tmp_path / "analysis.R"
    script.write_text("cat('analysis complete\\n')\n")
    program = tmp_path / "Rscript"
    program.write_bytes(b"test executable")
    monkeypatch.setattr(local_scripts, "_rscript_executable",
                        lambda explicit="": program.resolve())
    return home, script


def test_local_r_requires_approval_and_pins_hash(tmp_path, monkeypatch):
    home, script = fixture(tmp_path, monkeypatch)
    calls = []
    def fake_run(argv, **kwargs):
        calls.append((argv, kwargs))
        return Result(0, "analysis complete\n", "")
    monkeypatch.setattr(local_scripts, "run", fake_run)
    actions = Actions(home)
    proposal = actions.propose("run_local_r", {
        "script": str(script), "args": ["--mode", "normal"],
        "timeout": 15}, "session")
    assert proposal["status"] == "pending"
    assert proposal["parameters"]["script_sha256"] == checksum(script)
    assert proposal["parameters"]["working_dir"] == str(tmp_path.resolve())
    assert "user account permissions" in describe(proposal)
    assert calls == []
    with pytest.raises(Blocked, match="Approval"):
        actions.execute(proposal["id"], "session", "wrong")
    assert calls == []
    result = actions.execute(proposal["id"], "session", proposal["fingerprint"])
    assert len(calls) == 1
    assert calls[0][0] == [str(tmp_path / "Rscript"), str(script), "--mode", "normal"]
    assert calls[0][1]["cwd"] == tmp_path.resolve()
    assert calls[0][1]["timeout"] == 15
    assert result["exit_code"] == 0 and not result["scientifically_validated"]
    assert "analysis complete" in Path(result["stdout_log"]).read_text()
    assert home.store.get("local_run_receipts", result["run_id"])["status"] == "completed"


def test_r_script_modified_after_approval_never_executes(tmp_path, monkeypatch):
    home, script = fixture(tmp_path, monkeypatch)
    actions = Actions(home)
    proposal = actions.propose("run_local_r", {"script": str(script)}, "session")
    script.write_text("cat('changed')\n")
    monkeypatch.setattr(local_scripts, "run",
                        lambda *a, **kw: pytest.fail("modified script executed"))
    with pytest.raises(Blocked, match="changed"):
        actions.execute(proposal["id"], "session", proposal["fingerprint"])
    assert actions.get(proposal["id"], "session")["status"] == "needs_reconciliation"


def test_local_r_rejects_shell_commands_and_vault_scripts(tmp_path, monkeypatch):
    home, script = fixture(tmp_path, monkeypatch)
    actions = Actions(home)
    with pytest.raises(Blocked, match="absolute"):
        actions.propose("run_local_r", {"script": "scripts/analysis.R"}, "session")
    with pytest.raises(ValueError, match="Unexpected"):
        actions.propose("run_local_r", {"script": str(script), "shell": True}, "session")
    with pytest.raises(ValueError, match="arguments"):
        actions.propose("run_local_r", {"script": str(script), "args": ["x\nnot-safe"]}, "session")
    with pytest.raises(ValueError, match="time"):
        actions.propose("run_local_r", {"script": str(script), "timeout": 0}, "session")
    vault_script = home.vault.root / "private.R"
    vault_script.write_text("print(1)")
    with pytest.raises(Blocked, match="Obsidian"):
        actions.propose("run_local_r", {"script": str(vault_script)}, "session")
    symlink = tmp_path / "shortcut.R"
    try:
        symlink.symlink_to(script)
    except OSError:
        pytest.skip("Symlinks unavailable on this host")
    with pytest.raises(Blocked, match="symlinked"):
        actions.propose("run_local_r", {"script": str(symlink)}, "session")


def test_local_r_filters_account_secrets_and_does_not_claim_qc(tmp_path, monkeypatch):
    home, script = fixture(tmp_path, monkeypatch)
    monkeypatch.setenv("OLLAMA_API_KEY", "secret")
    monkeypatch.setenv("GITHUB_TOKEN", "secret")
    monkeypatch.setenv("R_LIBS_USER", "/tmp/r-project-libs")
    actions = Actions(home)
    proposal = actions.propose("run_local_r", {"script": str(script)}, "session")
    def fake_run(argv, **kw):
        assert "OLLAMA_API_KEY" not in kw["env"]
        assert "GITHUB_TOKEN" not in kw["env"]
        assert kw["env"]["R_LIBS_USER"] == "/tmp/r-project-libs"
        return Result(0, "numeric output", "")
    monkeypatch.setattr(local_scripts, "run", fake_run)
    result = actions.execute(proposal["id"], "session", proposal["fingerprint"])
    assert result["scientifically_validated"] is False


def test_failed_r_run_preserves_diagnostics_and_does_not_autoretry(tmp_path, monkeypatch):
    home, script = fixture(tmp_path, monkeypatch)
    actions = Actions(home)
    proposal = actions.propose("run_local_r", {"script": str(script)}, "session")
    count = []
    def fail_run(argv, **kw):
        count.append(1)
        return Result(1, "", "failed in the R code")
    monkeypatch.setattr(local_scripts, "run", fail_run)
    with pytest.raises(Blocked, match="exit code 1"):
        actions.execute(proposal["id"], "session", proposal["fingerprint"])
    assert len(count) == 1
    assert actions.get(proposal["id"], "session")["status"] == "needs_reconciliation"
    assert home.store.items("local_run_receipts")[0]["status"] == "failed"


def test_terminal_r_approval_one_confirmation_only(tmp_path, monkeypatch, capsys):
    from amazonia.chat import _confirm_action
    home, script = fixture(tmp_path, monkeypatch)
    actions = Actions(home)
    proposal = actions.propose("run_local_r", {"script": str(script)}, "session")
    inputs = []
    monkeypatch.setattr("builtins.input",
                        lambda question: inputs.append(question) or "y")
    monkeypatch.setattr(local_scripts, "run",
                        lambda *a, **k: Result(0, "okay", ""))
    _confirm_action(home, actions, "session", proposal)
    assert len(inputs) == 1
    assert "Run this R script" in inputs[0]
    assert not actions.pending("session")
    output = capsys.readouterr().out
    assert str(script) in output
