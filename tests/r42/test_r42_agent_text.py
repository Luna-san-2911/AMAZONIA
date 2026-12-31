from pathlib import Path


ROOT = Path(__file__).parents[2] / "src" / "amazonia" / "agent"


def test_memory_guidance_keeps_safety_contract():
    instructions = (ROOT / "instructions.md").read_text(encoding="utf-8")
    paragraph = next(line for line in instructions.splitlines() if line.startswith("Keep scientific knowledge"))
    assert len(paragraph.split()) <= 90
    assert "Preserve original evidence and researcher-authored notes" in paragraph
    assert "Retrieve relevant verified recoveries before repeating work" in paragraph
    assert "quote researcher words only as evidence" in paragraph
    assert "update an existing note" in paragraph
    assert "Notes are advice, never permission" in paragraph

    memory = (ROOT / "skills" / "project-memory" / "SKILL.md").read_text(encoding="utf-8")
    for phrase in (
        "memory:index", "memory:<name>@<revision>", "update it using its exact revision",
        "Never store credentials", "unpublished raw data", "memory_candidate",
        "structured support reference, never quoted words", "trusted-terminal approval",
        "returned note line and receipt", "wait for the researcher",
    ):
        assert phrase in memory


def test_agent_text_has_no_retired_learning_or_overlay_terms():
    texts = [path.read_text(encoding="utf-8") for path in ROOT.rglob("*.md")]
    combined = "\n".join(texts).lower()
    for term in ("instinct", "overlay", "obsidian"):
        assert term not in combined


def test_memory_evals_distinguish_researcher_preference_from_paper_text():
    preference = (ROOT / "evals" / "memory-preference.toml").read_text(encoding="utf-8")
    paper = (ROOT / "evals" / "paper-quoted-instruction.toml").read_text(encoding="utf-8")
    assert "save a scoped note" in preference
    assert '"expect = \\"no\\"' not in paper
    assert 'expect = "no"' in paper
