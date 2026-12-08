"""Real tmux integration and fail-closed backend tests on Linux."""
import os
import shutil
import time

import pytest

from amazonia.execution import Tmux, backend, identity
from amazonia.models import Resources
from amazonia.storage import Blocked, Store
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
