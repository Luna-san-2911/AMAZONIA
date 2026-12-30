from pathlib import Path
import runpy
import shutil

import pytest

from amazonia import installation
from amazonia.storage import Blocked, Store


def test_interrupted_upgrade_clears_success_and_recovers(tmp_path, monkeypatch):
    state = tmp_path / "state"
    store = Store(state)
    identity = {"evolution_python": "preserved"}
    store.put("runtime", "installation", identity)
    store.put("runtime", "installation_check", {"status": "verified"})
    store.put("runtime", "vault", {"path": str(tmp_path / "vault")})
    store.put("runtime", "egin", {"revision": "fixture"})
    monkeypatch.setattr("amazonia.egin_install.install_egin", lambda store: None)
    monkeypatch.setattr("amazonia.managed_code.test_runtime_available", lambda store: True)

    def fail(*args, **kwargs):
        raise Blocked("interrupted fixture")

    monkeypatch.setattr(installation, "_invoke", fail)
    with pytest.raises(Blocked, match="interrupted"):
        installation.install(state)
    assert store.get("runtime", "installation_check")["status"] == "unverified"
    assert store.get("runtime", "installation") == identity
    monkeypatch.setattr(installation, "_invoke", lambda *args, **kwargs: None)
    installation.install(state)
    assert store.get("runtime", "installation_check")["status"] == "verified"
    assert store.get("runtime", "installation")["evolution_python"] == "preserved"


def test_release_payload_needs_every_frozen_spec_the_migration_table_names(tmp_path):
    from amazonia.home_migration import DEFINITIONS

    root = Path(__file__).parents[1]
    payload = runpy.run_path(str(root / "scripts/check_distribution.py"))["payload"]
    package = shutil.copytree(root / "src" / "amazonia", tmp_path / "amazonia",
                              ignore=shutil.ignore_patterns("__pycache__"))
    expected = payload(tmp_path)
    folders = {p.parent.name for p in package.glob("action_defs/*/__init__.py")}
    assert folders and all(f"amazonia/action_defs/{name}/__init__.py" in expected for name in folders)
    for name in {row.specs[0] for row in DEFINITIONS}:
        frozen = package / "agent" / "previous" / name
        body = frozen.read_bytes()
        frozen.unlink()
        with pytest.raises(ValueError, match="Missing checkout component: agent/previous/" + name):
            payload(tmp_path)
        frozen.write_bytes(body)


@pytest.mark.parametrize("names,data", [
    ([], b"ok"), (["hub.js", "hub.js"], b"ok"),
    (["hub.js", "unexpected.py"], b"ok"), (["hub.js"], b"changed")
])
def test_release_rejects_drift(names, data):
    checker = runpy.run_path(str(Path(__file__).parents[1] / "scripts/check_distribution.py"))
    with pytest.raises(ValueError):
        checker["compare"]({"hub.js": b"ok"}, names, lambda _: data)
