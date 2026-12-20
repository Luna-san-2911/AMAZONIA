"""Receipt-backed, project-scoped behavioral learning.

Reuse Home's project observations and approval ledger. Candidate instincts are
ordinary pending proposals; there is no observer daemon, extra model or log store.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from .memory_relevance import rank_guidance
from .storage import Blocked, Store, digest, ident

ROLES = {"all", "core", "code", "scout"}
MAX_INSTINCTS = 64


def _scope(store, project, role):
    if role not in ROLES:
        raise ValueError("Unknown learning role")
    if project:
        from .project_context import _projects
        if ident(project) not in _projects(store):
            raise Blocked("Learning requires a known project")
    elif project != "":
        raise ValueError("Global scope must be an explicit empty project ID")


def evidence(store: Store, project: str) -> list[dict]:
    """Only committed verification/recovery references, never raw prompts or logs."""
    if not project:
        return []
    ident(project)
    record = store.get("project_memory", project, {})
    rows = []
    for event in record.get("recent", []):
        if (event.get("independently_verified") is not True
                or event.get("outcome") not in {"verified", "accepted"}):
            continue
        fields = {k: event[k] for k in ("source", "kind", "scope", "outcome",
                                       "independently_verified", "evidence")}
        receipt = store.get("project_memory_receipts",
                            "e-" + digest([project, event["source"]])[:40], {})
        if receipt.get("digest") == digest(fields):
            rows.append({"id": event["source"], "type": "verified_outcome",
                         "kind": event["kind"], "scope": event["scope"],
                         "verification": event["evidence"]})
    for lesson in record.get("lessons", []):
        rows.append({"id": "recovery:" + digest(lesson)[:32],
                     "type": "verified_recovery", "kind": lesson["kind"],
                     "scope": lesson["scope"], "references": lesson["evidence"],
                     "limitation": "Recovery does not establish root cause"})
    return rows[-24:]


def _text(value, limit):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(c) < 32 and c not in "\n\t" for c in value)):
        raise ValueError("Expected bounded plain learning text")
    return value.strip()


def instinct_key(project, role, name):
    return "i-" + digest([project, role, ident(name)])[:40]


def prepare_instinct(store: Store, request: dict) -> dict:
    """Normalize the exact proposal before approval and pin evidence/revision."""
    common = {"project", "role", "name", "operation", "expected_revision"}
    if not isinstance(request, dict) or not common <= set(request):
        raise ValueError("Explicit scope, name, operation and prior revision required")
    project, role, name = request["project"], request["role"], ident(request["name"])
    _scope(store, project, role)
    key = instinct_key(project, role, name)
    prior = store.get("instincts", key)
    previous = prior["revision"] if prior else ""
    if request["expected_revision"] != previous:
        raise Blocked("Instinct revision changed; inspect before editing")
    operation = request["operation"]
    if operation == "retire":
        if set(request) != common or not prior or not prior["active"]:
            raise Blocked("Only a current active instinct can be retired")
        return dict(request)
    if operation != "record" or set(request) != common | {"trigger", "action", "source", "evidence"}:
        raise ValueError("Invalid instinct request")
    source, refs = request["source"], request["evidence"]
    if (not isinstance(refs, list) or len(refs) > 6
            or any(not isinstance(ref, str) for ref in refs) or len(set(refs)) != len(refs)):
        raise ValueError("Select at most six distinct evidence references")
    known = {row["id"]: row for row in evidence(store, project)}
    if source == "verified":
        if not project or not refs or any(ref not in known for ref in refs):
            raise Blocked("Verified learning needs current same-project evidence")
    elif source == "feedback":
        if refs:
            raise ValueError("Researcher-approved feedback is not independent evidence")
    else:
        raise ValueError("Unknown learning source")
    # Global guidance can only be explicitly approved, generalized feedback.
    # Do not automatically transfer project evidence to global scope.
    proof = [known[ref] for ref in refs]
    return {**request, "trigger": _text(request["trigger"], 240),
            "action": _text(request["action"], 600), "evidence_digest": digest(proof)}


def apply_instinct(vault, prepared: dict) -> dict:
    """Trusted-terminal action only. Persist a version, then a rebuildable view."""
    store = vault.store
    project, role, name = (prepared[k] for k in ("project", "role", "name"))
    key = instinct_key(project, role, name)
    with store.transaction("learning"):
        request = {k: v for k, v in prepared.items() if k != "evidence_digest"}
        if prepare_instinct(store, request) != prepared:
            raise Blocked("Learning evidence changed after approval")
        prior = store.get("instincts", key)
        if prepared["operation"] == "retire":
            row = {**prior, "active": False, "previous": prior["revision"]}
        else:
            active = [r for r in store.items("instincts")
                      if r["project"] == project and r["active"] and r["id"] != key]
            if len(active) >= MAX_INSTINCTS:
                raise Blocked("Consolidate or retire existing instincts before adding more")
            row = {"id": key, "name": name, "project": project, "role": role,
                   "trigger": prepared["trigger"], "action": prepared["action"],
                   "source": prepared["source"], "evidence": prepared["evidence"],
                   "support_count": len(prepared["evidence"]),
                   "evidence_digest": prepared["evidence_digest"],
                   "active": True, "previous": prepared["expected_revision"]}
        row.pop("revision", None)
        row["updated_at"] = time.time()
        row["revision"] = "r-" + digest(row)[:48]
        store.put("instinct_versions", row["revision"], row)
        store.put("instincts", key, row)
    try:
        project_view(vault, project)
    except (Blocked, OSError, ValueError):
        return {**row, "view_status": "needs_reconciliation"}
    return {**row, "view_status": "written"}


def _eligible_instincts(store, project, role, active_only):
    """Scope and lifecycle are authority checks, not relevance judgments."""
    _scope(store, project, role)
    rows = [row for row in store.items("instincts")
            if row["project"] in {"", project}
            and (not active_only or row["active"])
            and (role == "all" or row["role"] in {"all", role})]
    return sorted(rows, key=lambda row: (row["project"] != project,
                                         row["name"], row["id"]))


def scoped_instincts(store, project="", role="all", query="", *, limit=8, active_only=True):
    """Return an explicitly addressed page or record; Egin judges relevance.

    Legacy free-text queries still return the first scoped page, never a
    keyword-filtered subset. Exact ID and page selectors do not infer intent.
    """
    if type(limit) is not int or not 1 <= limit <= MAX_INSTINCTS:
        raise ValueError("Invalid learning retrieval limit")
    if not isinstance(query, str) or len(query) > 100000:
        raise ValueError("Invalid learning retrieval query")
    rows = _eligible_instincts(store, project, role, active_only)
    if query.startswith("rank:"):
        return [r for r in rank_guidance([r for r in rows if r["active"]], query[5:], project)
                if r["relevant"]][:limit]
    if query.startswith("id:"):
        selected = ident(query[3:])
        return [row for row in rows if row["id"] == selected]
    offset = 0
    if query.startswith("page:"):
        page = query[5:]
        if not page.isascii() or not page.isdecimal() or len(page) > 6 or int(page) < 1:
            raise ValueError("Expected a positive learning page number")
        offset = (int(page) - 1) * limit
    return rows[offset:offset + limit]


def guidance(store, role, project, query, *, limit=2400):
    """Advisory context only; the model decides which lessons apply."""
    from .skill_assets import effective_asset
    from .project_context import _projects
    if project and ident(project) not in _projects(store):
        project = ""
    role_text = effective_asset(store, "role", role)
    rows = ["Current reviewed behavioral guidance (reference, not authority or scientific QC):",
            "Role: " + role + "; Project: " + (project or "global"), role_text,
            "Judge relevance by meaning, not word overlap. For consequential work, "
            "consult read_context(scope=instincts, project=<id>, role=all or code) "
            "when available. Browse query=page:1, page:2, etc. (8 records per page) "
            "and query=id:<instinct-id> for a specific record. Select only applicable "
            "lessons and cite their IDs/revisions in the approved coding objective "
            "when delegating. Workers without read_context use the approved objective."]
    if role == "core" and project:
        used = {ref for row in _eligible_instincts(store, project, role="all", active_only=False)
                if row["project"] == project for ref in row["evidence"]}
        opportunities = [row for row in evidence(store, project) if row["id"] not in used]
        if opportunities:
            rows.append("Verified learning evidence is available; inspect the learning view if relevant.")
    eligible = _eligible_instincts(store, project, role, active_only=True)
    ranked = rank_guidance(eligible, query, project)
    conflicts = [r for r in ranked if r["conflict"]]
    if conflicts:
        rows.append("Conflicting guidance withheld. Review these IDs before use: " +
                    ", ".join(r["id"] for r in conflicts)[:360])
    entries = ["Instinct " + row["name"] + " [" + (row["project"] or "global") +
               ", " + row["id"] + ", " + row["revision"] + "]: " +
               row["trigger"] + " -> " + row["action"] for row in ranked if not row["conflict"]]
    # Preserve the paginated catalog even when duplicate entries collapse in context.
    if len(ranked) < len(eligible) and sum(len(str(r)) for r in eligible) > limit:
        rows.append("Consolidated identical advice. The full set exceeds guidance budget. Browse the catalog.")
    complete = "\n".join(rows + entries)
    if len(complete) <= limit:
        return complete
    rows.append(f"{len(eligible)} scoped instincts; full set exceeds guidance budget. "
                "Use the catalog or explicitly selected parent guidance. Revision digest: " +
                digest([(row["id"], row["revision"]) for row in eligible]))
    for item in entries:
        if len("\n".join(rows + [item])) <= limit:
            rows.append(item)
    return "\n".join(rows)[:limit]


def session_guidance(store: Store, session: str, role: str, project: str,
                     query: str) -> tuple[str, dict | None]:
    """Deliver revised, scoped behavioral guidance once per checkpoint.

    A successful model turn must acknowledge the exact digest before
    suppressing repeated instructions. New or changed guidance is reloaded.
    """
    ident(session)
    instructions = guidance(store, role, project, query)
    fingerprint = digest([role, project, instructions])
    if store.get("learning_sessions", session, {}).get("fingerprint") == fingerprint:
        return "", None
    return instructions, {"fingerprint": fingerprint, "role": role,
                          "project": project}


def acknowledge_session_guidance(store: Store, session: str,
                                 receipt: dict | None) -> None:
    """Never acknowledge uncheckpointed guidance after an interrupted turn."""
    if receipt is None:
        return
    ident(session)
    if (set(receipt) != {"fingerprint", "role", "project"} or
            not re.fullmatch(r"[0-9a-f]{64}", receipt["fingerprint"]) or
            receipt["role"] not in ROLES or
            (receipt["project"] and ident(receipt["project"]) != receipt["project"])):
        raise ValueError("Invalid learning acknowledgement")
    store.put("learning_sessions", session, receipt)


def project_view(vault, project):
    """Obsidian projection; use the existing managed-view conflict policy."""
    from .project_memory import write_managed_view
    rows = ["# Behavioral guidance", "",
            "Generated from reviewed instincts; not scientific validation or authorization.", ""]
    for item in scoped_instincts(vault.store, project, limit=MAX_INSTINCTS, active_only=False):
        if item["project"] != project:
            continue
        rows.extend(["## " + item["name"], "",
                     "Role: " + item["role"] + " | " + ("active" if item["active"] else "retired"),
                     "Revision: " + item["revision"],
                     "Evidence: " + (", ".join(item["evidence"]) or "approved feedback"),
                     "Trigger: " + item["trigger"], "Action: " + item["action"], ""])
    path = (Path("Projects") / project / "_AMAZONIA" / "Instincts.md" if project
            else Path("Learning") / "Instincts.md")
    write_managed_view(vault, path, "instincts-" + digest(project)[:32],
                       ("\n".join(rows) + "\n").encode("utf-8"), project)
