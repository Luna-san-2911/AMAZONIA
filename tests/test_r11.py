import json

import pytest

from amazonia.claim_reviews import lookup, recent, record
from amazonia.research import review_material
from amazonia.storage import Blocked, Store


@pytest.fixture
def case(tmp_path):
    store = Store(tmp_path)
    store.put("research_dossiers", "source", {
        "request": {"project": "demo"},
        "records": [{"title": "Annual rainfall", "abstract": "Twelve monthly readings"},
                    {"title": "Daily temperature"}]})
    packet = review_material(store, "demo", "source")
    row = {"statement": "Rainfall is indexed", "kind": "observation",
           "uncertainty": "No full text", "citations": [{"source": 1, "quote": "Annual rainfall"}]}
    return store, packet, row


def save(case):
    store, packet, row = case
    return record(store, packet, {}, "scout-demo", "question", json.dumps({"claims": [row]}))


@pytest.mark.parametrize("change", [
    {"citations": []}, {"uncertainty": " "}, {"kind": "verified"},
    {"scientifically_validated": True}, {"citations": [{"source": True, "quote": "Annual rainfall"}]},
    {"citations": [{"source": 1, "quote": "Twelve monthly readings"}]},
    {"citations": [{"source": 2, "quote": "Annual rainfall"}]},
    {"citations": [{"source": 3, "quote": "Annual rainfall"}]},
    {"citations": [{"source": 1, "quote": "Fabrication"}]},
])
def test_invalid_claims_create_no_record(case, change):
    case[2].update(change)
    assert save(case)["trace_status"] == "untraceable"
    assert not case[0].items("claim_reviews")


def test_trace_and_tampering(case):
    store, packet, row = case
    result = save(case)
    key = result["review_id"]
    assert result["trace_status"] == "current" and not result["scientifically_validated"]
    assert recent(store, "demo", "source")[0]["review_id"] == key
    assert recent(store, "other", "source") == []
    with pytest.raises(Blocked):
        lookup(store, "other", key)
    store.put("research_dossiers", "source", {"request": {"project": "other"}})
    assert lookup(store, "demo", key)["trace_status"] == "unavailable"
    altered = store.get("claim_reviews", key)
    altered["scientifically_validated"] = True
    store.put("claim_reviews", key, altered)
    with pytest.raises(Blocked):
        lookup(store, "demo", key)


def test_approved_excerpt_and_changed_dossier(case):
    store, _, row = case
    packet = review_material(store, "demo", "source", include_abstracts=True)
    row["citations"][0]["quote"] = "Twelve monthly readings"
    result = record(store, packet, {"include_abstracts": True}, "scout", "q", json.dumps({"claims": [row]}))
    assert result["claims"][0]["citations"][0]["field"] == "abstract_excerpt"
    old = store.get("research_dossiers", "source")
    old["records"][0]["abstract"] = "Changed"
    store.put("research_dossiers", "source", old)
    assert lookup(store, "demo", result["review_id"])["trace_status"] == "stale"


def test_gap_and_duplicate_keys(case):
    store, packet, row = case
    row.update(kind="gap", citations=[])
    assert save(case)["trace_status"] == "current"
    bad = '{"claims":[],"claims":[' + json.dumps(row) + ']}'
    assert record(store, packet, {}, "scout", "q", bad)["trace_status"] == "untraceable"


def test_home_review_with_invalid_answer_retains_no_claims(tmp_path, monkeypatch):
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.home import Home
    from amazonia.egin_runtime import EginSession

    home = Home(tmp_path / "state", tmp_path / "vault")
    home.active_model = "ollama-local:fixture"
    home.store.put("research_dossiers", "demo", {
        "request": {"project": "demo"},
        "records": [{"title": "Synthetic record", "abstract": "excluded content"}]})

    def respond(self, prompt, **kwargs):
        assert "excluded content" not in prompt and "Synthetic record" in prompt
        assert "excluded content" not in str(self.functions[0]())
        return {"text": "unsupported conclusion"}

    monkeypatch.setattr(EginSession, "turn", respond)
    review = next(f for f in create_tools(home, Actions(home), "test") if f.__name__ == "review_science")
    result = review("demo", "demo", "Compare evidence")
    assert result["trace_status"] == "untraceable"
    assert not result["scientifically_validated"] and result["claims"] == []
    assert home.store.items("claim_reviews") == []


def test_method_revision_rechecked(case, monkeypatch):
    store, _, row = case
    method = dict(method="example", revision="r1", source_dossier="source", scope="fixture",
                  procedure="compare", limitations="synthetic", state="candidate", review_due=False,
                  review_due_at=10, reuse_allowed=False, scientifically_validated=False)
    monkeypatch.setattr("amazonia.method_memory.get_method", lambda *_: method)
    packet = review_material(store, "demo", "source", method="example")
    result = record(store, packet, {"method": "example"}, "scout", "q", json.dumps({"claims": [row]}))
    assert result["trace_status"] == "current"
    method["revision"] = "r2"
    assert lookup(store, "demo", result["review_id"])["trace_status"] == "stale"
