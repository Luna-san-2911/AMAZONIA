"""R40 W3-2: `amazonia acp --env-file` loads only credential names from a private file."""
from __future__ import annotations

import os

import pytest

from amazonia import env_file
from amazonia.storage import Blocked

SECRET = "sk-very-secret-value"


def _write(tmp_path, text, mode=0o600):
    path = tmp_path / "env"
    path.write_text(text)
    path.chmod(mode)
    return path


def test_loads_allowed_names_only(tmp_path):
    path = _write(tmp_path, f"# comment\n\nexport OLLAMA_API_KEY={SECRET}\nANTHROPIC_API_KEY=\"{SECRET}2\"\n"
                  f"AMAZONIA_MODEL=ollama-cloud:x\nAMAZONIA_BYOK_AB12_API_KEY={SECRET}3\n"
                  f"AMAZONIA_LITERATURE_EMAIL=a@b.org\nAMAZONIA_S2_API_KEY=s\nAMAZONIA_NCBI_API_KEY=n\n"
                  f"PATH=/evil\nLD_PRELOAD=/x.so\nnot a line\n")
    env = {"PATH": "/usr/bin"}
    result = env_file.load(path, env)
    assert env["PATH"] == "/usr/bin" and "LD_PRELOAD" not in env
    assert env["ANTHROPIC_API_KEY"] == SECRET + "2" and env["OLLAMA_API_KEY"] == SECRET
    assert result["rejected"] == 3 and "OLLAMA_API_KEY" in result["loaded"]
    assert len(result["loaded"]) == 7


def test_never_echoes_values(tmp_path):
    path = _write(tmp_path, f"OPENAI_API_KEY={SECRET}\nBAD={SECRET}\n")
    result = env_file.load(path, {})
    assert SECRET not in repr(result)
    bad = _write(tmp_path, f"OPENAI_API_KEY={SECRET}\n", mode=0o644)
    with pytest.raises(Blocked) as exc:
        env_file.load(bad, {})
    assert SECRET not in str(exc.value)


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604, 0o666])
def test_refuses_group_or_other_bits(tmp_path, mode):
    with pytest.raises(Blocked, match="chmod 600"):
        env_file.load(_write(tmp_path, "OPENAI_API_KEY=x\n", mode), {})


def test_accepts_stricter_mode(tmp_path):
    env = {}
    env_file.load(_write(tmp_path, "OPENAI_API_KEY=x\n", 0o400), env)
    assert env == {"OPENAI_API_KEY": "x"}


def test_refuses_symlink_and_directory(tmp_path):
    real = _write(tmp_path, "OPENAI_API_KEY=x\n")
    link = tmp_path / "link"
    link.symlink_to(real)
    with pytest.raises(Blocked):
        env_file.load(link, {})
    with pytest.raises(Blocked):
        env_file.load(tmp_path, {})
    with pytest.raises(Blocked):
        env_file.load(tmp_path / "missing", {})


def test_refuses_other_owner(tmp_path, monkeypatch):
    path = _write(tmp_path, "OPENAI_API_KEY=x\n")
    owner = os.stat(path).st_uid
    monkeypatch.setattr(os, "getuid", lambda: owner + 1)
    with pytest.raises(Blocked, match="owned"):
        env_file.load(path, {})


def test_cli_parser_takes_env_file_and_approve(monkeypatch, tmp_path):
    from amazonia import cli
    monkeypatch.setattr("sys.argv", ["amazonia", "acp", "--env-file", str(tmp_path / "e")])
    assert cli.parse().env_file == tmp_path / "e"
    monkeypatch.setattr("sys.argv", ["amazonia", "approve", "--list"])
    assert cli.parse().list is True


def test_cli_env_file_default_from_environment(monkeypatch, tmp_path):
    from amazonia import cli
    monkeypatch.setenv("AMAZONIA_ENV_FILE", str(tmp_path / "e"))
    monkeypatch.setattr("sys.argv", ["amazonia", "acp"])
    assert str(cli.parse().env_file) == str(tmp_path / "e")
