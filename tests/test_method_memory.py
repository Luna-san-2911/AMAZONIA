"""Evidence-first routing and method reuse, without paid API calls or new agents."""
import time
from unittest.mock import patch

import pytest

from amazonia.home import Home
from amazonia.actions import Actions
from amazonia.research import dossier, review_material
from amazonia.method_memory import (record_method, get_method, list_methods,
                                    reusable_method, scope_applies)
from amazonia.storage import Blocked, digest


def fake_fetch(url):
    if "europepmc" in url:
        return {"resultList": {"result": [
            {"title": "Independent reference", "doi": "10.1000/a",
             "pubYear": "2025", "authorString": "Evidence Team"}]}}
    return {"message": {"items": [
        {"title": ["An alternative method"], "DOI": "10.1000/b",
         "URL": "https://doi.org/10.1000/b"}]}}


def home_and_dossier(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    paper = dossier(home.store, home.vault.root, project="blueberry",
                    question="Which methods support reliable tetraploid genotyping?",
                    scope="Vaccinium, autotetraploid, HiFi",
                    queries=["autotetraploid variant discovery"], fetch=fake_fetch)
    kwargs = {
        "project": "blueberry", "method": "tetraploid-genotype",
        "title": "Reference-aware variant genotyping",
        "scope": "Vaccinium, autotetraploid, HiFi",
        "procedure": "Use a pinned variant caller with tested QC thresholds.",
        "limitations": "Do not transfer directly to diploids or short-read sequencing.",
        "source_dossier": paper["id"], "review_interval_days": 30,
    }
    return home, paper, kwargs


def validated_code_receipt(home, project="blueberry", *, passed=True):
    store = home.store
    key = "w-" + digest([project, "worker-task"])[:40]
    store.put("worktrees", key, {"id": key, "project": project})
    proposal = "p-verified"
    store.put("proposals", proposal, {
        "id": proposal, "action": "test_worktree",
        "parameters": {"key": key}, "status": "completed",
        "result": {"passed": passed, "evidence": "approved-test-receipt"},
    })
    return proposal


def test_scout_reads_only_approved_project_scoped_evidence(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    packet = review_material(home.store, "blueberry", paper["id"])
    assert packet["dossier_id"] == paper["id"]
    assert packet["total_sources"] == 2
    assert packet["scientific_validation"] == "pending"
    assert packet["novelty"] == "undetermined"
    assert {x["doi"] for x in packet["sources"]} == {"10.1000/a", "10.1000/b"}
    assert "not a live search" in packet["limitations"].lower()
    with pytest.raises(Blocked, match="Unknown approved dossier"):
        review_material(home.store, "switchgrass", paper["id"])
    with pytest.raises(Blocked, match="Unknown approved dossier"):
        review_material(home.store, "blueberry", "rd-unknown")


def test_scout_abstract_excerpts_are_opt_in_bounded_and_read_only(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    source = home.store.get("research_dossiers", paper["id"])
    source["records"][0]["abstract"] = "A" * 20000
    home.store.put("research_dossiers", paper["id"], source)
    brief = review_material(home.store, "blueberry", paper["id"], limit=1)
    assert brief["returned_sources"] == 1
    assert "abstract_excerpt" not in brief["sources"][0]
    detail = review_material(home.store, "blueberry", paper["id"],
                             limit=1, include_abstracts=True)
    assert len(detail["sources"][0]["abstract_excerpt"]) == 1200
    with pytest.raises(ValueError, match="at most 12"):
        review_material(home.store, "blueberry", paper["id"], limit=200)
    with pytest.raises(ValueError, match="boolean"):
        review_material(home.store, "blueberry", paper["id"], include_abstracts="yes")


def test_method_candidate_cannot_be_reused_without_verified_code_evidence(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    result = record_method(home.store, home.vault.root, **params)
    assert result["state"] == "candidate"
    assert list_methods(home.store, "blueberry")[0]["reuse_allowed"] is False
    with pytest.raises(Blocked, match="untested"):
        reusable_method(home.store, "blueberry", params["method"])
    assert list_methods(home.store, "switchgrass") == []
    note = (home.vault.root / result["note"]).read_text()
    assert "Technical test does not establish scientific correctness." in note
    assert "10.1000/a" in note
    assert not (home.vault.root / "Projects" / "blueberry" / "Methods" / "latest.py").exists()


def test_verified_method_can_be_reused_only_at_same_scope_and_revision(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    receipt = validated_code_receipt(home)
    params["validation_proposal"] = receipt
    result = record_method(home.store, home.vault.root, **params)
    assert result["state"] == "implementation_ready"
    same = reusable_method(home.store, "blueberry", params["method"], result["revision"])
    assert same["reuse_allowed"] is True
    assert same["scientifically_validated"] is False
    assert scope_applies(same["scope"], params["scope"])
    assert not scope_applies(same["scope"], "Arabidopsis, diploid, short reads")
    assert not scope_applies(same["scope"], "")
    packet = review_material(home.store, "blueberry", paper["id"], method=params["method"])
    assert packet["method"]["revision"] == result["revision"]
    assert packet["method"]["reuse_allowed"] is True
    assert record_method(home.store, home.vault.root, **params)["existing"] is True
    with pytest.raises(Blocked, match="revised"):
        reusable_method(home.store, "blueberry", params["method"], "f" * 64)
    with pytest.raises(Blocked):
        get_method(home.store, "switchgrass", params["method"])


def test_expired_methods_are_not_silently_used_as_current_science(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    params["validation_proposal"] = validated_code_receipt(home)
    record_method(home.store, home.vault.root, **params)
    row = get_method(home.store, "blueberry", params["method"])
    store = home.store
    key = "m-" + digest(["blueberry", params["method"]])[:40]
    row["reviewed_at"] = time.time() - 90 * 86400
    store.put("methods", key, row)
    with pytest.raises(Blocked, match="review"):
        reusable_method(store, "blueberry", params["method"])
    # A new review timestamp without a new literature dossier is insufficient.
    row["reviewed_at"] = time.time()
    row["source_observed_at"] = time.time() - 90 * 86400
    store.put("methods", key, row)
    with pytest.raises(Blocked, match="review"):
        reusable_method(store, "blueberry", params["method"])


def test_method_registration_rejects_cross_species_dossier_scope(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    params["scope"] = "Arabidopsis, diploid, short reads"
    with pytest.raises(Blocked, match="dossier species/ploidy/data scope"):
        record_method(home.store, home.vault.root, **params)
    assert list_methods(home.store, "blueberry") == []


def test_method_registration_rejects_unverified_technical_evidence(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    params["validation_proposal"] = validated_code_receipt(home, passed=False)
    with pytest.raises(Blocked, match="verified project test|independently passing"):
        record_method(home.store, home.vault.root, **params)
    params["source_dossier"] = "rd-unknown"
    with pytest.raises(Blocked, match="dossier"):
        record_method(home.store, home.vault.root, **params)


def test_new_and_updated_method_actions_require_approval(tmp_path):
    home, paper, params = home_and_dossier(tmp_path)
    actions = Actions(home)
    pending = actions.propose("record_method", params, "scientific-review")
    assert pending["status"] == "pending"
    assert list_methods(home.store, "blueberry") == []
    with pytest.raises(Blocked):
        actions.execute(pending["id"], "scientific-review", "wrong")
    result = actions.execute(pending["id"], "scientific-review", pending["fingerprint"])
    assert result["state"] == "candidate"
    assert list_methods(home.store, "blueberry")[0]["state"] == "candidate"


def test_egin_reuse_is_revision_locked_and_does_not_research_again(tmp_path, monkeypatch):
    home, paper, params = home_and_dossier(tmp_path)
    params["validation_proposal"] = validated_code_receipt(home)
    saved = record_method(home.store, home.vault.root, **params)
    actions = Actions(home)
    # The code_task preflight requires a registered repository, a selected model and a
    # verified Egin binary (precondition guard).
    home.store.put("projects", "blueberry", {"id": "blueberry", "path": str(tmp_path), "head": "0" * 40})
    monkeypatch.setenv("AMAZONIA_MODEL", "ollama-local:test")
    monkeypatch.setattr("amazonia.project_worker.verified_binary", lambda *_: (tmp_path / "egin", "a" * 64))
    task = {"project": "blueberry", "task_id": "reuse-1",
            "objective": "Adapt the existing script", "write": True,
            "method": params["method"], "method_scope": params["scope"]}
    proposed = actions.propose("code_task", task, "method-reuse")
    assert proposed["parameters"]["method_revision"] == saved["revision"]
    seen = {}
    def capture_worker(store, **kwargs):
        seen.update(kwargs)
        return {"preflight": None, "status": "tested independently later"}
    monkeypatch.setattr("amazonia.project_worker.run_worker", capture_worker)
    actions.execute(proposed["id"], "method-reuse", proposed["fingerprint"])
    assert "Approved reusable scientific method" in seen["objective"]
    assert "Do not transfer directly to diploids" in seen["objective"]
    assert "method" not in seen
    assert "method_scope" not in seen
    with pytest.raises(Blocked, match="scope"):
        actions.propose("code_task", {**task,
                        "task_id": "mismatch", "method_scope": "diploid Arabidopsis"}, "s")
    with pytest.raises(Blocked, match="Entire"):
        actions.propose("code_task", {**task, "task_id": "leaky",
                        "capture_entire": True}, "s")
    row = get_method(home.store, "blueberry", params["method"])
    key = "m-" + digest(["blueberry", params["method"]])[:40]
    row["reviewed_at"] = time.time() - 90 * 86400
    home.store.put("methods", key, row)
    with pytest.raises(Blocked, match="review"):
        actions.propose("code_task", {**task, "task_id": "expired"}, "s")


def test_project_brief_contains_only_small_method_index(tmp_path):
    from amazonia.project_memory import observe, brief
    home, paper, params = home_and_dossier(tmp_path)
    observe(home.vault, "blueberry", "proposal:method-index", "project",
            "project:blueberry", "registered")
    record_method(home.store, home.vault.root, **params)
    output = brief(home.store, "blueberry")
    assert "Method index" in output
    assert "tetraploid-genotype=candidate" in output
    assert "Use a pinned variant caller" not in output
    assert "10.1000/a" not in output
    assert len(output) <= 1200


def test_method_revision_change_blocks_previously_approved_egin_execution(tmp_path, monkeypatch):
    home, paper, params = home_and_dossier(tmp_path)
    params["validation_proposal"] = validated_code_receipt(home)
    original = record_method(home.store, home.vault.root, **params)
    actions = Actions(home)
    task = {"project": "blueberry", "task_id": "pinned-before-revision",
            "objective": "Refactor existing method", "write": True,
            "method": params["method"], "method_scope": params["scope"]}
    pending = actions.propose("code_task", task, "session")
    assert pending["parameters"]["method_revision"] == original["revision"]
    new = record_method(home.store, home.vault.root,
                        **{**params, "procedure": params["procedure"] + " Update."})
    assert new["revision"] != original["revision"]
    called = []
    monkeypatch.setattr("amazonia.project_worker.run_worker",
                        lambda *a, **kw: called.append(True))
    with pytest.raises(Blocked, match="revised"):
        actions.execute(pending["id"], "session", pending["fingerprint"])
    assert not called
    # Read-only and before any effect, so the proposal fails instead of reconciling (precondition guard).
    saved = home.store.get("proposals", pending["id"])
    assert saved["status"] == "failed" and saved["error"].startswith("failed before any effect: Method was revised")
