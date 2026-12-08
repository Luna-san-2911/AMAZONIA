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
    assert "streaming VCF" in home.vault.retrieve("blueberry")
    assert "coffee assay" not in home.vault.retrieve("blueberry")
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


def test_duplicate_remote_observations_keep_receipts_but_not_duplicate_contents(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    first = {"id": "remote-one", "project": "blueberry",
             "source": "HPC", "text": "Repeated identical task observation"}
    second = {**first, "id": "remote-two"}
    a = home.vault.import_update(first)
    b = home.vault.import_update(second)
    assert a["id"] != b["id"]
    assert "Repeated identical" in (home.vault.root / a["note"]).read_text()
    duplicate = (home.vault.root / b["note"]).read_text()
    assert "Duplicate of:" in duplicate
    assert "Repeated identical task observation" not in duplicate
    assert home.vault.import_update(second) == b
    # The content index never crosses project boundaries.
    third = home.vault.import_update({**second, "id": "remote-three",
                                     "project": "coffee"})
    assert "Repeated identical" in (home.vault.root / third["note"]).read_text()
    # Identical words from a different authority must not become a duplicate
    # of an unverified HPC observation.
    researcher = home.vault.import_update({**first, "id": "researcher-confirmed",
                                         "source": "researcher"})
    assert "Repeated identical" in (home.vault.root / researcher["note"]).read_text()
    assert home.vault.retrieve("blueberry", "identical").count("Repeated identical") == 2
    with pytest.raises(Blocked):
        home.vault.import_update({**first, "text": "conflicting content"})


def test_note_sources_are_portable_posix_paths(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    note = home.remember("blueberry", "A verified local decision from the researcher.")
    assert "\\" not in note["note"]
    result = home.vault.retrieve("blueberry", "path:" + note["note"])
    assert "verified local decision" in result
    assert "Source: Projects/blueberry/" in result


def test_edited_source_blocks_duplicate_ack_and_preserves_evidence(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    payload = {"project": "coffee", "source": "remote", "id": "one", "text": "Observation A"}
    original = home.vault.import_update(payload)
    path = home.vault.root / original["note"]
    path.write_text("Researcher's edited note")
    with pytest.raises(Blocked, match="reconciliation"):
        home.vault.import_update({**payload, "id": "two"})
    assert path.read_text() == "Researcher's edited note"
    assert home.store.get("memory_receipts", "two") is None


def test_links_between_projects_are_rejected_on_read_and_import(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.remember("blueberry", "Project private observation")
    root = home.vault.root / "Projects"
    (root / "coffee").symlink_to(root / "blueberry", target_is_directory=True)
    with pytest.raises(Blocked, match="symlink"):
        home.vault.retrieve("coffee")
    with pytest.raises(Blocked, match="symlink"):
        home.vault.import_update({"project": "coffee", "source": "HPC",
                                  "id": "one", "text": "Should remain separate"})
    assert home.store.get("memory_receipts", "one") is None


def test_project_search_retains_conflicting_evidence_and_excludes_superseded_notes(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    root = home.vault.root / "Projects" / "cedar"
    root.mkdir(parents=True)
    (root / "first.md").write_text("Observation: calibration supports the reading.")
    (root / "second.md").write_text("Observation: calibration contradicts the reading.")
    archived = root / "older.md"
    archived.write_text("Status: superseded\nObsolete calibration recommendation")
    results = home.vault.retrieve("cedar", "calibration")
    assert "supports the reading" in results
    assert "contradicts the reading" in results
    assert "Obsolete" not in results
    assert "Obsolete" in home.vault.retrieve("cedar", "path:Projects/cedar/older.md")


def test_catalog_allows_semantic_source_selection_without_keyword_ranking(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    a = home.remember("blueberry", "Use chunked parsing for oversized datasets.")
    home.remember("coffee", "Private coffee decision.")
    result = home.vault.retrieve("blueberry", "catalog")
    assert a["note"] in result and "chunked parsing" in result
    assert "Private coffee" not in result
    assert home.vault.retrieve("blueberry", "memory-efficient processing") == ""
    assert "chunked parsing" in home.vault.retrieve("blueberry", "path:" + a["note"])
    assert "Private coffee" not in home.vault.recall_shared("catalog")


def test_catalog_continuation_is_scoped_and_advances(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    root = home.vault.root / "Projects" / "blueberry"
    root.mkdir(parents=True)
    for i in range(4):
        (root / f"note-{i}.md").write_text("Observation " + str(i) + " " + "x" * 600)
    first = home.vault.retrieve("blueberry", "catalog", limit=850)
    assert "note-0.md" in first and "note-1.md" not in first
    assert "Next page: query=catalog:1" in first
    second = home.vault.retrieve("blueberry", "catalog:1", limit=850)
    assert "note-1.md" in second and "note-0.md" not in second
    assert "Next page: query=catalog:2" in second
