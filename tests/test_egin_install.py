"""Patch the exact pinned Egin source, or fail without partial modifications."""
from pathlib import Path
import subprocess

import pytest

from amazonia import egin_install as installer


def fake_checkout(tmp_path, monkeypatch):
    for relative, replacements in installer.PATCHES.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n\n".join(old for old, _ in replacements) + "\n", encoding="utf-8")

    def git(argv, **kwargs):
        assert kwargs["cwd"] == tmp_path
        if argv[1:] == ["rev-parse", "HEAD"]:
            return installer.EGIN_REVISION + "\n"
        assert argv[1:] == ["status", "--porcelain"]
        return ""

    monkeypatch.setattr(installer.subprocess, "check_output", git)
    return tmp_path


def test_native_windows_oauth_patch_preserves_unix_and_fails_closed(tmp_path, monkeypatch):
    root = fake_checkout(tmp_path, monkeypatch)
    installer.patch_checkout(root)
    oauth = (root / "src/tools/oauth.rs").read_text(encoding="utf-8")
    assert '#[cfg(unix)]\nfn save(file:' in oauth
    assert '#[cfg(not(unix))]\nfn save(_file:' in oauth
    assert 'bail!("OAuth token persistence is unavailable on this platform")' in oauth
    assert 'if !cfg!(unix) { bail!("OAuth token access is unavailable on this platform"); }' in oauth
    assert 'if !cfg!(unix) { bail!("OAuth sign-in is unavailable on this platform"); }' in oauth
    for relative, replacements in installer.PATCHES.items():
        patched = (root / relative).read_text(encoding="utf-8")
        assert all(new in patched for _, new in replacements)


def test_drifted_source_never_receives_partial_patch(tmp_path, monkeypatch):
    root = fake_checkout(tmp_path, monkeypatch)
    relative = "src/agent/mod.rs"
    (root / relative).write_text("upstream changed", encoding="utf-8")
    before = {name: (root / name).read_bytes() for name in installer.PATCHES}
    with pytest.raises(RuntimeError, match="source anchor mismatch"):
        installer.patch_checkout(root)
    assert all((root / name).read_bytes() == data for name, data in before.items())


def test_native_windows_logo_falls_back_without_unix_terminal_probe(tmp_path, monkeypatch):
    root = fake_checkout(tmp_path, monkeypatch)
    installer.patch_checkout(root)
    logo = (root / "src/tui/logo.rs").read_text(encoding="utf-8")
    assert "#[cfg(unix)]\nuse std::time::{Duration, Instant};" in logo
    assert "#[cfg(unix)]\nfn kitty_supported() -> bool {" in logo
    assert "#[cfg(not(unix))]\npub fn detect() -> Option<Proto> {\n" in logo
    assert "    None\n}\n\n#[cfg(unix)]\npub fn detect()" in logo


def test_candidate_transport_patch_projects_before_storage_and_replay(tmp_path, monkeypatch):
    root = fake_checkout(tmp_path, monkeypatch)
    installer.patch_checkout(root)
    run = (root / "src/agent/run.rs").read_text(encoding="utf-8")
    assert "sanitize_candidate_calls(&mut reply.message);\n        app.store.push_message" in run
    assert 'let candidate = parsed.as_ref().is_some_and(|v| v["action"] == "memory_candidate");' in run
    assert 'let action = if candidate { "memory_candidate" } else { "__invalid_arguments__" };' in run
    assert 'message.as_object_mut().unwrap().remove("openai_output");' in run
    assert 'message.as_object_mut().unwrap().remove("anthropic_content");' in run
    assert "sanitize_candidate_calls(&mut projected);" in run


def test_runtime_patch_accepts_crlf_with_empty_context_line(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=source, check=True)
    subprocess.run(["git", "config", "core.autocrlf", "true"], cwd=source, check=True)
    manifest = source / "Cargo.toml"
    manifest.write_bytes(b'features = ["download-binaries"]\n\n')
    patch = tmp_path / "runtime.patch"
    patch.write_bytes(
        b'--- a/Cargo.toml\r\n'
        b'+++ b/Cargo.toml\r\n'
        b'@@ -1,2 +1,2 @@\r\n'
        b'-features = ["download-binaries"]\r\n'
        b'+features = []\r\n'
        b'\r\n'
    )

    installer._apply_runtime_patch(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf"],
                                   source, patch, env=None)

    assert manifest.read_bytes() == b'features = []\n\n'
