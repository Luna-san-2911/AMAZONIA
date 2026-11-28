import time
from pathlib import Path
import pytest
from amazonia.models import Resources
from amazonia.slurm import Slurm, JobStatus, parse_nodes, wall_minutes, gpu_count, write_script
from amazonia.process import Result
from amazonia.storage import Blocked


def test_parsing_hardware():
    lines = "cpu|32|128000|1-00:00:00|(null)|idle|node001\n" \
            "gpu*|64|256000|04:00:00|gpu:a100:4(S:0-3)|mixed|node002"
    nodes = parse_nodes(lines)
    assert len(nodes) == 2
    assert nodes[1]["partition"] == "gpu"
    assert nodes[1]["gpus"] == 4
    assert nodes[0]["minutes"] == 1440
    assert wall_minutes("UNLIMITED") is not None
    assert wall_minutes("N/A") is None
    assert gpu_count("gpu:a100:4(S:0-3)") == 4


def test_slurm_validates_and_submits(tmp_path):
    calls = []
    def fake(argv, **kwargs):
        calls.append(argv)
        return Result(0, "1234;cluster\n", "")
    scheduler = Slurm(runner=fake)
    resources = Resources("cpu", 2, 1000, 30)
    profile = {"observed_at": time.time(), "nodes": [{
        "partition": "cpu", "cpus": 16, "memory_mb": 128000,
        "minutes": 120, "gpus": 0}]}
    policy = {"partitions": {"cpu": {
        "cpus": 16, "memory_mb": 128000, "minutes": 120, "gpus": 0,
        "accounts": [""], "qos": [""]}}}
    scheduler.validate(resources, profile, policy)
    jid = scheduler.submit(name="az-test", resources=resources,
                           cwd=tmp_path, script=tmp_path / "job.sh",
                           log=tmp_path / "job.log", profile=profile, policy=policy)
    assert jid == "1234"
    assert calls[-1][0] == "sbatch"
    assert "--mem=1000M" in calls[-1]
    with pytest.raises(Blocked):
        scheduler.validate(Resources("cpu", 99, 1000, 30), profile, policy)
    profile["observed_at"] -= 90000
    with pytest.raises(Blocked):
        scheduler.validate(resources, profile, policy)


def test_script_quotes_input(tmp_path):
    script = tmp_path / "job.sh"
    write_script(script, ["echo", "with space", "$(touch /tmp/should-not-run)"],
                 exports={"LABEL": "hello world"})
    data = script.read_text()
    assert "'$(touch /tmp/should-not-run)'" in data
    assert "exec echo" in data
    with pytest.raises(ValueError):
        write_script(script, ["echo"], exports={"BAD;KEY": "x"})


def test_scheduler_status_conservatively_uses_accounting():
    def runner(argv, **kw):
        if argv[0] == "squeue":
            return Result(1, "", "slurm_load_jobs error")
        return Result(0, "100|COMPLETED|0:0", "")
    s = Slurm(runner)
    assert s.status("100").state == "UNKNOWN"

    def missing(argv, **kw):
        if argv[0] == "squeue":
            return Result(1, "", "Invalid job id specified")
        return Result(0, "100|COMPLETED|0:0", "")
    s = Slurm(missing)
    assert s.status("100").success
    with pytest.raises(Blocked):
        s.status("123;rm -rf .")


def test_fails_closed_when_no_gpu_policy(tmp_path):
    resources = Resources("cpu", 1, 100, 5, gpus=1)
    policy = {"partitions": {"cpu": {"cpus": 4, "memory_mb": 2000,
              "minutes": 10, "gpus": 1, "accounts": [""], "qos": [""]}}}
    profile = {"observed_at": time.time(), "nodes": [{
        "partition": "cpu", "cpus": 4, "memory_mb": 2000,
        "minutes": 10, "gpus": 1}]}
    s = Slurm(lambda argv, **kw: Result(0, "1", ""))
    with pytest.raises(Blocked):
        s.submit(name="test", resources=resources, cwd=tmp_path,
                 script=tmp_path / "job.sh", log=tmp_path / "job.log",
                 profile=profile, policy=policy)
