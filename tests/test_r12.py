from pathlib import Path
import runpy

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


@pytest.mark.parametrize("names,data", [
    ([], b"ok"), (["hub.js", "hub.js"], b"ok"),
    (["hub.js", "unexpected.py"], b"ok"), (["hub.js"], b"changed")
])
def test_release_rejects_drift(names, data):
    checker = runpy.run_path(str(Path(__file__).parents[1] / "scripts/check_distribution.py"))
    with pytest.raises(ValueError):
        checker["compare"]({"hub.js": b"ok"}, names, lambda _: data)
