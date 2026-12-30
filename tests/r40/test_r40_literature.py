"""Offline tests for the literature core: fixtures stand in for each provider's real shape."""
import json
import urllib.error
from pathlib import Path

import pytest

from amazonia import literature as lit, literature_records as recs

FIX = Path(__file__).parent / "fixtures" / "literature"


def fx(name: str) -> bytes:
    return (FIX / name).read_bytes()


class Net:
    """Routes URLs to fixtures, records every URL, and can fail chosen hosts."""

    def __init__(self, fail=(), extra=None):
        self.urls, self.headers, self.fail, self.extra = [], [], set(fail), extra or {}

    def __call__(self, url, *, accept, headers=None):
        self.urls.append(url)
        self.headers.append(headers)
        for host in self.fail:
            if host in url:
                raise urllib.error.URLError("down")
        for needle, body in self.extra.items():
            if needle in url:
                return body
        if "api.openalex.org/works/W" in url:
            return fx("openalex_work.json")
        if "api.openalex.org" in url:
            if "filter=cites" in url:
                return fx("openalex_citing.json")
            if "filter=openalex" in url:
                return fx("openalex_refs.json")
            return fx("openalex_search.json")
        if "semanticscholar" in url:
            if "/references" in url:
                return fx("s2_references.json")
            if "/citations" in url:
                return fx("s2_citations.json")
            return fx("s2_search.json")
        if "esearch.fcgi" in url:
            return fx("pubmed_esearch.json")
        if "esummary.fcgi" in url:
            return fx("pubmed_esummary.json")
        if "europepmc" in url:
            return fx("europepmc_search.json")
        if "arxiv.org" in url:
            return fx("arxiv.xml")
        if "crossref" in url:
            return fx("crossref.json")
        if "unpaywall" in url:
            return fx("unpaywall.json")
        raise AssertionError(url)


def plan(**kw):
    return {"queries": ["forest carbon"], **kw}


def run(net=None, config=None, **kw):
    sleeps = []
    out = lit.search(plan(**kw), net or Net(), config, clock=lambda: 0.0, sleep=sleeps.append)
    out["_sleeps"] = sleeps
    return out


# --- providers ------------------------------------------------------------------------------

def test_openalex_parsing():
    first, second = recs.parse_openalex(json.loads(fx("openalex_search.json")))
    assert first["doi"] == "10.1234/alpha" and first["openalex"] == "W100"
    assert first["pmid"] == "111" and first["pmcid"] == "PMC999"
    assert first["abstract"] == "Forest carbon flux" and first["oa_url"] == "https://example.org/alpha.pdf"
    assert first["authors"] == ["Ana Silva", "Bo Chen"] and first["venue"] == "Journal of Forests"
    assert second["is_preprint"] and second["arxiv"] == "2101.00001"


def test_s2_parsing_and_edges():
    (paper,) = recs.parse_s2(json.loads(fx("s2_search.json")))
    assert paper["s2"] == "abc123" and paper["doi"] == "10.1234/alpha" and paper["pmid"] == "111"
    assert paper["oa_url"].endswith("s2alpha.pdf") and paper["cited_by_count"] == 45
    (ref,) = recs.parse_s2(json.loads(fx("s2_references.json")), "citedPaper")
    (cit,) = recs.parse_s2(json.loads(fx("s2_citations.json")), "citingPaper")
    assert ref["doi"] == "10.8888/s2ref" and cit["s2"] == "cit1"


def test_pubmed_parsing():
    a, b = recs.parse_pubmed_summary(json.loads(fx("pubmed_esummary.json")))
    assert (a["pmid"], a["doi"], a["pmcid"], a["year"]) == ("111", "10.1234/alpha", "PMC999", 2020)
    assert b["venue"] == "Nature" and b["doi"] == ""


def test_europepmc_parsing_flags_preprints():
    paper, preprint = recs.parse_europepmc(json.loads(fx("europepmc_search.json")))
    assert paper["abstract"] == "Background Forest carbon flux." and paper["authors"] == ["Silva A", "Chen B"]
    assert paper["oa_url"].startswith("https://europepmc.org") and not paper["is_preprint"]
    assert preprint["is_preprint"] and preprint["venue"] == "bioRxiv"


def test_arxiv_parsing():
    (entry,) = recs.parse_arxiv(fx("arxiv.xml"))
    assert entry["title"].split() == ["Beta", "soil", "respiration", "(preprint)"]
    assert entry["arxiv"] == "2101.00001" and entry["year"] == 2021 and entry["is_preprint"]
    assert entry["oa_url"].endswith("2101.00001v2") and entry["authors"] == ["Dee Park"]


def test_arxiv_refuses_doctype_and_entities():
    with pytest.raises(ValueError):
        recs.parse_arxiv(fx("arxiv_doctype.xml"))
    with pytest.raises(ValueError):
        recs.parse_arxiv(b'<?xml version="1.0"?><!ENTITY a "b"><feed/>')
    with pytest.raises(ValueError):
        recs.parse_arxiv(b"<feed")
    out = lit.search(plan(sources=["arxiv"]), Net(extra={"arxiv.org": fx("arxiv_doctype.xml")}),
                     clock=lambda: 0.0, sleep=lambda s: None)
    assert out["records"] == [] and out["errors"] == [{"source": "arxiv", "error": "ArgumentError"}]


def test_crossref_parsing():
    a, b = recs.parse_crossref(json.loads(fx("crossref.json")))
    assert a["doi"] == "10.1234/alpha" and a["year"] == 2020 and a["authors"] == ["Ana Silva"]
    assert b["is_preprint"] and b["abstract"] == "Wetlands."


# --- search -----------------------------------------------------------------------------------

def test_dedup_merges_ids_and_keeps_all_sources():
    out = run()
    alpha = next(r for r in out["records"] if r["doi"] == "10.1234/alpha")
    assert set(alpha["sources"]) >= {"openalex", "semantic_scholar", "pubmed", "europepmc", "crossref"}
    assert (alpha["pmid"], alpha["pmcid"], alpha["openalex"], alpha["s2"]) == ("111", "PMC999", "W100", "abc123")
    assert alpha["cited_by_count"] == 45 and alpha["abstract"].startswith("A longer abstract")
    assert alpha["found_by"][0] == {"query": "forest carbon", "source": "openalex", "round": 0}
    assert len([r for r in out["records"] if r["doi"] == "10.1234/alpha"]) == 1
    beta = [r for r in out["records"] if r["arxiv"] == "2101.00001"]
    assert len(beta) == 1 and set(beta[0]["sources"]) == {"openalex", "arxiv"}
    counts = out["counts"]
    assert counts["identified_per_source"]["europepmc"] == 4 and counts["after_dedup"] == len(out["records"])
    assert counts["snowball_added"] == 0 and out["limitations"] == lit.LIMITATIONS


def test_merge_priority_and_title_year():
    a = recs.record("x", title="The  Same, Title!", year=2001, doi="10.1/a")
    b = recs.record("y", title="the same title", year=2001, pmid="5")
    c = recs.record("z", title="the same title", year=2001, doi="10.1/OTHER")
    d = recs.record("w", title="the same title", year=2002)
    out = lit.merge([a, b, c, d])
    assert len(out) == 3  # b merges into a by title+year; c has a conflicting DOI; d has another year
    assert out[0]["pmid"] == "5" and out[0]["sources"] == ["x", "y"]
    pre = recs.record("p", title="the same title", year=2001, doi="10.1101/zz")
    assert len(lit.merge([a, pre])) == 1  # preprint of the same title may fuse with a DOI'd paper


def test_one_failing_provider_does_not_fail_search():
    out = run(Net(fail=["semanticscholar", "crossref"]))
    assert {e["source"] for e in out["errors"]} == {"semantic_scholar", "crossref"}
    assert out["records"] and not any(s in ("semantic_scholar", "crossref")
                                      for r in out["records"] for s in r["sources"])
    assert any(row["error"] == "URLError" for row in out["log"])
    bad = run(Net(extra={"openalex": b"not json"}))
    assert {"source": "openalex", "error": "JSONDecodeError"} in bad["errors"]


def test_rate_limited_source_is_not_retried():
    def limited(url, *, accept, headers=None):
        raise urllib.error.HTTPError(url, 429, "slow", None, None)
    out = lit.search({"queries": ["a", "b", "c"], "sources": ["openalex"]}, limited,
                     clock=lambda: 0.0, sleep=lambda s: None)
    assert out["errors"] == [{"source": "openalex", "error": "HTTPError 429"}] and out["records"] == []


def test_snowball_adds_round_one_records_and_respects_caps():
    net = Net()
    out = run(net, sources=["openalex", "semantic_scholar"], snowball_rounds=1, snowball_seeds=2)
    added = {r["title"]: r for r in out["records"] if r["found_by"][0]["round"] == 1}
    assert {"A later paper citing alpha", "Earlier reference", "S2 reference work",
            "S2 citing work"} <= set(added)
    assert out["counts"]["snowball_added"] == len(added) and out["counts"]["snowball_added"] >= 4
    assert any(u for u in net.urls if "filter=cites%3AW100" in u)
    assert any(row.get("seed") and row["round"] == 1 for row in out["log"])
    capped = run(sources=["openalex", "semantic_scholar"], snowball_rounds=2, snowball_seeds=3, max_records=3)
    assert len(capped["records"]) == 3
    seeds_used = {row["seed"] for row in run(Net(), sources=["openalex"], snowball_rounds=2,
                                             snowball_seeds=1)["log"] if row.get("seed")}
    assert len(seeds_used) <= 2  # one seed per round at most


def test_snowball_without_capable_source_is_logged():
    out = run(sources=["crossref"], snowball_rounds=1)
    assert out["counts"]["snowball_added"] == 0
    assert out["log"][-1]["error"] == "no snowball-capable source selected"


def test_per_source_limit_is_sent():
    net = Net()
    run(net, sources=["openalex", "semantic_scholar", "crossref", "arxiv"], per_source_limit=7)
    joined = " ".join(net.urls)
    assert "per-page=7" in joined and "limit=7" in joined and "rows=7" in joined and "max_results=7" in joined


def test_no_unpaywall_or_email_without_config():
    net = Net()
    run(net)
    joined = " ".join(net.urls).lower()
    assert "unpaywall" not in joined and "mailto" not in joined and "email" not in joined
    assert "@" not in joined and all(h is None for h in net.headers)


def test_config_adds_email_keys_and_unpaywall():
    net = Net()
    cfg = lit.LiteratureConfig(contact_email="ops@example.org", s2_api_key="S2KEY", ncbi_api_key="NKEY")
    out = run(net, cfg)
    joined = "\n".join(net.urls)
    assert "mailto=ops%40example.org" in joined and "api_key=NKEY" in joined
    assert any("unpaywall.org/v2/" in u and "email=ops%40example.org" in u for u in net.urls)
    assert {"x-api-key": "S2KEY"} in net.headers and "S2KEY" not in joined
    beta = next(r for r in out["records"] if r["doi"] == "10.9999/eps")
    assert beta["oa_url"] == "https://oa.example.org/paper.pdf" and "unpaywall" in beta["sources"]
    assert "S2KEY" not in json.dumps(out) and "NKEY" not in json.dumps(out)


def test_unpaywall_failure_is_recorded_once():
    net = Net(fail=["unpaywall"])
    out = run(net, lit.LiteratureConfig(contact_email="ops@example.org"))
    assert [e for e in out["errors"] if e["source"] == "unpaywall"] == [{"source": "unpaywall", "error": "URLError"}]
    assert sum("unpaywall" in u for u in net.urls) == 1


def test_rate_limiter_sleeps_between_calls_to_one_source():
    out = run(sources=["arxiv"], queries=["a", "b"])
    assert out["_sleeps"] == [3.0]


def test_deterministic_ordering():
    first = run(sources=list(lit.SOURCES), queries=["q1", "q2"])
    second = run(sources=list(lit.SOURCES), queries=["q1", "q2"])
    assert first["records"] == second["records"] and first["log"] == second["log"]
    assert first["records"] == lit.rank(first["records"])
    assert first["records"][0]["doi"] == "10.1234/alpha"


# --- validate_plan ---------------------------------------------------------------------------

@pytest.mark.parametrize("bad", [
    {}, {"queries": []}, {"queries": ["q"] * 13}, {"queries": [" "]}, {"queries": ["x" * 501]},
    {"queries": [1]}, {"queries": "q"},
    {"queries": ["q"], "sources": []}, {"queries": ["q"], "sources": ["bing"]},
    {"queries": ["q"], "sources": ["arxiv", "arxiv"]}, {"queries": ["q"], "sources": "arxiv"},
    {"queries": ["q"], "per_source_limit": 0}, {"queries": ["q"], "per_source_limit": 51},
    {"queries": ["q"], "per_source_limit": True}, {"queries": ["q"], "per_source_limit": "5"},
    {"queries": ["q"], "snowball_rounds": 3}, {"queries": ["q"], "snowball_rounds": -1},
    {"queries": ["q"], "snowball_seeds": 21}, {"queries": ["q"], "snowball_seeds": 0},
    {"queries": ["q"], "max_records": 401}, {"queries": ["q"], "max_records": 0},
    {"queries": ["q"], "surprise": 1}, "not a dict",
])
def test_validate_plan_rejects(bad):
    with pytest.raises(ValueError):
        lit.validate_plan(bad)
    with pytest.raises(ValueError):
        lit.search(bad, Net())


def test_validate_plan_accepts_limits_and_fills_defaults():
    ok = lit.validate_plan({"queries": [" a "] * 12, "sources": list(lit.SOURCES), "per_source_limit": 50,
                            "snowball_rounds": 2, "snowball_seeds": 20, "max_records": 400})
    assert ok["queries"][0] == "a" and ok["max_records"] == 400
    assert lit.validate_plan({"queries": ["q"]})["sources"] == list(lit.SOURCES)


def test_default_fetch_caps_size_and_sends_headers():
    class Resp:
        def __init__(self, n):
            self.n = n

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, size):
            return b"x" * min(self.n, size)

    seen = {}

    def opener(req, timeout):
        seen["req"], seen["timeout"] = req, timeout
        return Resp(2_000_001)

    with pytest.raises(lit.Blocked):
        lit._fetch("https://example.org/x", opener=opener)
    assert seen["timeout"] == 25 and seen["req"].get_header("User-agent") == "AMAZONIA/0.1 literature"
    assert lit._fetch("https://example.org/x", opener=lambda r, timeout: Resp(5), headers={"x-api-key": "k"}) == b"xxxxx"
