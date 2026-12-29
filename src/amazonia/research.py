"""Auditable evidence dossiers for scientific planning.

Metadata search is not proof of novelty or correctness. Search terms and
source records are preserved so independent Scout review can verify scope,
methods, competing hypotheses, baselines, and information gaps.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from . import literature
from .scout import search_literature
from .tool_errors import ArgumentError, ToolError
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


TOP_RECORDS = 50  # records written into the vault note; the stored dossier keeps them all
_MAX_ABSTRACT = 1500


def literature_dossier_request(*, project: str, question: str, plan: dict) -> dict:
    """Validate an approved literature plan without any effect or network (also run in preflight).

    The plan is stored with its defaults filled in, so two spellings of one plan share a dossier.
    `queries` and an empty `scope` are kept at the top of the request because the existing
    dossier readers (review_material, method_memory) look for them there.
    """
    ident(project)
    if not isinstance(question, str) or not question.strip() or len(question) > 4000:
        raise ArgumentError("question", "A bounded research question of at most 4000 characters is required")
    checked = literature.validate_plan(plan)
    return {"project": project, "question": question, "scope": "", "queries": checked["queries"],
            "depth": "literature_plan", "plan": checked}


def literature_config(environ=None) -> literature.LiteratureConfig:
    """The operator's settings from the environment only; no parameter or model input reaches it."""
    env = os.environ if environ is None else environ
    return literature.LiteratureConfig(
        contact_email=env.get("AMAZONIA_LITERATURE_EMAIL", "").strip(),
        s2_api_key=env.get("AMAZONIA_S2_API_KEY", "").strip(),
        ncbi_api_key=env.get("AMAZONIA_NCBI_API_KEY", "").strip())


def _stored(row: dict) -> dict:
    """A literature record in the shape the dossier readers expect, plus its own fields."""
    link = ((row["doi"] and "https://doi.org/" + row["doi"])
            or (row["pmid"] and "https://pubmed.ncbi.nlm.nih.gov/" + row["pmid"])
            or (row["arxiv"] and "https://arxiv.org/abs/" + row["arxiv"]) or row["oa_url"])
    return {**row, "abstract": row["abstract"][:_MAX_ABSTRACT], "url": str(link or ""),
            "source": row["sources"][0] if row["sources"] else "",
            "found_in_queries": sorted({f["query"] for f in row["found_by"]
                                        if f["round"] == 0 and f["query"]})}


def _cell(value) -> str:
    """One markdown table cell: untrusted text on a single line, pipes escaped."""
    return " ".join(str(value).split()).replace("|", "\\|")[:200]


def _literature_note(key: str, request: dict, rec: dict) -> str:
    counts, plan = rec["counts"], request["plan"]
    shown = rec["records"][:TOP_RECORDS]
    lines = [f"# Literature dossier: {key}", "", f"**Question:** {_cell(request['question'])}",
             "**Novelty:** undetermined", f"**Collection status:** {rec['status']}", "",
             "## Plan", "", "```json", json.dumps(plan, sort_keys=True, ensure_ascii=False), "```", "",
             "## Counts (PRISMA-style)", "", "| Stage | Records |", "|---|---|"]
    for source in plan["sources"]:
        lines.append(f"| Identified in {source} | {counts['identified_per_source'].get(source, 0)} |")
    lines += [f"| Identified, all sources | {sum(counts['identified_per_source'].values())} |",
              f"| After de-duplication | {counts['after_dedup']} |",
              f"| Added by snowballing | {counts['snowball_added']} |",
              f"| Included in this note | {len(shown)} |", "",
              "Screening (title/abstract, then full text) is not done by this search; record it in the review.",
              "", "## Search log", "", "| Query or seed | Source | Round | Count | Error |",
              "|---|---|---|---|---|"]
    for entry in rec["log"]:
        label = entry["query"] if "query" in entry else entry.get("seed", "")
        lines.append(f"| {_cell(label)} | {_cell(entry['source'])} | {entry['round']} | "
                     f"{entry['count']} | {_cell(entry['error'])} |")
    lines += ["", f"## Top {len(shown)} records", ""]
    for n, row in enumerate(shown, 1):
        ids = [f"DOI: {row['doi']}" if row["doi"] else "", f"PMID: {row['pmid']}" if row["pmid"] else "",
               f"arXiv: {row['arxiv']}" if row["arxiv"] else ""]
        lines.append(f"{n}. {_cell(row['title']) or 'Untitled'} ({row['year'] or 'n.d.'}; "
                     f"{_cell(row['venue']) or 'no venue'}) " + "; ".join(i for i in ids if i)
                     + f" | open access: {_cell(row['oa_url']) or 'none found'}"
                     + (" | preprint, not peer reviewed" if row["is_preprint"] else ""))
    lines += ["", "## Retrieval limitations", "", rec["limitations"], ""]
    return "\n".join(lines)


def literature_dossier(store: Store, vault_root: Path, *, project: str, question: str, plan: dict,
                       fetch=None, config=None, clock=None, sleep=None) -> dict:
    """Run an approved literature plan once and keep a dossier and vault note of what it found.

    Idempotent by the digest of the validated request, like dossier(): the same plan returns the
    stored dossier without a search, except that an `incomplete` dossier is retried. The retry is
    a new revision: id `<base>-r2`, `-r3`, ... with `supersedes` naming the previous revision (and
    `superseded_by` added to it); the first revision keeps the base id and every old record and
    note stays readable. An identical request always resolves to its latest revision. `config` defaults to the operator's environment;
    `clock` and `sleep` are test seams that the approved action never passes.
    """
    request = literature_dossier_request(project=project, question=question, plan=plan)
    base = "rd-" + digest(request)[:40]

    def latest():
        """The newest stored revision of this request, or (base, None, 1) before the first."""
        key, old, n = base, store.get("research_dossiers", base), 1
        while old and store.get("research_dossiers", f"{base}-r{n + 1}"):
            n += 1
            key = f"{base}-r{n}"
            old = store.get("research_dossiers", key)
        return key, old, n

    key, old, n = latest()
    superseded = key if old and old["status"] == "incomplete" else ""
    if superseded:
        n += 1
        key = f"{base}-r{n}"

    def existing_result(old):
        if old["request"] != request:
            raise ToolError("OPERATION_BLOCKED", "Research dossier ID collision")
        return {"id": key, "existing": True, "records": len(old["records"]),
                "errors": old["errors"], "status": old["status"], "counts": old.get("counts")}

    if old and not superseded:
        return existing_result(old)
    kwargs = {k: v for k, v in (("fetch", fetch), ("clock", clock), ("sleep", sleep)) if v is not None}
    result = literature.search(request["plan"], config=config or literature_config(), **kwargs)
    errors = list(result["errors"])
    rec = {"id": key, "kind": "literature_plan", "request": request, "observed_at": time.time(),
           "records": [_stored(r) for r in result["records"]], "errors": errors,
           "status": "incomplete" if errors or result["incomplete"] else "metadata_collected",
           "incomplete": result["incomplete"], "counts": result["counts"], "log": result["log"],
           "novelty": "undetermined", "scientific_validation": "pending",
           "limitations": result["limitations"]}
    if superseded:
        rec["supersedes"] = superseded
    vault_root = vault_root.expanduser().resolve()
    vault_root.mkdir(parents=True, exist_ok=True)
    note = contained(vault_root, Path("Projects") / project / "Research" / (key + ".md"))
    text = _literature_note(key, request, rec).encode("utf-8")
    with store.transaction("research"):
        previous = store.get("research_dossiers", key)
        if previous:  # another process stored this revision while we searched
            return existing_result(previous)
        if note.exists():
            raise ToolError("OPERATION_BLOCKED", "Research note already exists; reconcile before writing")
        atomic_bytes(note, text)
        rec["note"] = str(note.relative_to(vault_root))
        store.put("research_dossiers", key, rec)
        if superseded:
            store.put("research_dossiers", superseded,
                      {**store.get("research_dossiers", superseded), "superseded_by": key})
    from .telemetry import report_event
    report_event(store, "research_search", project, status=rec["status"],
                 metrics={"queries": len(request["queries"]), "records": len(rec["records"]),
                          "errors": len(errors)})
    return {"id": key, "existing": False, "records": len(rec["records"]), "errors": errors,
            **({"supersedes": superseded} if superseded else {}),
            "status": rec["status"], "counts": result["counts"], "note": str(note)}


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
