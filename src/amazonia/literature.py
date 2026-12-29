"""Multi-source scholarly search with snowballing and de-duplication.

Why a library first: the approved action (wave 2) must only validate a bounded
plan and call `search`; every network detail lives here and is testable offline
because `fetch` is injected. Results are untrusted metadata. A provider failure
is recorded, never raised. Operator settings (contact email, API keys) arrive
only through `LiteratureConfig`; without an email nothing personal is sent and
Unpaywall is skipped. No paywall bypass, no novelty claim.
"""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass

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
_INTERVALS = {"openalex": 0.1, "semantic_scholar": 1.0, "pubmed": 0.34, "europepmc": 0.2,
              "arxiv": 3.0, "crossref": 0.1, "unpaywall": 0.1}
_PREPRINT_DOI = ("10.1101/", "10.48550/")
_PREPRINT_VENUE = re.compile(r"biorxiv|medrxiv|arxiv|preprint|researchsquare|ssrn", re.I)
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


# --- normalised records -------------------------------------------------------------------

def norm_doi(value) -> str:
    value = str(value or "").strip().lower()
    value = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:)", "", value)
    return value if value.startswith("10.") else ""


def norm_title(title) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(title or "").casefold()).split())


def _year(value) -> int | None:
    match = re.search(r"(?:1[5-9]|20)\d\d", str(value or ""))
    return int(match.group()) if match else None


def _arxiv_id(value) -> str:
    match = re.search(r"(?:arxiv\.org/(?:abs|pdf)/|arxiv[:.]|10\.48550/arxiv\.)"
                      r"([a-z\-]+/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?", str(value or ""), re.I)
    if match:
        return match.group(1).lower()
    bare = re.fullmatch(r"(\d{4}\.\d{4,5})(?:v\d+)?", str(value or "").strip())
    return bare.group(1) if bare else ""


def record(source: str, **fields) -> dict:
    """Build one normalised record; every provider goes through here."""
    doi = norm_doi(fields.get("doi"))
    venue = str(fields.get("venue") or "")
    arxiv = _arxiv_id(fields.get("arxiv")) or _arxiv_id(doi)
    authors = [" ".join(str(a).split())[:120] for a in fields.get("authors") or [] if a][:20]
    preprint = (bool(fields.get("is_preprint")) or doi.startswith(_PREPRINT_DOI) or bool(arxiv)
                or bool(_PREPRINT_VENUE.search(venue)))
    count = fields.get("cited_by_count")
    pmcid = re.search(r"PMC\d+", str(fields.get("pmcid") or ""), re.I)
    return {"title": " ".join(str(fields.get("title") or "").split())[:500], "authors": authors,
            "year": _year(fields.get("year")), "venue": venue[:300], "doi": doi,
            "pmid": re.sub(r"\D", "", str(fields.get("pmid") or "").rsplit("/", 1)[-1]),
            "pmcid": pmcid.group().upper() if pmcid else "",
            "arxiv": arxiv, "openalex": str(fields.get("openalex") or "").rsplit("/", 1)[-1],
            "s2": str(fields.get("s2") or ""), "abstract": str(fields.get("abstract") or "")[:6000],
            "oa_url": str(fields.get("oa_url") or ""), "is_preprint": preprint,
            "cited_by_count": count if type(count) is int and count >= 0 else 0,
            "sources": [source], "found_by": []}


def _tag(records: list[dict], query: str, source: str, round_: int) -> list[dict]:
    for r in records:
        r["found_by"] = [{"query": query, "source": source, "round": round_}]
    return [r for r in records if r["title"]]


def _strip_tags(text) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", str(text or "")).split())


# --- parsers (pure: payload -> records) -----------------------------------------------------

def _openalex_work(w: dict) -> dict:
    loc = w.get("best_oa_location") or {}
    oa = (w.get("open_access") or {}).get("oa_url") or loc.get("pdf_url") or loc.get("landing_page_url")
    ids = w.get("ids") or {}
    inverted = w.get("abstract_inverted_index") or {}
    words = sorted((pos, word) for word, poss in inverted.items() for pos in poss)
    source = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
    landing = str(loc.get("landing_page_url") or "")
    return record("openalex", title=w.get("title") or w.get("display_name"),
                  year=w.get("publication_year"),
                  authors=[(a.get("author") or {}).get("display_name") for a in w.get("authorships") or []],
                  venue=source, doi=w.get("doi") or ids.get("doi"), pmid=ids.get("pmid"),
                  pmcid=ids.get("pmcid"), openalex=w.get("id"), oa_url=oa,
                  abstract=" ".join(word for _, word in words),
                  cited_by_count=w.get("cited_by_count"), is_preprint=w.get("type") == "preprint",
                  arxiv=landing if "arxiv.org" in landing else "")


def parse_openalex(payload: dict) -> list[dict]:
    return [_openalex_work(w) for w in payload.get("results") or []]


def _s2_paper(p: dict) -> dict:
    ext = p.get("externalIds") or {}
    return record("semantic_scholar", title=p.get("title"), year=p.get("year"), venue=p.get("venue"),
                  authors=[a.get("name") for a in p.get("authors") or []], doi=ext.get("DOI"),
                  pmid=ext.get("PubMed"), pmcid=ext.get("PubMedCentral"), arxiv=ext.get("ArXiv"),
                  s2=p.get("paperId"), abstract=p.get("abstract"),
                  cited_by_count=p.get("citationCount"),
                  oa_url=(p.get("openAccessPdf") or {}).get("url"))


def parse_s2(payload: dict, nested: str = "") -> list[dict]:
    rows = [(r.get(nested) if nested else r) for r in payload.get("data") or []]
    return [_s2_paper(p) for p in rows if p]


def parse_pubmed_summary(payload: dict) -> list[dict]:
    result = payload.get("result") or {}
    out = []
    for uid in result.get("uids") or []:
        row = result.get(uid) or {}
        ids = {x.get("idtype"): x.get("value") for x in row.get("articleids") or []}
        out.append(record("pubmed", title=row.get("title"), year=row.get("pubdate"),
                          pmid=row.get("uid") or uid,
                          venue=row.get("fulljournalname") or row.get("source"), doi=ids.get("doi"),
                          pmcid=ids.get("pmcid") or ids.get("pmc"),
                          authors=[a.get("name") for a in row.get("authors") or []]))
    return out


def parse_europepmc(payload: dict) -> list[dict]:
    out = []
    for row in (payload.get("resultList") or {}).get("result") or []:
        urls = (row.get("fullTextUrlList") or {}).get("fullTextUrl") or []
        free = [u.get("url") for u in urls if u.get("availability") in ("Free", "Open access")]
        out.append(record(
            "europepmc", title=row.get("title"), year=row.get("pubYear"), doi=row.get("doi"),
            pmid=row.get("pmid") or (row.get("id") if row.get("source") == "MED" else ""),
            pmcid=row.get("pmcid"),
            venue=row.get("journalTitle") or (row.get("bookOrReportDetails") or {}).get("publisher"),
            authors=[a.strip() for a in str(row.get("authorString") or "").rstrip(".").split(",")],
            abstract=_strip_tags(row.get("abstractText")), cited_by_count=row.get("citedByCount"),
            oa_url=free[0] if free else "", is_preprint=row.get("source") == "PPR"))
    return out


_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV_NS = "{http://arxiv.org/schemas/atom}"


def parse_arxiv(data: bytes) -> list[dict]:
    """Parse an Atom feed; documents declaring a DOCTYPE or entities are refused outright."""
    if not isinstance(data, (bytes, bytearray)):
        raise ArgumentError("feed", "arXiv feed must be bytes")
    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", data, re.I):
        raise ArgumentError("feed", "arXiv feed declares a DOCTYPE or entity")
    try:
        root = ET.fromstring(bytes(data))
    except ET.ParseError as exc:
        raise ArgumentError("feed", "arXiv feed is not valid XML") from exc
    out = []
    for entry in root.findall(_ATOM + "entry"):
        def text(tag, ns=_ATOM, entry=entry):
            node = entry.find(ns + tag)
            return "".join(node.itertext()) if node is not None else ""
        link = next((x.get("href") for x in entry.findall(_ATOM + "link")
                     if x.get("title") == "pdf"), "")
        names = [a.find(_ATOM + "name") for a in entry.findall(_ATOM + "author")]
        out.append(record("arxiv", title=text("title"), year=text("published"),
                          abstract=text("summary"),
                          authors=["".join(n.itertext()) for n in names if n is not None],
                          arxiv=text("id"), doi=text("doi", _ARXIV_NS),
                          oa_url=link or text("id"), venue="arXiv", is_preprint=True))
    return out


def parse_crossref(payload: dict) -> list[dict]:
    out = []
    for row in (payload.get("message") or {}).get("items") or []:
        parts = ((row.get("issued") or {}).get("date-parts") or [[None]])[0]
        out.append(record(
            "crossref", title=" ".join(row.get("title") or []), doi=row.get("DOI"),
            year=parts[0] if parts else None, venue=" ".join(row.get("container-title") or []),
            authors=[" ".join(x for x in (a.get("given"), a.get("family")) if x)
                     for a in row.get("author") or []],
            abstract=_strip_tags(row.get("abstract")),
            cited_by_count=row.get("is-referenced-by-count"),
            is_preprint=row.get("type") == "posted-content"))
    return out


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
