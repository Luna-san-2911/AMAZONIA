"""Public scientific metadata search. Queries are explicit exports.

Results are untrusted data; identifiers/links are preserved. No novelty claim
may be inferred from an empty search. No paywall bypass or private data export.
"""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from .storage import Blocked

def _fetch(url: str, *, opener=urllib.request.urlopen):
    req = urllib.request.Request(url, headers={"User-Agent": "AMAZONIA/0.1 research metadata",
                                               "Accept": "application/json"})
    with opener(req, timeout=25) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise Blocked("Literature response exceeds size limit")
    return json.loads(data)


_QUERIES = {"literature": (500, "Use a bounded public literature query"),
            "repositories": (300, "Use a bounded public software search")}


def check_query(kind: str, query: str, limit: int = 8) -> None:
    """Validate an approved public search without any request (also run in preflight)."""
    longest, message = _QUERIES[kind]
    if not query.strip() or len(query) > longest or type(limit) is not int or not 1 <= limit <= 20:
        raise ValueError(message)


def search_literature(query: str, limit: int = 8, *, fetch=_fetch) -> dict:
    check_query("literature", query, limit)
    results = []
    errors = []
    q = urllib.parse.urlencode({"query": query, "format": "json", "pageSize": limit,
                                "resultType": "core"})
    try:
        payload = fetch("https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + q)
        for row in payload.get("resultList", {}).get("result", [])[:limit]:
            doi = row.get("doi")
            pmid = row.get("pmid")
            results.append({"source": "Europe PMC", "title": row.get("title"),
                            "authors": row.get("authorString"), "year": row.get("pubYear"),
                            "abstract": (row.get("abstractText") or "")[:6000],
                            "doi": doi, "pmid": pmid,
                            "url": f"https://doi.org/{doi}" if doi else
                            f"https://europepmc.org/article/{row.get('source')}/{row.get('id')}"})
    except (OSError, ValueError, Blocked) as exc:
        errors.append({"source": "Europe PMC", "error": type(exc).__name__})
    q = urllib.parse.urlencode({"query.bibliographic": query, "rows": limit,
                                "select": "DOI,title,author,published,URL,type"})
    try:
        payload = fetch("https://api.crossref.org/works?" + q)
        for row in payload.get("message", {}).get("items", [])[:limit]:
            doi = row.get("DOI")
            if doi and any((x.get("doi") or "").lower() == doi.lower() for x in results):
                continue
            results.append({"source": "Crossref", "title": " ".join(row.get("title", [])),
                            "year": row.get("published", {}).get("date-parts", [[]])[0][:1],
                            "doi": doi, "url": row.get("URL"), "type": row.get("type")})
    except (OSError, ValueError, Blocked) as exc:
        errors.append({"source": "Crossref", "error": type(exc).__name__})
    return {"query": query, "records": results, "errors": errors,
            "limitations": "Metadata/abstract retrieval only; inspect full methods before making scientific claims. No exhaustive novelty guarantee."}


def search_repositories(query: str, limit: int = 8, *, fetch=_fetch) -> dict:
    check_query("repositories", query, limit)
    q = urllib.parse.urlencode({"q": query, "per_page": limit, "sort": "updated"})
    data = fetch("https://api.github.com/search/repositories?" + q)
    return {"query": query, "records": [
        {"name": x["full_name"], "url": x["html_url"], "description": x.get("description"),
         "updated": x.get("updated_at"), "license": (x.get("license") or {}).get("spdx_id"),
         "default_branch": x.get("default_branch"), "archived": x.get("archived")}
        for x in data.get("items", [])[:limit]],
        "incomplete": data.get("incomplete_results", True),
        "limitations": "Search metadata, not verified code or suitability; inspect pinned source and benchmark before adoption."}
