"""Scoped coding tools with realistic repository artifacts and protected files."""
import subprocess

import pytest

from amazonia.egin_bridge import Capabilities
from amazonia import managed_code
from amazonia.managed_code import worker_tools
from amazonia.process import Result
from amazonia.storage import Blocked, Store


def test_ranges_search_and_guarded_edits(tmp_path):
    root = tmp_path
    src = root / "src"
    src.mkdir()
    original = src / "analysis.py"
    original.write_bytes(b"# synthetic fixture padding\r\n" * 38_000 + b"return threshold\r\n")
    (src / "other.py").write_text("threshold\n", encoding="utf-8")
    (src / ".env").write_text("threshold/private", encoding="utf-8")
    tools = Capabilities(worker_tools(root, True, protected=lambda path: path == "src/validator.py"))
    page = tools.invoke("list_code_page", {"scope": "src", "limit": 1})
    assert page == {"paths": ["src/analysis.py"], "next_offset": 1}
    found = tools.invoke("search_code", {"query": "threshold", "limit": 1})
    assert found["matches"] == [{"path": "src/analysis.py", "line": 38_001, "text": "return threshold"}]
    next_page = tools.invoke("search_code", {"query": "threshold", "file_offset": found["next_file"],
                                               "after_line": found["next_after_line"]})
    assert [entry["path"] for entry in next_page["matches"]] == ["src/other.py"]
    lines = tools.invoke("read_code_range", {"path": "src/analysis.py", "start_line": 38_000, "limit": 1})
    assert lines["text"] == "# synthetic fixture padding\r\n" and lines["next_line"] == 38_001
    small = src / "other.py"
    tools.invoke("edit_code", {"path": "src/other.py", "old": "threshold", "new": "revised_threshold"})
    assert small.read_text() == "revised_threshold\n"
    with pytest.raises(Blocked, match="protected"):
        tools.invoke("move_code", {"path": "src/other.py", "destination": "src/validator.py"})
    tools.invoke("move_code", {"path": "src/other.py", "destination": "renamed.py"})
    with pytest.raises(Blocked, match="changed"):
        tools.invoke("remove_code", {"path": "renamed.py", "sha256": "wrong"})
    current = tools.invoke("read_code_range", {"path": "renamed.py"})
    tools.invoke("remove_code", {"path": "renamed.py", "sha256": current["sha256"]})
    assert not (root / "renamed.py").exists()
    assert "edit_code" not in Capabilities(worker_tools(root, False)).functions


def test_git_diff_cannot_expand_into_a_directory_with_protected_files(tmp_path):
    def git(*args):
        subprocess.run(["git", "-C", str(tmp_path), *args], check=True, capture_output=True)

    git("init")
    src = tmp_path / "src"
    src.mkdir()
    (src / "analysis.py").write_text("value = 1\n", encoding="utf-8")
    (src / ".env").write_text("secret = old\n", encoding="utf-8")
    git("add", "--force", "--", "src")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
    (src / "analysis.py").write_text("value = 2\n", encoding="utf-8")
    (src / ".env").write_text("secret = changed\n", encoding="utf-8")
    tools = Capabilities(worker_tools(tmp_path, False))
    diff = tools.invoke("inspect_git", {"operation": "diff", "path": "src/analysis.py"})
    assert "+value = 2" in diff["text"] and "secret" not in diff["text"]
    with pytest.raises(Blocked, match="directory"):
        tools.invoke("inspect_git", {"operation": "diff", "path": "src"})
    with pytest.raises(Blocked, match="outside"):
        tools.invoke("inspect_git", {"operation": "diff", "path": "src/.env"})


def test_exploration_rejects_a_remote_docker_context(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    store.put("runtime", "test_image", {"id": "sha256:" + "a" * 64, "smoke_passed": True})
    monkeypatch.setattr(managed_code.shutil, "which", lambda name: "docker")
    monkeypatch.setenv("DOCKER_HOST", "unix:///fixture.sock")
    monkeypatch.setenv("DOCKER_CONTEXT", "remote-fixture")

    def inspect(command, **kwargs):
        assert command[-1] == "remote-fixture"
        return "ssh://remote.example.invalid"

    monkeypatch.setattr(managed_code.subprocess, "check_output", inspect)
    assert managed_code.exploration_endpoint(store) is None


def test_docker_experiment_dispatch_keeps_pinned_local_isolation(tmp_path, monkeypatch):
    from pathlib import Path
    from types import SimpleNamespace

    root = tmp_path / "work"
    root.mkdir()
    (root / ".env").write_text("TEST_SECRET=placeholder", encoding="utf-8")
    (root / "analysis.py").write_text("value = 1", encoding="utf-8")
    store = Store(tmp_path / "state")
    image = "sha256:" + "a" * 64
    store.put("runtime", "test_image", {"id": image, "smoke_passed": True})
    socket = "unix:///fixture.sock"
    monkeypatch.setenv("DOCKER_CONTEXT", "elsewhere")
    monkeypatch.setattr(managed_code.shutil, "which", lambda name: "docker")
    monkeypatch.setattr(managed_code, "docker_available", lambda endpoint: endpoint == socket)

    def execute(command, *, timeout, limit, env):
        assert command[:4] == ["docker", "--host", socket, "run"]
        assert {"--network=none", "--read-only", "--cap-drop=ALL", "--pull=never", image} <= set(command)
        assert command[-2:] == ["python", "--version"] and "DOCKER_CONTEXT" not in env
        mount = next(arg for arg in command if arg.startswith("type=bind,source="))
        path = Path(mount.removeprefix("type=bind,source=").partition(",target=")[0])
        assert list(p.name for p in path.iterdir()) == ["analysis.py"]
        return Result(0, "verified fixture", "")

    monkeypatch.setattr(managed_code, "run", execute)
    monkeypatch.setattr(managed_code.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0, stderr=""))
    assert managed_code.offline_test(store, root, ["python", "--version"],
                                    timeout=10, endpoint=socket).code == 0
