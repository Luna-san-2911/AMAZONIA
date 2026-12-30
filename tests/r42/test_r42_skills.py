import pytest

from amazonia.skill_assets import AGENT
from amazonia.skills import available_skills, skill, skill_catalog, skill_reference
from amazonia.storage import Blocked


def test_no_packaged_obsidian_skills():
    expected = [
        "environment-management",
        "genomics",
        "github-development",
        "hpc",
        "literature-review",
        "project-memory",
        "scientific-reporting",
        "scientific-research",
        "software-installation-and-management",
        "software-onboarding",
        "statistics",
        "verification",
        "visualization",
        "workspace-management",
    ]
    skills_root = AGENT / "skills"
    for path in skills_root.rglob("*"):
        if path.is_file():
            assert "obsidian" not in path.name.lower()
            assert "obsidian" not in path.read_text(encoding="utf-8").lower()

    names = available_skills()
    catalog_names = [entry.split(": ", 1)[0] for entry in skill_catalog()]
    assert names == expected
    assert catalog_names == names
    assert "pull requests" in skill("github-development")
    assert len(skill_reference("github-development", "references/engineering.md")) > 100


def test_skill_references_reject_traversal():
    with pytest.raises(Blocked, match="Only a bundled references"):
        skill_reference("project-memory", "../../secret.md")
    with pytest.raises(Blocked, match="Only a bundled references"):
        skill_reference("project-memory", "references/../SKILL.md")
