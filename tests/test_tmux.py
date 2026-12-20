"""Real tmux integration and fail-closed backend tests on Linux."""
import os
import shutil
import sys
import time

import pytest

from amazonia.execution import Tmux, backend, identity
from amazonia.models import Campaign, Resources, Step
from amazonia.storage import Blocked, Store, checksum
from amazonia.tmux_jobs import _directory, _id, status as direct_status

pytestmark = pytest.mark.skipif(
    os.name == "nt" or shutil.which("tmux") is None,
    reason="Requires Linux tmux (installed in Ubuntu CI)",
)


def configured(tmp_path):
    store = Store(tmp_path / "state")
    policy = {
        "execution_backend": "tmux", "direct_execution_authorized": True,
        "unlimited_walltime": True, "gpu_devices": [], "max_active_steps": 5,
        "partitions": {"direct": {
            "cpus": 1, "memory_mb": 512, "gpus": 0,
            "minutes": 100000, "accounts": [""], "qos": [""]}}
    }
    scheduler = Tmux(store, policy)
    return store, policy, scheduler, Resources("direct", 1, 128, 1)


def until(scheduler, jid, target, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        state = scheduler.status(jid)
        if state.state in target:
            return state
        time.sleep(0.1)
    raise AssertionError("Timed out awaiting tmux result: " + str(scheduler.status(jid)))


def test_tmux_success_survives_parent_submission(tmp_path):
    store, policy, scheduler, res = configured(tmp_path)
    scheduler.validate(res, scheduler.probe(), policy)
    script = tmp_path / "command.sh"
    script.write_text("#!/bin/bash\nset -e\nsleep 0.25\necho done > success.txt\n")
    name = "aztest-success"
    jid = scheduler.submit(name=name, resources=res, cwd=tmp_path, script=script,
                           log=tmp_path / "output.log", profile=scheduler.probe(),
                           policy=policy)
    assert jid == _id(name)
    result = until(scheduler, jid, {"COMPLETED", "FAILED", "CANCELLED"})
    assert result.success and result.exit_code == "0:0"
    assert (tmp_path / "success.txt").read_text().strip() == "done"
    assert scheduler.find_submission(name, time.time() - 100) == jid
    with pytest.raises(Blocked):
        scheduler.submit(name=name, resources=res, cwd=tmp_path, script=script,
                         log=tmp_path / "retry.log", profile=scheduler.probe(),
                         policy=policy)


def test_tmux_failure_is_not_success(tmp_path):
    store, policy, scheduler, res = configured(tmp_path)
    script = tmp_path / "failed.sh"
    script.write_text("#!/bin/bash\nexit 7\n")
    jid = scheduler.submit(name="aztest-fail", resources=res, cwd=tmp_path,
                           script=script, log=tmp_path / "failed.log",
                           profile=scheduler.probe(), policy=policy)
    result = until(scheduler, jid, {"COMPLETED", "FAILED", "CANCELLED"})
    assert result.state == "FAILED"
    assert not result.success


@pytest.mark.parametrize("threshold", [18, 19], ids=["accept", "reject"])
def test_tmux_scientific_campaign_verifies_inputs_preflight_and_qc(tmp_path, threshold):
    from amazonia.campaign import Runner, approve
    from amazonia.inputs import register_request
    from amazonia.registry import Registry
    from amazonia.remote import dispatch
    from amazonia.scientific_qc import Criterion, QCPlan, plan_qc, register_qc_contract

    store, policy, scheduler, resources = configured(tmp_path)
    project = tmp_path / "project"
    project.mkdir()
    config = {"id": "direct-test", "roots": [str(project)], "policy": policy,
              "python": sys.executable, "revision": "a" * 40}
    store.put("host", "config", config)
    store.put("host", "state_schema", {"version": 1, "installed_revision": config["revision"]})
    store.put("host", "profile", {"scheduler": scheduler.probe()})

    source = project / "numbers.txt"
    source.write_text("2\n3\n5\n8\n", encoding="utf-8")
    registration = register_request(store, key="numbers", path=str(source), resources=resources,
                                    config=config, expected_sha256=checksum(source))
    assert until(scheduler, registration["job_id"], {"COMPLETED", "FAILED"}).success
    assert Registry(store, config["roots"]).artifact("numbers")["sha256"] == checksum(source)

    argv = [sys.executable, "-c", """import json, os
from pathlib import Path
inputs = json.loads(Path(os.environ['AMAZONIA_INPUTS']).read_text())
values = list(map(int, Path(inputs[0]['path']).read_text().splitlines()))
Path('summary.txt').write_text(str(sum(values)))
"""]
    step = Step("total", argv, resources, outputs=["summary.txt"],
                preflight_tests=[[sys.executable, "--version"]], preflight_resources=resources)
    campaign = Campaign("numbers-total", "Check the sum of a synthetic series", "fixture",
                        config["id"], str(project / "campaign"), resources, [step],
                        max_cpu_minutes=4, input_artifacts=["numbers"])
    validator = project / "validator.py"
    validator.write_text("""import hashlib, json, sys
from pathlib import Path
items = json.loads(Path(sys.argv[1]).read_text())['artifacts']
(key, item), = items.items()
content = Path(item['path']).read_bytes()
Path(sys.argv[2]).write_text(json.dumps({'metrics': {'total': int(content)},
    'artifacts': {key: hashlib.sha256(content).hexdigest()}}))
""", encoding="utf-8")
    qc_resources = Resources("direct", 1, resources.memory_mb, 2)
    plan = QCPlan(campaign.id, campaign.fingerprint, str(validator), checksum(validator),
                  qc_resources, [Criterion("total", "equal", threshold)])
    approve(store, campaign, config["roots"])
    register_qc_contract(store, config, plan.record())

    runner = Runner(store, campaign, config)
    assert runner.tick() == "running"
    progress = runner.state["steps"][step.id]
    assert not progress["attempts"]
    assert until(scheduler, progress["preflights"][0]["job_id"], {"COMPLETED", "FAILED"}).success
    assert runner.tick() == "running"
    assert progress["verified_preflight"]["passed"]
    assert until(scheduler, progress["attempts"][0]["job_id"], {"COMPLETED", "FAILED"}).success
    assert runner.tick() == "technical_complete"

    artifact, = runner.state["artifacts"]
    registry = Registry(store, config["roots"])
    with pytest.raises(Blocked, match="not scientifically accepted"):
        registry.artifact(artifact["id"])
    quality = plan_qc(store, config, plan.record())
    assert until(scheduler, quality["job_id"], {"COMPLETED", "FAILED"}).success
    receipt = store.get("qc_receipts", campaign.id)
    assert receipt["metrics"]["total"]["value"] == 18
    assert receipt["artifacts"] == {artifact["id"]: artifact["sha256"]}

    request = {"protocol": 1, "operation": "accept", "payload": {
        "id": campaign.id, "fingerprint": campaign.fingerprint, "evidence": "Reviewed synthetic result"}}
    if threshold == 18:
        assert dispatch(store, request)["artifacts"] == [artifact["id"]]
        assert registry.artifact(artifact["id"])["sha256"] == artifact["sha256"]
    else:
        with pytest.raises(Blocked, match="independent scientific QC must pass"):
            dispatch(store, request)
        assert store.get("acceptances", campaign.id) is None


def test_disappeared_tmux_session_without_receipt_is_unknown(tmp_path):
    store, policy, scheduler, res = configured(tmp_path)
    from amazonia.tmux_jobs import _write
    jid = _id("aztest-unknown")
    directory = _directory(store.root, jid)
    directory.mkdir(parents=True)
    _write(directory / "intent.json", {
        "job_id": jid, "name": "aztest-unknown",
        "started_at": time.time(), "resources": {
            "cpus": 1, "memory_mb": 128, "gpus": 0, "minutes": 1},
        "gpu_devices": [], "cwd": str(tmp_path), "log": str(tmp_path / "lost.log")})
    assert direct_status(store.root, jid)["state"] == "UNKNOWN"
    assert scheduler.find_submission("aztest-unknown", time.time() - 10) == jid
    with pytest.raises(Blocked, match="capacity|reconcile|unconfirmed"):
        scheduler.check_available(res, policy)


def test_host_policy_fails_closed(tmp_path):
    store, policy, scheduler, res = configured(tmp_path)
    with pytest.raises(Blocked):
        backend({"execution_backend": "tmux"})
    with pytest.raises(Blocked):
        Tmux(store, {**policy, "direct_execution_authorized": False})
    with pytest.raises(Blocked):
        scheduler.validate(Resources("other", 1, 128, 1), scheduler.probe(), policy)
    with pytest.raises(Blocked):
        identity(store, {"policy": policy})


def test_hard_scope_verifies_kernel_caps_before_starting_command(tmp_path):
    import subprocess

    from amazonia.tmux_jobs import SCOPE_CHECK, scope_command

    scope = tmp_path / "demo.scope"
    scope.mkdir()
    membership = tmp_path / "cgroup"
    membership.write_text("0::/demo.scope\n")
    (scope / "memory.max").write_text("134217728")
    (scope / "memory.swap.max").write_text("0")
    cpu = scope / "cpu.max"
    cpu.write_text("100000 100000")
    command = scope_command(sys.executable, 1, 128, [sys.executable, "-c", "print('executed')"])
    assert "--property=CPUQuota=100%" in command and "--property=MemoryMax=134217728" in command
    script = SCOPE_CHECK.replace("'/proc/self/cgroup'", repr(str(membership))).replace(
        "'/sys/fs/cgroup'", repr(str(tmp_path)))
    entry = [sys.executable, "-c", script, *command[command.index(SCOPE_CHECK) + 1:]]
    assert subprocess.run(entry, capture_output=True, text=True, check=True).stdout.strip() == "executed"
    cpu.write_text("max 100000")
    failure = subprocess.run(entry, capture_output=True, text=True, check=False)
    assert failure.returncode and not failure.stdout
    assert "Cannot verify CPU" in failure.stderr


def test_tmux_bootstrap_launcher_staging_and_accounting(tmp_path):
    """Exercise the pre-wheel stdlib launcher and Home accounting end to end."""
    import json
    import subprocess
    import sys
    from amazonia.remote_transport import Host, Remote
    from amazonia.process import Result

    root = tmp_path / "remote"
    root.mkdir()
    host = Host("direct-test", "direct-test", str(root), "a" * 40,
                execution_backend="tmux")
    remote = Remote(host)

    def local_ssh(argv, data=None, *, timeout=60):
        run = subprocess.run(argv, input=data, text=True, capture_output=True,
                             timeout=timeout, check=False)
        return Result(run.returncode, run.stdout, run.stderr)

    remote._ssh = local_ssh
    helper = remote._stage_tmux_launcher()
    assert (root / ".bootstrap-tmux" / "tmux_jobs.py").is_file()
    assert remote._stage_tmux_launcher() == helper

    script = "#!/bin/bash\nset -e\nprintf ready > installed.txt\n"
    args = [sys.executable, helper, "bootstrap", str(root),
            "azboot-test", json.dumps({
                "cpus": 1, "memory_mb": 128, "gpus": 0, "minutes": 1,
                "partition": "direct", "account": "", "qos": ""}), str(root)]
    submission = local_ssh(args, data=script)
    assert submission.code == 0, submission.stderr
    jid = submission.stdout.strip()
    assert jid.isdigit()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        outcome = remote.bootstrap_status(jid)
        if outcome["state"] in {"COMPLETED", "FAILED", "CANCELLED"}:
            break
        time.sleep(0.1)
    assert outcome["state"] == "COMPLETED", outcome
    assert outcome["success"] is True
    assert (root / "installed.txt").read_text() == "ready"
