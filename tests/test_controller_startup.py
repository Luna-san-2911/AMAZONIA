"""Controller startup failure injection: sbatch may begin before response persists."""
import pytest
from dataclasses import asdict

import amazonia.remote as remote
from amazonia.campaign import approve
from amazonia.storage import Blocked


def test_controller_waits_for_delayed_submit_receipt(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    c = campaign_factory("delayed-controller")
    approve(store, c, config["roots"])
    pending = {"number": 1, "name": "azc-delay",
               "started_at": 0, "resources": asdict(c.controller),
               "job_id": None}
    store.put("controllers", c.id, {"attempts": [pending]})
    monkeypatch.setenv("SLURM_JOB_ID", "5555")
    monkeypatch.setenv("SLURM_JOB_NAME", "azc-delay")
    monkeypatch.setattr(remote, "refresh", lambda *a, **k: {})
    monkeypatch.setattr(remote, "Slurm", lambda: scheduler)
    monkeypatch.setattr(remote, "ensure_successor", lambda *a, **k: {"successor": None})
    monkeypatch.setattr(remote, "reconcile_owner", lambda *a, **k: False)
    monkeypatch.setattr(remote, "controller", lambda *a, **k: "blocked")
    calls = []
    def delay(value):
        calls.append(value)
        rec = store.get("controllers", c.id)
        rec["attempts"][0]["job_id"] = "5555"
        store.put("controllers", c.id, rec)
    monkeypatch.setattr(remote.time, "sleep", delay)
    assert remote.run_controller(store, c.id) == "blocked"
    assert calls == [2]


def test_controller_wrong_job_name_never_acquires_owner(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    c = campaign_factory("wrong-controller-name")
    approve(store, c, config["roots"])
    store.put("controllers", c.id, {"attempts": [
        {"number": 1, "name": "azc-expected", "started_at": 0,
         "resources": asdict(c.controller), "job_id": "5555"}]})
    monkeypatch.setenv("SLURM_JOB_ID", "5555")
    monkeypatch.setenv("SLURM_JOB_NAME", "azc-impostor")
    monkeypatch.setattr(remote, "refresh", lambda *a, **k: {})
    monkeypatch.setattr(remote, "Slurm", lambda: scheduler)
    monkeypatch.setattr(remote.time, "sleep", lambda _: None)
    with pytest.raises(Blocked, match="job identity mismatched"):
        remote.run_controller(store, c.id)
    assert not (store.root / "owners" / c.id).exists()
