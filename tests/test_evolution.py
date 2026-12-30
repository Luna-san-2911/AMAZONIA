"""Evolution launch contract tests without external API calls."""
import os
import stat
import sys
import time
import types
from pathlib import Path
import pytest
from amazonia.evolution import (EvolutionPolicy, save_policy,
                                launch_experiment, run_shinka, due_policies)
from amazonia.storage import Store, Blocked, checksum


def simulated_certified_worker(store):
    """Test-only synthetic worker; never constitutes certified isolation."""
    from amazonia.process import Result
    from amazonia import evolution_worker as worker
    from amazonia.storage import write_json
    def run(argv, **kwargs):
        # worker isolation: the worker sees only its private directory, never the store.
        work = Path(argv[argv.index("--work") + 1])
        lease = worker.claim(work)
        assert store.get("evolution_runs", lease["run_id"])["status"] == "executing"
        write_json(work / worker.RESULT, {
            "run_id": lease["run_id"], "status": worker.COMPLETE,
            "results": worker.results_path(lease["task_root"]), "promotion": worker.PROMOTION})
        return Result(0, "", "")
    return run


@pytest.fixture(autouse=True)
def declared_isolation(monkeypatch):
    # worker isolation: the operator declares the wrapper's write boundary.
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATION", "accept_same_uid_risk")


def make_task(tmp_path):
    task = tmp_path / "benchmark"
    task.mkdir()
    (task / "initial.py").write_text("print('seed')\n")
    (task / "evaluate.py").write_text("print('evaluate')\n")
    return task


def policy():
    return EvolutionPolicy(id="safe-evolve", target="code",
                           objective="Improve correctness under protected tests",
                           interval_hours=24, max_generations=2,
                           max_api_cost=1.5, max_evaluations=2)


def test_unisolated_evolution_does_not_run(tmp_path, monkeypatch):
    p = policy()
    task = make_task(tmp_path)
    monkeypatch.delenv("AMAZONIA_EVOLUTION_ISOLATED", raising=False)
    with pytest.raises(Blocked):
        run_shinka(p, task, model="provider/test",
                   expected_seed_hash=checksum(task / "initial.py"),
                   expected_evaluator_hash=checksum(task / "evaluate.py"))


def test_evolution_approval_wrapper_and_technical_receipt(tmp_path, monkeypatch):
    store = Store(tmp_path / "home")
    p = policy()
    save_policy(store, p)
    task = make_task(tmp_path)
    seed = checksum(task / "initial.py")
    evaluator = checksum(task / "evaluate.py")
    kwargs = {"policy_id": p.id, "task_root": str(task), "model": "ollama-local:test",
              "expected_seed_hash": seed, "expected_evaluator_hash": evaluator,
              "timeout": 60}
    monkeypatch.delenv("AMAZONIA_EVOLUTION_SANDBOX", raising=False)
    with pytest.raises(Blocked, match="sandbox"):
        launch_experiment(store, **kwargs)

    # This is only a fake wrapper for testing the receipt protocol, not
    # evidence that an OS isolation mechanism has been installed.
    wrapper = tmp_path / "fake-verified-wrapper"
    wrapper.write_text("#!/bin/sh\n"
                       "printf '%s\\n' '{\"status\":\"candidate_evaluation_complete\",\"results\":\"mock\"}'\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", str(wrapper))
    # The external certification contract is tested separately with Ed25519.
    # Here only the already-verified worker receipt pipeline is exercised.
    monkeypatch.setattr("amazonia.evolution_gate.verify_gate", lambda *a, **kw: "test-gate-receipt")
    monkeypatch.setattr("amazonia.process.run", simulated_certified_worker(store))
    receipt = launch_experiment(store, **kwargs)
    assert receipt["status"] == "candidates_unverified"
    assert store.get("evolution_runs", receipt["id"])["status"] == "candidates_unverified"
    assert not due_policies(store, now=time.time())
    assert store.get("evolution_policies", p.id)["next_review"] > time.time()


def test_evolution_rejects_modified_evaluator(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    p = policy()
    save_policy(store, p)
    task = make_task(tmp_path)
    expected = checksum(task / "evaluate.py")
    (task / "evaluate.py").write_text("print('tampered')\n")
    with pytest.raises(Blocked, match="hash mismatch"):
        launch_experiment(store, policy_id=p.id, task_root=str(task),
                          model="ollama-local:test",
                          expected_seed_hash=checksum(task / "initial.py"),
                          expected_evaluator_hash=expected)


def test_shinka_adapter_invokes_protected_bounded_runner(tmp_path, monkeypatch):
    task = make_task(tmp_path)
    p = policy()
    calls = []
    class FakeRunner:
        def __init__(self, **kwargs):
            calls.append(kwargs)
        def run(self):
            calls.append("run")
    class Config:
        def __init__(self, **kwargs):
            self.options = kwargs
    shinka = types.ModuleType("shinka")
    shinka.__path__ = []
    core = types.ModuleType("shinka.core")
    core.ShinkaEvolveRunner = FakeRunner
    core.EvolutionConfig = Config
    database = types.ModuleType("shinka.database")
    database.DatabaseConfig = Config
    launch = types.ModuleType("shinka.launch")
    launch.LocalJobConfig = Config
    for key, value in {"shinka": shinka, "shinka.core": core,
                       "shinka.database": database, "shinka.launch": launch}.items():
        monkeypatch.setitem(sys.modules, key, value)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
    from dataclasses import asdict
    from amazonia.storage import digest
    from amazonia import evolution_worker as worker
    store = Store(tmp_path / "store")
    seed = checksum(task / "initial.py")
    evaluator = checksum(task / "evaluate.py")
    work = worker.prepare(store, {
        "run_id": "e-test", "policy": asdict(p),
        "policy_digest": digest(asdict(p)), "worker_model": "ollama-local:test",
        "seed_sha256": seed, "evaluator_sha256": evaluator,
        "gate_receipt_sha256": "signed-receipt", "task_root": str(task),
        "reserved_usd": p.max_api_cost, "reserved_evaluations": p.max_evaluations,
    })
    monkeypatch.setenv("AMAZONIA_EVOLUTION_EVALUATOR", "")
    result = run_shinka(p, task, model="ollama-local:test",
                        expected_seed_hash=seed,
                        expected_evaluator_hash=evaluator, work=work,
                        run_id="e-test", gate_receipt_sha256="signed-receipt")
    assert result["status"] == "candidate_evaluation_complete"
    assert calls[0]["evo_config"].options["num_generations"] == 2
    assert calls[0]["max_evaluation_jobs"] == 1
    assert calls[-1] == "run"
    assert (work / worker.CLAIM).is_file()
    with pytest.raises(Blocked, match="already claimed"):
        run_shinka(p, task, model="ollama-local:test",
                   expected_seed_hash=seed, expected_evaluator_hash=evaluator,
                   work=work, run_id="e-test",
                   gate_receipt_sha256="signed-receipt")
    assert calls.count("run") == 1
    worker.discard(work)



def test_one_time_approved_evolution_schedule_ticks_once(tmp_path, monkeypatch):
    from amazonia.evolution import schedule_experiment, tick_due
    store = Store(tmp_path / "home")
    p = policy()
    save_policy(store, p)
    root = make_task(tmp_path)
    wrapper = tmp_path / "fake-wrapper"
    wrapper.write_text("#!/bin/sh\n"
                       "printf '%s\\n' '{\"status\":\"candidate_evaluation_complete\",\"results\":\"mock\"}'\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", str(wrapper))
    monkeypatch.setattr("amazonia.evolution_gate.verify_gate", lambda *a, **kw: "test-gate-receipt")
    monkeypatch.setattr("amazonia.process.run", simulated_certified_worker(store))
    scheduled = schedule_experiment(
        store, policy_id=p.id, task_root=str(root), model="ollama-local:test",
        expected_seed_hash=checksum(root / "initial.py"),
        expected_evaluator_hash=checksum(root / "evaluate.py"), timeout=60)
    assert scheduled["state"] == "scheduled"
    first = tick_due(store)
    assert len(first) == 1 and first[0]["status"] == "candidates_unverified"
    assert tick_due(store) == []
    assert store.get("evolution_schedules", p.id)["state"] == "budget_reserved"


def test_scheduled_evolution_failure_pauses_and_never_repeats(tmp_path, monkeypatch):
    from amazonia.evolution import schedule_experiment, tick_due
    store = Store(tmp_path / "state")
    p = policy()
    save_policy(store, p)
    root = make_task(tmp_path)
    schedule_experiment(store, policy_id=p.id, task_root=str(root), model="ollama-local:test",
                        expected_seed_hash=checksum(root / "initial.py"),
                        expected_evaluator_hash=checksum(root / "evaluate.py"), timeout=60)
    monkeypatch.delenv("AMAZONIA_EVOLUTION_SANDBOX", raising=False)
    first = tick_due(store)
    assert first[0]["status"] == "needs_reconciliation"
    assert store.get("evolution_schedules", p.id)["state"] == "needs_reconciliation"
    assert tick_due(store) == []



def test_evolution_policy_reapproval_is_idempotent_and_contract_immutable(tmp_path):
    from dataclasses import replace
    from amazonia.evolution import set_policy_enabled
    store = Store(tmp_path / "state")
    original = policy()
    first = save_policy(store, original)
    before = first["next_review"]
    assert save_policy(store, original)["next_review"] == before
    with pytest.raises(Blocked, match="immutable"):
        save_policy(store, replace(original, max_api_cost=10000))
    with pytest.raises(Blocked, match="immutable"):
        save_policy(store, replace(original, objective="Optimize away scientific safeguards"))
    assert due_policies(store)
    result = set_policy_enabled(store, original.id, False)
    assert result["enabled"] is False
    assert not due_policies(store)
    assert set_policy_enabled(store, original.id, True)["enabled"] is True
    assert due_policies(store)
    assert store.get("evolution_policies", original.id)["policy"]["objective"] == original.objective


def test_campaign_allowance_cannot_be_reused(tmp_path, monkeypatch):
    from amazonia.process import Result
    import amazonia.process
    store = Store(tmp_path / "home")
    p = policy()
    save_policy(store, p)
    root = make_task(tmp_path)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", sys.executable)
    monkeypatch.setattr("amazonia.evolution_gate.verify_gate", lambda *a, **kw: "test-gate-receipt")
    calls = []
    simulate = simulated_certified_worker(store)
    def fake_run(*args, **kwargs):
        calls.append(1)
        return simulate(*args, **kwargs)
    monkeypatch.setattr(amazonia.process, "run", fake_run)
    kwargs = dict(policy_id=p.id, task_root=str(root), model="ollama-local:test",
                  expected_seed_hash=checksum(root / "initial.py"),
                  expected_evaluator_hash=checksum(root / "evaluate.py"), timeout=60)
    launch_experiment(store, **kwargs)
    with pytest.raises(Blocked, match="budget already reserved"):
        launch_experiment(store, **kwargs)
    assert len(calls) == 1
    assert store.get("evolution_budget_reservations", p.id)["reserved_usd"] == p.max_api_cost


def test_unverified_wrapper_never_runs_or_spends_budget(tmp_path, monkeypatch):
    from amazonia.process import Result
    import amazonia.process
    store = Store(tmp_path / "state")
    p = policy()
    save_policy(store, p)
    root = make_task(tmp_path)
    wrapper = tmp_path / "untrusted-wrapper"
    wrapper.write_text("#!/bin/sh\necho unsafe\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", str(wrapper))
    calls = []
    monkeypatch.setattr(amazonia.process, "run", lambda *args, **kw: calls.append(1))
    with pytest.raises(Blocked, match="Certified hard-budget"):
        launch_experiment(
            store, policy_id=p.id, task_root=str(root), model="ollama-local:test",
            expected_seed_hash=checksum(root / "initial.py"),
            expected_evaluator_hash=checksum(root / "evaluate.py"), timeout=60)
    assert not calls
    assert not store.get("evolution_budget_reservations", p.id)
    assert store.items("evolution_runs") == []


def test_worker_rejects_isolation_env_without_authorized_run(tmp_path, monkeypatch):
    task = make_task(tmp_path)
    p = policy()
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
    with pytest.raises(Blocked, match="registered certified launch"):
        run_shinka(p, task, model="ollama-local:test",
                   expected_seed_hash=checksum(task / "initial.py"),
                   expected_evaluator_hash=checksum(task / "evaluate.py"))
    work = tmp_path / "forged-work"
    work.mkdir()
    with pytest.raises(Blocked, match="lease is missing"):
        run_shinka(p, task, model="ollama-local:test",
                   expected_seed_hash=checksum(task / "initial.py"),
                   expected_evaluator_hash=checksum(task / "evaluate.py"),
                   work=work, run_id="e-fake",
                   gate_receipt_sha256="forged")


def test_forged_evolution_stdout_without_worker_claim_is_not_accepted(tmp_path, monkeypatch):
    from amazonia.process import Result
    store = Store(tmp_path / "home")
    p = policy()
    save_policy(store, p)
    task = make_task(tmp_path)
    wrapper = tmp_path / "fake-receipt-only-wrapper"
    wrapper.write_text("#!/bin/sh" + chr(10) + "exit 0" + chr(10))
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", str(wrapper))
    monkeypatch.setattr("amazonia.evolution_gate.verify_gate",
                        lambda *a, **kw: "test-gate-receipt")
    monkeypatch.setattr("amazonia.process.run",
                        lambda *a, **kw: Result(0, '{"status":"candidate_evaluation_complete"}', ""))
    with pytest.raises(Blocked, match="did not confirm"):
        launch_experiment(
            store, policy_id=p.id, task_root=str(task), model="ollama-local:test",
            expected_seed_hash=checksum(task / "initial.py"),
            expected_evaluator_hash=checksum(task / "evaluate.py"), timeout=60)
    runs = store.items("evolution_runs")
    assert len(runs) == 1 and runs[0]["status"] == "needs_reconciliation"
    assert store.get("evolution_budget_reservations", p.id)
