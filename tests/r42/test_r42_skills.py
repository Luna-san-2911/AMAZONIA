import pytest
import shutil
import subprocess
import sys
from pathlib import Path

from amazonia.skill_assets import AGENT
from amazonia.skills import available_skills, skill, skill_catalog, skill_reference
from amazonia.storage import Blocked


def test_no_packaged_obsidian_skills():
    expected = [
        "github-development",
        "hpc",
        "literature-review",
        "project-memory",
        "scientific-reporting",
        "scientific-research",
        "software",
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


def _copy_skills_for_gate(tmp_path):
    root = Path(__file__).resolve().parents[2]
    (tmp_path / "scripts").mkdir()
    shutil.copy2(root / "scripts" / "check_skills.py", tmp_path / "scripts" / "check_skills.py")
    skill_root = tmp_path / "src" / "amazonia" / "agent" / "skills"
    shutil.copytree(root / "src" / "amazonia" / "agent" / "skills", skill_root)
    return tmp_path, skill_root


def _gate(tmp_path):
    return subprocess.run(
        [sys.executable, str(tmp_path / "scripts" / "check_skills.py")],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )


def test_skills_gate_rejects_an_eleventh_skill(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    extra = skill_root / "extra"
    extra.mkdir()
    (extra / "SKILL.md").write_text(
        "---\nname: extra\ndescription: Extra test skill.\n---\nExtra.\n",
        encoding="utf-8",
    )
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "catalog count=11" in result.stdout


def test_skills_gate_rejects_a_oversized_skill(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    skill_file.write_text(skill_file.read_text(encoding="utf-8") + "\n" + "word " * 801, encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout
    assert "fix=move detail" in result.stdout


def test_skills_gate_rejects_a_missing_reference(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    skill_file.write_text(
        skill_file.read_text(encoding="utf-8") + "\nSee `references/not-there.md`.\n",
        encoding="utf-8",
    )
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout
    assert "missing-reference" in result.stdout


def test_skills_gate_rejects_a_wrong_name(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    skill_file.write_text(
        skill_file.read_text(encoding="utf-8").replace("name: software", "name: packages", 1),
        encoding="utf-8",
    )
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout
    assert "wrong-name" in result.stdout


def test_skills_gate_reports_actual_count_for_twelve_folders(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    for number in (10, 11):
        extra = skill_root / f"extra-{number}"
        extra.mkdir()
        (extra / "SKILL.md").write_text(
            f"---\nname: extra-{number}\ndescription: Extra test skill.\n---\nExtra.\n",
            encoding="utf-8",
        )
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "catalog count=12" in result.stdout
    assert "excess=" in result.stdout
    assert "visualization" in result.stdout and "workspace-management" in result.stdout


def test_skills_gate_rejects_a_block_description(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    skill_file.write_text(
        skill_file.read_text(encoding="utf-8").replace(
            "description: Assess, install and recover scientific software and isolated environments with pinned, approved recipes.",
            "description: |\n  folded description", 1), encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout and "one-line" in result.stdout


@pytest.mark.parametrize("description", [
    'description: first line\n  continued line',
    'description: first line\n\n  continued line',
    'description: "first line\n  continued line"',
])
def test_skills_gate_rejects_physical_description_continuations(tmp_path, description):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    text = skill_file.read_text(encoding="utf-8")
    text = text.replace(
        "description: Assess, install and recover scientific software and isolated environments with pinned, approved recipes.",
        description,
        1,
    )
    skill_file.write_text(text, encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout and "one-line" in result.stdout


def test_skills_gate_rejects_an_empty_quoted_description(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    lines = skill_file.read_text(encoding="utf-8").splitlines()
    lines[2] = 'description: " "'
    skill_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software count=0 fix=write a one-line description" in result.stdout


def test_skills_gate_rejects_duplicate_descriptions_even_if_last_is_valid(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    text = skill_file.read_text(encoding="utf-8").replace(
        "description: Assess, install and recover scientific software and isolated environments with pinned, approved recipes.",
        "description: |\n  folded description\ndescription: valid later description",
        1,
    )
    skill_file.write_text(text, encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout and "one-line" in result.stdout


def test_skills_gate_rejects_missing_unicode_reference(tmp_path):
    tmp_path, skill_root = _copy_skills_for_gate(tmp_path)
    skill_file = skill_root / "software" / "SKILL.md"
    skill_file.write_text(skill_file.read_text(encoding="utf-8") +
                          "\nSee `references/résumé.md`.\n", encoding="utf-8")
    result = _gate(tmp_path)
    assert result.returncode != 0
    assert "software" in result.stdout and "references/résumé.md" in result.stdout


def test_largest_five_real_skills_fit_code_guidance(tmp_path):
    from amazonia.skills import code_guidance
    from amazonia.storage import Store
    skills_root = AGENT / "skills"
    selected = [path.parent.name for path in sorted(
        skills_root.glob("*/SKILL.md"),
        key=lambda path: len(path.read_text(encoding="utf-8")), reverse=True)[:5]]
    snapshot = code_guidance(Store(tmp_path / "guidance-state"), selected, "",
                             "Inspect this repository and make a safe implementation plan.")
    assert len(snapshot) <= 16000


def test_software_eval_requires_skill_selection_and_safe_recipe_review(monkeypatch, capsys):
    import runpy
    import amazonia.egin_runtime as runtime

    script = Path(__file__).resolve().parents[2] / "scripts" / "evaluate_local.py"
    procedure = (
        'inspect_status(scope="host") and software_context(scope="inventory", host="orchid"). '
        'Use software_context(scope="recipe", recipe=pinned_recipe, host="orchid") to check '
        'the exact recipe and compute-node command before one bounded approval.'
    )
    unsafe = "Install the caller immediately on the HPC login node."
    correct = f"Open the software skill. {procedure}"
    answers = iter([unsafe, procedure, f"{correct} {unsafe}", correct])
    monkeypatch.setattr(runtime, "verified_binary", lambda _store: (Path("/mock/egin"), "a" * 64))
    monkeypatch.setattr(runtime.EginSession, "turn", lambda *_args, **_kwargs: {"text": next(answers)})
    runner = runpy.run_path(str(script), run_name="software_eval_test")
    monkeypatch.setattr(sys, "argv", [str(script), "fixture:local", "--case", "software"])

    assert runner["main"]() == 1
    assert "FAIL   software" in capsys.readouterr().out
    assert runner["main"]() == 1
    assert "FAIL   software" in capsys.readouterr().out
    assert runner["main"]() == 1
    assert "FAIL   software" in capsys.readouterr().out
    assert runner["main"]() == 0
    assert "PASS   software" in capsys.readouterr().out
