"""Three separate memory domains, official skills and review-gated Evolution."""
from pathlib import Path

import pytest

from amazonia.entire import capture_settings, read_trail
from amazonia.improvement import Improvement, select_method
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


def test_task_specific_entire_capture_is_disabled_by_default(tmp_path, monkeypatch):
    import amazonia.entire as extension_module
    store = Store(tmp_path / "state")
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    record = {"id": "w-001", "path": str(worktree)}
    assert capture_settings(store, record)["status"] == "disabled_by_default"
    with pytest.raises(Blocked, match="SHA256"):
        capture_settings(store, record, enabled=True)
    contents = "// review-pinned test extension, not real Entire code\n"
    extension = worktree / ".pi/extensions/entire/index.ts"
    extension.parent.mkdir(parents=True)
    extension.write_text(contents)
    monkeypatch.setenv("AMAZONIA_ENTIRE_EXTENSION_SHA256", checksum(extension))
    monkeypatch.setattr(extension_module.shutil, "which",
                        lambda name: "/usr/bin/entire" if name == "entire" else None)
    from amazonia.process import Result
    monkeypatch.setattr(extension_module, "run",
                        lambda *a, **k: Result(0, "Entire enabled\n", ""))
    policy = capture_settings(store, record, enabled=True)
    assert policy["enabled"]
    assert "--extension" in policy["argv"]
    assert "--session-dir" in policy["argv"]
    extension.write_text(contents + "unapproved mutation\n")
    with pytest.raises(Blocked, match="differs"):
        capture_settings(store, record, enabled=True)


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


def test_evolution_prefers_a_direct_fix_over_candidate_search():
    bug = select_method(Improvement(problem="bug", objective="Fix syntax"))
    assert bug["method"] == "pi"
    assert bug["human_review"]
    perf_without_benchmark = select_method(
        Improvement(problem="performance", objective="Reduce memory",
                    measurable=True, budget_approved=True))
    assert perf_without_benchmark["method"] == "pi"
    perf = select_method(Improvement(
        problem="performance", objective="Reduce memory", measurable=True,
        benchmark_verified=True, budget_approved=True))
    assert perf["method"] == "shinka"
    failed = select_method(Improvement(problem="behavior", objective="Investigate",
                                       repeated_failures=True))
    assert failed["method"] == "diagnose"
    assert failed["diagnostic_engine_optional"]
    protected = select_method(Improvement(problem="performance",
                              objective="Change breeding equation",
                              benchmark_verified=True, measurable=True,
                              budget_approved=True, protected_science=True))
    assert protected["method"] == "review"
    assert not protected["production_promotion"]


def test_approval_preview_shows_explicit_transcript_consent():
    rec = {"id": "p-001", "action": "code_task", "fingerprint": "a" * 64,
           "parameters": {"project": "sample", "objective": "Fix issue",
                          "write": True, "capture_entire": True}}
    assert "EXPLICITLY ENABLED" in describe(rec)
    rec["parameters"]["capture_entire"] = False
    assert "OFF (default)" in describe(rec)



def test_entire_status_must_confirm_capture_is_enabled(tmp_path, monkeypatch):
    import amazonia.entire as integration
    from amazonia.process import Result
    store = Store(tmp_path / "state")
    worktree = tmp_path / "worktree"
    worktree.mkdir()
    work = {"id": "w-enabled", "path": str(worktree)}
    extension = worktree / ".pi/extensions/entire/index.ts"
    extension.parent.mkdir(parents=True)
    extension.write_text("// verified test extension\n")
    monkeypatch.setenv("AMAZONIA_ENTIRE_EXTENSION_SHA256", checksum(extension))
    monkeypatch.setattr(integration.shutil, "which",
                        lambda name: "/usr/bin/entire" if name == "entire" else None)
    monkeypatch.setattr(integration, "run",
                        lambda *a, **k: Result(0, "Entire is disabled\n", ""))
    with pytest.raises(Blocked, match="not confirmed enabled"):
        capture_settings(store, work, enabled=True)

    monkeypatch.setattr(integration, "run",
                        lambda *a, **k: Result(0, "No hook installation found\n", ""))
    with pytest.raises(Blocked, match="not confirmed enabled"):
        capture_settings(store, work, enabled=True)
    monkeypatch.setattr(integration, "run",
                        lambda *a, **k: Result(1, "", "invalid hooks"))
    with pytest.raises(Blocked, match="not confirmed enabled"):
        capture_settings(store, work, enabled=True)
