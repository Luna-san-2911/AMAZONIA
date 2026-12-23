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


def test_r19_comparison_distinguishes_source_coverage_from_shared_excerpts(case):
    from types import SimpleNamespace

    from amazonia.core_tools import _context_tools

    store, packet, _ = case
    def review(session, statement, refs):
        claim = {"kind": "observation", "statement": statement,
                 "uncertainty": "Bounded excerpt", "citations": refs}
        return record(store, packet, {}, session, "q", json.dumps({"claims": [claim]}))["review_id"]

    left = review("left", "First interpretation", [{"source": 1, "quote": "Annual"},
                                                  {"source": 2, "quote": "temperature"}])
    right = review("right", "Second interpretation", [{"source": 2, "quote": "Daily"}])
    third = review("third", "Third interpretation", [{"source": 2, "quote": "Daily"}])
    read = _context_tools(SimpleNamespace(store=store), "synthesis")[0]
    view = read("dossiers", "demo", f"compare:{left}/{right}")
    assert view["status"] == "comparable" and not view["scientifically_validated"]
    assert view["source_coverage"] == {"both": [2], "left_only": [1], "right_only": []}
    assert view["shared_quote_pairs"] == []
    overlap = read("dossiers", "demo", f"compare:{right}/{third}")
    assert overlap["shared_quote_pairs"] == [
        {"left_claim": 1, "right_claim": 1, "exact_quotes_in_common": 1}]
    assert overlap["left_claims"][0]["statement"] != overlap["right_claims"][0]["statement"]
    with pytest.raises(Blocked, match="Unknown or changed"):
        read("dossiers", "other", f"compare:{left}/{right}")
    with pytest.raises(ValueError, match="different review IDs"):
        read("dossiers", "demo", f"compare:{left}/{left}")


def test_r19_withholds_claims_for_stale_and_different_packets(case):
    from amazonia.claim_reviews import compare

    store, _, row = case
    left = save(case)["review_id"]
    packet = review_material(store, "demo", "source", include_abstracts=True)
    right = record(store, packet, {"include_abstracts": True}, "second", "q",
                   json.dumps({"claims": [row]}))["review_id"]
    mismatch = compare(store, "demo", left, right)
    assert mismatch["status"] == "different_packets" and "left_claims" not in mismatch
    dossier = store.get("research_dossiers", "source")
    dossier["records"][0]["abstract"] = "New calibration information"
    store.put("research_dossiers", "source", dossier)
    stale = compare(store, "demo", left, right)
    assert stale["status"] == "evidence_not_current"
    assert stale["trace_statuses"] == ["current", "stale"]
    assert "left_claims" not in stale and "right_claims" not in stale
