"""Parallel DAG execution, dependent outputs, and failure draining."""
from dataclasses import replace
import pytest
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
    b = replace(b, workspace=str(root / "parent" / "nested"))
    approve(store, a, config["roots"])
    approve(store, b, config["roots"])
    Runner(store, a, config, scheduler).tick()
    with pytest.raises(Blocked, match="conflicts"):
        Runner(store, b, config, scheduler).tick()
