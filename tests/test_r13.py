"""R13 complete investigation handoffs, tamper checks and legacy limits."""
import json
from pathlib import Path

import pytest

from amazonia import investigations
from amazonia import investigation_review
from amazonia.home import Home
from amazonia.investigation_reports import PAGE_CHARS, read_report, save_report
from amazonia.storage import Blocked


def test_complete_report_pages_keep_late_unicode_warning_and_detect_tampering(tmp_path):
    store = Home(tmp_path / "state", tmp_path / "vault").store
    contract = {"project": "fixture", "batch_id": "invest-fixture"}
    task = {"id": "upstream"}
    full = "αβ" * 2100 + "\nDO NOT ACCEPT"
    ref = save_report(store, contract, task, "checkpoint", full)
    assert ref["complete"] and ref["pages"] > 1
    pages = []
    for page in range(ref["pages"]):
        part = read_report(store, contract, "upstream", ref, page)
        pages.append(part["text"])
        assert part["sha256"] == ref["sha256"]
    assert "".join(pages) == full and pages[-1].endswith("DO NOT ACCEPT")
    with pytest.raises(Blocked, match="outside this batch"):
        read_report(store, {**contract, "project": "other"}, "upstream", ref, 0)
    saved = store.get("investigation_reports", ref["key"])
    store.put("investigation_reports", ref["key"], {**saved, "text": full.replace("DO NOT", "SAFE TO")})
    with pytest.raises(Blocked, match="changed"):
        read_report(store, contract, "upstream", ref, 0)


def test_downstream_reads_complete_report_not_short_preview(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    home.store.put("research_dossiers", "sample", {
        "request": {"project": "fixture", "question": "Inspect synthetic warning"},
        "records": [{"title": "Synthetic packet"}]})
    contract = investigations.prepare_investigation(home.store, {
        "project": "fixture", "dossier_id": "sample", "batch_id": "r13", "parallel": 1,
        "tasks": [{"id": "upstream", "objective": "Inspect", "depends_on": []},
                  {"id": "downstream", "objective": "Review", "depends_on": ["upstream"]}]},
        "fixture", "ollama-local:test", scientific=True)
    full = "evidence " * 500 + "DO NOT ACCEPT"

    class Session:
        def __init__(self, store, session, model, instructions, functions, **kwargs):
            self.tools = {fn.__name__: fn for fn in functions}

        def turn(self, message, **kwargs):
            if message == "Inspect":
                return {"text": full}
            assert "read_prerequisite_report" in message
            assert "prerequisite_findings" not in self.tools
            pieces = []
            page = 0
            while True:
                result = self.tools["read_prerequisite_report"]("upstream", page)
                assert result["complete"]
                pieces.append(result["text"])
                if result["next_page"] is None:
                    break
                page = result["next_page"]
            assert "".join(pieces) == full
            return {"text": "Late warning found. DO NOT ACCEPT"}

    monkeypatch.setattr(investigations, "EginSession", Session)
    result = investigations.run_investigation(home.store, contract)
    row = result["findings"]["upstream"]
    assert row["report"]["pages"] == (len(full) + PAGE_CHARS - 1) // PAGE_CHARS
    assert "INCOMPLETE PREVIEW" in row["findings"]
    assert result["findings"]["downstream"]["findings"].endswith("DO NOT ACCEPT")
    assert investigations.run_investigation(home.store, contract) == result


def test_prior_release_legacy_boundary_is_explicit():
    fixture = json.loads((Path(__file__).parent / "fixtures/r12_investigation_row.json").read_text())
    old = fixture["row"]
    assert old["status"] == "completed" and fixture["expected_lost_tail"] not in old["findings"]
    text = investigations._dependency_preview(old)
    assert "legacy full report unavailable" in text
    assert "Direct prerequisite reports" not in investigations._handoff("Review", {"old": text})


def test_candidate_recommendation_waits_for_every_report_page(tmp_path, monkeypatch):
    store = Home(tmp_path / "state", tmp_path / "vault").store
    contract = {"project": "fixture", "batch_id": "invest-fixture",
                "tasks": [{"id": "candidate", "role": "implementer", "objective": "Fix fixture"},
                          {"id": "candidate-review", "objective": "Review"}],
                "acceptance": {"preflight_tests": [["python", "verify.py"]]}}
    ref = save_report(store, contract, {"id": "candidate"}, "worker", "e" * 3500)
    patch = tmp_path / "patch.diff"
    patch.write_text("+verified\n", encoding="utf-8")
    monkeypatch.setattr(investigation_review, "current_patch", lambda *_: {
        "patch": {"path": str(patch)}, "checks": [{"argv": ["python", "verify.py"], "passed": True}]})
    records = {"candidate": {"status": "completed", "files": ["fixture.py"],
                             "worktree": "candidate-work", "patch_sha256": "digest", "report": ref},
               "candidate-review": {"status": "completed", "checkpoint": "reviewer",
                                    "findings": "RECOMMEND candidate"}}
    store.put("candidate_reads", "reviewer", {"candidate": [0]})
    assert investigation_review.summarize(store, contract, records)["review"] == "incomplete_or_stale"
    store.put("investigation_report_reads", "reviewer", {"candidate": [0, 1]})
    assert investigation_review.summarize(store, contract, records)["recommended"] == "candidate"
