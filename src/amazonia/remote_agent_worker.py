"""Approved Egin worker for a single registered HPC compute allocation.

The control plane remains deterministic. This worker neither invents a Slurm
allocation nor modifies scientific contracts, and publishes only a technical
result receipt for independently reviewed campaign QC.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from .campaign import load_contract
from .discovery import compute_only
from .storage import Blocked, Store, read_json, write_json


def run_agent_step(store: Store, campaign_id: str, step_id: str) -> dict:
    """Execute a contract-bound Egin worker *inside a scheduled allocation*."""
    from .registry import Registry
    from .storage import contained, checksum, digest
    compute_only()
    c = load_contract(store, campaign_id)
    step = next((s for s in c.steps if s.id == step_id), None)
    if step is None or step.kind != "code":
        raise Blocked("No approved Code agent step")
    from .remote import config_for
    config = config_for(store)
    if c.host != config["id"]:
        raise Blocked("Agent step assigned to a different host")
    registry = Registry(store, config["roots"])
    state = store.get("states", c.id)
    if not state:
        raise Blocked("No campaign execution receipt")
    rec = state["steps"].get(step.id)
    if not rec or not rec["attempts"] or rec["status"] != "active":
        raise Blocked("No active agent attempt")
    attempt = rec["attempts"][-1]
    from .execution import identity
    current, current_name = identity(store, config)
    if not current.isdigit():
        raise Blocked("Invalid scheduled job ID")
    # An sbatch job may start before the controller receives the job ID.
    # Compare the persisted unique name first, then wait a bounded interval
    # for the durable submit receipt rather than invent an identity.
    if current_name != attempt["name"]:
        raise Blocked("Job name does not match the approved attempt")
    for _ in range(15):
        state = store.get("states", c.id)
        attempt = state["steps"][step.id]["attempts"][-1]
        if attempt.get("job_id") is not None:
            break
        time.sleep(2)
    if attempt.get("job_id") != current:
        raise Blocked("Agent worker job is not registered or receipt is incomplete")
    work = registry.path(attempt["work"])
    if Path.cwd().resolve() != work:
        raise Blocked("Agent worker has an unexpected working directory")
    manifest = contained(work, ".amazonia-inputs.json")
    rows = read_json(manifest)
    if not isinstance(rows, list):
        raise Blocked("Missing or invalid input manifest")
    for row in rows:
        path = registry.path(row["path"])
        if not path.is_file() or checksum(path) != row["sha256"]:
            raise Blocked("Code worker input was modified")
    from .project_worker import run_worker
    from .skills import preferences, skill
    guidance = step.agent_guidance
    if not guidance:
        # Only legacy approved campaigns use the original packaged guidance.
        guidance = "\n\n".join(skill(name) for name in step.agent_skills)
        if "visualization" in step.agent_skills:
            guidance += "\nUser visualization preferences: " + json.dumps(
                preferences(store), sort_keys=True)
    objective = (step.agent_objective + "\n\nApproved source context:\n" + c.context
                 + "\n\n" + guidance + "\n\nInput manifest: "
                 + str(manifest) + "\nDo not alter unapproved scientific contracts.")
    result = run_worker(store, project=step.agent_project,
                       task_id="run-" + digest([c.fingerprint, step.id, attempt["number"]])[:40],
                       objective=objective, model=step.agent_model,
                       timeout=min(max(60, step.resources.minutes * 60 - 60), 3600),
                       write=True, preflight_tests=step.agent_tests)
    # Persist technical evidence; independent scientific review comes later.
    output = {"campaign": c.id, "step": step.id, "attempt": attempt["number"],
              "result": result, "scientifically_validated": False}
    write_json(work / "result.json", output)
    return {"output": str(work / "result.json"), "status": "technical_result"}
