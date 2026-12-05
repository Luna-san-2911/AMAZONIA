"""Deterministic mock environment; no SLURM or external services required."""
import time
from dataclasses import replace
from pathlib import Path
import pytest

from amazonia.storage import Store
from amazonia.models import Resources, Step, Campaign
from amazonia.slurm import JobStatus


class FakeScheduler:
    def __init__(self):
        self.jobs = {}
        self.serial = 1000
        self.calls = []

    def validate(self, resources, profile, policy):
        assert resources.partition == "cpu"
        assert "cpu" in policy["partitions"]

    def submit(self, *, name, resources, cwd, script, log, profile, policy,
               dependency=None):
        self.serial += 1
        jid = str(self.serial)
        self.jobs[jid] = {"name": name, "resources": resources, "cwd": Path(cwd),
                          "state": JobStatus("PENDING"), "dependency": dependency}
        self.calls.append(("submit", jid))
        return jid

    def status(self, jid):
        return self.jobs[jid]["state"]

    def find_submission(self, name, since):
        hits = [jid for jid, j in self.jobs.items() if j["name"] == name]
        if len(hits) > 1:
            raise RuntimeError("Ambiguous scheduler name")
        return hits[0] if hits else None

    def finish(self, jid, status="COMPLETED", code="0:0", text="validated-data"):
        self.jobs[jid]["state"] = JobStatus(status, code, "fake-sacct")
        if status == "COMPLETED":
            (self.jobs[jid]["cwd"] / "result.txt").write_text(text)

    def cancel(self, jid):
        self.jobs[jid]["state"] = JobStatus("CANCELLED", "0:15", "fake-sacct")


@pytest.fixture
def runtime(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    store = Store(tmp_path / "state")
    scheduler = FakeScheduler()
    config = {"id": "testhost", "revision": "a" * 40, "roots": [str(root)],
              "python": "/usr/bin/python3",
              "policy": {"max_active_steps": 8, "partitions": {"cpu": {"cpus": 8, "memory_mb": 32768,
                          "minutes": 120, "gpus": 0, "accounts": [""],
                          "qos": [""]}}}}
    profile = {"observed_at": time.time(),
               "scheduler": {"observed_at": time.time(), "nodes": [
                   {"partition": "cpu", "cpus": 8, "memory_mb": 32768,
                    "minutes": 120, "gpus": 0}]}}
    store.put("host", "profile", profile)
    store.put("host", "config", config)
    store.put("host", "state_schema", {"version": 1,
                                      "installed_revision": config["revision"]})
    return store, scheduler, config, root


@pytest.fixture
def campaign_factory(runtime):
    store, scheduler, config, root = runtime
    def build(name="sample", depends=None, max_attempts=1, memory_cap=None,
              cpu_budget=2000, outputs=None, workspace=None):
        step = Step(id="prepare", argv=["python3", "-c", "print('sample')"],
                    resources=Resources("cpu", 1, 100, 10), depends=[],
                    outputs=["result.txt"] if outputs is None else outputs,
                    max_attempts=max_attempts, max_memory_mb=memory_cap)
        return Campaign(id=name, objective="Test approved objective", project="example",
                        host="testhost", workspace=str(root / name) if workspace is None else workspace,
                        controller=Resources("cpu", 1, 100, 10), steps=[step],
                        max_cpu_minutes=cpu_budget, depends_on=depends or [])
    return build
