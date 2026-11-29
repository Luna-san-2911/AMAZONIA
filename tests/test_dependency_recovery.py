from dataclasses import replace
import pytest
from amazonia.campaign import Runner, approve
from amazonia.dependency_recovery import choose, command_for_rule, normalize_rules
from amazonia.storage import Blocked

RULE = {"missing": ["samtools"], "modules": ["samtools/1.21"],
        "tests": [["samtools", "--version"]]}

def test_missing_command_retries_only_failed_step(runtime, campaign_factory):
    store, scheduler, config, _ = runtime
    base = campaign_factory("missing-tool", max_attempts=2)
    c = replace(base, steps=[replace(base.steps[0], software_recovery=[RULE])])
    approve(store, c, config["roots"])
    runner = Runner(store, c, config, scheduler)
    runner.tick()
    rec = runner.state["steps"]["prepare"]
    first = rec["attempts"][0]
    from pathlib import Path
    (Path(first["work"]) / ".amazonia-job.log").write_text("script.sh: samtools: command not found\n")
    scheduler.finish(first["job_id"], "FAILED", "127:0")
    assert runner.tick() == "running"
    second = rec["attempts"][1]
    assert second["dependency_recovery"] == 0
    assert first["work"] != second["work"]
    assert "_recover_dependency" in (Path(second["work"]) / ".amazonia-job.sh").read_text()
    scheduler.finish(second["job_id"])
    assert runner.tick() == "technical_complete"

def test_unapproved_dependency_is_not_installed(tmp_path):
    log = tmp_path / "job.log"
    log.write_text("ModuleNotFoundError: No module named 'unknown'\n")
    assert choose([RULE], log, []) is None
    log.write_text("samtools: command not found\n")
    assert choose([RULE], log, [{"dependency_recovery": 0}]) is None

def test_module_command_preserves_argv(runtime):
    store, *_ = runtime
    argv = ["samtools", "view", "file name.bam"]
    command, evidence = command_for_rule(store, RULE, argv)
    assert command[:2] == ["bash", "-lc"]
    assert "exec samtools view 'file name.bam'" in command[2]
    assert evidence["modules"] == ["samtools/1.21"]

def test_reject_unsafe_module():
    with pytest.raises(ValueError):
        normalize_rules([{**RULE, "modules": ["samtools/1.21;echo bad"]}])

def test_recipe_runtime_receipt(runtime):
    store, *_ = runtime
    recipe = {"backend": "conda", "packages": ["python=3.10"], "tests": [["python", "--version"]]}
    rule = {"missing": ["pysam"], "recipe": recipe}
    def installer(store, spec):
        return {"status": "validated", "invocation": ["conda", "run", "-p", "/env"],
                "id": "env-test", "resolved_fingerprint": "abc"}
    argv, evidence = command_for_rule(store, rule, ["python", "script.py"], installer=installer)
    assert argv == ["conda", "run", "-p", "/env", "python", "script.py"]
    assert evidence["environment"] == "env-test"
    with pytest.raises(Blocked):
        command_for_rule(store, rule, ["python"], installer=lambda *_: {"status": "failed"})
