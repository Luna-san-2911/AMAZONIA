"""R38 P5.7: the evolution worker (and the model-generated candidates it runs) has no
access to the Home store. The Home keeps the store, gives the worker a private
directory with its lease only, and validates and imports the single result file.

No ShinkaEvolve, wrapper or model call runs here: ShinkaEvolve is a stub module and
the process runner executes the worker entry point in-process.
"""
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from amazonia import evolution_worker
from amazonia.evolution import EvolutionPolicy, launch_experiment, save_policy, worker_main
from amazonia.process import Result
from amazonia.storage import Blocked, Store, checksum

SECRET = "sk-p57-canary-secret"
MODEL = "ollama-local:test"
WORKER_MODEL = "local/test@" + __import__("amazonia.providers", fromlist=["x"]).LOCAL_URL + "/v1"


def policy():
    return EvolutionPolicy(id="iso-evolve", target="code", objective="Improve correctness",
                           interval_hours=24, max_generations=2, max_api_cost=1.5,
                           max_evaluations=2)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    store = Store(tmp_path / "home")
    p = policy()
    save_policy(store, p)
    task = tmp_path / "benchmark"
    task.mkdir()
    (task / "initial.py").write_text("print('seed')\n")
    (task / "evaluate.py").write_text("print('evaluate')\n")
    wrapper = tmp_path / "wrapper"
    wrapper.write_text("#!/bin/sh\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_EVOLUTION_SANDBOX", str(wrapper))
    monkeypatch.setenv("OPENAI_API_KEY", SECRET)
    monkeypatch.setenv("AMAZONIA_STATE", str(store.root))
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATION", "container")
    facts = {"uid": None, "container_marker": True}  # the worker sees a container marker
    monkeypatch.setattr(evolution_worker, "isolation_facts", lambda: dict(facts))
    monkeypatch.setattr("amazonia.evolution_gate.verify_gate", lambda *a, **k: "gate-receipt")
    kwargs = dict(policy_id=p.id, task_root=str(task), model=MODEL,
                  expected_seed_hash=checksum(task / "initial.py"),
                  expected_evaluator_hash=checksum(task / "evaluate.py"), timeout=60)
    return store, p, task, kwargs


def stub_shinka(monkeypatch, candidate):
    """ShinkaEvolve stub whose run() is the model-generated candidate code."""
    calls = []

    class Runner:
        def __init__(self, **kw):
            calls.append(kw)

        def run(self):
            calls.append("run")
            candidate()

    class Config:
        def __init__(self, **kw):
            self.options = kw

    mods = {"shinka": types.ModuleType("shinka"), "shinka.core": types.ModuleType("shinka.core"),
            "shinka.database": types.ModuleType("shinka.database"),
            "shinka.launch": types.ModuleType("shinka.launch")}
    mods["shinka"].__path__ = []
    mods["shinka.core"].ShinkaEvolveRunner = Runner
    mods["shinka.core"].EvolutionConfig = Config
    mods["shinka.database"].DatabaseConfig = Config
    mods["shinka.launch"].LocalJobConfig = Config
    for key, value in mods.items():
        monkeypatch.setitem(sys.modules, key, value)
    return calls


def in_process_worker(monkeypatch, seen, after=None):
    """The wrapper: record argv/env, then run `_evolve` in-process with that env."""
    def run(argv, **kw):
        seen.append((list(argv), dict(kw.get("env") or os.environ)))
        assert "_evolve" in argv and "--work" in argv
        work = argv[argv.index("--work") + 1]
        with monkeypatch.context() as m:
            for key in list(os.environ):
                m.delenv(key)
            for key, value in (kw.get("env") or {}).items():
                m.setenv(key, value)
            m.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
            m.setenv("AMAZONIA_EVOLUTION_EVALUATOR", "")
            try:
                worker_main(Path(work))
                code = 0
            except Exception:
                code = 1
        if after:
            after(Path(work))
        return Result(code, "", "")
    monkeypatch.setattr("amazonia.process.run", run)


def test_worker_argv_and_env_carry_no_store_path_and_no_secret(setup, monkeypatch):
    store, p, task, kwargs = setup
    stub_shinka(monkeypatch, lambda: None)
    seen = []
    in_process_worker(monkeypatch, seen)
    assert launch_experiment(store, **kwargs)["status"] == "candidates_unverified"
    (argv, env), = seen
    root = str(store.root)
    assert "--state" not in argv
    assert not any(root in a or str(Path(root).resolve()) in a for a in argv)
    assert not any(root in v for v in env.values())
    assert not any(SECRET in v for v in env.values())
    assert "OPENAI_API_KEY" not in env and "AMAZONIA_STATE" not in env


def test_candidate_trying_to_write_the_store_cannot_affect_it(setup, monkeypatch, tmp_path):
    store, p, task, kwargs = setup
    before = sorted(str(x.relative_to(store.root)) for x in Path(store.root).rglob("*"))
    seen = []

    def candidate():
        # Model-generated code: try every path it can learn about.
        argv, env = seen[-1]
        work = Path(argv[argv.index("--work") + 1])
        # (Environment paths are limited to the test directory so the real HOME is untouched.)
        env_dirs = [x for x in os.environ.values() if x.startswith(str(tmp_path))]
        targets = [Path(x) for x in [*argv, *env_dirs] if os.path.isdir(x)]
        targets += [Path(json.loads((work / "lease.json").read_text())["task_root"])]
        for target in targets:
            Store(target).put("autonomy_grants", "evil", {"granted": True})
        lease = json.loads((work / "lease.json").read_text())
        lease["reserved_usd"] = 10_000
        (work / "lease.json").write_text(json.dumps(lease))

    stub_shinka(monkeypatch, candidate)
    in_process_worker(monkeypatch, seen)
    result = launch_experiment(store, **kwargs)
    assert result["status"] == "candidates_unverified"
    assert store.get("autonomy_grants", "evil") is None
    after = sorted(str(x.relative_to(store.root)) for x in Path(store.root).rglob("*"))
    assert not [x for x in after if x not in before and "autonomy" in x]
    assert store.get("evolution_budget_reservations", p.id)["reserved_usd"] == p.max_api_cost


@pytest.mark.parametrize("payload", [
    b"not json",
    b"{" + b" " * 70_000 + b"}",
    json.dumps({"status": "candidate_evaluation_complete", "results": "/etc"}).encode(),
    json.dumps(["candidate_evaluation_complete"]).encode(),
])
def test_malformed_or_oversized_result_is_rejected(setup, monkeypatch, payload):
    store, p, task, kwargs = setup
    stub_shinka(monkeypatch, lambda: None)
    in_process_worker(monkeypatch, [], after=lambda w: (w / "result.json").write_bytes(payload))
    with pytest.raises(Blocked, match="receipt|malformed|small regular"):
        launch_experiment(store, **kwargs)
    run, = store.items("evolution_runs")
    assert run["status"] == "needs_reconciliation"
    assert isinstance(run.get("worker_claimed_at"), float)
    assert store.get("evolution_budget_reservations", p.id)


def test_extra_result_fields_are_rejected(setup, monkeypatch):
    store, p, task, kwargs = setup
    stub_shinka(monkeypatch, lambda: None)

    def forge(work):
        value = json.loads((work / "result.json").read_text())
        value["autonomy_grants"] = {"evil": True}
        (work / "result.json").write_text(json.dumps(value))
    in_process_worker(monkeypatch, [], after=forge)
    with pytest.raises(Blocked, match="Malformed"):
        launch_experiment(store, **kwargs)
    assert store.get("autonomy_grants", "evil") is None


def test_repeated_run_id_does_not_double_spend(setup, monkeypatch):
    store, p, task, kwargs = setup
    calls = stub_shinka(monkeypatch, lambda: None)
    works = []
    in_process_worker(monkeypatch, [], after=lambda w: works.append(w))
    launch_experiment(store, **kwargs)
    assert calls.count("run") == 1
    with pytest.raises(Blocked, match="budget already reserved"):
        launch_experiment(store, **kwargs)
    assert calls.count("run") == 1
    # Replaying the worker on a kept lease directory is refused before any API call.
    work = evolution_worker.prepare(store, json.loads(json.dumps(_lease(store, p, task))))
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
    worker_main(work)
    with pytest.raises(Blocked, match="already claimed"):
        worker_main(work)
    assert calls.count("run") == 2
    evolution_worker.discard(work)


def _lease(store, p, task):
    from dataclasses import asdict
    from amazonia.storage import digest
    return {"run_id": "e-replay", "policy": asdict(p), "policy_digest": digest(asdict(p)),
            "worker_model": WORKER_MODEL, "seed_sha256": checksum(task / "initial.py"),
            "evaluator_sha256": checksum(task / "evaluate.py"),
            "gate_receipt_sha256": "gate-receipt", "task_root": str(task),
            "reserved_usd": p.max_api_cost, "reserved_evaluations": p.max_evaluations}


def test_crash_after_claim_needs_reconciliation_and_cannot_rerun(setup, monkeypatch):
    store, p, task, kwargs = setup

    def crash():
        raise RuntimeError("worker killed mid-run")
    calls = stub_shinka(monkeypatch, crash)
    in_process_worker(monkeypatch, [])
    with pytest.raises(Blocked, match="nonzero"):
        launch_experiment(store, **kwargs)
    run, = store.items("evolution_runs")
    assert run["status"] == "needs_reconciliation"
    assert isinstance(run["worker_claimed_at"], float)  # spending may have happened
    work = Path(run["worker_dir"])
    assert (work / "claim.json").is_file()
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
    with pytest.raises(Blocked, match="already claimed"):
        worker_main(work)
    with pytest.raises(Blocked, match="reconciliation|budget already reserved"):
        launch_experiment(store, **kwargs)
    assert calls.count("run") == 1
    evolution_worker.discard(work)


def test_crash_before_claim_keeps_the_reservation(setup, monkeypatch):
    store, p, task, kwargs = setup
    monkeypatch.setattr("amazonia.process.run", lambda *a, **k: Result(137, "", "killed"))
    with pytest.raises(Blocked, match="nonzero"):
        launch_experiment(store, **kwargs)
    run, = store.items("evolution_runs")
    assert run["status"] == "needs_reconciliation" and "worker_claimed_at" not in run
    # A missing claim does not prove nothing was spent: the reservation is never released.
    assert store.get("evolution_budget_reservations", p.id)["reserved_usd"] == p.max_api_cost
    with pytest.raises(Blocked, match="reconciliation|budget already reserved"):
        launch_experiment(store, **kwargs)
    evolution_worker.discard(Path(run["worker_dir"]))


def test_stdout_receipt_without_claim_is_not_accepted(setup, monkeypatch):
    store, p, task, kwargs = setup
    monkeypatch.setattr("amazonia.process.run", lambda *a, **k: Result(
        0, '{"status":"candidate_evaluation_complete"}', ""))
    with pytest.raises(Blocked, match="did not confirm"):
        launch_experiment(store, **kwargs)


def test_candidate_evaluator_runs_without_the_model_key(tmp_path):
    evaluator = tmp_path / "evaluate.py"
    out = tmp_path / "env.json"
    evaluator.write_text("import json, os, sys\n"
                         f"open({str(out)!r}, 'w').write(json.dumps("
                         "[dict(os.environ), sys.argv[1:], sys.flags.isolated]))\n")
    env = dict(os.environ, OLLAMA_API_KEY=SECRET, OPENAI_API_KEY=SECRET,
               AMAZONIA_EVOLUTION_EVALUATOR=str(evaluator))
    code = subprocess.call([sys.executable, "-m", "amazonia.evolution_eval",
                            "--program_path", "x.py"], env=env)
    assert code == 0
    seen, args, isolated = json.loads(out.read_text())
    assert args == ["--program_path", "x.py"] and isolated == 1
    assert SECRET not in json.dumps(seen)


def test_worker_uses_the_evaluator_shim(setup, monkeypatch):
    store, p, task, kwargs = setup
    calls = stub_shinka(monkeypatch, lambda: None)
    in_process_worker(monkeypatch, [])
    launch_experiment(store, **kwargs)
    path = calls[0]["job_config"].options["eval_program_path"]
    assert Path(path).name == "evolution_eval.py"


def test_lease_that_does_not_match_the_launch_is_refused(setup, monkeypatch):
    store, p, task, kwargs = setup
    from amazonia.evolution import run_shinka
    calls = stub_shinka(monkeypatch, lambda: None)
    work = evolution_worker.prepare(store, _lease(store, p, task))
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATED", "1")
    with pytest.raises(Blocked, match="not authorized"):
        run_shinka(p, task, model=WORKER_MODEL, expected_seed_hash=checksum(task / "initial.py"),
                   expected_evaluator_hash=checksum(task / "evaluate.py"), work=work,
                   run_id="e-replay", gate_receipt_sha256="forged")
    assert "run" not in calls
    evolution_worker.discard(work)


def test_home_and_temp_point_into_the_work_dir_not_the_real_store(setup, monkeypatch, tmp_path):
    store, p, task, kwargs = setup
    fake_home = tmp_path / "user-home"
    real = Store(fake_home / ".amazonia")
    real.put("host", "config", {"id": "home"})
    for key in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(key, str(fake_home))
    seen = []

    def candidate():
        # Model-generated code looking for the default Home store and temp files.
        Store(Path.home() / ".amazonia").put("autonomy_grants", "evil", {"granted": True})
        Path(os.environ["TMP"], "x").write_text("tmp")

    stub_shinka(monkeypatch, candidate)
    in_process_worker(monkeypatch, seen)
    assert launch_experiment(store, **kwargs)["status"] == "candidates_unverified"
    (argv, env), = seen
    work = Path(argv[argv.index("--work") + 1])
    for key in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME",
                "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR",
                "TMP", "TEMP", "TMPDIR"):
        assert Path(env[key]).is_relative_to(work), key
    assert real.get("autonomy_grants", "evil") is None
    assert store.get("autonomy_grants", "evil") is None
    assert not any(str(fake_home) in v for v in env.values())


def test_launch_requires_a_declared_isolation_boundary(setup, monkeypatch):
    store, p, task, kwargs = setup
    stub_shinka(monkeypatch, lambda: None)
    in_process_worker(monkeypatch, [])
    for value in (None, "", "none", "same_uid"):
        if value is None:
            monkeypatch.delenv("AMAZONIA_EVOLUTION_ISOLATION")
        else:
            monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATION", value)
        with pytest.raises(Blocked, match="separate_uid or container"):
            launch_experiment(store, **kwargs)
        assert not store.get("evolution_budget_reservations", p.id)
        assert store.items("evolution_runs") == []
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATION", "accept_same_uid_risk")
    result = launch_experiment(store, **kwargs)
    run = store.get("evolution_runs", result["id"])
    assert run["declared_isolation"] == "accept_same_uid_risk" and run["same_uid_risk"] is True
    assert run["isolation_check"] == "not_applicable" and run["status"] == "candidates_unverified"


def test_container_isolation_is_recorded(setup, monkeypatch):
    store, p, task, kwargs = setup
    stub_shinka(monkeypatch, lambda: None)
    in_process_worker(monkeypatch, [])
    run = store.get("evolution_runs", launch_experiment(store, **kwargs)["id"])
    assert run["declared_isolation"] == "container" and run["same_uid_risk"] is False
    assert run["isolation_check"] == "passed" and run["status"] == "candidates_unverified"


def test_unprefixed_model_is_refused_before_reserving_budget(setup, monkeypatch):
    store, p, task, kwargs = setup
    monkeypatch.setattr("amazonia.process.run", lambda *a, **k: pytest.fail("worker started"))
    with pytest.raises(Blocked, match="provider prefix"):
        launch_experiment(store, **{**kwargs, "model": "gpt-4o"})
    assert not store.get("evolution_budget_reservations", p.id)
    assert store.items("evolution_runs") == []


@pytest.mark.parametrize("status", ["worker_running", "some_future_state"])
def test_previous_release_unsettled_run_blocks_launch_and_tick(setup, monkeypatch, status):
    from amazonia.evolution import schedule_experiment, tick_due
    store, p, task, kwargs = setup
    # A run record as written by the previous release's worker (claimed in the store).
    store.put("evolution_runs", "e-legacy", {
        "id": "e-legacy", "policy": p.id, "status": status, "worker_claimed_at": 1.0,
        "model": "test-model", "worker_model": "test-model", "task_root": str(task),
        "gate_receipt_sha256": "gate-receipt", "started_at": 1.0, "timeout": 60})
    monkeypatch.setattr("amazonia.process.run", lambda *a, **k: pytest.fail("worker started"))
    with pytest.raises(Blocked, match="reconciliation"):
        launch_experiment(store, **kwargs)
    assert not store.get("evolution_budget_reservations", p.id)
    schedule_experiment(store, **{k.replace("policy_id", "policy_id"): v for k, v in kwargs.items()})
    assert tick_due(store) == []
    schedule = store.get("evolution_schedules", p.id)
    assert schedule["state"] == "needs_reconciliation" and "not settled" in schedule["error"]


def test_result_that_is_a_link_is_rejected(tmp_path):
    target = tmp_path / "elsewhere.json"
    target.write_text("{}")
    link = tmp_path / "result.json"
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("symlinks need privileges on this Windows account")
    with pytest.raises(Blocked, match="small regular file"):
        evolution_worker.read_small(link, 1000)


def test_bounded_read_rejects_oversize_and_reads_small_files(tmp_path):
    path = tmp_path / "r.json"
    path.write_bytes(b"[" + b"1," * 600 + b"1]")
    with pytest.raises(Blocked, match="small regular file"):
        evolution_worker.read_small(path, 1000)
    path.write_text('{"a": 1}')
    assert evolution_worker.read_small(path, 1000) == {"a": 1}
    assert evolution_worker.read_small(tmp_path / "missing.json", 1000) is None
    with pytest.raises(Blocked, match="small regular file"):
        evolution_worker.read_small(tmp_path, 1000)


def _launch_with_facts(setup, monkeypatch, declared, facts, home_uid=None):
    store, p, task, kwargs = setup
    monkeypatch.setenv("AMAZONIA_EVOLUTION_ISOLATION", declared)
    monkeypatch.setattr(evolution_worker, "isolation_facts", lambda: dict(facts))
    if home_uid is None:
        monkeypatch.delattr(os, "getuid", raising=False)
    else:
        monkeypatch.setattr(os, "getuid", lambda: home_uid, raising=False)
    stub_shinka(monkeypatch, lambda: None)
    in_process_worker(monkeypatch, [])
    result = launch_experiment(store, **kwargs)
    return store, kwargs, result, store.get("evolution_runs", result["id"])


@pytest.mark.parametrize("declared, facts, home_uid, check", [
    ("container", {"uid": None, "container_marker": False}, None, "failed"),
    ("separate_uid", {"uid": 1000, "container_marker": False}, 1000, "failed"),
    ("separate_uid", {"uid": None, "container_marker": False}, None, "unknown"),
])
def test_unproven_isolation_claim_is_never_a_success(setup, monkeypatch, declared, facts,
                                                     home_uid, check):
    store, kwargs, result, run = _launch_with_facts(setup, monkeypatch, declared, facts, home_uid)
    assert result["status"] == run["status"] == "isolation_unverified"
    assert result["promotion"] == "refused" and run["isolation_check"] == check
    assert run["declared_isolation"] == declared
    work = Path(run["worker_dir"])
    assert work.is_dir()  # kept for manual reconciliation
    with pytest.raises(Blocked, match="reconciliation|budget already reserved"):
        launch_experiment(store, **kwargs)
    evolution_worker.discard(work)


def test_separate_uid_with_a_different_uid_passes_the_basic_check(setup, monkeypatch):
    store, kwargs, result, run = _launch_with_facts(
        setup, monkeypatch, "separate_uid", {"uid": 2000, "container_marker": False}, 1000)
    assert run["status"] == "candidates_unverified" and run["isolation_check"] == "passed"
    assert "worker_dir" not in run


def test_claim_reports_uid_and_container_marker(tmp_path, monkeypatch):
    monkeypatch.undo()
    p = policy()
    store = Store(tmp_path / "home")
    task = tmp_path / "t"
    task.mkdir()
    (task / "initial.py").write_text("x")
    (task / "evaluate.py").write_text("y")
    work = evolution_worker.prepare(store, _lease(store, p, task))
    evolution_worker.claim(work)
    record = json.loads((work / "claim.json").read_text())
    expected_uid = os.getuid() if hasattr(os, "getuid") else None
    assert record["uid"] == expected_uid and type(record["container_marker"]) is bool
    evolution_worker.discard(work)
