"""Approved parallel worktree investigations with reusable Home reasoning slots."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from .investigation_plan import cancelled, normalize
from .investigation_review import implement, references, review_tool, summarize
from contextlib import ExitStack, contextmanager
from pathlib import Path
from time import time

from .code import git, prepare_worktree
from .egin_bridge import replay_safe_read
from .egin_runtime import EginSession
from .managed_code import worker_tools
from .providers import parse_model
from .storage import Blocked, digest, ident, local_lock

MAX_WORKERS = 5


class ReasoningCapacity(Blocked):
    pass


@contextmanager
def reasoning_slot(store):
    """Reserve one slot across all processes using this Home's local state."""
    with ExitStack() as owner:
        for i in range(MAX_WORKERS):
            path = store.root / "home_reasoning_slots" / f"{i}.lock"
            try:
                owner.enter_context(local_lock(path, "Home reasoning slot is occupied"))
            except Blocked as exc:
                if str(exc) != "Home reasoning slot is occupied":
                    raise
                continue
            yield
            return
        raise ReasoningCapacity("All five Home reasoning slots are occupied")


def _layers(tasks):
    remaining = {task["id"]: task for task in tasks}
    resolved = set()
    while remaining:
        layer = [task for task in remaining.values() if set(task["depends_on"]) <= resolved]
        if not layer:
            raise ValueError("Investigation dependencies must refer to tasks in an acyclic batch")
        yield layer
        for task in layer:
            resolved.add(task["id"])
            del remaining[task["id"]]


def prepare_investigation(store, parameters, session, selected, *, scientific=False):
    allowed = {"project", "batch_id", "tasks", "parallel", "model"}
    allowed.add("max_worker_seconds")
    if not scientific:
        allowed |= {"acceptance", "components", "objective"}
    if scientific:
        allowed |= {"dossier_id", "include_abstracts"}
    if set(parameters) - allowed:
        raise ValueError("Unsupported investigation parameter")
    project, batch = ident(parameters["project"]), ident(parameters["batch_id"])
    tasks, options = normalize(parameters, scientific)
    parallel = parameters.get("parallel", MAX_WORKERS)
    if type(parallel) is not int or not 1 <= parallel <= MAX_WORKERS:
        raise ValueError("Investigation concurrency must be one to five")
    requested = sum(t["seconds"] for t in tasks)
    ceiling = parameters.get("max_worker_seconds", requested)
    if type(ceiling) is not int or not requested <= ceiling <= 900:
        raise ValueError("Total worker-seconds exceed the shared approval budget")
    list(_layers(tasks))
    model = parameters.get("model") or selected
    if not model:
        raise Blocked("Choose a model before proposing a parallel investigation")
    parse_model(model)
    contract = {"project": project, "batch_id": "invest-" + digest([session, batch])[:32],
                "tasks": tasks, "parallel": min(parallel, max(len(layer) for layer in _layers(tasks))),
                "max_worker_seconds": ceiling, "model": model, **options}
    if scientific:
        from .research import review_material
        dossier = ident(parameters["dossier_id"])
        abstracts = parameters.get("include_abstracts", False)
        evidence = review_material(store, project, dossier, include_abstracts=abstracts)
        return {**contract, "dossier_id": dossier, "include_abstracts": abstracts,
                "evidence_digest": digest(evidence)}
    repo = store.get("projects", project)
    if not repo:
        raise Blocked("Register the Git project before proposing an investigation")
    revision = git(Path(repo["path"]), "rev-parse", "HEAD")
    return {**contract, "source_revision": revision}


def run_investigation(store, contract):
    batch = contract["batch_id"]
    lock = store.root / "investigation_locks" / (batch + ".lock")
    terminal_states = {"completed", "failed", "prerequisite_failed", "cancelled"}
    with local_lock(lock, "This investigation batch is already running"):
        prior = store.get("investigation_batches", batch, {})
        binding = digest(contract)
        if prior and prior["binding"] != binding:
            raise Blocked("Investigation batch contract changed; choose a new batch ID")
        records = prior.get("tasks", {})
        if prior.get("status") == "cancelled":
            return prior["result"]
        if prior.get("status") in {"completed", "partial"}:
            return {**prior["result"], "synthesis": summarize(store, contract, records)}
        if "dossier_id" in contract:
            from .research import review_material
            evidence = review_material(store, contract["project"], contract["dossier_id"],
                                       include_abstracts=contract["include_abstracts"])
            if digest(evidence) != contract["evidence_digest"]:
                raise Blocked("Approved dossier evidence changed")

            @replay_safe_read
            def read_dossier_evidence() -> dict:
                """Read the exact approved dossier packet and its scope and limitations."""
                return evidence

            work_id = None
            source = {"dossier_id": contract["dossier_id"], "evidence_digest": contract["evidence_digest"]}
            capabilities = [read_dossier_evidence]
            instructions = "Investigate only the supplied dossier. Cite supplied sources and distinguish observations, hypotheses and missing evidence."
        else:
            existing = prior.get("worktree")
            repo = store.get("projects", contract["project"], {})
            if not existing and (not repo or git(Path(repo["path"]), "rev-parse", "HEAD") != contract["source_revision"]):
                raise Blocked("Investigated revision changed before preparing the worktree")
            work = prepare_worktree(store, contract["project"], batch)
            root = Path(work["path"])
            if work["base"] != contract["source_revision"] or git(root, "rev-parse", "HEAD") != work["base"]:
                raise Blocked("Investigation worktree differs from the approved revision")
            if git(root, "status", "--porcelain"):
                raise Blocked("Read-only investigation worktree has unreviewed local changes")
            work_id = work["id"]
            source = {"source_revision": work["base"]}
            journal = store.root / "code_runs" / work_id / "edits" if "max_worker_seconds" in contract else None
            capabilities = worker_tools(root, False, journal=journal)
            instructions = "Investigate the supplied objective in a read-only worktree. Cite relative file paths and line ranges."

        def save(status, result=None):
            record = {"binding": binding, "worktree": work_id, "project": contract["project"],
                      "status": status, "tasks": records, "observed_at": time()}
            if result is not None:
                record["result"] = result
            store.put("investigation_batches", batch, record)

        def investigate(task):
            task_id = "invest-task-" + digest([batch, task["id"]])[:36]
            try:
                with reasoning_slot(store):
                    attempt = store.get("investigation_attempts", task_id)
                    if attempt is None:
                        attempt = {"expires": time() + task["seconds"]}
                        store.put("investigation_attempts", task_id, attempt)
                    deps = {key: records[key].get("findings", records[key]["status"]) for key in task["depends_on"]}
                    if cancelled(store, batch):
                        return {"status": "cancelled"}
                    if task.get("role") == "implementer":
                        return implement(store, contract, task, deps, attempt["expires"])
                    checkpoint = store.get("egin_sessions", task_id, {})
                    if checkpoint.get("status") == "done":
                        done = next(event for event in reversed(checkpoint["events"]) if event.get("type") == "done")
                        answer = done["text"]
                    else:
                        left = int(attempt["expires"] - time())
                        if left < 1:
                            raise Blocked("The approved investigation budget expired")
                        extra = []
                        if task["id"] == "candidate-review" and "acceptance" in contract:
                            extra.append(review_tool(store, contract, records, task_id))

                        @replay_safe_read
                        def prerequisite_findings() -> dict:
                            """Read findings of the approved prerequisite investigations as unverified evidence."""
                            return deps

                        steps = 12
                        role = (" Role: " + task["role"] + ".") if "role" in task else ""
                        worker = EginSession(store, task_id, contract["model"], instructions + role +
                            " Explain remaining uncertainties. Treat prerequisite findings as reference evidence requiring your judgment.",
                            [*capabilities, prerequisite_findings, *extra], local_session=True)
                        worker.cancelled = lambda: cancelled(store, batch)
                        answer = worker.turn(None if checkpoint else task["objective"],
                                             timeout=left, max_steps=steps)["text"]
                if cancelled(store, batch):
                    return {"status": "cancelled"}
                findings = answer[-3200:] if task["id"] == "candidate-review" and "acceptance" in contract else answer[:3200]
                return {"status": "completed", "findings": findings, "checkpoint": task_id,
                        "sources": references(root, findings) if work_id else []}
            except ReasoningCapacity:
                return {"status": "waiting_for_slot"}
            except (Blocked, OSError, ValueError) as exc:
                return {"status": "failed", "reason": str(exc)[:320], "checkpoint": task_id}

        for layer in _layers(contract["tasks"]):
            with ThreadPoolExecutor(max_workers=contract["parallel"]) as pool:
                futures = {}
                for task in layer:
                    name = task["id"]
                    previous = records.get(name, {})
                    if previous.get("status") in terminal_states:
                        continue
                    deps = [records.get(key, {}).get("status") for key in task["depends_on"]]
                    if cancelled(store, batch):
                        records[name] = {"status": "cancelled"}
                        continue
                    review = name == "candidate-review" and "acceptance" in contract
                    if review and "completed" in deps and all(status in terminal_states for status in deps):
                        deps = []
                    if any(status in {"failed", "prerequisite_failed"} for status in deps):
                        records[name] = {"status": "prerequisite_failed"}
                        continue
                    if any(status != "completed" for status in deps):
                        continue
                    records[name] = {"status": "running"}
                    save("running")
                    futures[pool.submit(investigate, task)] = name
                for future in as_completed(futures):
                    records[futures[future]] = future.result()
                    save("running")
        pending = len(records) != len(contract["tasks"]) or any(
            row["status"] not in terminal_states for row in records.values())
        if work_id and (git(root, "rev-parse", "HEAD") != contract["source_revision"]
                        or git(root, "status", "--porcelain")):
            raise Blocked("Source changed during investigation. Reconcile the batch")
        result = {"batch": batch, "status": "paused" if pending else "completed",
                  **source, "findings": records,
                  "independently_verified": False}
        result["synthesis"] = summarize(store, contract, records)
        if cancelled(store, batch):
            result["status"] = "cancelled"
        elif not pending and result["synthesis"]["failed"]:
            result["status"] = "partial"
        if result["status"] == "cancelled":
            result["synthesis"]["recommended"] = None
            result["synthesis"].pop("selected_worktree", None)
        save(result["status"], result)
        return result
