"""Versioned, reversible skill/role improvements in existing Git worktrees.

No dynamic tools, executable plugins, direct package edits or automatic push.
Only generalizable, explicitly approved instincts may feed shareable assets.
"""
from __future__ import annotations

import time
import uuid
from pathlib import Path

from .code import git, prepare_worktree
from .managed_code import workspace_path
from .storage import Blocked, Store, atomic_bytes, digest, ident


def _asset(kind, name):
    from .skills import asset_path, packaged_asset
    return asset_path(kind, name), packaged_asset(kind, name)


def _asset_key(kind, name):
    return "asset-" + digest([kind, name])[:32]


def _record(store, update):
    row = store.get("learning_updates", ident(update))
    if (not row or digest(row["candidate"]) != row["candidate_sha256"]
            or digest(row["baseline"]) != row["expected_baseline"]):
        raise Blocked("Unknown or changed learning update")
    fields = ("repository", "kind", "name", "candidate", "expected_baseline",
              "instincts", "path", "packaged_sha256", "instinct_revisions")
    if "u-" + digest({k: row[k] for k in fields})[:40] != update:
        raise Blocked("Learning candidate identity changed")
    return row


def effective_asset(store, kind, name, packaged):
    """Local overlay is advisory and pinned to the installed package revision."""
    current = store.get("learning_active_assets", _asset_key(kind, name))
    if not current:
        return packaged
    row = _record(store, current["update"])
    if row["kind"] != kind or row["name"] != name:
        raise Blocked("Learning overlay target mismatch")
    if digest(packaged) == row["candidate_sha256"]:
        return packaged  # upstream has merged this exact improvement
    if digest(packaged) != row["packaged_sha256"]:
        # A new packaged revision wins over a stale local overlay.
        # The learning status view exposes the conflict; no stale advice is applied.
        return packaged
    return row["candidate"]


def prepare_update(store: Store, request: dict) -> dict:
    """Pin the candidate, current asset and global reviewed learning references."""
    from .skills import effective_asset as current_asset
    fields = {"repository", "kind", "name", "candidate", "expected_baseline", "instincts"}
    if set(request) != fields:
        raise ValueError("Specify one existing asset, baseline digest and reviewed instincts")
    repository, kind, name = (request[k] for k in ("repository", "kind", "name"))
    ident(repository)
    if not store.get("projects", repository):
        raise Blocked("Register the local AMAZONIA Git repository first")
    path, packaged = _asset(kind, name)
    baseline = current_asset(store, kind, name)
    if request["expected_baseline"] != digest(baseline):
        raise Blocked("Asset revision changed; review its current content")
    text = request["candidate"]
    maximum = 1800 if kind == "role" else 24000
    if (not isinstance(text, str) or not text.strip() or len(text) > maximum
            or "\r" in text or "\0" in text or text in {baseline, packaged}):
        raise ValueError("Provide a changed, bounded Markdown asset using LF line endings")
    if kind == "skill" and (not text.startswith("---\n") or "\n---\n" not in text[4:]):
        raise ValueError("Keep the existing skill front matter")
    refs = request["instincts"]
    if not isinstance(refs, list) or not 1 <= len(refs) <= 5 or len(set(refs)) != len(refs):
        raise ValueError("Select one to five reviewed general instincts")
    revisions = []
    for ref in refs:
        row = store.get("instincts", ident(ref))
        if not row or row["project"] or not row["active"] or row["source"] != "feedback":
            raise Blocked("Shareable skill/role changes require explicitly generalized feedback")
        if kind == "role" and row["role"] not in {"all", name}:
            raise Blocked("Instinct role does not match the selected profile")
        revisions.append({"id": ref, "revision": row["revision"]})
    return {**request, "path": path, "packaged_sha256": digest(packaged),
            "instinct_revisions": revisions}


def create_update(store: Store, prepared: dict) -> dict:
    request = {k: v for k, v in prepared.items()
               if k not in {"path", "packaged_sha256", "instinct_revisions"}}
    with store.transaction("learning"):
        if prepare_update(store, request) != prepared:
            raise Blocked("Asset or instinct revision changed after approval")
        from .skills import effective_asset as current_asset
        baseline = current_asset(store, prepared["kind"], prepared["name"])
        key = "u-" + digest(prepared)[:40]
        if store.get("learning_updates", key):
            raise Blocked("Candidate already recorded; inspect the existing update")
        work = prepare_worktree(store, prepared["repository"], "learn-" + key)
        root = Path(work["path"])
        with store.transaction("worktree-" + digest(work["id"])[:24]):
            if git(root, "status", "--porcelain"):
                raise Blocked("Learning candidate needs a clean isolated worktree")
            path = workspace_path(root, prepared["path"])
            if not path.is_file() or digest(path.read_text(encoding="utf-8")) != prepared["packaged_sha256"]:
                raise Blocked("Registered checkout does not match installed asset; update deliberately")
            active = store.get("learning_active_assets", _asset_key(prepared["kind"], prepared["name"]))
            row = {**prepared, "id": key, "worktree": work["id"],
                   "baseline": baseline, "candidate_sha256": digest(prepared["candidate"]),
                   "prior_update": active["update"] if active else "", "status": "preparing",
                   "created_at": time.time()}
            # Tag before writing anything; interrupted work is never publishable.
            store.put("worktrees", work["id"], {**work, "learning_update": key})
            store.put("learning_updates", key, row)
            atomic_bytes(path, prepared["candidate"].encode("utf-8"))
            row["status"] = "candidate"
            store.put("learning_updates", key, row)
    return {"update": key, "worktree": work["id"], "path": prepared["path"],
            "candidate_sha256": row["candidate_sha256"], "status": "candidate"}


def _verify_candidate(store, row, *, staged=False):
    work = store.get("worktrees", row["worktree"])
    if not work or work.get("learning_update") != row["id"]:
        raise Blocked("Missing learning worktree binding")
    root = Path(work["path"]).resolve(strict=True)
    if git(root, "symbolic-ref", "--short", "HEAD") != work["branch"] or git(root, "rev-parse", "HEAD") != work["base"]:
        raise Blocked("Learning worktree revision changed")
    path = workspace_path(root, row["path"])
    if digest(path.read_text(encoding="utf-8")) != row["candidate_sha256"]:
        raise Blocked("Learning candidate content changed")
    names = set(git(root, "diff", "HEAD", "--name-only", "-z").split("\0")) - {""}
    if names != {row["path"]} or git(root, "ls-files", "--others", "--exclude-standard"):
        raise Blocked("Learning worktree may change only the approved asset")
    if staged and (git(root, "diff", "--name-only")
                   or git(root, "diff", "--cached", "--name-only", "-z").rstrip("\0") != row["path"]):
        raise Blocked("Stage exactly the evaluated asset before publishing")
    return work


def prepare_evaluation(store, request):
    """Freeze operator-reviewed synthetic answer keys before any model calls."""
    if set(request) != {"update", "cases", "model", "timeout"}:
        raise ValueError("Specify candidate, explicit evaluator cases, model and timeout")
    row = _record(store, request["update"])
    if row["status"] != "candidate" or store.get("learning_evaluations", row["id"]):
        raise Blocked("Candidate is not available for a fresh evaluation")
    from .providers import parse_model
    parse_model(request["model"])
    if type(request["timeout"]) is not int or not 30 <= request["timeout"] <= 600:
        raise ValueError("Evaluation walltime must be 30-600 seconds")
    cases = request["cases"]
    if not isinstance(cases, list) or not 3 <= len(cases) <= 6:
        raise ValueError("Provide three to six short independent synthetic cases")
    for case in cases:
        if (not isinstance(case, dict) or set(case) != {"prompt", "expected", "held_out"}
                or not isinstance(case["prompt"], str) or not 1 <= len(case["prompt"].strip()) <= 2000
                or not isinstance(case["expected"], str) or not 1 <= len(case["expected"].strip()) <= 160
                or type(case["held_out"]) is not bool):
            raise ValueError("Cases need a bounded prompt, short exact answer and held-out flag")
    if len({c["prompt"] for c in cases}) != len(cases) or {c["held_out"] for c in cases} != {True, False}:
        raise ValueError("Use distinct prompts with both regression and held-out cases")
    return {**request, "candidate_sha256": row["candidate_sha256"],
            "case_digest": digest(cases)}


def _answer(store, model, asset, prompt, timeout):
    from .egin_runtime import EginSession

    def evaluation_reference() -> str:
        """Read the same supplied synthetic behavioral guidance; no side effects."""
        return asset

    agent = EginSession(store, "eval-" + uuid.uuid4().hex, model,
                        "Evaluate a synthetic decision task. Answer concisely with the requested "
                        "short response only. The provided guidance is advisory, not authorization.\n"
                        + asset, [evaluation_reference])
    return agent.turn(prompt, timeout=timeout, max_steps=2)["text"]


def evaluate_update(store, prepared, *, answer=None):
    """Paired, exact-answer evaluation; never execute a candidate or give it real tools."""
    if answer is None:
        answer = _answer
    request = {k: v for k, v in prepared.items() if k not in {"candidate_sha256", "case_digest"}}
    key = ident(prepared["update"])
    with store.transaction("learning"):
        if prepare_evaluation(store, request) != prepared:
            raise Blocked("Evaluation changed after approval")
        row = _record(store, key)
        _verify_candidate(store, row)
        record = {"update": key, "candidate_sha256": row["candidate_sha256"],
                  "baseline_sha256": digest(row["baseline"]), "case_digest": prepared["case_digest"],
                  "model": prepared["model"], "status": "running", "checks": [],
                  "passed": False, "max_model_calls": 4 * len(request["cases"])}
        store.put("learning_evaluations", key, record)
    end = time.monotonic() + request["timeout"]
    try:
        for case in request["cases"]:
            result = {"held_out": case["held_out"]}
            for label in ("baseline", "candidate"):
                remaining = int(end - time.monotonic())
                if remaining < 1:
                    raise Blocked("Learning evaluation walltime exhausted")
                observed = answer(store, request["model"], row[label], case["prompt"], remaining)
                result[label] = " ".join(observed.casefold().split()) == " ".join(case["expected"].casefold().split())
            record["checks"].append(result)
        record["passed"] = (all(c["candidate"] for c in record["checks"])
                            and any(c["held_out"] and c["candidate"] and not c["baseline"]
                                    for c in record["checks"]))
        _verify_candidate(store, row)
        record["status"] = "completed"
    except Exception:
        record["status"] = "unresolved"
        record["passed"] = False
        store.put("learning_evaluations", key, record)
        raise
    store.put("learning_evaluations", key, record)
    return record


def _passing(store, row):
    receipt = store.get("learning_evaluations", row["id"], {})
    if (receipt.get("status") != "completed" or receipt.get("passed") is not True
            or receipt.get("candidate_sha256") != row["candidate_sha256"]
            or receipt.get("baseline_sha256") != digest(row["baseline"])):
        raise Blocked("Exact candidate has no passing paired evaluation")
    return receipt


def control_update(store, request):
    """One explicit reviewed activation or rollback; never mutate installed source."""
    if set(request) != {"update", "operation"} or request["operation"] not in {"activate", "rollback"}:
        raise ValueError("Select activate or rollback for one update")
    row = _record(store, request["update"])
    key = _asset_key(row["kind"], row["name"])
    with store.transaction("learning"):
        active = store.get("learning_active_assets", key)
        current = active["update"] if active else ""
        if request["operation"] == "activate":
            _passing(store, row)
            _verify_candidate(store, row)
            from .skills import effective_asset as current_asset
            if current != row["prior_update"] or digest(current_asset(store, row["kind"], row["name"])) != digest(row["baseline"]):
                raise Blocked("Asset baseline changed; evaluate a new candidate")
            store.put("learning_active_assets", key, {"update": row["id"]})
            current = row["id"]
        else:
            if current != row["id"]:
                raise Blocked("Only the current local revision can be rolled back")
            current = row["prior_update"]
            if current:
                prior = _record(store, current)
                _passing(store, prior)
                store.put("learning_active_assets", key, {"update": current})
            else:
                store.path("learning_active_assets", key).unlink()
    return {"asset": row["path"], "active_update": current, "operation": request["operation"]}


def check_publishable(store, work):
    """Called by the existing Git publication boundary, not by the model."""
    if work.get("learning_update"):
        row = _record(store, work["learning_update"])
        _passing(store, row)
        _verify_candidate(store, row, staged=True)


def status(store):
    rows = sorted(store.items("learning_updates"), key=lambda r: r.get("created_at", 0),
                  reverse=True)[:24]
    result = []
    for row in rows:
        evaluation = store.get("learning_evaluations", row["id"], {})
        active = store.get("learning_active_assets", _asset_key(row["kind"], row["name"]), {}).get("update") == row["id"]
        try:
            packaged_sha = digest(_asset(row["kind"], row["name"])[1])
            stale = active and packaged_sha not in {row["packaged_sha256"], row["candidate_sha256"]}
        except (Blocked, OSError):
            stale = active
        result.append({"update": row["id"], "worktree": row["worktree"], "kind": row["kind"],
                       "name": row["name"], "candidate_sha256": row["candidate_sha256"],
                       "status": row["status"], "evaluation": evaluation.get("status", "not_run"),
                       "passed": evaluation.get("passed", False), "active": active and not stale,
                       "stale_overlay": stale})
    return result
