"""F1.3: owner-managed extra `inspect_local` roots, Downloads by default."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest

from amazonia import inspect_roots, inspect_roots_cli, local_inspection
from amazonia.actions import Actions
from amazonia.tool_errors import ToolError

SESSION = "replay"


@pytest.fixture
def user(tmp_path, monkeypatch):
    """A temporary home directory with a fake Downloads folder from the Known Folder resolver."""
    user = tmp_path / "user"
    downloads = user / "Downloads"
    downloads.mkdir(parents=True)
    (downloads / "report.txt").write_text("downloaded\n")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: user))
    monkeypatch.setattr(inspect_roots, "_known_downloads", lambda: downloads)
    return user


@pytest.fixture
def outside(request):
    """A folder outside home and free of AppData (pytest's default temp is under AppData)."""
    path = Path(__file__).resolve().parents[2] / f".r39-outside-{uuid4().hex}"
    path.mkdir()
    request.addfinalizer(lambda: shutil.rmtree(path, ignore_errors=True))
    return path


def _run(home, **parameters):
    actions = Actions(home)
    rec = actions.propose("inspect_local", parameters, SESSION)
    return actions.execute(rec["id"], SESSION, rec["fingerprint"])


def test_default_downloads_root_is_accepted_without_a_project(home, user):
    path = user / "Downloads" / "report.txt"
    result = _run(home, path=str(path))
    assert result["kind"] == "text" and "downloaded" in result["content"]
    assert result["project"] == ""
    key, root, real = local_inspection.locate(home.store, {"path": str(path)})
    assert key == "" and root == (user / "Downloads").resolve()
    assert [r["path"] for r in inspect_roots.list_roots(home.store)] == [str((user / "Downloads").resolve())]
    assert inspect_roots.list_roots(home.store)[0]["default"] is True


def test_known_folder_failure_falls_back_to_home_downloads(user, monkeypatch):
    monkeypatch.setattr(inspect_roots, "_windows_downloads", lambda: None)
    monkeypatch.setattr(inspect_roots, "_xdg_downloads", lambda: None)
    assert inspect_roots._resolve_downloads() == user / "Downloads"


def test_xdg_download_dir_is_read(user, monkeypatch):
    (user / ".config").mkdir()
    (user / "Fetched").mkdir()
    (user / ".config" / "user-dirs.dirs").write_text('XDG_DOWNLOAD_DIR="$HOME/Fetched"\n')
    assert inspect_roots._xdg_downloads() == user / "Fetched"


def test_add_list_and_remove(home, user):
    data = user / "data"
    data.mkdir()
    (data / "a.csv").write_text("x,y\n")
    listed = inspect_roots_cli.add_root(home.store, str(data))
    paths = [r["path"] for r in listed]
    assert str(data.resolve()) in paths and str((user / "Downloads").resolve()) in paths
    assert _run(home, path=str(data / "a.csv"))["kind"] == "text"
    inspect_roots_cli.remove_root(home.store, str(data))
    assert [r["path"] for r in inspect_roots.list_roots(home.store)] == [str((user / "Downloads").resolve())]
    with pytest.raises(ToolError, match="outside every"):
        local_inspection.locate(home.store, {"path": str(data / "a.csv")})


def test_removing_downloads_leaves_no_extra_roots(home, user):
    inspect_roots_cli.remove_root(home.store, str(user / "Downloads"))
    assert inspect_roots.list_roots(home.store) == []
    with pytest.raises(ToolError):
        local_inspection.locate(home.store, {"path": str(user / "Downloads" / "report.txt")})


def test_cli_list_add_remove(home, user, capsys, monkeypatch):
    from amazonia import cli
    data = user / "data"
    data.mkdir()
    for argv in (["inspect", "add-root", str(data)], ["inspect", "list"], ["inspect", "remove-root", str(data)]):
        monkeypatch.setattr(sys, "argv", ["amazonia", *argv, "--state", str(home.store.root)])
        assert cli.main() == 0
    out = capsys.readouterr().out
    assert str(data.resolve()).replace("\\", "\\\\") in out
    monkeypatch.setattr(sys, "argv", ["amazonia", "inspect", "add-root", str(user), "--state", str(home.store.root)])
    assert cli.main() == 1


@pytest.mark.parametrize("where", ["home", "ancestor", "anchor", "state", "state-ancestor", "missing",
                                   ".ssh", ".aws", ".kube", ".gnupg", "AppData", ".git-credentials"])
def test_add_root_refusals(home, user, where):
    state = Path(home.store.root)
    if where in {".ssh", ".aws", ".kube", ".gnupg", "AppData", ".git-credentials"}:
        target = user / where / "inner"
        target.mkdir(parents=True)
    else:
        target = {"home": user, "ancestor": user.parent, "anchor": Path(user.anchor), "state": state,
                  "state-ancestor": state.parent, "missing": user / "nope"}[where]
    with pytest.raises(ToolError):
        inspect_roots_cli.add_root(home.store, str(target))
    assert str(target) not in [r["path"] for r in inspect_roots.list_roots(home.store)]


def test_a_denied_subfolder_inside_an_extra_root_is_refused(home, user):
    secret = user / "Downloads" / ".ssh"
    secret.mkdir()
    (secret / "notes.txt").write_text("x")
    (user / "Downloads" / "server.pem").write_text("x")
    for path in (secret / "notes.txt", user / "Downloads" / "server.pem"):
        with pytest.raises(ToolError, match="Credential"):
            local_inspection.locate(home.store, {"path": str(path)})


def test_state_directory_inside_an_extra_root_is_refused(home, user, monkeypatch):
    monkeypatch.setattr(inspect_roots, "_known_downloads", lambda: Path(home.store.root).parent)
    assert inspect_roots.list_roots(home.store) == []  # an invalid default is dropped, not used


def _link_dir(link, target):
    if sys.platform == "win32":
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)
    else:
        try:
            os.symlink(target, link, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks unavailable")


def test_a_link_escaping_the_extra_root_is_refused(home, user):
    outside = user / "outside"
    outside.mkdir()
    (outside / "f.txt").write_text("OUTSIDE")
    _link_dir(user / "Downloads" / "escape", outside)
    with pytest.raises(ToolError, match="outside every"):
        local_inspection.locate(home.store, {"path": str(user / "Downloads" / "escape" / "f.txt")})


def test_add_root_resolves_links_first(home, user):
    _link_dir(user / "Downloads" / "to-home", user)
    with pytest.raises(ToolError):
        inspect_roots_cli.add_root(home.store, str(user / "Downloads" / "to-home"))


def test_relative_path_error_mentions_add_root(home, user, core_call):
    failed, error = core_call("propose", {"action": "inspect_local", "parameters": {"path": "report.txt"}})
    assert failed and "amazonia inspect add-root" in str(error)
    failed, error = core_call("propose", {"action": "inspect_local",
                                          "parameters": {"path": str(user / "elsewhere.txt")}})
    (user / "elsewhere.txt").write_text("x")
    failed, error = core_call("propose", {"action": "inspect_local",
                                          "parameters": {"path": str(user / "elsewhere.txt")}})
    assert failed and "amazonia inspect add-root" in str(error) and str(user) not in str(error)


def test_fingerprint_is_unchanged_for_a_project_request(home, user, tmp_path, core_call):
    from r38.test_r38_local_inspection import local_inspection_fingerprint
    root = tmp_path / "proj"
    (root / "src").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / "src" / "main.py").write_bytes(b"print('hello')\n")
    home.store.put("projects", "proj", {"id": "proj", "path": str(root), "head": "0" * 40})
    failed, proposal = core_call("propose", {"action": "inspect_local",
                                             "parameters": {"project": "proj", "path": "src/main.py"}})
    assert not failed and proposal["fingerprint"] == local_inspection_fingerprint()


@pytest.mark.parametrize("source", ["known_folder", "xdg"])
@pytest.mark.parametrize("where", ["tmp-outside", "system"])
def test_default_downloads_outside_home_is_dropped(home, user, outside, monkeypatch, capsys, source, where):
    (outside / "f.txt").write_text("x")
    target = outside if where == "tmp-outside" else Path("C:/Windows" if sys.platform == "win32" else "/etc")
    if not target.is_dir():
        pytest.skip("no system directory here")
    if source == "known_folder":
        monkeypatch.setattr(inspect_roots, "_known_downloads", lambda: target)
    else:
        monkeypatch.setattr(inspect_roots, "_known_downloads", inspect_roots._resolve_downloads)
        monkeypatch.setattr(inspect_roots.sys, "platform", "linux")
        (user / ".config").mkdir()
        (user / ".config" / "user-dirs.dirs").write_text(f'XDG_DOWNLOAD_DIR="{target.as_posix()}"\n')
        assert inspect_roots._known_downloads() == target
    assert inspect_roots.list_roots(home.store) == []
    assert inspect_roots.default_note(home.store) == inspect_roots.OUTSIDE_HOME
    if where == "tmp-outside":
        with pytest.raises(ToolError, match="outside every"):
            local_inspection.locate(home.store, {"path": str(outside / "f.txt")})
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "inspect", "list", "--state", str(home.store.root)])
    assert cli.main() == 0
    assert "default Downloads is outside your home folder" in capsys.readouterr().out


def test_cloud_only_placeholders_are_never_opened(home, user, monkeypatch):
    import types
    path = (user / "Downloads" / "report.txt").resolve()
    real_stat, real_open, opened = os.stat, os.open, []

    def fake_stat(target, *args, **kwargs):
        info = real_stat(target, *args, **kwargs)
        if Path(target) == path:
            return types.SimpleNamespace(st_dev=info.st_dev, st_ino=info.st_ino, st_mode=info.st_mode,
                                         st_size=info.st_size, st_file_attributes=0x400000)
        return info

    def fake_open(target, *args, **kwargs):
        opened.append(Path(target))
        return real_open(target, *args, **kwargs)

    monkeypatch.setattr(local_inspection.os, "stat", fake_stat)
    monkeypatch.setattr(local_inspection.os, "open", fake_open)
    with pytest.raises(ToolError, match="Cloud-only"):
        local_inspection.inspect(home.store, {"path": str(path)})
    assert path not in opened
    listing = local_inspection.inspect(home.store, {"path": str(user / "Downloads")})
    assert [e["name"] for e in listing["entries"]] == ["report.txt"]


def test_remove_root_is_case_insensitive_on_windows_and_refuses_unknown(home, user):
    data = user / "Data"
    data.mkdir()
    inspect_roots_cli.add_root(home.store, str(data))
    with pytest.raises(ToolError, match="not a configured root"):
        inspect_roots_cli.remove_root(home.store, str(user / "nowhere"))
    if sys.platform == "win32":
        inspect_roots_cli.remove_root(home.store, str(data).upper())
        assert str(data.resolve()) not in [r["path"] for r in inspect_roots.list_roots(home.store)]


def test_cli_remove_unknown_root_exits_non_zero(home, user, monkeypatch, capsys):
    from amazonia import cli
    monkeypatch.setattr(sys, "argv", ["amazonia", "inspect", "remove-root", str(user / "nowhere"),
                                      "--state", str(home.store.root)])
    assert cli.main() == 1
    assert "not a configured root" in capsys.readouterr().err


def test_display_inside_home_uses_tilde(home, user):
    result = _run(home, path=str(user / "Downloads" / "report.txt"))
    assert result["path"] == "~/Downloads/report.txt"


def test_display_outside_home_is_the_full_path(home, user, outside):
    (outside / "a.txt").write_text("x")
    inspect_roots_cli.add_root(home.store, str(outside))
    result = _run(home, path=str(outside / "a.txt"))
    assert result["path"] == (outside / "a.txt").resolve().as_posix()
