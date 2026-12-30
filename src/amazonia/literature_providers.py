"""Literature provider calls: the rate-limited client, per-source searches and snowball steps.
`fetch`, the clock and sleep are injected, so everything here is testable offline."""
from __future__ import annotations

import json
import re
import urllib.parse

from .literature_records import (parse_arxiv, parse_crossref, parse_europepmc,
                                 parse_openalex, parse_pubmed_summary, parse_s2)

_INTERVALS = {"openalex": 0.1, "semantic_scholar": 1.0, "pubmed": 0.34, "europepmc": 0.2,
              "arxiv": 3.0, "crossref": 0.1, "unpaywall": 0.1}


# --- provider calls -----------------------------------------------------------------------

class _Client:
    """Injected fetch plus a per-source minimum interval; clock and sleep are injectable."""

    def __init__(self, fetch, config, clock, sleep):
        self.fetch, self.config, self.clock, self.sleep = fetch, config, clock, sleep
        self.last: dict[str, float] = {}

    def get(self, source: str, url: str, *, accept: str = "application/json", headers=None):
        wait = _INTERVALS.get(source, 0.1)
        if source == "pubmed" and self.config.ncbi_api_key:
            wait = 0.11
        if source in self.last:
            delay = self.last[source] + wait - self.clock()
            if delay > 0:
                self.sleep(delay)
        self.last[source] = self.clock()
        data = self.fetch(url, accept=accept, **({"headers": headers} if headers else {}))
        if accept == "application/json" and isinstance(data, (bytes, bytearray)):
            return json.loads(data)
        return data

    def mailto(self, params: dict, name: str = "mailto") -> dict:
        if self.config.contact_email:
            params[name] = self.config.contact_email
        return params


def _q(params: dict) -> str:
    return urllib.parse.urlencode({k: v for k, v in params.items() if v not in ("", None)})


_S2_FIELDS = "title,year,venue,authors,externalIds,abstract,citationCount,openAccessPdf"
_OA_BASE = "https://api.openalex.org/works"
_S2_BASE = "https://api.semanticscholar.org/graph/v1/paper"


def _s2_headers(client):
    return {"x-api-key": client.config.s2_api_key} if client.config.s2_api_key else None


def _search_openalex(c, query, limit):
    url = _OA_BASE + "?" + _q(c.mailto({"search": query, "per-page": limit}))
    return parse_openalex(c.get("openalex", url))


def _search_s2(c, query, limit):
    url = f"{_S2_BASE}/search?" + _q({"query": query, "limit": limit, "fields": _S2_FIELDS})
    return parse_s2(c.get("semantic_scholar", url, headers=_s2_headers(c)))


def _search_pubmed(c, query, limit):
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"
    common = {"db": "pubmed", "retmode": "json", "api_key": c.config.ncbi_api_key}
    if c.config.contact_email:
        common.update(tool="amazonia", email=c.config.contact_email)
    found = c.get("pubmed", base + "esearch.fcgi?" + _q({**common, "term": query, "retmax": limit}))
    ids = [i for i in (found.get("esearchresult") or {}).get("idlist") or []
           if str(i).isdigit()][:limit]
    if not ids:
        return []
    return parse_pubmed_summary(
        c.get("pubmed", base + "esummary.fcgi?" + _q({**common, "id": ",".join(ids)})))


def _search_europepmc(c, query, limit):
    base = "https://www.ebi.ac.uk/europepmc/webservices/rest/search?"
    out = []
    for term in (query, f"({query}) AND SRC:PPR"):  # second pass reaches preprints
        out += parse_europepmc(c.get("europepmc", base + _q(
            {"query": term, "format": "json", "pageSize": limit, "resultType": "core"})))
    return out


def _search_arxiv(c, query, limit):
    url = "https://export.arxiv.org/api/query?" + _q(
        {"search_query": "all:" + query, "start": 0, "max_results": limit})
    return parse_arxiv(c.get("arxiv", url, accept="application/atom+xml"))


def _search_crossref(c, query, limit):
    params = c.mailto({"query.bibliographic": query, "rows": limit, "select":
                       "DOI,title,author,issued,container-title,abstract,is-referenced-by-count,type"})
    return parse_crossref(c.get("crossref", "https://api.crossref.org/works?" + _q(params)))


_SEARCH = {"openalex": _search_openalex, "semantic_scholar": _search_s2, "pubmed": _search_pubmed,
           "europepmc": _search_europepmc, "arxiv": _search_arxiv, "crossref": _search_crossref}


def _snowball_openalex(c, seed, limit):
    wid = seed["openalex"]
    if not re.fullmatch(r"W\d+", wid):
        return []
    out = parse_openalex(c.get("openalex", _OA_BASE + "?" + _q(
        c.mailto({"filter": f"cites:{wid}", "per-page": limit}))))
    work = c.get("openalex", f"{_OA_BASE}/{wid}?" + _q(c.mailto({"select": "id,referenced_works"})))
    refs = [str(r).rsplit("/", 1)[-1] for r in work.get("referenced_works") or []]
    refs = [r for r in refs if re.fullmatch(r"W\d+", r)][:limit]
    if refs:
        out += parse_openalex(c.get("openalex", _OA_BASE + "?" + _q(
            c.mailto({"filter": "openalex:" + "|".join(refs), "per-page": limit}))))
    return out


def _s2_ref(seed) -> str:
    for prefix, field in (("", "s2"), ("DOI:", "doi"), ("PMID:", "pmid"), ("ARXIV:", "arxiv")):
        if seed[field]:
            return prefix + seed[field]
    return ""


def _snowball_s2(c, seed, limit):
    ref = _s2_ref(seed)
    if not ref:
        return []
    out = []
    for edge, nested in (("references", "citedPaper"), ("citations", "citingPaper")):
        url = f"{_S2_BASE}/{urllib.parse.quote(ref, safe=':/')}/{edge}?" + _q(
            {"fields": _S2_FIELDS, "limit": limit})
        out += parse_s2(c.get("semantic_scholar", url, headers=_s2_headers(c)), nested)
    return out


_SNOWBALL = {"openalex": _snowball_openalex, "semantic_scholar": _snowball_s2}

