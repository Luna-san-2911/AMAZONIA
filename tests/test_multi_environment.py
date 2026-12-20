from dataclasses import replace
from pathlib import Path

import pytest

from amazonia.environment_planning import plan_toolsets
from amazonia.models import Step
from amazonia.process import Result
from amazonia.software import normalize, recipe_id, validated_invocation
from amazonia.storage import Blocked, write_json


def tool(name, requires, package=None):
    return {
        "name": name,
        "python_requires": requires,
        "packages": [package or f"{name}=1.0"],
        "tests": [[name, "--version"]],
    }


def test_incompatible_python_versions_create_separate_environments():
    plan = plan_toolsets([tool("oldtool", ">=3.9,<3.11"),
                          tool("newtool", ">=3.12,<3.14")])
    assert plan["environment_count"] == 2
    assert {x["python"] for x in plan["environments"]} == {"3.10", "3.12"}
    assert all(not x["status"] == "validated" for x in plan["environments"])


def test_compatible_tools_share_one_candidate_environment():
    plan = plan_toolsets([tool("samtools", "none"),
                          tool("analysis", ">=3.11,<3.13")])
    assert plan["environment_count"] == 1
    assert plan["environments"][0]["tools"] == ["analysis", "samtools"]
    assert plan["environments"][0]["python"] == "3.11"


def test_pinned_package_clash_forces_isolation():
    plan = plan_toolsets([tool("a", ">=3.10", "numpy=1.26"),
                          tool("b", ">=3.10", "numpy=2.0")])
    assert plan["environment_count"] == 2


def test_invalid_or_unavailable_python_constraints_fail_closed():
    with pytest.raises(Blocked):
        plan_toolsets([tool("legacy", "<3.9")])
    with pytest.raises(ValueError):
        plan_toolsets([tool("unknown", "latest")])
    with pytest.raises(ValueError):
        plan_toolsets([tool("a", "none"), tool("a", "none")])


def test_reuse_same_recipe_id_for_same_tool_group():
    tools = [tool("a", ">=3.10,<3.12"), tool("b", "none")]
    first = plan_toolsets(tools)
    second = plan_toolsets(list(reversed(tools)))
    assert first["environments"] == second["environments"]


def test_step_environment_keeps_legacy_contract_unchanged(runtime, campaign_factory):
    store, scheduler, config, root = runtime
    old = campaign_factory("compat")
    assert "software_environment" not in old.record()["steps"][0]
    key = "env-" + "a" * 40
    modified = replace(old, steps=[replace(old.steps[0], software_environment=key)])
    assert modified.record()["steps"][0]["software_environment"] == key
    assert modified.fingerprint != old.fingerprint
    with pytest.raises(ValueError):
        replace(old.steps[0], software_environment="env-invalid")


def test_step_wraps_only_its_own_registered_runtime(runtime, campaign_factory, monkeypatch):
    store, scheduler, config, root = runtime
    original = campaign_factory("per-step")
    key = "env-" + "b" * 40
    step = replace(original.steps[0], software_environment=key)
    campaign = replace(original, steps=[step])
    from amazonia.campaign import Runner, approve
    approve(store, campaign, config["roots"])
    monkeypatch.setattr("amazonia.software.validated_invocation",
                        lambda recorded, selected: ["/some/isolated/conda", "run", "-p", "/tools"] if selected == key else [])
    runner = Runner(store, campaign, config, scheduler)
    runner.tick()
    script = Path(runner.state["steps"]["prepare"]["attempts"][0]["work"]) / ".amazonia-job.sh"
    assert "/some/isolated/conda run -p /tools python3 -c" in script.read_text()


def test_environment_revalidation_detects_missing_or_modified_manifest(tmp_path):
    from amazonia.storage import Store
    store = Store(tmp_path / "state")
    spec = normalize({"backend": "conda", "packages": ["python=3.10"],
                      "tests": [["python", "--version"]]})
    key = recipe_id(spec)
    root = store.root / "software" / key
    prefix = root / "prefix"
    prefix.mkdir(parents=True)
    lock = "@EXPLICIT\nhttps://example.invalid/python.tar.bz2\n"
    (root / "packages.lock").write_bytes(lock.encode("utf-8"))
    manager = tmp_path / "conda"
    manager.write_text("#!/bin/sh\n")
    from amazonia.storage import digest
    store.put("software_environments", key, {"id": key, "status": "validated",
        "directory": str(root), "recipe": spec,
        "invocation": [str(manager), "run", "--prefix", str(prefix)],
        "resolved_fingerprint": digest(lock)})
    def fake_run(argv, **kwargs):
        return Result(0, lock, "")
    assert validated_invocation(store, key, runner=fake_run)[0] == str(manager)
    (root / "packages.lock").write_text("tampered")
    with pytest.raises(Blocked):
        validated_invocation(store, key, runner=fake_run)


def test_scientific_software_can_plan_python_315_without_changing_home():
    plan = plan_toolsets([tool("futuretool", "==3.15")])
    assert plan["environment_count"] == 1
    assert plan["environments"][0]["python"] == "3.15"
    assert plan["environments"][0]["status"] == "candidate_requires_target_host_solve"


def test_pep440_python_constraints_use_standard_parser():
    from amazonia.environment_planning import _version, _accepts
    assert _accepts("~=3.12.0", "3.12")
    assert not _accepts("~=3.12.0", "3.13")
    assert _version("3.12").release == (3, 12)
    for invalid in ("latest", ">=3.12,broken", ""):
        with pytest.raises(ValueError):
            _accepts(invalid, "3.12")
    with pytest.raises(ValueError):
        _version("3.12rc1")
