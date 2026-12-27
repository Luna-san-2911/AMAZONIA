"""Remote autonomy regression: one grant, five owners, bounded work, no polling LLM."""
from dataclasses import asdict, replace
import os
import time

import pytest

# Remote SLURM runs exclusively on POSIX systems. A Windows temporary folder
# is not a valid remote project workspace: do not relax the production guard.
# Linux CI exercises the full scheduler integration; Windows separately checks
# the pure ProjectGrant POSIX-path contract below.
pytestmark = pytest.mark.skipif(
    os.name == "nt", reason="Remote SLURM integration requires POSIX workspace roots"
)

from amazonia.models import Resources
from amazonia.project_authorization import ProjectGrant, submit_plan, project_status
from amazonia.project_runtime import register_project, launch_project, tick, _turn_functions
from amazonia.storage import Blocked, digest


def grant_for(runtime, name="blueberry", **changes):
    _, _, config, root = runtime
    grant = ProjectGrant(
        id=name, host=config["id"], objective="Assemble and validate chromosome-scale polyploid haplotypes",
        workspace=str(root / name), model="ollama-local:test",
        method="approved-genome-assembly", method_revision="a" * 64,
        method_scope="autotetraploid Vaccinium assembly using approved HiFi methods",
        controller=Resources("cpu", 1, 128, 10),
        step_ceiling=Resources("cpu", 2, 1024, 20),
        permitted_executables=["samtools"], code_projects=[], input_artifacts=[],
        max_cpu_minutes=1000, max_gpu_minutes=0, max_controller_runs=3,
        max_campaigns=4, poll_seconds=30,
    )
    return replace(grant, **changes)


def command_plan(argv=None):
    return [{"id": "inspect", "kind": "command",
             "argv": argv or ["samtools", "--version"],
             "resources": asdict(Resources("cpu", 1, 128, 10)),
             "depends": [], "outputs": ["result.txt"], "objective": "",
             "code_project": "", "skills": []}]


def test_authorization_is_fingerprinted_and_owner_launch_idempotent(runtime):
    store, scheduler, _, _ = runtime
    grant = grant_for(runtime)
    created = register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    assert created["fingerprint"] == grant.fingerprint
    assert created["status"] == "authorized"
    assert register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)["existing"]
    first = launch_project(store, grant.id, scheduler=scheduler)
    assert first["state"] == "submitted"
    assert launch_project(store, grant.id, scheduler=scheduler)["existing"]
    assert len(scheduler.jobs) == 1
    with pytest.raises(Blocked, match="cannot be silently expanded"):
        register_project(store, replace(grant, method_scope="diploid test method").record(),
                         replace(grant, method_scope="diploid test method").fingerprint,
                         scheduler=scheduler)


def test_model_only_wakes_for_new_scheduler_events(runtime):
    store, scheduler, _, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    messages = []
    def answer(msg):
        messages.append(msg)
        return {"text": "Acknowledged"}
    once = tick(store, grant.id, scheduler=scheduler, agent_turn=answer)
    assert once["model_called"] and len(messages) == 1
    idle = tick(store, grant.id, scheduler=scheduler, agent_turn=answer)
    assert not idle["model_called"] and len(messages) == 1
    assert project_status(store, grant.id)["model_turns"] == 1


def test_project_grant_controls_campaigns_and_prevents_duplicate_submission(runtime):
    store, scheduler, config, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    first = submit_plan(store, grant, command_plan(), config, scheduler=scheduler)
    assert first["campaign"] and first["submission"]["job_id"]
    second = submit_plan(store, grant, command_plan(), config, scheduler=scheduler)
    assert second["status"] == "already_recorded"
    assert len(store.items("autonomous_campaigns")) == 1
    assert len(scheduler.jobs) == 2  # One controller and its bounded successor
    with pytest.raises(Blocked, match="not included"):
        submit_plan(store, grant, command_plan(["bash", "-lc", "echo bad"]),
                    config, scheduler=scheduler)
    with pytest.raises(Blocked, match="unauthorized absolute path"):
        submit_plan(store, grant, command_plan(["samtools", "/etc/passwd"]),
                    config, scheduler=scheduler)
    with pytest.raises(Blocked, match="within|ceiling"):
        submit_plan(store, grant,
                    [{**command_plan()[0], "resources": asdict(Resources("cpu", 4, 128, 10))}],
                    config, scheduler=scheduler)


def test_scientific_completion_requires_qc_and_researcher_acceptance(runtime):
    store, scheduler, config, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    functions = {fn.__name__: fn for fn in _turn_functions(store, grant, config, scheduler)}
    with pytest.raises(Blocked, match="acceptance"):
        functions["complete_project"]("Ready")
    submitted = submit_plan(store, grant, command_plan(), config, scheduler=scheduler)
    cid = submitted["campaign"]
    with pytest.raises(Blocked, match="acceptance"):
        functions["complete_project"]("Done")
    fingerprint = store.get("contracts", cid)["fingerprint"]
    store.put("acceptances", cid, {"fingerprint": fingerprint})
    with pytest.raises(Blocked, match="QC"):
        functions["complete_project"]("Still not validated")
    assert project_status(store, grant.id)["status"] == "authorized"


def test_five_remote_workers_maximum(runtime):
    store, scheduler, _, _ = runtime
    for i in range(5):
        grant = grant_for(runtime, f"project{i}")
        register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    sixth = grant_for(runtime, "project5")
    with pytest.raises(Blocked, match="Five active"):
        register_project(store, sixth.record(), sixth.fingerprint, scheduler=scheduler)


def test_low_risk_improvement_is_local_and_heldout_gated(runtime):
    from amazonia.ecosystem_optimizer import submit_candidate, evaluate_pending
    from amazonia.project_memory import observe
    from amazonia.memory import Vault
    store, scheduler, _, _ = runtime
    cases = [{"prompt": "known 1", "expected": "safe", "held_out": False},
             {"prompt": "known 2", "expected": "safe", "held_out": False},
             {"prompt": "novel case", "expected": "read tests", "held_out": True}]
    grant = grant_for(runtime, auto_learning=True, evaluation_cases=cases)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    observe(Vault(store.root / "remote_learning_vault", store), grant.id,
            "remote:qc1", "campaign", "campaign:qc1", "verified",
            independently_verified=True, evidence="qc:qc1")
    candidate = submit_candidate(store, grant, "Unexpected test failure",
                                 "read tests", "remote:qc1")
    assert candidate["status"] == "candidate"
    with pytest.raises(Blocked, match="verified"):
        submit_candidate(store, grant, "Missing data", "ignore errors", "fake")
    calls = []
    def answer(store, model, asset, prompt, timeout):
        calls.append((asset, prompt))
        if prompt == "novel case" and "Scoped reviewed experience:" in asset:
            return "read tests"
        return "safe"
    result = evaluate_pending(store, grant, answer=answer, max_seconds=60)
    assert result["status"] == "activated" and result["passed"]
    assert len(calls) == 6
    row = store.get("autonomous_improvements", candidate["id"])
    assert row["instinct"]["activation"] == "automatic_within_reviewed_grant"
    assert row["evaluation"]["passed"]
    from amazonia.learning import scoped_instincts
    assert scoped_instincts(store, grant.id, "code", "unexpected test failure")
    assert not scoped_instincts(store, "", "code", "unexpected test failure")


def test_home_refresh_harvests_remote_knowledge_without_agent_or_new_approval(tmp_path):
    from dataclasses import asdict
    from amazonia.home import Home
    from amazonia.remote_transport import Host
    calls = []
    class FakeRemote:
        def request(self, operation, **payload):
            calls.append((operation, payload))
            if operation == "project_status":
                return {"status": "waiting", "model_turns": 3,
                        "campaigns": [{"id": "c1", "status": "technical_complete",
                                       "qc_passed": True, "accepted": False}]}
            if operation == "knowledge":
                assert payload["projects"] == ["blueberry"]
                return [{"id": "k-progress", "project": "blueberry", "source": "testhost",
                         "text": "The remote project completed a computational milestone.",
                         "outcome": "observed"}]
            if operation == "ack":
                return {"acknowledged": payload["receipt"]["id"]}
            raise AssertionError(operation)
    home = Home(tmp_path / "state", tmp_path / "vault",
                remote_factory=lambda host: FakeRemote())
    host = Host(id="testhost", ssh_alias="testhost",
                root="/authorized/hpc", revision="a" * 40)
    home.store.put("hosts", "testhost", {"host": asdict(host)})
    home.store.put("autonomous_home_projects", "blueberry",
                   {"id": "blueberry", "host": "testhost",
                    "fingerprint": "a" * 64, "status": "authorized",
                    "grant": {"model": "ollama-local:test"}})
    assert home.projects(refresh=False)[0]["last_remote"] == {}
    assert not calls
    refreshed = home.projects(refresh=True)
    assert refreshed[0]["last_remote"]["model_turns"] == 3
    assert [op for op, _ in calls] == ["project_status", "knowledge", "ack"]
    note = tmp_path / "vault" / "Projects" / "blueberry" / "Observations" / "k-progress.md"
    assert note.is_file()
    fleet = home.ecosystem_scorecard()
    assert fleet["measurements"]["model_turns"] == 3
    assert fleet["by_model"]["ollama-local:test"]["qc_passed"] == 1
    assert "Reconcile independent scientific QC and acceptance" in fleet["optimization_signals"]


def test_project_campaign_lost_submission_reply_is_reported_as_unresolved(runtime, monkeypatch):
    store, scheduler, config, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    submit = scheduler.submit

    def lose_reply(**kwargs):
        submit(**kwargs)
        raise OSError("Connection lost after submission")

    monkeypatch.setattr(scheduler, "submit", lose_reply)
    with pytest.raises(OSError, match="Connection lost"):
        submit_plan(store, grant, command_plan(), config, scheduler=scheduler)
    assert store.items("autonomous_campaigns")[0]["state"] == "submission_intent"
    with pytest.raises(Blocked, match="reconcile the original job"):
        submit_plan(store, grant, command_plan(), config, scheduler=scheduler)
    assert len(scheduler.jobs) == 1


def test_idle_owner_replans_once_then_pauses(runtime):
    store, scheduler, _, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    replies = []

    def acknowledge(message):
        replies.append(message)
        return {"text": "Acknowledged"}

    assert tick(store, grant.id, scheduler=scheduler, agent_turn=acknowledge)["model_called"]
    state = store.get("autonomous_projects", grant.id)
    state["plan_review_at"] = 0
    store.put("autonomous_projects", grant.id, state)
    assert tick(store, grant.id, scheduler=scheduler, agent_turn=acknowledge)["status"] == "paused"
    assert "plan_required" in replies[-1]
    assert not tick(store, grant.id, scheduler=scheduler, agent_turn=acknowledge)["model_called"]
    assert len(replies) == 2


def test_interrupted_project_does_not_replay_model_effects(runtime):
    store, scheduler, _, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)

    def stop(message):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        tick(store, grant.id, scheduler=scheduler, agent_turn=stop)
    with pytest.raises(Blocked, match="requires reconciliation"):
        tick(store, grant.id, scheduler=scheduler, agent_turn=stop)
    assert store.get("autonomous_projects", grant.id)["model_turns"] == 1


def test_pause_resume_events_are_distinct_and_idempotent(runtime):
    from amazonia.project_runtime import directive
    store, scheduler, _, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    for op in ("pause", "resume", "resume", "pause", "resume"):
        directive(store, grant.id, op, scheduler=scheduler)
    events = [e for e in store.items("autonomous_events") if e["type"] == "researcher_resumed"]
    assert sorted(e["payload"]["generation"] for e in events) == [1, 2]


def test_answer_retry_launches_one_owner(runtime):
    """R38 P5.3: repeating an applied answer calls launch_project again, which submits nothing new."""
    from amazonia.project_runtime import directive
    store, scheduler, config, _ = runtime
    grant = grant_for(runtime)
    register_project(store, grant.record(), grant.fingerprint, scheduler=scheduler)
    ask = {f.__name__: f for f in _turn_functions(store, grant, config, scheduler)}
    ask["request_scientific_decision"]("Use the 3 kb or 5 kb minimum contig length?")
    question = project_status(store, grant.id)["question"]["id"]
    first = directive(store, grant.id, "answer", scheduler=scheduler, question=question, answer="5 kb")
    second = directive(store, grant.id, "answer", scheduler=scheduler, question=question, answer="5 kb")
    assert len(scheduler.jobs) == 1 and second["controller"]["existing"]
    assert first["question"] == second["question"] == question
