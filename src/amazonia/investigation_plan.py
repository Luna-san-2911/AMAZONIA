"""Freeze a small dependency graph and any candidate-edit permissions before approval."""
from dataclasses import dataclass

from .budgets import coding_budget
from .resume_rules import INVESTIGATIONS
from .storage import Blocked, digest, ident
from .workspace_paths import verify_path_list

ROLES = {"explorer", "implementer", "tester", "reviewer", "researcher",
         "infrastructure", "scientific_reviewer", "performance"}


@dataclass(frozen=True)
class Candidate:
    batch: str
    revision: str
    deadline: float


def components(parameters):
    """Expand intersecting source scopes into a minimal set of independent reads."""
    paths = verify_path_list(parameters.get("components"))
    goal = parameters.get("objective")
    if not paths or not isinstance(goal, str) or not goal.strip() or len(goal) > 2400:
        raise ValueError("Supply an objective and relative components, or explicit tasks")
    roots = []
    for path in sorted(set(paths), key=lambda x: (len(x), x)):
        if not any(path == root or path.startswith(root + "/") for root in roots):
            roots.append(path)
    if len(roots) > 4:
        raise ValueError("Group related components into at most four scopes")
    tasks = [{"id": "source-" + str(i), "role": "explorer", "objective": goal + "\nFocus on " + path}
             for i, path in enumerate(roots, 1)]
    if len(tasks) > 1:
        tasks.append({"id": "synthesis", "role": "reviewer", "depends_on": [t["id"] for t in tasks],
                      "objective": goal + "\nRead prerequisite findings, check source claims and reconcile conflicts."})
    return tasks


def normalize(parameters, scientific):
    explicit = parameters.get("tasks")
    if explicit is not None and ("components" in parameters or "objective" in parameters):
        raise ValueError("Choose an explicit task graph or component decomposition")
    raw = explicit if explicit is not None else components(parameters)
    if not isinstance(raw, list) or not 1 <= len(raw) <= 5:
        raise ValueError("Provide one to five temporary investigations")
    tasks, names, seen = [], set(), set()
    for row in raw:
        if not isinstance(row, dict) or set(row) - {"id", "objective", "depends_on", "seconds", "role"}:
            raise ValueError("Invalid investigation task")
        name, goal = ident(row["id"]), row["objective"]
        role = row.get("role", "researcher" if scientific else "explorer")
        if role not in ROLES or scientific and role not in {"researcher", "reviewer", "scientific_reviewer"}:
            raise ValueError("Invalid role for the approved evidence source")
        if not isinstance(goal, str) or not 1 <= len(goal.strip()) <= 3000:
            raise ValueError("Provide a bounded investigation objective")
        seconds, deps = row.get("seconds", 90), row.get("depends_on", [])
        if type(seconds) is not int or not 10 <= seconds <= 180:
            raise ValueError("Each investigation requires a 10-180 second budget")
        if not isinstance(deps, list) or len(deps) > 4 or len(set(deps)) != len(deps):
            raise ValueError("Invalid investigation dependencies")
        signature = (role, " ".join(goal.casefold().split()), tuple(sorted(deps)))
        if signature in seen or name in names:
            raise ValueError("Investigation task IDs and objectives must be distinct")
        names.add(name)
        seen.add(signature)
        tasks.append({"id": name, "objective": goal, "role": role, "seconds": seconds,
                      "depends_on": [ident(dep) for dep in deps]})
    implementers = [t for t in tasks if t["role"] == "implementer"]
    checks = parameters.get("acceptance")
    if not implementers:
        if checks is not None:
            raise ValueError("Only implementation candidates have a writable acceptance contract")
        return tasks, {}
    if len(tasks) >= 5 or "candidate-review" in names:
        raise ValueError("Leave one worker slot for independent candidate review")
    allowed = {"preflight_tests", "verification_paths", "preflight_timeout", "reproduction_test"}
    if not isinstance(checks, dict) or set(checks) - allowed or not checks.get("preflight_tests"):
        raise ValueError("Implementation requires one shared approved acceptance suite")
    options = {"preflight_timeout": 30, **checks}
    for task in implementers:
        coding_budget(write=True, timeout=task["seconds"], max_preflight_repairs=0, **options)
    tasks.append({"id": "candidate-review", "role": "reviewer", "seconds": 90,
                  "depends_on": [t["id"] for t in implementers],
                  "objective": "Read candidate_evidence for each passing candidate. Compare complete patches "
                               "against their objectives and independent tests. Reject regressions. End with "
                               "RECOMMEND <task-id> on its own line or NO RECOMMENDATION."})
    return tasks, {"acceptance": options}


def cancelled(store, batch):
    return bool(store.get("investigation_cancellations", batch))


def cancel(store, session, proposal):
    row = store.get("proposals", ident(proposal), {})
    if (row.get("session") != ident(session) or row.get("action") not in INVESTIGATIONS
            or row.get("status") not in {"executing", "completed", "needs_reconciliation"}
            or row.get("fingerprint") != digest({k: row[k] for k in ("action", "parameters", "session")})):
        raise Blocked("Select an approved investigation in this conversation")
    key = row["parameters"]["batch_id"]
    if store.get("investigation_batches", key, {}).get("status") in {"completed", "partial", "cancelled"}:
        raise Blocked("Investigation has already finished")
    store.put("investigation_cancellations", key, {"proposal": proposal})
    return {"batch": key, "status": "cancellation_requested"}
