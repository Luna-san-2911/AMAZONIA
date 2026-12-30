"""Literature records: the normalised record shape and the pure per-provider parsers
(payload -> records). No network and no clock."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from .tool_errors import ArgumentError

_PREPRINT_DOI = ("10.1101/", "10.48550/")
_PREPRINT_VENUE = re.compile(r"biorxiv|medrxiv|arxiv|preprint|researchsquare|ssrn", re.I)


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

