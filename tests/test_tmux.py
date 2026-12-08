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
