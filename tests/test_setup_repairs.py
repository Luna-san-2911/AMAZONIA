"""Setup regression tests: credential reuse, safe paths and trusted client installers."""
import io
import hashlib
import json
import tarfile
import zipfile
from pathlib import Path

import pytest

from amazonia import managed_clients as clients
from amazonia import onboarding
from amazonia.installation import setup_vault, vault_path
from amazonia.storage import Blocked, Store, read_json, write_json


class TTY(io.StringIO):
    def isatty(self): return True


def test_ollama_cloud_existing_environment_key_is_reported_and_reused(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", TTY())
    monkeypatch.setenv("OLLAMA_API_KEY", "already-set")
    monkeypatch.setattr(onboarding, "available_models", lambda p: [])
    answers = iter(["ollama-cloud", "glm-5.3-flash"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt:
                        pytest.fail("Existing environment key must not be requested"))
    assert onboarding.setup(tmp_path) == 0
    output = capsys.readouterr().out
    assert "already configured via environment variable" in output
    assert "already-set" not in output
    assert "Reusing the existing key" in output
    assert read_json(onboarding.config_path(tmp_path)) == {
        "model": "ollama-cloud:glm-5.3-flash"}


def test_saved_credential_reuse_is_explicit_and_does_not_prompt_for_secret(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", TTY())
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.setattr(onboarding, "read_credential",
                        lambda provider: "stored-secret" if provider == "ollama-cloud" else None)
    monkeypatch.setattr(onboarding, "available_models", lambda p: [])
    answers = iter(["ollama-cloud", "n", "glm-5.3"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt:
                        pytest.fail("Saved key must not be requested"))
    monkeypatch.setattr(onboarding, "save_credential", lambda *a:
                        pytest.fail("Saved key must not be replaced"))
    assert onboarding.setup(tmp_path) == 0
    output = capsys.readouterr().out
    assert "operating system credential vault" in output
    assert "reused without modifying" in output
    assert "stored-secret" not in output


def test_saved_credential_replacement_only_after_explicit_yes(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", TTY())
    monkeypatch.delenv("OLLAMA_API_KEY", raising=False)
    monkeypatch.setattr(onboarding, "read_credential", lambda p: "prior-key")
    monkeypatch.setattr(onboarding, "available_models", lambda p: [])
    answers = iter(["ollama-cloud", "yes", "glm-5.3"])
    monkeypatch.setattr("builtins.input", lambda prompt: next(answers))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "new-key")
    stored = []
    monkeypatch.setattr(onboarding, "save_credential", lambda p, key:
                        stored.append((p, key)))
    assert onboarding.setup(tmp_path) == 0
    assert stored == [("ollama-cloud", "new-key")]
    assert "new-key" not in onboarding.config_path(tmp_path).read_text()


def test_vault_refuses_boolean_path_and_preserves_previous_directory(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", TTY())
    state = tmp_path / "state"
    old = tmp_path / "AMAZONIA" / "y"
    old.mkdir(parents=True)
    (old / "previous.md").write_text("Do not delete!")
    Store(state).put("runtime", "vault", {"path": str(old)})
    answers = iter(["y", str(tmp_path / "corrected"), "yes"])
    monkeypatch.setattr("builtins.input", lambda p: next(answers))
    assert setup_vault(state) == 0
    assert vault_path(state) == tmp_path / "corrected"
    assert (old / "previous.md").read_text() == "Do not delete!"
    output = capsys.readouterr().out
    assert "Please enter a folder path" in output
    assert "not deleted or moved" in output


def test_vault_rejects_unconfirmed_migration(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", TTY())
    state = tmp_path / "state"
    old = tmp_path / "original"
    old.mkdir()
    Store(state).put("runtime", "vault", {"path": str(old)})
    new = tmp_path / "new-vault"
    answers = iter([str(new), "n"])
    monkeypatch.setattr("builtins.input", lambda p: next(answers))
    assert setup_vault(state) == 0
    assert vault_path(state) == old
    assert not new.exists()


def test_vault_receipts_block_unreviewed_migration(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin", TTY())
    state = tmp_path / "state"
    old = tmp_path / "original"
    old.mkdir()
    store = Store(state)
    store.put("runtime", "vault", {"path": str(old)})
    store.put("memory_receipts", "receipt", {"path": "some.md"})
    monkeypatch.setattr("builtins.input", lambda p: str(tmp_path / "other"))
    with pytest.raises(Blocked, match="explicit vault migration"):
        setup_vault(state)
    assert vault_path(state) == old


def test_client_archive_extraction_is_only_expected_binary(tmp_path):
    binary = b"verified-executable-bytes"
    archive = tmp_path / "gh.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("gh_2.106.0_windows_amd64/bin/gh.exe", binary)
        z.writestr("../../evil.txt", "untrusted")
    target = tmp_path / "gh.exe"
    clients._extract_binary(archive, target, "gh.exe")
    assert target.read_bytes() == binary
    assert not (tmp_path / "evil.txt").exists()


def test_executable_archive_rejects_duplicate_entries(tmp_path):
    archive = tmp_path / "entire.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a/entire.exe", "first")
        z.writestr("b/entire.exe", "second")
    with pytest.raises(Blocked, match="exactly one"):
        clients._extract_binary(archive, tmp_path / "entire.exe", "entire.exe")


def test_tar_extracts_single_regular_executable(tmp_path):
    archive = tmp_path / "entire.tar.gz"
    content = b"binary"
    with tarfile.open(archive, "w:gz") as t:
        member = tarfile.TarInfo("entire")
        member.size = len(content)
        t.addfile(member, io.BytesIO(content))
    target = tmp_path / "entire"
    clients._extract_binary(archive, target, "entire")
    assert target.read_bytes() == content


def test_release_checksum_is_verified_before_archive_extraction(tmp_path, monkeypatch):
    archive = tmp_path / "download.zip"
    data = b"fake archive bytes"
    class Response(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def geturl(self): return "https://github.com/cli/cli/releases/download/v1/file.zip"
    monkeypatch.setattr(clients.urllib.request, "urlopen",
                        lambda request, timeout: Response(data))
    clients._download_verified(
        "https://github.com/cli/cli/releases/download/v1/file.zip",
        hashlib.sha256(data).hexdigest(), archive)
    assert archive.read_bytes() == data
    with pytest.raises(Blocked, match="SHA-256 mismatch"):
        clients._download_verified("https://github.com/cli/cli/releases/download/v1/file.zip",
                                   "0" * 64, archive)


def test_managed_client_is_resolved_by_absolute_path_without_changing_path(tmp_path):
    state = tmp_path / "state"
    executable = state / "runtime" / "clients" / "gh-test" / "gh"
    executable.parent.mkdir(parents=True)
    executable.write_bytes(b"fake executable")
    Store(state).put("runtime", "client_gh", {"argv": [str(executable)]})
    assert clients.client_command(state, "gh") == [str(executable)]


def test_missing_node_blocks_optional_obsidian_install(tmp_path, monkeypatch):
    monkeypatch.setattr("amazonia.node_runtime._existing_node", lambda: None)
    def unavailable(*args, **kwargs):
        raise Blocked("optional runtime unavailable")
    monkeypatch.setattr("amazonia.node_runtime._portable_node", unavailable)
    with pytest.raises(Blocked, match="optional runtime unavailable"):
        clients.install_client(tmp_path, "ob")

