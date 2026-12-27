"""Auditable evidence dossiers for scientific planning.

Metadata search is not proof of novelty or correctness. Search terms and
source records are preserved so independent Scout review can verify scope,
methods, competing hypotheses, baselines, and information gaps.
"""
from __future__ import annotations

import time
from pathlib import Path
from .scout import search_literature
from .storage import Blocked, Store, ident, digest, atomic_bytes, contained, canonical

def dossier_request(*, project: str, question: str, queries: list[str], scope: str = "",
                    depth: str = "targeted") -> dict:
    """Validate an approved dossier request without any effect (also run in preflight)."""
    ident(project)
    if depth not in {"targeted", "deep"}:
        raise ValueError("Choose targeted or deep literature review")
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ValueError("A bounded biological question is required")
    if not isinstance(scope, str) or len(scope) > 4000:
        raise ValueError("Invalid research scope")
    if not isinstance(queries, list) or not 1 <= len(queries) <= (5 if depth == "deep" else 3):
        raise ValueError("Invalid number of explicitly approved searches")
    if any(not isinstance(q, str) or not q.strip() or len(q) > 500 for q in queries):
        raise ValueError("Invalid search phrase")
    return {"project": project, "question": question, "queries": queries,
            "scope": scope, "depth": depth}


def dossier(store: Store, vault_root: Path, *, project: str, question: str,
            queries: list[str], scope: str = "", depth: str = "targeted",
            fetch=None) -> dict:
    request = dossier_request(project=project, question=question, queries=queries,
                              scope=scope, depth=depth)
    key = "rd-" + digest(request)[:40]
    existing = store.get("research_dossiers", key)
    if existing:
        if existing["request"] != request:
            raise Blocked("Research dossier ID collision")
        return {"id": key, "existing": True, "records": len(existing["records"]),
                "errors": existing["errors"], "status": existing["status"]}
    records = {}
    errors = []
    for query in queries:
        kwargs = {"fetch": fetch} if fetch is not None else {}
        result = search_literature(query, limit=12 if depth == "deep" else 6, **kwargs)
        errors += [{"query": query, **x} for x in result["errors"]]
        for row in result["records"]:
            identity = row.get("doi") or row.get("pmid") or row.get("url")
            if not identity:
                continue
            token = identity.strip().lower()
            records.setdefault(token, {**row, "found_in_queries": []})
            records[token]["found_in_queries"].append(query)
    accepted = list(records.values())
    status = "incomplete" if errors else "metadata_collected"
    rec = {"id": key, "request": request, "observed_at": time.time(),
           "records": accepted, "errors": errors, "status": status,
           "novelty": "undetermined", "scientific_validation": "pending",
           "limitations": ("Metadata and abstracts only. Full articles, evidence "
                            "quality, methods, competing hypotheses, and exact "
                            "study scope require independent review. Search "
                            "absence cannot establish that a result is novel.")}
    vault_root = vault_root.expanduser().resolve()
    vault_root.mkdir(parents=True, exist_ok=True)
    note = contained(vault_root, Path("Projects") / project / "Research" / (key + ".md"))
    lines = [f"# Research dossier: {key}", "", f"**Question:** {question}",
             f"**Scope:** {scope or 'Not specified'}",
             f"**Search depth:** {depth}", "**Novelty:** undetermined",
             f"**Collection status:** {status}", "",
             "## Search queries", ""]
    lines += [f"- {q}" for q in queries]
    lines += ["", "## Retrieved evidence", ""]
    for row in accepted:
        title = str(row.get("title") or "Untitled").replace("\n", " ")
        url = str(row.get("url") or "")
        lines += [f"- {title} — {url} (DOI: {row.get('doi') or 'not supplied'})"]
    lines += ["", "## Gaps for independent review", "",
              "- Read the primary sources and distinguish data from model interpretation",
              "- Identify methodological baselines and alternative tools",
              "- Check organism, ploidy, experimental context and sample size",
              "- Identify controls, counterexamples and previous discoveries",
              "- State evidence limitations and unresolved biological questions",
              "", "## Retrieval limitations", "", rec["limitations"], ""]
    text = "\n".join(lines).encode("utf-8")
    with store.transaction("research"):
        previous = store.get("research_dossiers", key)
        if previous:
            if previous["request"] != request:
                raise Blocked("Research dossier key collision")
            return {"id": key, "existing": True, "records": len(previous["records"]),
                    "errors": previous["errors"], "status": previous["status"]}
        if note.exists():
            raise Blocked("Research note already exists; reconcile before writing")
        atomic_bytes(note, text)
        rec["note"] = str(note.relative_to(vault_root))
        store.put("research_dossiers", key, rec)
    from .telemetry import report_event
    report_event(store, "research_search", project, status=status,
                 metrics={"queries": len(queries), "records": len(accepted),
                          "errors": len(errors)})
    return {"id": key, "existing": False, "records": len(accepted),
            "errors": errors, "status": status, "note": str(note)}


def summary(store: Store, project: str):
    ident(project)
    return [{k: item[k] for k in ("id", "status", "novelty", "observed_at")}
            for item in store.items("research_dossiers")
            if item["request"]["project"] == project]


def review_material(store: Store, project: str, dossier_id: str,
                    *, method: str = "", limit: int = 8,
                    include_abstracts: bool = False) -> dict:
    """Bounded, read-only evidence packet for Scout, never a live web search.

    A dossier is a recorded metadata search, not independently reviewed primary
    literature. This function exposes DOI/URLs and limitations so Scout can
    compare the supplied evidence without giving the subagent network or write
    authority. A different project's dossier is never disclosed.
    """
    ident(project)
    ident(dossier_id)
    if type(limit) is not int or not 1 <= limit <= 12:
        raise ValueError("Review at most 12 preapproved source records")
    if type(include_abstracts) is not bool:
        raise ValueError("Abstract review toggle must be a boolean")
    row = store.get("research_dossiers", dossier_id)
    if not isinstance(row, dict) or row.get("request", {}).get("project") != project:
        raise Blocked("Unknown approved dossier in this project")
    entries = []
    for source in row.get("records", [])[:limit]:
        if not isinstance(source, dict):
            continue
        entry = {
            "title": str(source.get("title") or "")[:200],
            "doi": str(source.get("doi") or "")[:100],
            "url": str(source.get("url") or "")[:250],
            "year": source.get("year"),
            "source": source.get("source"),
            "found_in_queries": source.get("found_in_queries", [])[:5],
        }
        if include_abstracts:
            entry["abstract_excerpt"] = str(source.get("abstract") or "")[:1200]
        entries.append(entry)
    request = row["request"]
    result = {
        "project": project,
        "dossier_id": dossier_id,
        "question": request.get("question", "")[:1000],
        "scope": request.get("scope", "")[:600],
        "queries": request.get("queries", [])[:5],
        "observed_at": row.get("observed_at"),
        "status": row.get("status"),
        "scientific_validation": row.get("scientific_validation", "pending"),
        "novelty": "undetermined",
        "errors": row.get("errors", [])[:10],
        "sources": entries,
        "total_sources": len(row.get("records", [])),
        "returned_sources": len(entries),
        "limitations": "Metadata and bibliographic records only. No independent full-text verification. An old dossier is not a live search. For new literature Core must obtain terminal approval.",
    }
    if method:
        from .method_memory import get_method
        entry = get_method(store, project, ident(method))
        if entry["source_dossier"] != dossier_id:
            raise Blocked("Selected method does not cite the supplied scoped dossier")
        result["method"] = {k: entry[k] for k in (
            "method", "revision", "scope", "procedure", "limitations",
            "state", "review_due", "review_due_at", "reuse_allowed",
            "scientifically_validated")}
    return result
