"""Controller successor and owner-recovery failure-injection tests."""
import time
from dataclasses import asdict
import pytest
from amazonia.campaign import approve
from amazonia.remote import ensure_successor, reconcile_owner
from amazonia.storage import Blocked, write_json
from amazonia.slurm import JobStatus


def seed(store, scheduler, c):
    jid = scheduler.submit(name="azc-first", resources=c.controller,
                           cwd=store.root, script=store.root / "first.sh",
                           log=store.root / "first.log", profile={}, policy={})
    store.put("controllers", c.id, {"attempts": [
        {"job_id": jid, "number": 1, "name": "azc-first",
         "started_at": time.time(), "resources": asdict(c.controller)}]})
    return jid


def test_successors_are_budgeted_and_idempotent(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = campaign_factory("succ", cpu_budget=35)
    approve(store, c, config["roots"])
    first = seed(store, scheduler, c)
    second = ensure_successor(store, c.id, first, scheduler=scheduler)["successor"]
    assert scheduler.jobs[second]["dependency"] == first
    assert ensure_successor(store, c.id, first, scheduler=scheduler)["existing"]
    third = ensure_successor(store, c.id, second, scheduler=scheduler)["successor"]
    assert third != second
    assert "exhausted" in ensure_successor(
        store, c.id, third, scheduler=scheduler)["reason"]
    assert len(store.get("controllers", c.id)["attempts"]) == 3


def test_orphan_only_recovers_when_terminal(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = campaign_factory("orphan")
    approve(store, c, config["roots"])
    jid = seed(store, scheduler, c)
    owner = store.root / "owners" / c.id
    owner.mkdir(parents=True)
    write_json(owner / "owner.json", {"pid": 3, "slurm_job_id": jid})
    with pytest.raises(Blocked):
        reconcile_owner(store, c.id, scheduler=scheduler)
    scheduler.jobs[jid]["state"] = JobStatus("UNKNOWN", "", "scheduler")
    with pytest.raises(Blocked):
        reconcile_owner(store, c.id, scheduler=scheduler)
    scheduler.jobs[jid]["state"] = JobStatus("TIMEOUT", "0:15", "sacct")
    assert reconcile_owner(store, c.id, scheduler=scheduler)
    assert not owner.exists()


def test_corrupted_owner_blocks(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = campaign_factory("broken-owner")
    approve(store, c, config["roots"])
    seed(store, scheduler, c)
    owner = store.root / "owners" / c.id
    owner.mkdir(parents=True)
    write_json(owner / "owner.json", {"pid": 10})
    with pytest.raises(Blocked):
        reconcile_owner(store, c.id, scheduler=scheduler)
    assert owner.exists()


def test_uncertain_successor_is_reconciled_not_resubmitted(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    c = campaign_factory("uncertain")
    approve(store, c, config["roots"])
    first = seed(store, scheduler, c)

    class Uncertain(type(scheduler)):
        def submit(self, **kwargs):
            super().submit(**kwargs)
            raise Blocked("Connection dropped after sbatch")

    mock = Uncertain()
    mock.jobs = scheduler.jobs
    mock.serial = scheduler.serial
    with pytest.raises(Blocked):
        ensure_successor(store, c.id, first, scheduler=mock)
    assert len(store.get("controllers", c.id)["attempts"]) == 2
    recovered = ensure_successor(store, c.id, first, scheduler=mock)
    assert recovered["existing"]
    assert len(store.get("controllers", c.id)["attempts"]) == 2


def test_unknown_scheduler_state_requires_reconciliation(runtime, campaign_factory):
    from amazonia.campaign import Runner
    store, scheduler, config, _ = runtime
    c = campaign_factory("unknown-accounting")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    jid = runner.state["steps"]["prepare"]["attempts"][0]["job_id"]
    scheduler.jobs[jid]["state"] = JobStatus("UNKNOWN", "", "sacct")
    runner.tick()
    runner.tick()
    with pytest.raises(Blocked, match="three consecutive"):
        runner.tick()
    # No duplicate job is allowed merely because accounting is unavailable.
    assert len(scheduler.calls) == 1


def test_blocked_checkpoint_never_restarts_without_approval(runtime, campaign_factory):
    from amazonia.campaign import Runner
    store, scheduler, config, _ = runtime
    c = campaign_factory("waiting-human")
    approve(store, c, config["roots"])
    store.put("states", c.id, {"id": c.id, "fingerprint": c.fingerprint,
                               "status": "blocked", "steps": {}, "artifacts": [],
                               "updated_at": 0, "reason": "unknown accounting"})
    runner = Runner(store, c, config, scheduler)
    assert runner.tick() == "blocked"
    assert not scheduler.calls



def test_preempted_or_unrecognized_slurm_state_never_polls_forever(runtime, campaign_factory):
    from amazonia.campaign import Runner
    store, scheduler, config, root = runtime
    c = campaign_factory("preempted")
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    jid = runner.state["steps"]["prepare"]["attempts"][0]["job_id"]
    scheduler.jobs[jid]["state"] = JobStatus("PREEMPTED", "", "sacct")
    runner.tick()
    runner.tick()
    with pytest.raises(Blocked, match="three consecutive"):
        runner.tick()
    assert len(scheduler.calls) == 1
