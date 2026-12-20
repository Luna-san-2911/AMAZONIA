"""Home-to-Remote lifecycle with simulated SSH and SLURM and real receipt checks."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import shlex
import sys

import pytest

from amazonia import PROTOCOL, __version__, account_setup, installation, onboarding
from amazonia.actions import Actions
from amazonia.campaign import Runner, load_contract
from amazonia.chat import chat
from amazonia.home import Home
from amazonia.models import Resources
from amazonia.process import Result, run
from amazonia.project_authorization import submit_plan
from amazonia.project_memory import session_brief
from amazonia.project_runtime import _turn_functions
from amazonia.remote import Host, Remote, configure, dispatch
from amazonia.scientific_qc import run_qc
from amazonia.storage import Blocked, Store, checksum
from test_autonomous_projects import command_plan, grant_for
from test_home_deployment import _bundle, _fake_runtime_dependency, _transport


@pytest.mark.skipif(os.name == "nt", reason="Remote compute and bootstrap use POSIX paths")
def test_deployment_lifecycle(tmp_path, monkeypatch, runtime, mock_provider, capsys):
    template, scheduler, config, root = runtime
    home_state, vault = tmp_path / "home", tmp_path / "vault"
    wheels = os.environ.get("AMAZONIA_UPGRADE_WHEELS")
    if wheels:
        wheel, = (Path(wheels) / "new").glob("amazonia_research-*.whl")
        revision = run(["git", "rev-parse", "HEAD"], cwd=Path(__file__).resolve().parents[1]).stdout.strip()
        bundle = {"revision": revision, "path": str(wheel), "name": wheel.name,
                  "sha256": checksum(wheel), "size_bytes": wheel.stat().st_size}
        bin_dir = tmp_path / "scheduler-bin"
        bin_dir.mkdir()
        sinfo = bin_dir / "sinfo"
        sinfo.write_text("#!/bin/sh\nprintf '%s\\n' 'cpu|8|32768|02:00:00|(null)|idle|fixture'\n")
        sinfo.chmod(0o700)
        for name in ("scontrol", "sacctmgr", "quota", "conda"):
            command = bin_dir / name
            command.write_text("#!/bin/sh\nexit 1\n")
            command.chmod(0o700)
    else:
        bundle = _bundle(tmp_path, config["revision"])
        _fake_runtime_dependency(tmp_path, monkeypatch)
    host = Host(config["id"], "fixture", str(tmp_path / "remote"), bundle["revision"])
    remote = Store(Path(host.state))
    receipts = []
    lose_ack = False

    def ssh(argv, **kwargs):
        assert "StrictHostKeyChecking=yes" in argv
        command = shlex.split(argv[-1])
        if command[0] == "sbatch":
            script = kwargs["data"]
            assert "sha256sum -c -" in script and "pip install --no-index --no-deps" in script
            if wheels:
                env = {**os.environ, "SLURM_JOB_ID": "42",
                       "PATH": str(bin_dir) + os.pathsep + os.environ["PATH"]}
                boot = run(["bash", "-s"], data=script, env=env, timeout=90)
                assert boot.code == 0, boot.stdout + boot.stderr
                assert remote.get("host", "state_schema")["installed_revision"] == bundle["revision"]
                assert remote.get("host", "profile")["scheduler"]["nodes"][0]["partition"] == "cpu"
            else:
                # The fast fixture runs the configure stage in-process.
                with monkeypatch.context() as job:
                    job.setenv("SLURM_JOB_ID", "42")
                    bootstrap = next(line for line in script.splitlines() if " _configure " in line)
                    configure(remote, json.loads(shlex.split(bootstrap)[2]))
                    remote.put("host", "profile", template.get("host", "profile"))
            receipts.append("bootstrap")
            return Result(0, "42;fixture\n", "")
        if "_rpc" not in command:
            return _transport(argv, **kwargs)
        request = json.loads(kwargs["data"])
        identity = remote.get("host", "config")
        if request["operation"] == "ack" and lose_ack:
            return Result(1, "", "Synthetic disconnect before acknowledgement")
        try:
            result = dispatch(remote, request, scheduler=scheduler)
        except Blocked as exc:
            response = {"ok": False, "error": str(exc)}
        else:
            response = {"ok": True, "result": result}
        return Result(0, json.dumps({"protocol": PROTOCOL, "version": __version__,
                      "revision": identity["revision"], "state_schema": 1,
                      "headquarters_id": identity["headquarters_id"], **response}), "")

    monkeypatch.setattr("amazonia.bootstrap_package.build_bundle", lambda *args: bundle)
    monkeypatch.setattr("amazonia.egin_install.install_egin", lambda store: receipts.append("Egin"))
    monkeypatch.setattr(installation, "_invoke", lambda *args, **kw: None)
    monkeypatch.setattr("amazonia.managed_code.provision_tests", lambda store: False)
    monkeypatch.setattr(installation, "component_status", lambda state: {"Egin": "installed"})
    monkeypatch.setattr(installation, "vault_path", lambda state: vault)
    monkeypatch.setattr(account_setup, "_interactive", lambda: None)
    monkeypatch.setattr(account_setup, "_yes", lambda *args, **kw: False)
    monkeypatch.setattr(account_setup, "_ensure_client", lambda *args, **kw: None)
    monkeypatch.setattr(onboarding, "importlib", type("Imports", (), {"import_module": staticmethod(lambda name: None)}))
    monkeypatch.setattr("amazonia.live_check.verify_model", lambda *a, **k: "Synthetic catalog ready")
    assert installation.install(home_state) == 0
    onboarding.switch_model(home_state, "ollama-local:fixture")
    assert account_setup.all_accounts(home_state) == 0

    home = Home(home_state, vault, remote_factory=lambda site: Remote(site, runner=ssh))
    actions = Actions(home)

    def approve(action, payload):
        row = actions.propose(action, payload, "deployment")
        return actions.execute(row["id"], "deployment", row["fingerprint"])

    resources = Resources("cpu", 1, 100, 10)
    registration = {"host": asdict(host), "roots": [str(root)], "resources": asdict(resources),
                    "policy": config["policy"]}
    assert approve("register_host", registration)["bootstrap_job_id"] == "42"
    assert home.register_host(host, roots=[str(root)], resources=resources, policy=config["policy"])["bootstrap_job_id"] == "42"
    assert receipts == ["Egin", "bootstrap"]
    assert home.hosts()[0]["reachable"]

    # Native verification also crosses the Home chat entry point on both
    # sides of the Remote activity. The scheduler test remains usable alone.
    native_state = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if native_state:
        binary = Store(Path(native_state)).get("runtime", "egin")
        home.store.put("runtime", "egin", binary)
        monkeypatch.setattr("amazonia.egin_runtime.LOCAL_URL", mock_provider.url)
        approve("remember", {"project": "cedar", "text": "Cedar initial fixture evidence"})
        mock_provider.replies.extend([
            ("amazonia__read_context", {"scope": "focus", "project": "cedar"}),
            "Cedar is the active project",
        ])
        messages = iter(["Focus Cedar", "exit"])
        monkeypatch.setattr("builtins.input", lambda _: next(messages))
        assert chat(home, model="ollama-local:fixture", session="deployment") == 0
        assert "Cedar is the active project" in capsys.readouterr().out

    validator = root / "validate.py"
    validator.write_text(
        "import json, pathlib, sys\n"
        "artifacts = json.loads(pathlib.Path(sys.argv[1]).read_text())['artifacts']\n"
        "count = sum(pathlib.Path(a['path']).read_text() == 'fixture-result' for a in artifacts.values())\n"
        "pathlib.Path(sys.argv[2]).write_text(json.dumps({'metrics': {'match': count},\n"
        "    'artifacts': {k: a['sha256'] for k, a in artifacts.items()}}))\n", encoding="utf-8")
    grant = grant_for(runtime, name="cedar", qc_validator=str(validator),
                      qc_validator_sha256=checksum(validator), qc_resources=resources,
                      qc_criteria=[{"metric": "match", "operator": "min", "threshold": 1}])
    assert approve("authorize_project", {"grant": grant.record()})["status"] == "authorized"
    with pytest.raises(Blocked, match="authorization changed"):
        actions.propose("authorize_project", {"grant": replace(grant, method_scope="Changed threshold and method").record()}, "deployment")
    settings = remote.get("host", "config")
    # Map the installed Remote interpreter to the local test interpreter.
    executable = Path(settings["python"])
    if not wheels:
        executable.parent.mkdir(parents=True)
        executable.symlink_to(sys.executable)
    with pytest.raises(Blocked, match="ceiling"):
        submit_plan(remote, grant, [{**command_plan()[0], "resources": asdict(Resources("cpu", 4, 100, 10))}],
                    settings, scheduler=scheduler)
    answer = submit_plan(remote, grant, command_plan(), settings, scheduler=scheduler)
    campaign = load_contract(remote, answer["campaign"])
    assert submit_plan(remote, grant, command_plan(), settings, scheduler=scheduler)["status"] == "already_recorded"

    send = scheduler.submit
    def lose_submit_reply(**kwargs):
        send(**kwargs)
        raise OSError("Scheduler accepted the job but the reply was lost")

    with monkeypatch.context() as loss:
        loss.setattr(scheduler, "submit", lose_submit_reply)
        with pytest.raises(OSError, match="reply was lost"):
            Runner(remote, campaign, settings, scheduler).tick()
    campaign_runner = Runner(remote, campaign, settings, scheduler)
    count = len(scheduler.jobs)
    campaign_runner.tick()
    assert len(scheduler.jobs) == count
    job = campaign_runner.state["steps"]["inspect"]["attempts"][0]["job_id"]
    scheduler.finish(job, text="fixture-result")
    assert campaign_runner.tick() == "technical_complete"
    acceptance = {"host": host.id, "id": campaign.id, "fingerprint": campaign.fingerprint,
                  "evidence": "Researcher verified synthetic output and validator evidence"}
    with pytest.raises(Blocked, match="QC"):
        approve("accept_campaign", acceptance)
    plan = remote.get("qc_plans", campaign.id)
    qc = approve("submit_scientific_qc", {"host": host.id, "id": campaign.id, "plan": plan})
    record = remote.get("qc_jobs", campaign.id)
    with monkeypatch.context() as login_node:
        login_node.delenv("SLURM_JOB_ID", raising=False)
        login_node.delenv("AMAZONIA_EXECUTION_BACKEND", raising=False)
        with pytest.raises(Blocked, match="scheduled compute allocation"):
            run_qc(remote, settings, campaign.id)
    with monkeypatch.context() as allocation:
        allocation.setenv("SLURM_JOB_ID", qc["job_id"])
        allocation.setenv("SLURM_JOB_NAME", record["name"])
        allocation.chdir(record["work"])
        assert run_qc(remote, settings, campaign.id)["passed"]
    with pytest.raises(Blocked, match="COMPLETED"):
        approve("accept_campaign", acceptance)
    scheduler.finish(qc["job_id"])
    assert approve("accept_campaign", acceptance)["qc_receipt_sha256"]
    tools = {fn.__name__: fn for fn in _turn_functions(remote, grant, settings, scheduler)}
    update = tools["complete_project"]("Synthetic output accepted by the researcher")["outbox"]

    # Simulate a disconnect after local persistence, then replay the import only.
    with monkeypatch.context() as interrupted:
        def index_interrupted(*args, **kwargs):
            raise OSError("Synthetic disk failure before provenance receipt")
        interrupted.setattr("amazonia.project_memory.track_remote_import", index_interrupted)
        with pytest.raises(OSError, match="provenance receipt"):
            home.sync(host.id, allowed_projects={"cedar"})
        assert remote.get("knowledge_outbox", update)
        assert not remote.get("knowledge_ack", update)

    lose_ack = True
    with pytest.raises(Blocked, match="not confirmed"):
        home.sync(host.id, allowed_projects={"cedar"})
    note = home.store.get("memory_receipts", update)
    assert note and remote.get("knowledge_outbox", update)
    lose_ack = False
    assert home.sync(host.id, allowed_projects={"cedar"}) == [note]
    assert home.sync(host.id, allowed_projects={"cedar"}) == []
    assert remote.get("knowledge_ack", update) == note
    assert "Synthetic output accepted" in Home(home_state, vault).vault.retrieve("cedar", "accepted")
    assert "cedar" in session_brief(Home(home_state, vault), "deployment", "Continue Cedar")[0]

    if native_state:
        mock_provider.replies.extend([
            ("amazonia__read_context", {"scope": "notes", "project": "cedar", "query": "accepted"}),
            "Retrieved Cedar's accepted result",
        ])
        messages = iter(["Continue", "exit"])
        monkeypatch.setattr("builtins.input", lambda _: next(messages))
        assert chat(Home(home_state, vault), model="ollama-local:fixture", session="deployment") == 0
        assert "Retrieved Cedar's accepted result" in capsys.readouterr().out
        context = str(mock_provider.requests[-1]["messages"])
        assert "Cedar is the active project" in context
        assert "Synthetic output accepted by the researcher" in context
        assert len(mock_provider.requests) == 4
