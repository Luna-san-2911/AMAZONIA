"""Auditable, project-scoped literature retrieval without false novelty claims."""
from amazonia.storage import Store
from amazonia.research import dossier, summary


def fake_fetch(url):
    if "europepmc" in url:
        return {"resultList": {"result": [
            {"title": "The relevant study", "doi": "10.1000/relevant", "pubYear": "2024",
             "authorString": "Research Authors"}]}}
    return {"message": {"items": [
        {"title": ["The relevant study"], "DOI": "10.1000/relevant",
         "URL": "https://doi.org/10.1000/relevant"},
        {"title": ["Competing method"], "DOI": "10.1000/alternative",
         "URL": "https://doi.org/10.1000/alternative"}]}}


def test_research_dossier_is_deduplicated_and_project_scoped(tmp_path):
    store = Store(tmp_path / "state")
    vault = tmp_path / "Obsidian"
    kwargs = {"project": "blueberry", "question": "What methods predict variant effects?",
              "queries": ["plant missense variant models", "protein zero shot"],
              "scope": "Polyploid blueberry", "depth": "targeted", "fetch": fake_fetch}
    result = dossier(store, vault, **kwargs)
    assert result["records"] == 2
    assert result["status"] == "metadata_collected"
    record = store.get("research_dossiers", result["id"])
    assert record["novelty"] == "undetermined"
    assert len(record["records"][0]["found_in_queries"]) == 2
    note = (vault / record["note"]).read_text()
    assert "Search absence cannot establish" in note
    assert "10.1000/relevant" in note
    assert len(summary(store, "blueberry")) == 1
    assert not summary(store, "switchgrass")
    assert dossier(store, vault, **kwargs)["existing"] is True


def test_search_failures_preserve_uncertainty(tmp_path):
    def fail(url):
        raise OSError("offline")
    store = Store(tmp_path / "state")
    result = dossier(store, tmp_path / "vault", project="coffee",
                     question="Are there alternatives to this analysis?",
                     queries=["coffee genotype matrix"], fetch=fail)
    assert result["status"] == "incomplete"
    assert len(result["errors"]) == 2
    assert store.get("research_dossiers", result["id"])["novelty"] == "undetermined"
