"""Core and the optional independent reviewer use a scoped Egin capability set."""
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home


def test_core_uses_scoped_capabilities_and_human_approval(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    actions = Actions(home)
    tools = create_tools(home, actions, "core")
    caps = Capabilities(tools)
    names = {f.__name__ for f in tools}
    assert "review_science" in names
    assert names.isdisjoint({"bash", "execute", "approve", "write_code", "reject"})
    assert len(caps.specs) == len(names) == 8
    proposal = next(f for f in tools if f.__name__ == "propose")
    from amazonia.user_turn import record_user_turn
    record_user_turn(home.store, "core", "remember that scope matters")  # records a user request, which the remember gate requires
    result = proposal("remember", {"project": "blueberry", "text": "Scope matters"})
    assert result["status"] == "pending"
    assert actions.pending("core")
    assert home.store.get("project_memory", "blueberry") is None


def test_packaged_skill_metadata_and_progressive_reads(tmp_path):
    from amazonia.skills import AGENT, available_skills, skill
    home = Home(tmp_path / "state", tmp_path / "vault")
    library = next(f for f in create_tools(home, Actions(home), "test") if f.__name__ == "skill_library")
    entries = dict(line.split(": ", 1) for line in library("list"))
    assert set(entries) == set(available_skills())
    for name, description in entries.items():
        front, body = skill(name).removeprefix("---\n").split("\n---\n", 1)
        assert f"name: {name}" in front.splitlines()
        assert f"description: {description}" in front.splitlines()
        assert body.strip() and body.strip() not in description
        assert "unlocks:" not in front
    assert library("read", "hpc") == skill("hpc")
    assert library("read", "software") == skill("software")
    assert library("reference", "github-development", "references/coding.md")
    assert AGENT.joinpath("evals", "approval.toml").is_file()
    assert not AGENT.joinpath("subagents").is_dir()


def test_packaged_eval_cases_are_local_answer_checks():
    import tomllib
    from amazonia.skills import AGENT

    cases = [tomllib.loads(path.read_text(encoding="utf-8"))
             for path in AGENT.joinpath("evals").iterdir() if path.name.endswith(".toml")]
    assert len(cases) >= 9
    assert len({case["prompt"] for case in cases}) == len(cases)
    for case in cases:
        assert {"prompt", "expect"} <= case.keys() <= {"prompt", "expect", "reject"}
        expected = case["expect"]
        required = [expected] if isinstance(expected, str) else expected
        assert isinstance(required, list) and required
        assert all(isinstance(item, str) and item.strip() for item in required)
        rejected = case.get("reject", [])
        assert isinstance(rejected, list)
        assert all(isinstance(item, str) and item.strip() for item in rejected)
