import io
import sys

from amazonia import cli, installation
from amazonia.storage import Store


class Terminal(io.StringIO):
    def isatty(self):
        return True


def test_setup_and_install_preserve_notes_and_legacy_records(tmp_path, monkeypatch, capsys):
    vault = (tmp_path / "notes").resolve()
    (vault / ".obsidian").mkdir(parents=True)
    (vault / ".obsidian" / "workspace.json").write_bytes(b'{"tabs": []}\n')
    (vault / "observation.md").write_bytes(b"# Original observation\r\n")
    store = Store(tmp_path / "state")
    store.put("runtime", "vault", {"path": str(vault)})
    store.put("runtime", "installation", {
        "home_python": sys.executable, "vault": str(vault), "evolution_python": "/legacy/python",
    })
    store.path("runtime", "client_ob").write_bytes(
        b'{ "argv": ["/legacy/node", "/legacy/cli.js"], "version": "0.0.14" }\n')
    records = [store.path("runtime", key) for key in ("vault", "installation", "client_ob")]
    before_records = {path: path.read_bytes() for path in records}

    def tree():
        return {path.relative_to(vault): path.read_bytes() if path.is_file() else None
                for path in vault.rglob("*")}

    before_tree = tree()
    monkeypatch.setattr(sys, "stdin", Terminal())
    monkeypatch.setattr("builtins.input", lambda _: "n")
    monkeypatch.setattr("amazonia.egin_install.install_egin",
                        lambda target: target.put("runtime", "egin", {"fixture": True}))
    monkeypatch.setattr("amazonia.egin_runtime.verified_binary", lambda _: (sys.executable, "fixture"))
    monkeypatch.setattr("amazonia.managed_clients.shutil.which", lambda _: None)
    monkeypatch.setattr("amazonia.managed_code.test_runtime_available", lambda _: True)
    monkeypatch.setattr(installation, "_invoke", lambda *args, **kwargs: None)

    for args in (("setup", "notes"), ("setup", "status"), ("install",)):
        monkeypatch.setattr(sys, "argv", ["amazonia", *args, "--state", str(store.root)])
        assert cli.main() == 0
        assert {path: path.read_bytes() for path in records} == before_records
        assert tree() == before_tree

    assert "Notes folder: ready" in capsys.readouterr().out
    status = installation.component_status(store.root)
    assert status["Notes folder"] == str(vault)
    assert status["Egin"] == "installed"
    assert {path: path.read_bytes() for path in records} == before_records
    assert tree() == before_tree


def test_setup_notes_switches_folders_after_confirmation(tmp_path, monkeypatch):
    old, new = (tmp_path / "old").resolve(), (tmp_path / "new").resolve()
    old.mkdir()
    note = old / "original.md"
    note.write_bytes(b"Keep original evidence.")
    store = Store(tmp_path / "state")
    store.put("runtime", "vault", {"path": str(old)})
    monkeypatch.setattr(sys, "stdin", Terminal())
    answers = iter(("y", str(new), "y"))
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    monkeypatch.setattr(sys, "argv", ["amazonia", "setup", "notes", "--state", str(store.root)])

    assert cli.main() == 0
    assert installation.vault_path(store.root) == new
    assert new.is_dir()
    assert note.read_bytes() == b"Keep original evidence."
