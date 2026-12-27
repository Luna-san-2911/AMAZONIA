"""Scoped, versioned scientific methods with explicit review dates.

Method knowledge stays in the Home Store/Obsidian vault, never Entire or a
code repository. A passed code test is technical evidence only, not scientific
validation. All writes are made through the existing approved action gateway.
"""
from __future__ import annotations

import time
from pathlib import Path

from .storage import Blocked, Store, atomic_bytes, contained, digest, ident

MAX_METHODS_PER_LIST = 30
MAX_REVIEW_DAYS = 180


def _key(project: str, method: str) -> str:
    return "m-" + digest([ident(project), ident(method)])[:40]


def _text(value: str, field: str, max_chars: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > max_chars:
        raise ValueError(f"{field} must be nonempty and at most {max_chars} characters")
    return value.strip()


def _technical_evidence(store: Store, project: str, proposal_id: str) -> bool:
    """Only a completed, independently tested Egin worktree counts as a test."""
    if not proposal_id:
        return False
    proposal = store.get("proposals", ident(proposal_id))
    if not proposal or proposal.get("status") != "completed":
        return False
    params, result = proposal.get("parameters", {}), proposal.get("result")
    if not isinstance(result, dict):
        return False
    if proposal.get("action") == "test_worktree":
        work = store.get("worktrees", params.get("key", ""))
        return (bool(work) and work.get("project") == project
                and result.get("passed") is True
                and bool(result.get("evidence")))
    if proposal.get("action") == "code_task":
        preflight = result.get("preflight")
        return (params.get("project") == project
                and isinstance(preflight, dict)
                and preflight.get("passed") is True
                and bool(preflight.get("evidence")))
    return False


def scope_applies(saved_scope: str, requested_scope: str) -> bool:
    """Require an explicit exact match: no speculative biology/ploidy expansion."""
    return (isinstance(saved_scope, str) and isinstance(requested_scope, str)
            and bool(saved_scope.strip())
            and saved_scope.strip() == requested_scope.strip())


def validate_method_request(store: Store, parameters: dict) -> dict:
    """Validate new method claims before asking the operator for approval."""
    required = {"project", "method", "title", "scope", "procedure",
                "limitations", "source_dossier"}
    optional = {"review_interval_days", "validation_proposal"}
    if not isinstance(parameters, dict) or not required <= parameters.keys() or not set(parameters) <= required | optional:
        raise ValueError("Method registration requires explicit scope, sources, procedure and limitations")
    request = {**parameters}
    request.setdefault("review_interval_days", 30)
    request.setdefault("validation_proposal", "")
    project, method, dossier_id = map(ident, (
        request["project"], request["method"], request["source_dossier"]))
    for field, limit in (("title", 120), ("scope", 500),
                         ("procedure", 5000), ("limitations", 1500)):
        request[field] = _text(request[field], field, limit)
    interval = request["review_interval_days"]
    if type(interval) is not int or not 7 <= interval <= MAX_REVIEW_DAYS:
        raise ValueError("Review interval must be 7-180 days")
    source = store.get("research_dossiers", dossier_id)
    if (not isinstance(source, dict)
            or not isinstance(source.get("request"), dict)
            or source["request"].get("project") != project):
        raise Blocked("A project-scoped research dossier must exist before method registration")
    if not scope_applies(source["request"].get("scope", ""), request["scope"]):
        raise Blocked("Method applicability must exactly match approved dossier species/ploidy/data scope")
    validation = request["validation_proposal"]
    if validation:
        ident(validation)
        if (source.get("status") != "metadata_collected" or not source.get("records")
                or type(source.get("observed_at")) not in (int, float)
                or not 0 <= time.time() - source["observed_at"] <= interval * 86400
                or not _technical_evidence(store, project, validation)):
            raise Blocked("Method needs fresh scientific sources and independently passing code tests")
    return request


def record_method(store: Store, vault_root: Path, *, project: str, method: str,
                  title: str, scope: str, procedure: str, limitations: str,
                  source_dossier: str, review_interval_days: int = 30,
                  validation_proposal: str = "") -> dict:
    """Save an operator-approved method revision with provenance and applicability.

    A source dossier alone is metadata, NOT proof of biological validity.
    Implementation-ready requires a fresh, completed literature dossier and
    a separate, successful technical test receipt; human review is required
    by Actions.execute. Biological QC remains an independent requirement.
    """
    request_fields = validate_method_request(store, {
        "project": project, "method": method, "title": title, "scope": scope,
        "procedure": procedure, "limitations": limitations,
        "source_dossier": source_dossier, "review_interval_days": review_interval_days,
        "validation_proposal": validation_proposal,
    })
    project, method, source_dossier = (
        request_fields["project"], request_fields["method"], request_fields["source_dossier"])
    title, scope = request_fields["title"], request_fields["scope"]
    procedure, limitations = request_fields["procedure"], request_fields["limitations"]

    source = store.get("research_dossiers", source_dossier)
    if (not isinstance(source, dict) or not isinstance(source.get("request"), dict)
            or source["request"].get("project") != project):
        raise Blocked("Method requires an existing project-scoped approved research dossier")
    state = "implementation_ready" if validation_proposal else "candidate"
    request = {
        "project": project, "method": method, "title": title, "scope": scope,
        "procedure": procedure, "limitations": limitations,
        "source_dossier": source_dossier, "review_interval_days": review_interval_days,
        "validation_proposal": validation_proposal, "state": state,
    }
    revision = digest(request)
    key = _key(project, method)
    vault_root = Path(vault_root).expanduser().resolve()
    vault_root.mkdir(parents=True, exist_ok=True)
    note = contained(vault_root, Path("Projects") / project / "Methods" /
                     (method + "-" + revision[:12] + ".md"))
    citations = []
    for row in source.get("records", [])[:12]:
        title_part = str(row.get("title") or "Untitled").replace("\n", " ")[:120]
        identifier = str(row.get("doi") or row.get("url") or "").replace("\n", " ")[:200]
        if identifier:
            citations.append(f"- {title_part}: {identifier}")
    content = ("\n".join([
        "# Method: " + title, "", "Project: " + project, "Method ID: " + method,
        "Revision: " + revision, "State: " + state,
        "Applicability: " + scope, "Source dossier: " + source_dossier,
        "Validated code action: " + (validation_proposal or "none"),
        "Technical test does not establish scientific correctness.",
        "", "## Procedure", "", procedure, "", "## Limitations", "",
        limitations, "", "## Research references", "",
        *(citations or ["- No source identifiers recorded"]),
        "", "## Re-review policy", "",
        f"Review interval: {review_interval_days} days",
        "Recheck earlier if important new evidence, new species/ploidy or changed methods emerge.",
        ""
    ])).encode("utf-8")
    with store.transaction("method-" + digest([project, method])[:24]):
        old = store.get("methods", key)
        if old and old["revision"] == revision:
            if old["request"] != request:
                raise Blocked("Method revision collision")
            return {"project": project, "method": method, "revision": revision,
                    "state": old["state"], "existing": True}
        if note.exists() and (note.is_symlink() or note.read_bytes() != content):
            raise Blocked("Conflicting scientific method note; reconcile first")
        if not note.exists():
            atomic_bytes(note, content)
        record = {**request, "request": request, "revision": revision,
                  "reviewed_at": time.time(), "source_observed_at": source["observed_at"],
                  "note": str(note.relative_to(vault_root)),
                  "scientifically_validated": False}
        store.put("method_revisions", "v-" + revision, record)
        store.put("methods", key, record)
    return {"project": project, "method": method, "revision": revision,
            "state": state, "existing": False, "note": record["note"]}


def _status(record: dict, now: float | None = None) -> dict:
    current = time.time() if now is None else now
    due = record["reviewed_at"] + record["review_interval_days"] * 86400
    source_age_due = (current >= record["source_observed_at"]
                      + record["review_interval_days"] * 86400)
    overdue = current >= due or source_age_due
    return {**record, "review_due_at": min(due, record["source_observed_at"] + record["review_interval_days"] * 86400),
            "review_due": overdue,
            "reuse_allowed": record["state"] == "implementation_ready" and not overdue}


def get_method(store: Store, project: str, method: str) -> dict:
    row = store.get("methods", _key(project, method))
    if not row:
        raise Blocked("No registered method in this project")
    return _status(row)


def list_methods(store: Store, project: str) -> list[dict]:
    ident(project)
    matches = []
    for row in store.items("methods"):
        if row["project"] != project:
            continue
        item = _status(row)
        matches.append({key: item[key] for key in (
            "method", "title", "scope", "state", "revision", "review_due",
            "review_due_at", "reuse_allowed", "source_dossier")})
    return sorted(matches, key=lambda x: x["method"])[:MAX_METHODS_PER_LIST]


def approved_method(store: Store, project: str, method: str, revision: str, scope: str) -> dict:
    """The approved method revision for exactly the approved scope (also run in preflight)."""
    selected = reusable_method(store, project, method, revision)
    if not scope_applies(selected["scope"], scope):
        raise Blocked("Method scope changed after approval")
    return selected


def reusable_method(store: Store, project: str, method: str,
                    revision: str = "") -> dict:
    result = get_method(store, project, method)
    if revision and result["revision"] != revision:
        raise Blocked("Method was revised since the approval; review the new revision")
    if not result["reuse_allowed"]:
        raise Blocked("Method is untested or its literature review is due; request Scout review")
    return result
