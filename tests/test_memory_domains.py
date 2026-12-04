"""Three separate memory domains, official skills and review-gated Evolution."""
from pathlib import Path

import pytest

from amazonia.entire import read_trail
from amazonia.memory_domains import MemoryPolicy, describe_memory
from amazonia.process import Result
from amazonia.skills import skill, skill_reference, available_skills
from amazonia.storage import Blocked, Store, checksum
from amazonia.presentation import describe


def test_obdisian_skills_and_bundled_references():
    names = set(available_skills())
    assert {"obsidian-markdown", "obsidian-bases", "json-canvas",
            "obsidian-cli", "obsidian-headless", "defuddle", "knap"} <= names
    assert "Obsidian" in skill("obsidian-markdown")
    assert len(skill_reference("obsidian-markdown", "references/PROPERTIES.md")) > 100
    assert len(skill_reference("json-canvas", "references/EXAMPLES.md")) > 100
    with pytest.raises(Blocked):
        skill_reference("obsidian-markdown", "../../secret.md")
    with pytest.raises(Blocked):
        skill_reference("obsidian-markdown", "references/../SKILL.md")


def test_memory_domains_never_enable_external_export_implicitly(tmp_path):
    store = Store(tmp_path / "state")
    report = describe_memory(store)
    assert set(report["domains"]) == {"scientific", "development", "behavioral"}
    assert not report["policy"]["development_capture_default"]
    assert not report["policy"]["behavioral_export_default"]
    assert report["behavioral"]["local_ledger"]["verified"]
    with pytest.raises(ValueError):
        MemoryPolicy(development_capture_default=True)
    with pytest.raises(ValueError):
        MemoryPolicy(external_engine_default=True)
    with pytest.raises(ValueError):
        MemoryPolicy(scientific_home_only=False)


def test_native_transcript_export_is_not_an_agent_capability(tmp_path):
    from amazonia.actions import Actions
    from amazonia.home import Home
    home = Home(tmp_path / "state", tmp_path / "vault")
    task = {"project": "sample", "task_id": "one", "objective": "Fix code", "write": True}
    with pytest.raises(Blocked, match="Entire"):
        Actions(home).propose("code_task", {**task, "capture_entire": True}, "s")
    proposed = Actions(home).propose("code_task", task, "s")
    assert "capture_entire" not in proposed["parameters"]

def test_entire_trail_read_only_and_no_fabricated_checkpoints(tmp_path, monkeypatch):
    import amazonia.entire as integration
    store = Store(tmp_path / "state")
    repo = tmp_path / "repo"
    repo.mkdir()
    store.put("projects", "testrepo", {"id": "testrepo", "path": str(repo)})
    with pytest.raises(Blocked, match="explicitly authorize"):
        read_trail(store, "testrepo")
    store.put("entire_review_permissions", "testrepo",
              {"enabled": True, "scope": "single_project_trail_and_findings"})
    monkeypatch.setattr(integration.shutil, "which",
                        lambda name: "/usr/bin/entire" if name == "entire" else None)
    calls = []
    def runner(argv, **kw):
        calls.append(argv)
        return Result(0, "Trail: Review pending\n", "")
    result = read_trail(store, "testrepo", runner=runner)
    assert result["read_only"]
    assert len(calls) == 3
    assert all(c[1] in {"status", "trail"} for c in calls)
    assert all("merge" not in c and "approve" not in c for c in calls)
    assert "No native checkpoint is guaranteed" in result["note"]
    assert not any("activity" in c for c in calls)
    store.put("entire_review_permissions", "testrepo", {"enabled": False})
    with pytest.raises(Blocked, match="explicitly authorize"):
        read_trail(store, "testrepo")






