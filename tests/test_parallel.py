"""Parallel DAG execution, dependent outputs, and failure draining."""
from dataclasses import replace
import pytest
from conftest import remote_path
from amazonia.campaign import Runner, approve
from amazonia.models import Step, Resources
from amazonia.registry import Registry
from amazonia.storage import Blocked


def pipeline(build):
    c = build("parallel-dag")
    resources = c.steps[0].resources
    steps = [
        Step("extract", ["echo", "extract"], resources, outputs=["result.txt"]),
        Step("align", ["echo", "align"], resources, outputs=["result.txt"]),
        Step("merge", ["echo", "merge"], resources,
             depends=["extract", "align"], outputs=["result.txt"]),
    ]
    return replace(c, steps=steps, max_parallel=2)


def test_two_parallel_producers_feed_one_dependent_step(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    c = pipeline(campaign_factory)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    assert runner.tick() == "running"
    assert set(runner.state["steps"]) == {"extract", "align", "merge"}
    assert len(scheduler.calls) == 2
    extract = runner.state["steps"]["extract"]["attempts"][0]["job_id"]
    align = runner.state["steps"]["align"]["attempts"][0]["job_id"]
    scheduler.finish(extract, text="extract-output")
    runner.tick()
    assert len(scheduler.calls) == 2
    assert runner.state["steps"]["merge"]["status"] == "pending"
    scheduler.finish(align, text="alignment-output")
    runner.tick()
    assert len(scheduler.calls) == 3
    merge = runner.state["steps"]["merge"]["attempts"][0]["job_id"]
    manifest = scheduler.jobs[merge]["cwd"] / ".amazonia-inputs.json"
    import json
    sources = json.loads(manifest.read_text())
    assert len(sources) == 2
    assert {x["step"] for x in sources} == {"extract", "align"}
    scheduler.finish(merge, text="merged-output")
    assert runner.tick() == "technical_complete"
    assert len(runner.state["artifacts"]) == 3


def test_failed_parallel_step_drains_others_before_releasing(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    c = pipeline(campaign_factory)
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    bad = runner.state["steps"]["extract"]["attempts"][0]["job_id"]
    good = runner.state["steps"]["align"]["attempts"][0]["job_id"]
    scheduler.finish(bad, status="FAILED", code="1:0")
    assert runner.tick() == "draining"
    assert not store.get("reservations", c.id)["released"]
    scheduler.finish(good)
    assert runner.tick() == "failed"
    assert store.get("reservations", c.id)["released"]
    assert not any(row["status"] == "active" for row in runner.state["steps"].values())
    assert len(scheduler.calls) == 2


def test_concurrent_campaigns_get_distinct_workspaces(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    c1, c2 = campaign_factory("run1"), campaign_factory("run2")
    for c in (c1, c2):
        approve(store, c, config["roots"])
    r1, r2 = Runner(store, c1, config, scheduler), Runner(store, c2, config, scheduler)
    r1.tick()
    r2.tick()
    assert len(scheduler.calls) == 2
    assert store.get("reservations", c1.id)["workspace"] != store.get("reservations", c2.id)["workspace"]
    assert not store.get("reservations", c1.id)["released"]
    assert not store.get("reservations", c2.id)["released"]


def test_reservations_refuse_overlapping_workspaces(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    a = campaign_factory("parent")
    b = campaign_factory("nested")
    b = replace(b, workspace=remote_path(root / "parent" / "nested"))
    approve(store, a, config["roots"])
    approve(store, b, config["roots"])
    Runner(store, a, config, scheduler).tick()
    with pytest.raises(Blocked, match="conflicts"):
        Runner(store, b, config, scheduler).tick()



def test_hostwide_step_capacity_across_independent_campaigns(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    config["policy"]["max_active_steps"] = 1
    a = campaign_factory("first-host-cap")
    b = campaign_factory("second-host-cap")
    approve(store, a, config["roots"])
    approve(store, b, config["roots"])
    runner_a = Runner(store, a, config, scheduler)
    runner_b = Runner(store, b, config, scheduler)
    assert runner_a.tick() == "running"
    assert runner_b.tick() == "running"
    assert len(scheduler.calls) == 1
    assert runner_b.state["steps"]["prepare"]["status"] == "pending"
    scheduler.finish(runner_a.state["steps"]["prepare"]["attempts"][0]["job_id"])
    assert runner_a.tick() == "technical_complete"
    assert runner_b.tick() == "running"
    assert len(scheduler.calls) == 2


def test_capacity_unknown_policy_never_silently_accepted(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    config["policy"]["max_active_steps"] = 0
    c = campaign_factory("bad-host-cap")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    with pytest.raises(Blocked, match="max_active_steps"):
        runner.tick()
    assert not scheduler.calls



def test_independent_qc_and_input_allocations_share_hostwide_capacity(runtime, campaign_factory):
    from amazonia.scientific_qc import QCPlan, Criterion, plan_qc
    from amazonia.storage import checksum
    from amazonia.models import Resources
    from amazonia.inputs import register_request
    store, scheduler, config, root = runtime
    config["policy"]["max_active_steps"] = 1
    a = campaign_factory("qc-owner")
    approve(store, a, config["roots"])
    runner_a = Runner(store, a, config, scheduler)
    runner_a.tick()
    scheduler.finish(runner_a.state["steps"]["prepare"]["attempts"][0]["job_id"])
    assert runner_a.tick() == "technical_complete"
    validator = root / "validator.py"
    validator.write_text("print('qc')\n")
    plan = QCPlan(campaign=a.id, fingerprint=a.fingerprint,
                  validator=remote_path(validator), validator_sha256=checksum(validator),
                  resources=Resources("cpu", 1, 100, 5),
                  criteria=[Criterion("support", "min", 3)])

    b = campaign_factory("worker-busy")
    approve(store, b, config["roots"])
    runner_b = Runner(store, b, config, scheduler)
    runner_b.tick()
    active_id = runner_b.state["steps"]["prepare"]["attempts"][0]["job_id"]
    with pytest.raises(Blocked, match="capacity"):
        plan_qc(store, config, plan.record(), scheduler=scheduler)
    assert store.get("qc_jobs", a.id) is None
    scheduler.finish(active_id)
    runner_b.tick()
    qc_job = plan_qc(store, config, plan.record(), scheduler=scheduler)["job_id"]
    c = campaign_factory("pending-during-qc")
    approve(store, c, config["roots"])
    runner_c = Runner(store, c, config, scheduler)
    assert runner_c.tick() == "running"
    assert runner_c.state["steps"]["prepare"]["status"] == "pending"
    scheduler.finish(qc_job, status="COMPLETED")
    assert runner_c.tick() == "running"
    assert runner_c.state["steps"]["prepare"]["status"] == "active"
    input_file = root / "raw.fa"
    input_file.write_text(">ref\nACGT")
    with pytest.raises(Blocked, match="capacity"):
        register_request(store, key="raw-reference", path=str(input_file),
                         resources=Resources("cpu", 1, 100, 5),
                         config=config, scheduler=scheduler)
