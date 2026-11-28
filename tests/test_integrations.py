"""Home, Git, research, provenance and execution-boundary integration tests."""
import json
import os
import subprocess
from pathlib import Path
import pytest
from amazonia.home import Home
from amazonia.remote import Host, Remote, absolute_posix
from amazonia.storage import Store, Blocked, digest, checksum
from amazonia.code import register_project, prepare_worktree, preview_worktree
from amazonia.scout import search_literature, search_repositories
from amazonia.provenance import import_evidence, evidence_index
from amazonia.actions import Actions
from amazonia.models import Resources


def git(*argv):
    return subprocess.run(["git", *map(str, argv)], check=True,
                          capture_output=True, text=True).stdout.strip()


def test_code_worktree_isolated_and_reviewable(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git("-C", root, "init", "-b", "main")
    git("-C", root, "config", "user.email", "test@example.org")
    git("-C", root, "config", "user.name", "Test User")
    (root / "README.md").write_text("# Project\n")
    git("-C", root, "add", "README.md")
    git("-C", root, "commit", "-m", "start")
    store = Store(tmp_path / "home")
    reg = register_project(store, "example", str(root))
    first = prepare_worktree(store, "example", "plot-001")
    assert first == prepare_worktree(store, "example", "plot-001")
    work = Path(first["path"])
    (work / "plot.R").write_text("plot(1:2)\n")
    preview = preview_worktree(store, first["id"])
    assert "plot.R" in preview["diff"]
    assert digest(preview["diff"]) == preview["digest"]
    assert not (root / "plot.R").exists()
    assert git("-C", root, "status", "--porcelain") == ""


def test_home_submission_requires_exact_fingerprint(runtime, campaign_factory, tmp_path):
    store, scheduler, config, root = runtime
    state = tmp_path / "home"
    calls = []
    class StubRemote:
        def __init__(self, host):
            self.host = host
        def request(self, name, **parameters):
            calls.append((name, parameters))
            return {"ok": True, "job_id": "1000"}
    home = Home(state, tmp_path / "vault", remote_factory=StubRemote)
    host = Host(id="testhost", ssh_alias="verified-cluster",
                root="/example/amazonia", revision="a" * 40)
    home.store.put("hosts", host.id, {"host": {
        "id": host.id, "ssh_alias": host.ssh_alias,
        "root": host.root, "revision": host.revision}})
    c = campaign_factory("approved")
    with pytest.raises(Blocked):
        home.submit(c, approved_fingerprint="wrong")
    assert home.submit(c, approved_fingerprint=c.fingerprint)["job_id"] == "1000"
    assert calls[0][0] == "submit"
    assert calls[0][1]["fingerprint"] == c.fingerprint
    assert home.store.get("delegations", c.id)["status"] == "dispatched"


def test_actions_cannot_execute_from_wrong_session(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    p = actions.propose("set_visualization", {
        "values": {"categorical_palette": "Okabe-Ito"}}, "research")
    with pytest.raises(Blocked):
        actions.execute(p["id"], "other", p["fingerprint"])
    assert actions.get(p["id"], "research")["status"] == "pending"
    result = actions.execute(p["id"], "research", p["fingerprint"])
    assert result["categorical_palette"] == "Okabe-Ito"


def test_scientific_sources_are_public_metadata_not_unverified_claims():
    def fake(url):
        if "europepmc" in url:
            return {"resultList": {"result": [
                {"title": "A verified example", "doi": "10.1000/test",
                 "pubYear": "2020", "authorString": "A Researcher"}]}}
        if "crossref" in url:
            return {"message": {"items": [
                {"title": ["A verified example"], "DOI": "10.1000/test",
                 "URL": "https://doi.org/10.1000/test"},
                {"title": ["Another study"], "DOI": "10.1000/other",
                 "URL": "https://doi.org/10.1000/other"}]}}
        return {"items": [{"full_name": "org/method", "html_url":
                "https://github.com/org/method", "default_branch": "main",
                "license": {"spdx_id": "MIT"}}], "incomplete_results": False}
    papers = search_literature("blueberry variant", fetch=fake)
    assert len(papers["records"]) == 2
    assert papers["records"][0]["doi"] == "10.1000/test"
    assert "No exhaustive novelty guarantee" in papers["limitations"]
    repos = search_repositories("variant", fetch=fake)
    assert repos["records"][0]["license"] == "MIT"
    assert repos["incomplete"] is False


def test_provenance_requires_local_bounded_json(tmp_path):
    store = Store(tmp_path / "state")
    path = tmp_path / "entire.json"
    path.write_text(json.dumps({"checkpoint": "demo", "trusted": False}))
    a = import_evidence(store, path, source="entire")
    assert a["status"] == "imported_unverified"
    b = import_evidence(store, path, source="entire")
    assert b["status"] == "already_imported"
    assert not evidence_index(store)[0]["verified"]
    with pytest.raises(ValueError):
        import_evidence(store, path, source="unexpected")


def test_ssh_alias_and_pinned_revision_are_required():
    Host("host", "login", "/authorized/home", "b" * 40)
    with pytest.raises(ValueError):
        Host("host", "-oProxyCommand=bad", "/home", "b" * 40)
    with pytest.raises(ValueError):
        Host("host", "login", "/home", "main")
    with pytest.raises(ValueError):
        absolute_posix("/../etc")


def test_evolution_refuses_unisolated_experiments(tmp_path):
    from amazonia.evolution import EvolutionPolicy, run_shinka
    p = EvolutionPolicy(id="target", target="code", objective="Improve correctness",
                        interval_hours=24, max_generations=1, max_api_cost=1.0,
                        max_evaluations=1)
    (tmp_path / "initial.py").write_text("print('seed')")
    (tmp_path / "evaluate.py").write_text("print('evaluate')")
    with pytest.raises(Blocked):
        run_shinka(p, tmp_path, model="test",
                   expected_evaluator_hash=checksum(tmp_path / "evaluate.py"),
                   expected_seed_hash=checksum(tmp_path / "initial.py"))


def test_home_rejects_unregistered_and_cross_host_dependencies(runtime, campaign_factory, tmp_path):
    from amazonia.models import Campaign
    store, scheduler, config, root = runtime

    class Stub:
        def __init__(self, host):
            self.host = host
        def request(self, action, **params):
            return {"id": "1001"}

    home = Home(tmp_path / "global", tmp_path / "vault", remote_factory=Stub)
    for name in ("testhost", "second"):
        host = Host(name, name, "/remote/amazonia", "a" * 40)
        home.store.put("hosts", name, {"host": {
            "id": name, "ssh_alias": name, "root": host.root, "revision": host.revision}})
    upstream = campaign_factory("upstream")
    downstream = campaign_factory("downstream", depends=["upstream"])
    with pytest.raises(Blocked, match="Upstream campaign"):
        home.submit(downstream, approved_fingerprint=downstream.fingerprint)
    home.submit(upstream, approved_fingerprint=upstream.fingerprint)
    import dataclasses
    cross = dataclasses.replace(downstream, host="second")
    with pytest.raises(Blocked, match="Cross-host dependency"):
        home.submit(cross, approved_fingerprint=cross.fingerprint)
    assert home.submit(downstream, approved_fingerprint=downstream.fingerprint)



def test_remote_project_registration_obeys_authorized_roots(runtime):
    from amazonia.remote import dispatch
    store, scheduler, config, root = runtime
    repo = root / "research-code"
    repo.mkdir()
    git("-C", repo, "init", "-b", "main")
    git("-C", repo, "config", "user.email", "test@example.org")
    git("-C", repo, "config", "user.name", "Test User")
    (repo / "README.md").write_text("research")
    git("-C", repo, "add", "README.md")
    git("-C", repo, "commit", "-m", "initial")
    request = {"protocol": 1, "operation": "register_project", "payload":
               {"project": "myproject", "directory": str(repo)}}
    out = dispatch(store, request, scheduler=scheduler)
    assert out["id"] == "myproject"
    assert store.get("projects", "myproject")["path"] == str(repo)
    request["payload"]["directory"] = str(root.parent)
    with pytest.raises(Blocked):
        dispatch(store, request, scheduler=scheduler)
    request["payload"]["directory"] = str(root)
    with pytest.raises(Blocked):
        dispatch(store, request, scheduler=scheduler)



def test_pi_coding_worker_gets_shell_only_behind_approved_sandbox(tmp_path, monkeypatch):
    from amazonia.code import pi_worker
    from amazonia.process import Result
    import amazonia.code as module
    root = tmp_path / "source"
    root.mkdir()
    git("-C", root, "init", "-b", "main")
    git("-C", root, "config", "user.email", "test@example.org")
    git("-C", root, "config", "user.name", "Test User")
    (root / "readme.md").write_text("source")
    git("-C", root, "add", "readme.md")
    git("-C", root, "commit", "-m", "initial")
    store = Store(tmp_path / "home")
    register_project(store, "repo", str(root))
    sandbox = tmp_path / "dummy-wrapper"
    sandbox.write_text("#!/bin/sh\nexit 0\n")
    sandbox.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_PI_SANDBOX", str(sandbox))
    original_which = module.shutil.which
    monkeypatch.setattr(module.shutil, "which",
                        lambda name: "/usr/bin/pi" if name == "pi" else original_which(name))
    captured = []
    def fake_run(argv, **kwargs):
        captured.append(argv)
        return Result(0, json.dumps({
            "type": "message_end", "message": {"role": "assistant",
            "content": [{"type": "text", "text": "Analysis completed"}]}}), "")
    monkeypatch.setattr(module, "run", fake_run)
    out = pi_worker(store, project="repo", task_id="analysis1",
                    objective="Analyze the data", write=True)
    assert out["summary"] == "Analysis completed"
    argv = captured[0]
    assert argv[0] == str(sandbox)
    assert argv[2] == "/usr/bin/pi"
    assert "--no-extensions" in argv
    assert "--no-session" in argv
    assert "bash" in argv[argv.index("--tools") + 1].split(",")



def test_pi_opt_in_entire_extension_is_loaded_and_session_is_persistent(tmp_path, monkeypatch):
    import amazonia.code as module
    import amazonia.entire as entire_module
    from amazonia.process import Result
    root = tmp_path / "repo"
    root.mkdir()
    git("-C", root, "init", "-b", "main")
    git("-C", root, "config", "user.email", "test@example.org")
    git("-C", root, "config", "user.name", "Test User")
    (root / "README.md").write_text("initial\n")
    git("-C", root, "add", "README.md")
    git("-C", root, "commit", "-m", "initial")
    store = Store(tmp_path / "state")
    register_project(store, "project", str(root))
    work = prepare_worktree(store, "project", "capture-01")
    ext = Path(work["path"]) / ".pi/extensions/entire/index.ts"
    ext.parent.mkdir(parents=True)
    ext.write_text("// operator-reviewed Entire extension\n")
    sandbox = tmp_path / "wrapper"
    sandbox.write_text("#!/bin/sh\nexit 0\n")
    sandbox.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_PI_SANDBOX", str(sandbox))
    monkeypatch.setenv("AMAZONIA_ENTIRE_EXTENSION_SHA256", checksum(ext))
    monkeypatch.setattr(entire_module, "run",
                        lambda *a, **k: Result(0, "Entire enabled\n", ""))
    monkeypatch.setattr(module.shutil, "which",
                        lambda name: "/usr/bin/" + name if name in {"pi", "entire"} else None)
    commands = []
    def fake_run(argv, **kw):
        commands.append(argv)
        return Result(0, json.dumps({"type": "message_end",
                                     "message": {"role": "assistant",
                                     "content": [{"type": "text", "text": "done"}]}}), "")
    monkeypatch.setattr(module, "run", fake_run)
    result = module.pi_worker(store, project="project", task_id="capture-01",
                              objective="Review a proposed change", capture_entire=True)
    assert result["development_capture"] == "capture_enabled_not_checkpoint_verified"
    argv = commands[0]
    assert "--extension" in argv
    assert str(ext) in argv
    assert "--session-dir" in argv
    assert "--no-session" not in argv
    assert "--no-extensions" in argv



def test_publish_rejects_entire_agent_extension_and_biological_data(tmp_path):
    from amazonia.code import publish_worktree
    store = Store(tmp_path / "state")
    repo = tmp_path / "source"
    repo.mkdir()
    git("-C", repo, "init", "-b", "main")
    git("-C", repo, "config", "user.email", "test@example.org")
    git("-C", repo, "config", "user.name", "Test User")
    (repo / "README.md").write_text("research source")
    git("-C", repo, "add", "README.md")
    git("-C", repo, "commit", "-m", "initial")
    git("-C", repo, "remote", "add", "origin",
        "https://github.com/example/research-code.git")
    register_project(store, "research", str(repo))
    record = prepare_worktree(store, "research", "entire-sandbox")
    work = Path(record["path"])
    extension = work / ".pi/extensions/entire/index.ts"
    extension.parent.mkdir(parents=True)
    extension.write_text("// sensitive extension state")
    preview = preview_worktree(store, record["id"])
    with pytest.raises(Blocked, match="Protected development"):
        publish_worktree(store, record["id"], "Update", "Body", preview["digest"])
    git("-C", work, "reset")
    extension.unlink()
    data = work / "patient_sample.vcf.gz"
    data.write_text("private genotype data")
    preview = preview_worktree(store, record["id"])
    with pytest.raises(Blocked, match="research data"):
        publish_worktree(store, record["id"], "Update", "Body", preview["digest"])



def test_pi_failed_execution_is_recorded_without_raw_prompt_in_telemetry(tmp_path, monkeypatch):
    import amazonia.code as module
    from amazonia.process import Result
    from amazonia.telemetry import verify_chain
    root = tmp_path / "repo"
    root.mkdir()
    git("-C", root, "init", "-b", "main")
    git("-C", root, "config", "user.email", "test@example.org")
    git("-C", root, "config", "user.name", "Test User")
    (root / "readme.md").write_text("initial")
    git("-C", root, "add", "readme.md")
    git("-C", root, "commit", "-m", "start")
    store = Store(tmp_path / "state")
    register_project(store, "repo", str(root))
    wrapper = tmp_path / "wrapper"
    wrapper.write_text("#!/bin/sh\nexit 0\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("AMAZONIA_PI_SANDBOX", str(wrapper))
    monkeypatch.setattr(module.shutil, "which",
                        lambda value: "/usr/bin/pi" if value == "pi" else None)
    monkeypatch.setattr(module, "run",
                        lambda *args, **kwargs: Result(1, "secret research prompt", ""))
    with pytest.raises(Blocked, match="Pi failed"):
        module.pi_worker(store, project="repo", task_id="failed-task",
                         objective="confidential genome assembly")
    assert verify_chain(store)["events"] == 1
    event = store.get("telemetry_events", "000000000001")
    assert event["status"] == "failed"
    assert "confidential" not in str(event)
    assert "secret research" not in str(event)
