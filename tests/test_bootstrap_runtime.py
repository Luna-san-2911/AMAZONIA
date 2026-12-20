"""The stdlib bootstrap works without agent deps, network or a real Windows host."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
import pytest

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "bootstrap.py"
spec = importlib.util.spec_from_file_location("bootstrap_runtime", MODULE)
bootstrap = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bootstrap)


def test_python_315_not_selected_for_home():
    assert bootstrap.installed_versions(probe_fn=lambda argv: ((3, 15, 2), "python315")) == {}
    assert bootstrap.SUPPORTED[0] == (3, 12)


def test_find_multiple_interpreters_in_preferred_order():
    def check(command):
        s = " ".join(command)
        if "3.12" in s:
            return (3, 12, 4), "/python312"
        if "3.11" in s:
            return (3, 11, 9), "/python311"
        return (3, 15, 2), "/python315"
    found = bootstrap.installed_versions(probe_fn=check)
    assert list(found)[:2] == [(3, 12), (3, 11)]
    assert (3, 15) not in found


def test_windows_launcher_uses_explicit_python_version():
    assert ("py", "-3.12") in bootstrap.commands_for((3, 12), "win32")
    assert ("python3.12",) in bootstrap.commands_for((3, 12), "linux")


def test_preserve_unsupported_existing_environment(tmp_path):
    old = tmp_path / ".amazonia-home"
    old.mkdir()
    (old / "keep").write_text("original")
    new = bootstrap.environment_target(tmp_path, (3, 11), existing=lambda _: None)
    assert new.name == ".amazonia-home-py311"
    assert (old / "keep").read_text() == "original"


def test_symlinked_environment_rejected(tmp_path):
    other = tmp_path / "outside"
    other.mkdir()
    try:
        (tmp_path / ".amazonia-home").symlink_to(other, target_is_directory=True)
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        pytest.skip("Windows runner does not have permission to create symlinks")
    with pytest.raises(bootstrap.BootstrapError, match="symlink"):
        bootstrap.environment_target(tmp_path, (3, 12))


def test_existing_home_environment_is_reused(tmp_path):
    old = tmp_path / ".amazonia-home"
    old.mkdir()
    assert bootstrap.select(tmp_path, discover=lambda: {(3, 12): "python312"},
                            existing=lambda p: (3, 11)) == (
                                (3, 11), str(bootstrap.python_in(old)))


def test_missing_python_has_safe_install_hint(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    with pytest.raises(bootstrap.BootstrapError, match="py install 3.12"):
        bootstrap.run_bootstrap(tmp_path, discover=lambda: {})


def test_dry_run_never_creates_environment(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    result = bootstrap.run_bootstrap(
        tmp_path, discover=lambda: {(3, 12): "python312"}, dry_run=True)
    assert result["version"] == "3.12"
    assert not (tmp_path / ".amazonia-home").exists()


def test_binary_wheel_preflight_and_pip_check_required(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    commands = []
    def fake_run(argv, **kwargs):
        commands.append([str(x) for x in argv])
        if argv[1:3] == ["-m", "venv"]:
            Path(argv[-1]).mkdir()
        return SimpleNamespace(returncode=0)
    result = bootstrap.run_bootstrap(
        tmp_path, discover=lambda: {(3, 12): "python312"},
        existing=lambda p: (3, 12) if p.is_dir() else None,
        runner=fake_run)
    assert result["version"] == "3.12"
    assert any("--dry-run" in c and "--only-binary=:all:" in c for c in commands)
    assert any(c[-2:] == ["pip", "check"] for c in commands)
    assert any("import amazonia.egin_runtime" in " ".join(c) for c in commands)


def test_wheel_failure_falls_back_without_deleting_existing_prefix(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    created = {}
    def fake_run(argv, **kwargs):
        if argv[1:3] == ["-m", "venv"]:
            p = Path(argv[-1])
            p.mkdir()
            created[p.name] = (3, 11) if "311" in p.name else (3, 12)
        if "--dry-run" in argv and Path(argv[0]) == bootstrap.python_in(tmp_path.resolve() / ".amazonia-home"):
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)
    result = bootstrap.run_bootstrap(
        tmp_path, discover=lambda: {(3, 12): "python312", (3, 11): "python311"},
        existing=lambda p: created.get(Path(p).name), runner=fake_run)
    assert result["version"] == "3.11"
    assert (tmp_path / ".amazonia-home").is_dir()
    assert (tmp_path / ".amazonia-home-py311").is_dir()


def test_explicit_version_never_switches_silently(tmp_path):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    def fake_run(argv, **kwargs):
        if argv[1:3] == ["-m", "venv"]:
            Path(argv[-1]).mkdir()
        return SimpleNamespace(returncode=1 if "--dry-run" in argv else 0)
    with pytest.raises(bootstrap.WheelUnavailable):
        bootstrap.run_bootstrap(
            tmp_path, requested=(3, 12),
            discover=lambda: {(3, 12): "python312", (3, 11): "python311"},
            existing=lambda p: (3, 12) if p.exists() else None, runner=fake_run)


def test_explicit_windows_provisioning_after_binary_failure(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[project]\nname='test'")
    monkeypatch.setattr(bootstrap, "os", SimpleNamespace(name="nt"))
    found = {(3, 14): "python314"}
    created = {}
    initial_python = bootstrap.python_in(tmp_path.resolve() / ".amazonia-home")
    def provision(version):
        assert version == (3, 12)
        found[version] = "python312"
    def fake_run(argv, **kwargs):
        if argv[1:3] == ["-m", "venv"]:
            path = Path(argv[-1])
            path.mkdir()
            created[path.name] = (3, 12) if "312" in path.name else (3, 14)
        if "--dry-run" in argv and Path(argv[0]) == initial_python:
            return SimpleNamespace(returncode=1)
        return SimpleNamespace(returncode=0)
    result = bootstrap.run_bootstrap(
        tmp_path, install_python=True, runner=fake_run,
        discover=lambda: found, existing=lambda p: created.get(Path(p).name),
        provision=provision)
    assert result["version"] == "3.12"
    assert (tmp_path / ".amazonia-home").is_dir()
    assert (tmp_path / ".amazonia-home-py312").is_dir()
