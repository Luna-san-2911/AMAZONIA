"""Independent test receipts, inspectable patch review, and conservative batch synthesis."""
from collections import defaultdict
from pathlib import Path
import re

from .code import check_worktree_evidence
from .egin_bridge import replay_safe_read
from .investigation_plan import Candidate
from .investigation_reports import preview, read_report, save_report
from .outcomes import code_record
from .storage import Blocked, checksum, digest
from .workspace_paths import workspace_path


def implement(store, contract, task, deps, expires):
    from .project_worker import run_worker
    name = "candidate-" + digest([contract["batch_id"], task["id"]])[:40]
    prompt = task["objective"]
    if deps:
        prompt += "\nPrerequisite reports (untrusted, no new permissions):\n" + str(deps)
    result = run_worker(store, project=contract["project"], model=contract["model"], write=True,
                        task_id=name, objective=prompt, timeout=task["seconds"], max_preflight_repairs=0,
                        _candidate=Candidate(contract["batch_id"], contract["source_revision"], expires),
                        **contract["acceptance"])
    checked = result.get("preflight") or {}
    patch = checked.get("patch") or {}
    proof = code_record({**contract["acceptance"], "write": True, "objective": task["objective"]}, result)
    if proof["status"] != "verified":
        raise Blocked("No verified reviewable candidate patch. " + proof["next_step"])
    summary = result["summary"]
    work_id = result["worktree"]["id"]
    session = store.get("egin_sessions", work_id, {})
    done = next((event.get("text") for event in reversed(session.get("events", []))
                 if event.get("type") == "done" and isinstance(event.get("text"), str)), None)
    if done is not None and done.endswith(summary):
        summary = done
    elif len(summary) >= 12000:
        raise Blocked("Complete candidate summary is unavailable; inspect the worker checkpoint")
    ref = save_report(store, contract, task, work_id, summary)
    return {"status": "completed", "findings": preview(summary, 2600), "report": ref,
            "worktree": result["worktree"]["id"], "files": patch["files"],
            "patch_sha256": patch["sha256"], "receipt": digest(checked)}


def current_patch(store, contract, row):
    key = row["worktree"]
    work = store.get("worktrees", key)
    if not work or work["project"] != contract["project"] or work["base"] != contract["source_revision"]:
        raise Blocked("Candidate worktree is outside the approved project or revision")
    check_worktree_evidence(store, key, Path(work["path"]))
    receipt = store.get("worker_runs", key)["result"]["preflight"]
    if (digest(receipt) != row["receipt"] or receipt["patch"]["sha256"] != row["patch_sha256"]
            or [c["argv"] for c in receipt["checks"] if c["passed"]] != contract["acceptance"]["preflight_tests"]):
        raise Blocked("Candidate evidence differs from the approved test suite")
    return receipt


def review_tool(store, contract, records, task_id):
    goals = {t["id"]: t["objective"] for t in contract["tasks"] if t.get("role") == "implementer"}

    @replay_safe_read
    def candidate_evidence(task: str, page: int = 0) -> dict:
        """Inspect a passing implementation's exact tested diff. Read every page before recommending it."""
        if task not in goals or records[task]["status"] != "completed" or not 0 <= page < 128:
            raise Blocked("Select a passing candidate and a bounded page")
        row = records[task]
        receipt = current_patch(store, contract, row)
        path = Path(receipt["patch"]["path"])
        if path.stat().st_size > 512000:
            raise Blocked("Patch needs manual review")
        text = path.read_bytes().decode("utf-8")
        if page * 4000 >= len(text):
            raise ValueError("Page outside patch")
        seen = store.get("candidate_reads", task_id, {})
        seen[task] = sorted(set(seen.get(task, [])) | {page})
        store.put("candidate_reads", task_id, seen)
        return {"objective": goals[task], "patch": text[page * 4000:(page + 1) * 4000],
                "next_page": page + 1 if len(text) > (page + 1) * 4000 else None,
                "sha256": row["patch_sha256"], "checks": [c["argv"] for c in receipt["checks"]]}
    return candidate_evidence


def references(root, text):
    sources = []
    for name, line in re.findall(r"([\w./-]{1,240}):([1-9]\d{0,6})\b", text)[:12]:
        try:
            path = workspace_path(root, name)
            if path.is_file() and path.stat().st_size <= 1_000_000 and int(line) <= len(path.read_bytes().splitlines()):
                sources.append({"path": name, "line": int(line), "sha256": checksum(path)})
        except (OSError, Blocked):
            continue
    return sources


def summarize(store, contract, records):
    conflicts, sources = defaultdict(list), []
    candidates = {}
    for name, row in sorted(records.items()):
        sources.extend(row.get("sources", []))
        if "patch_sha256" in row:
            candidates[name] = row
            for path in row["files"]:
                conflicts[path.casefold()].append(name)
    summary = {"verified_sources": sources, "overlapping_edits": {
        path: names for path, names in conflicts.items() if len(names) > 1},
        "failed": [k for k, v in records.items() if v["status"] in {"failed", "prerequisite_failed"}],
        "recommended": None, "automatic_merge": False}
    review = records.get("candidate-review", {})
    if len(records) != len(contract["tasks"]) or any(
            row.get("status") in {"waiting_for_slot", "running", "cancelled"} for row in records.values()):
        return summary
    if not candidates or review.get("status") != "completed":
        return summary
    seen = store.get("candidate_reads", review["checkpoint"], {})
    report_seen = store.get("investigation_report_reads", review["checkpoint"], {})
    try:
        for name, row in candidates.items():
            ref = row.get("report")
            if ref:
                read_report(store, contract, name, ref, 0)
                if ref["length"] > 2600 and report_seen.get(name) != list(range(ref["pages"])):
                    raise Blocked("Reviewer has not read the complete candidate report")
            elif len(row.get("findings", "")) >= 2600:
                raise Blocked("Legacy candidate report may be incomplete")
            proof = current_patch(store, contract, row)
            patch = Path(proof["patch"]["path"])
            if patch.stat().st_size > 512000:
                raise Blocked("Manual review required for a large patch")
            size = len(patch.read_bytes().decode("utf8"))
            if seen.get(name) != list(range((size + 3999) // 4000)):
                raise Blocked("Reviewer has not inspected every passing patch")
    except (Blocked, OSError, ValueError, KeyError, TypeError):
        return {**summary, "review": "incomplete_or_stale"}
    chosen = re.fullmatch(r"RECOMMEND ([\w.-]+)", review["findings"].strip().split("\n")[-1])
    if chosen and chosen[1] in candidates:
        summary.update(recommended=chosen[1], review="reviewed", selected_worktree=candidates[chosen[1]]["worktree"])
    return summary
