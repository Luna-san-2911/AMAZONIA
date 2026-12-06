"""Offline checks for progressive Obsidian memory and portable evidence."""
import pytest

from amazonia.home import Home
from amazonia.project_memory import observe
from amazonia.storage import Blocked, digest
from amazonia.actions import Actions
from amazonia.core_tools import create_tools


def test_project_search_is_scoped_and_focused(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    a = home.remember("blueberry", "Prefer streaming VCF parsing for large input files.")
    home.remember("coffee", "Private coffee assay decision; do not share automatically.")
    assert "streaming VCF" in home.vault.retrieve("blueberry", "streaming")
    assert "coffee assay" not in home.vault.retrieve("blueberry", "streaming")
    assert home.vault.retrieve("blueberry", "utterlyabsentkeyword") == ""
    assert "Prefer streaming VCF" in home.vault.retrieve("blueberry", "path:" + a["note"])
    with pytest.raises(Blocked, match="outside"):
        home.vault.retrieve("blueberry", "path:Projects/coffee/Observations/note.md")
    assert home.vault.retrieve("blueberry") == ""  # no random vault dump
    assert home.vault.recall_shared("private coffee") == ""


def test_reusable_verified_recovery_is_consolidated_and_not_a_science_claim(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    for i in range(2):
        observe(home.vault, "blueberry", "proposal:fail-" + str(i),
                "code", "code:vcf_filter", "failed")
    observe(home.vault, "blueberry", "proposal:recovered",
            "code", "code:vcf_filter", "verified",
            independently_verified=True, evidence="preflight:vcf_filter")
    shared = home.vault.root / "Knowledge" / "Technical Recoveries.md"
    original = shared.read_bytes()
    assert "vcf_filter" in original.decode()
    assert "scientific validity" in original.decode()
    assert "preflight:vcf_filter" in home.vault.recall_shared("vcf_filter")
    observe(home.vault, "blueberry", "proposal:recovered",
            "code", "code:vcf_filter", "verified",
            independently_verified=True, evidence="preflight:vcf_filter")
    assert shared.read_bytes() == original
    assert home.vault.recall_shared("madeupbiology") == ""
    with pytest.raises(Blocked):
        home.vault.recall_shared("path:Projects/blueberry/_AMAZONIA/Status.md")


def test_shared_knowledge_is_retrieved_from_existing_context_tool(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    for i in range(2):
        observe(home.vault, "blueberry", "proposal:bad-" + str(i),
                "test", "worktree:matrix", "failed")
    observe(home.vault, "blueberry", "proposal:good", "test",
            "worktree:matrix", "verified", independently_verified=True,
            evidence="test:matrix")
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "research")}
    assert len(tools) == 8  # no new model-visible capability
    assert "worktree:matrix" in tools["read_context"]("notes", query="matrix")
    assert "worktree:matrix" in tools["read_context"](
        "notes", project="blueberry", query="matrix")
    assert "worktree:matrix" not in tools["read_context"](
        "notes", project="coffee", query="matrix")


def test_human_edits_to_generated_shared_index_are_not_overwritten(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    for i in range(2):
        observe(home.vault, "coffee", "proposal:fail-" + str(i),
                "code", "code:plot", "failed")
    observe(home.vault, "coffee", "proposal:success",
            "code", "code:plot", "verified",
            independently_verified=True, evidence="preflight:plot")
    path = home.vault.root / "Knowledge" / "Technical Recoveries.md"
    path.write_text("Manual editing", encoding="utf-8")
    result = observe(home.vault, "coffee", "proposal:next",
                     "code", "code:plot", "completed")
    assert result["recorded"]
    assert path.read_text() == "Manual editing"
    warning = home.store.get("project_memory_warnings",
                             "knowledge-" + digest("coffee")[:32])
    assert warning["status"] == "shared_index_needs_reconciliation"
