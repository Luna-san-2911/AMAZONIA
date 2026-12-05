"""ECC-inspired project-local improvements, fed by verified Egin/SLURM evidence.

Candidates are proposed during ordinary project reasoning. The deterministic
controller evaluates them *after* the Egin turn, on researcher-pinned held-out
cases. Only project-scoped coding advice can activate automatically. It never
rewrites permissions, biological methods, QC criteria or GitHub branches.
"""
from __future__ import annotations

import time

from .storage import Blocked, Store, digest, ident

MAX_CANDIDATES_PER_PROJECT = 16


def submit_candidate(store: Store, grant, trigger: str, action: str, evidence_id: str):
    from .learning import evidence, _text
    if not grant.auto_learning or not grant.evaluation_cases:
        return {"status": "disabled", "reason": "No approved automatic learning evaluations"}
    trigger = _text(trigger, 240)
    action = _text(action, 600)
    if not isinstance(evidence_id, str) or evidence_id not in {
            x["id"] for x in evidence(store, grant.id)}:
        raise Blocked("Automatic improvement needs independently verified project evidence")
    existing = [x for x in store.items("autonomous_improvements")
                if x["project"] == grant.id]
    if len(existing) >= MAX_CANDIDATES_PER_PROJECT:
        raise Blocked("Learning candidate budget exhausted; consolidate existing lessons")
    candidate_id = "learn-" + digest([grant.fingerprint, trigger, action, evidence_id])[:38]
    if store.get("autonomous_improvements", candidate_id):
        return {"id": candidate_id, "status": "already_recorded"}
    row = {"id": candidate_id, "project": grant.id, "grant": grant.fingerprint,
           "trigger": trigger, "action": action, "evidence_id": evidence_id,
           "status": "candidate", "created_at": time.time(),
           "evaluation_digest": digest(grant.evaluation_cases)}
    with store.transaction("autonomous-learning-" + digest(grant.id)[:20]):
        if not store.get("autonomous_improvements", candidate_id):
            store.put("autonomous_improvements", candidate_id, row)
    return {"id": candidate_id, "status": "candidate"}


def _answer(store, model, asset, prompt, timeout):
    from .learning_assets import _answer
    return _answer(store, model, asset, prompt, timeout)


def evaluate_pending(store: Store, grant, *, answer=None, max_seconds=300):
    """At most one candidate per tick, after the model's tool callback completes."""
    from .learning import prepare_instinct, apply_instinct, instinct_key
    from .skills import effective_asset
    from .memory import Vault
    if answer is None:
        answer = _answer
    if not grant.auto_learning or not grant.evaluation_cases:
        return None
    due = sorted((x for x in store.items("autonomous_improvements")
                  if x["project"] == grant.id and x["status"] == "candidate"),
                 key=lambda x: (x["created_at"], x["id"]))
    if not due:
        return None
    proposal = due[0]
    with store.transaction("autonomous-learning-" + digest(grant.id)[:20]):
        current = store.get("autonomous_improvements", proposal["id"])
        if current["status"] != "candidate":
            return None
        if (current["grant"] != grant.fingerprint or
                current["evaluation_digest"] != digest(grant.evaluation_cases)):
            raise Blocked("Learning evaluation no longer matches approved project")
        current["status"] = "evaluating"
        store.put("autonomous_improvements", current["id"], current)
    baseline = effective_asset(store, "role", "code")
    candidate = baseline + "\n\nScoped reviewed experience:\nWhen " + (
        proposal["trigger"] + ", " + proposal["action"] + "\n")
    results = []
    deadline = time.monotonic() + max_seconds
    try:
        for case in grant.evaluation_cases:
            result = {"held_out": case["held_out"]}
            for label, asset in (("baseline", baseline), ("candidate", candidate)):
                remaining = int(deadline - time.monotonic())
                if remaining < 1:
                    raise Blocked("Automatic evaluation walltime exhausted")
                observed = answer(store, grant.model, asset, case["prompt"], remaining)
                result[label] = " ".join(observed.casefold().split()) == (
                    " ".join(case["expected"].casefold().split()))
            results.append(result)
        passed = (all(x["candidate"] for x in results) and
                  any(x["held_out"] and x["candidate"] and not x["baseline"]
                      for x in results))
    except Exception as exc:
        current["status"] = "unresolved"
        current["error_type"] = type(exc).__name__
        store.put("autonomous_improvements", current["id"], current)
        raise
    current["status"] = "passed" if passed else "rejected"
    current["evaluation"] = {"cases": results, "passed": passed,
                             "baseline_sha256": digest(baseline),
                             "candidate_sha256": digest(candidate),
                             "suite_sha256": current["evaluation_digest"],
                             "model": grant.model,
                             "model_calls_upper_bound": 4 * len(results)}
    if passed:
        name = "learned-" + digest([proposal["trigger"], proposal["action"]])[:24]
        prior = store.get("instincts", instinct_key(grant.id, "code", name))
        request = {"project": grant.id, "role": "code", "name": name,
                   "operation": "record", "expected_revision": prior["revision"] if prior else "",
                   "trigger": proposal["trigger"], "action": proposal["action"],
                   "source": "verified", "evidence": [proposal["evidence_id"]]}
        prepared = prepare_instinct(store, request)
        created = apply_instinct(Vault(store.root / "remote_learning_vault", store), prepared)
        current["instinct"] = {"id": created["id"], "revision": created["revision"],
                              "activation": "automatic_within_reviewed_grant",
                              "view_status": created["view_status"]}
        current["status"] = "activated"
    store.put("autonomous_improvements", current["id"], current)
    return {"candidate": current["id"], "status": current["status"],
            "passed": passed}


def summarize_project(store: Store, grant):
    """Bounded objective metrics; a recommendation is never scientific acceptance."""
    rows = [x for x in store.items("autonomous_campaigns") if x["grant"] == grant.id]
     counts = {"campaigns": len(rows), "qc_passed": 0, "scientifically_accepted": 0,
              "technical_complete": 0, "failed": 0, "pending": 0}
    for row in rows:
        cid = row["campaign"]
        state = store.get("states", cid, {})
        status = state.get("status", "planned")
        if status == "technical_complete":
            counts["technical_complete"] += 1
        elif status == "failed":
            counts["failed"] += 1
        elif status not in {"cancelled", "blocked"}:
            counts["pending"] += 1
        counts["qc_passed"] += int(store.get("qc_receipts", cid, {}).get("passed", False))
        counts["scientifically_accepted"] += int(bool(store.get("acceptances", cid)))
    outcome = {"project": grant.id, "grant": grant.fingerprint,
               "model": grant.model, "updated_at": time.time(),
               "reasoning_turns": store.get("autonomous_projects", grant.id, {}).get("model_turns", 0),
               "campaign_outcomes": counts,
               "learning": {"candidate_count": len([x for x in store.items("autonomous_improvements")
                                                    if x["project"] == grant.id]),
                            "activated_count": len([x for x in store.items("autonomous_improvements")
                                                    if x["project"] == grant.id and
                                                    x["status"] == "activated"])},
               "recommendation": "Review failed/expensive operations against verified receipts; "
                                 "never infer biological validity from successful scheduling."}
    store.put("autonomous_optimization", grant.id, outcome)
    return outcome
