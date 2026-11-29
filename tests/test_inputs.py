"""Scheduled reference artifact registration, immutability, collision safety."""
from pathlib import Path

import pytest

from amazonia.inputs import register_request, run_registration
from amazonia.models import Resources
from amazonia.registry import Registry
from amazonia.storage import Blocked, checksum


def test_reference_registration_uses_compute_node(runtime, monkeypatch):
    store, scheduler, config, root = runtime
    reference = root / "reference.fa"
    reference.write_text(">ref\nACTG\n")
    res = Resources("cpu", cpus=1, memory_mb=100, minutes=10)
    receipt = register_request(store, key="reference-v1", path=str(reference),
                               resources=res, config=config, scheduler=scheduler)
    assert receipt["status"] == "submitted"
    assert len(scheduler.calls) == 1
    assert store.get("input_jobs", "reference-v1")["path"] == str(reference)
    assert store.get("artifacts", "reference-v1") is None
    assert register_request(store, key="reference-v1", path=str(reference),
                            resources=res, config=config,
                            scheduler=scheduler)["existing"] is True
    monkeypatch.setenv("SLURM_JOB_ID", receipt["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("input_jobs", "reference-v1")["name"])
    recorded = run_registration(store, "reference-v1", config)
    assert recorded["sha256"] == checksum(reference)
    assert Registry(store, config["roots"]).artifact("reference-v1") == recorded
    reference.write_text(">ref\nAAAA\n")
    with pytest.raises(Blocked, match="changed"):
        Registry(store, config["roots"]).artifact("reference-v1")


def test_unknown_and_colliding_registration_blocks(runtime, monkeypatch):
    store, scheduler, config, root = runtime
    source = root / "source.vcf"
    source.write_text("##fileformat=VCFv4.2\n")
    res = Resources("cpu", 1, 100, 10)
    with pytest.raises(Blocked):
        register_request(store, key="a-protected", path=str(source),
                         resources=res, config=config, scheduler=scheduler)
    req = register_request(store, key="raw-vcf", path=str(source),
                           resources=res, config=config, scheduler=scheduler)
    with pytest.raises(Blocked, match="bound"):
        register_request(store, key="raw-vcf", path=str(source),
                         resources=Resources("cpu", 2, 100, 10),
                         config=config, scheduler=scheduler)
    monkeypatch.delenv("SLURM_JOB_ID", raising=False)
    with pytest.raises(Blocked):
        run_registration(store, "raw-vcf", config)
    assert store.get("artifacts", "raw-vcf") is None


def test_input_outside_roots_and_active_workspace_rejected(runtime, campaign_factory):
    from amazonia.campaign import Runner, approve
    store, scheduler, config, root = runtime
    external = root.parent / "outside.fa"
    external.write_text(">e\nACGT\n")
    res = Resources("cpu", 1, 100, 10)
    with pytest.raises(Blocked):
        register_request(store, key="outside", path=str(external),
                         resources=res, config=config, scheduler=scheduler)
    c = campaign_factory("busy")
    approve(store, c, config["roots"])
    Runner(store, c, config, scheduler).tick()
    raw = root / "busy" / "raw.fa"
    raw.write_text(">e\nACGT\n")
    with pytest.raises(Blocked, match="workspace"):
        register_request(store, key="busy-raw", path=str(raw),
                         resources=res, config=config, scheduler=scheduler)



def test_registration_rpc_reports_metadata_and_status(runtime, monkeypatch):
    from amazonia.remote import dispatch
    store, scheduler, config, root = runtime
    reference = root / "genome.fa"
    reference.write_text(">a\nACGT\n")
    received = dispatch(store, {"protocol": 1, "operation": "register_input",
                                "payload": {"key": "genome-source", "path": str(reference),
                                            "resources": Resources("cpu", 1, 100, 10).__dict__}},
                        scheduler=scheduler)
    status = dispatch(store, {"protocol": 1, "operation": "input_status",
                              "payload": {"key": "genome-source"}},
                      scheduler=scheduler)
    assert status["status"] == "submitted"
    assert status["scheduler"]["state"] == "PENDING"
    monkeypatch.setenv("SLURM_JOB_ID", received["job_id"])
    monkeypatch.setenv("SLURM_JOB_NAME", store.get("input_jobs", "genome-source")["name"])
    run_registration(store, "genome-source", config)
    status = dispatch(store, {"protocol": 1, "operation": "input_status",
                              "payload": {"key": "genome-source"}},
                      scheduler=scheduler)
    assert status["sha256"] == checksum(reference)
    assert status["size"] == reference.stat().st_size
