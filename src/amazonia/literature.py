"""Multi-source scholarly search with snowballing and de-duplication.

Why a library first: the approved action (wave 2) must only validate a bounded
plan and call `search`; every network detail lives here and is testable offline
because `fetch` is injected. Results are untrusted metadata. A provider failure
is recorded, never raised. Operator settings (contact email, API keys) arrive
only through `LiteratureConfig`; without an email nothing personal is sent and
Unpaywall is skipped. No paywall bypass, no novelty claim.
"""
from __future__ import annotations

import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

from .literature_providers import _SEARCH, _SNOWBALL, _Client, _q
from .literature_records import (_tag, norm_doi, norm_title, parse_arxiv, parse_crossref,  # noqa: F401
                                 parse_europepmc, parse_openalex, parse_pubmed_summary, parse_s2,
                                 record)
from .storage import Blocked
from .tool_errors import ArgumentError, ToolError

LIMITATIONS = ("Metadata/abstract retrieval across public indexes only; coverage differs by source "
               "and is not exhaustive. Absence of results is not evidence of novelty. Screen titles "
               "and abstracts, then read full text before making scientific claims.")
SOURCES = ("openalex", "semantic_scholar", "pubmed", "europepmc", "arxiv", "crossref")
SNOWBALL_SOURCES = ("openalex", "semantic_scholar")
MAX_QUERIES, MAX_QUERY_CHARS, MAX_PER_SOURCE = 12, 500, 50
MAX_ROUNDS, MAX_SEEDS, MAX_RECORDS = 2, 20, 400
MAX_UNPAYWALL = 100
DEADLINE_SECONDS, MAX_DEADLINE_SECONDS = 240, 600
_PLAN_KEYS = {"queries", "sources", "per_source_limit", "snowball_rounds", "snowball_seeds",
              "max_records"}
_CALL_ERRORS = (OSError, ValueError, Blocked, KeyError, TypeError, AttributeError, ET.ParseError)


@dataclass(frozen=True)
class LiteratureConfig:
    """Optional operator settings; never filled from chat or model input."""
    contact_email: str = ""
    s2_api_key: str = ""
    ncbi_api_key: str = ""


def _fetch(url: str, *, accept: str = "application/json", headers: dict | None = None,
           opener=urllib.request.urlopen) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "AMAZONIA/0.1 literature",
                                               "Accept": accept, **(headers or {})})
    with opener(req, timeout=25) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ToolError("OPERATION_BLOCKED", "Literature response exceeds size limit")
    return data


def validate_plan(plan: dict) -> dict:
    """Return the plan with defaults filled in, or raise ValueError naming the bound."""
    if not isinstance(plan, dict):
        raise ArgumentError("plan", "Literature plan must be an object")
    extra = sorted(set(plan) - _PLAN_KEYS)
    if extra:
        raise ArgumentError("plan", f"Unknown literature plan field: {extra[0]}")

    def integer(name, default, low, high):
        value = plan.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ArgumentError(name, f"{name} must be an integer from {low} to {high}")
        return value

    queries = plan.get("queries")
    if (not isinstance(queries, list) or not 1 <= len(queries) <= MAX_QUERIES
            or any(not isinstance(q, str) or not q.strip() or len(q) > MAX_QUERY_CHARS
                   for q in queries)):
        raise ArgumentError("queries", f"queries must be 1 to {MAX_QUERIES} non-empty strings of at most "
                         f"{MAX_QUERY_CHARS} characters")
    sources = plan.get("sources", list(SOURCES))
    if (not isinstance(sources, list) or not 1 <= len(sources) <= len(SOURCES)
            or len(set(map(str, sources))) != len(sources) or any(s not in SOURCES for s in sources)):
        raise ArgumentError("sources", "sources must be a non-empty list of distinct names from: "
                         + ", ".join(SOURCES))
    return {"queries": [q.strip() for q in queries], "sources": list(sources),
            "per_source_limit": integer("per_source_limit", 20, 1, MAX_PER_SOURCE),
            "snowball_rounds": integer("snowball_rounds", 0, 0, MAX_ROUNDS),
            "snowball_seeds": integer("snowball_seeds", 10, 1, MAX_SEEDS),
            "max_records": integer("max_records", 200, 1, MAX_RECORDS)}


# --- merging and ranking ------------------------------------------------------------------

def _keys(r: dict) -> list[tuple]:
    keys = [(k, r[k]) for k in ("doi", "pmid", "arxiv") if r.get(k)]
    if norm_title(r.get("title")) and r.get("year"):
        keys.append(("title", norm_title(r["title"]), r["year"]))
    return keys


def _absorb(into: dict, other: dict) -> None:
    for field in ("title", "year", "venue", "doi", "pmid", "pmcid", "arxiv", "openalex", "s2",
                  "oa_url"):
        if not into[field] and other[field]:
            into[field] = other[field]
    if len(other["abstract"]) > len(into["abstract"]):
        into["abstract"] = other["abstract"]
    into["authors"] = (into["authors"] or other["authors"])[:20]
    into["is_preprint"] = into["is_preprint"] or other["is_preprint"]
    into["cited_by_count"] = max(into["cited_by_count"], other["cited_by_count"])
    into["sources"] += [s for s in other["sources"] if s not in into["sources"]]
    into["found_by"] += [f for f in other["found_by"] if f not in into["found_by"]]


def _conflict(a: dict, b: dict) -> bool:
    """Title+year alone must not fuse two different DOIs unless one is a preprint."""
    return bool(a["doi"] and b["doi"] and a["doi"] != b["doi"]
                and not (a["is_preprint"] or b["is_preprint"]))


def merge(records: list[dict]) -> list[dict]:
    """De-duplicate by DOI > PMID > arXiv id > normalised title + year; union ids and sources."""
    groups: list[dict] = []
    index: dict[tuple, int] = {}
    for rec in records:
        hit = None
        for key in _keys(rec):
            found = index.get(key)
            if found is not None and (key[0] != "title" or not _conflict(groups[found], rec)):
                hit = found
                break
        if hit is None:
            groups.append({**rec, "authors": list(rec["authors"]), "sources": list(rec["sources"]),
                           "found_by": list(rec["found_by"])})
            hit = len(groups) - 1
        else:
            _absorb(groups[hit], rec)
        for key in _keys(groups[hit]):
            index.setdefault(key, hit)
    return groups


def rank(records: list[dict]) -> list[dict]:
    """Deterministic: breadth of discovery first, then citations, recency, then stable text keys."""
    def key(r):
        return (-len(r["sources"]), -len({f["query"] for f in r["found_by"]}),
                -r["cited_by_count"], -(r["year"] or 0), norm_title(r["title"]), r["doi"],
                r["pmid"], r["openalex"], r["s2"])
    return sorted(records, key=key)



def _error(source: str, exc: Exception) -> dict:
    code = getattr(exc, "code", None)
    return {"source": source, "error": type(exc).__name__ + (f" {code}" if isinstance(code, int) else "")}


def _unpaywall(c, records, errors, log):
    """Add oa_url only; skipped without a configured contact email."""
    if not c.config.contact_email:
        return
    for r in [r for r in records if r["doi"] and not r["oa_url"]][:MAX_UNPAYWALL]:
        url = f"https://api.unpaywall.org/v2/{urllib.parse.quote(r['doi'], safe='/')}?" + _q(
            {"email": c.config.contact_email})
        try:
            best = c.get("unpaywall", url).get("best_oa_location") or {}
            link = best.get("url_for_pdf") or best.get("url")
        except _CALL_ERRORS as exc:
            err = _error("unpaywall", exc)
            errors.append(err)
            log.append({"seed": r["doi"], "source": "unpaywall", "round": 0, "count": 0,
                        "error": err["error"]})
            return  # one failure stops the rest: do not hammer a failing endpoint
        if link:
            r["oa_url"] = str(link)
            r["sources"].append("unpaywall")


def _seed_label(seed: dict) -> str:
    return (seed["doi"] or seed["openalex"] or seed["s2"] or seed["pmid"]
            or norm_title(seed["title"])[:80])


def search(plan: dict, fetch=_fetch, config: LiteratureConfig | None = None, *,
           clock=time.monotonic, sleep=time.sleep, deadline_seconds: float = DEADLINE_SECONDS) -> dict:
    """Run the queries, then bounded snowball rounds; never raises on provider failure.

    `deadline_seconds` (at most 600) bounds the whole run on the wall clock, so an action that
    waits on slow indexes ends: once it passes no further call is issued, the error
    {"source": "all", "error": "Deadline"} is recorded and the result says `incomplete`.
    """
    plan = validate_plan(plan)
    if (isinstance(deadline_seconds, bool) or not isinstance(deadline_seconds, (int, float))
            or not 0 < deadline_seconds <= MAX_DEADLINE_SECONDS):
        raise ArgumentError("deadline_seconds", f"deadline_seconds must be above 0 and at most {MAX_DEADLINE_SECONDS}")
    started = clock()
    expired: list[bool] = []

    def late() -> bool:
        if expired:
            return True
        if clock() - started <= deadline_seconds:
            return False
        expired.append(True)
        errors.append({"source": "all", "error": "Deadline"})
        log.append({"seed": "", "source": "all", "round": 0, "count": 0, "error": "Deadline"})
        return True

    client = _Client(fetch, config or LiteratureConfig(), clock, sleep)
    limit, cap = plan["per_source_limit"], plan["max_records"]
    log: list[dict] = []
    errors: list[dict] = []
    identified = {s: 0 for s in plan["sources"]}
    dead: set[str] = set()
    pool: list[dict] = []

    def run(source, label, round_, call, key):
        if source in dead or late():
            return
        try:
            found = _tag(call(), label, source, round_)
        except _CALL_ERRORS as exc:
            err = _error(source, exc)
            errors.append(err)
            log.append({key: label, "source": source, "round": round_, "count": 0,
                        "error": err["error"]})
            if isinstance(exc, urllib.error.HTTPError) and exc.code in (401, 403, 429):
                dead.add(source)  # rate-limited or refused: stop asking this run
            return
        identified[source] += len(found)
        log.append({key: label, "source": source, "round": round_, "count": len(found), "error": ""})
        pool.extend(found)

    for query in plan["queries"]:
        for source in plan["sources"]:
            run(source, query, 0, lambda s=source, q=query: _SEARCH[s](client, q, limit), "query")
    ranked = rank(merge(pool))
    first_pass = len(ranked)
    ranked = ranked[:cap]
    used: set[str] = set()
    snow_sources = [s for s in plan["sources"] if s in SNOWBALL_SOURCES]
    for round_ in range(1, plan["snowball_rounds"] + 1):
        if expired:
            break
        if not snow_sources:
            log.append({"seed": "", "source": "", "round": round_, "count": 0,
                        "error": "no snowball-capable source selected"})
            break
        seeds = [r for r in ranked if _seed_label(r) not in used][:plan["snowball_seeds"]]
        if not seeds:
            break
        pool[:] = ranked
        for seed in seeds:
            used.add(_seed_label(seed))
            for source in snow_sources:
                run(source, _seed_label(seed), round_,
                    lambda s=source, x=seed: _SNOWBALL[s](client, x, limit), "seed")
        ranked = rank(merge(pool))[:cap]
    if not expired:
        _unpaywall(client, ranked, errors, log)
    added = sum(1 for r in ranked if r["found_by"] and min(f["round"] for f in r["found_by"]) > 0)
    return {"records": ranked,
            "counts": {"identified_per_source": identified, "after_dedup": len(ranked),
                       "snowball_added": added, "first_pass_unique": first_pass},
            "log": log, "errors": errors, "incomplete": bool(expired), "limitations": LIMITATIONS}
