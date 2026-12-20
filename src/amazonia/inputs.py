"""Explicit source-data registration on scheduled compute nodes.

Input data are never read or hashed by the login-node RPC. A small
correlation/intent record precedes sbatch, and an uncertain submission
must be reconciled rather than retried. No input bytes are transferred.
"""
from __future__ import annotations

import os
import re
import time
from dataclasses import asdict
from pathlib import Path

from .discovery import compute_only
from .models import Resources
from .registry import Registry, overlap
from .slurm import Slurm, write_script
from .execution import scheduler_for, identity
from .storage import Blocked, Store, digest, ident


def register_request(store: Store, *, key: str, path: str, resources: Resources,
                     config: dict, expected_sha256: str | None = None,
                     scheduler: Slurm | None = None) -> dict:
    """Reserve exactly one ingestion attempt for an approved input contract."""
    key = ident(key)
    if key.startswith("a-"):
        raise Blocked("Published artifact ID prefix is reserved")
    if resources.gpus:
        raise Blocked("Reference input registration must use a CPU allocation")
    if expected_sha256 is not None and not re.fullmatch("[0-9a-f]{64}", expected_sha256):
        raise ValueError("Expected lowercase SHA256 hex")
    registry = Registry(store, config["roots"])
    if Path(path).is_symlink():
        raise Blocked("Do not register a symlink as an immutable input")
    canonical_path = registry.path(path)
    # Metadata inspection only, no hashing or recursive search on login.
    if not canonical_path.is_file():
        raise Blocked("Input file is missing or not a regular file")
    for reservation in store.items("reservations"):
        if overlap(canonical_path, Path(reservation["workspace"])):
            raise Blocked("Input overlaps a campaign workspace; use its published artifacts")
    for artifact in store.items("artifacts"):
        if artifact.get("campaign") and overlap(canonical_path, Path(artifact["path"])):
            raise Blocked("Published campaign output cannot be re-registered as raw input")
    spec = {"id": key, "path": str(canonical_path),
            "expected_sha256": expected_sha256, "resources": asdict(resources)}
    fingerprint = digest(spec)
    scheduler = scheduler or scheduler_for(store, config)
    with store.transaction("ingest-" + digest(key)[:24]):
        old = store.get("input_jobs", key)
        if old:
            if old["fingerprint"] != fingerprint:
                raise Blocked("Input identifier already bound to another source contract")
            if not old.get("job_id"):
                found = scheduler.find_submission(old["name"], old["started_at"])
                if not found:
                    raise Blocked("Prior registration submission unresolved")
                old["job_id"] = found
                store.put("input_jobs", key, old)
            return {"id": key, "job_id": old["job_id"], "status": old["status"],
                    "existing": True}
        if store.get("artifacts", key):
            raise Blocked("Artifact identifier already in use")
        profile = store.get("host", "profile")
        if not profile:
            raise Blocked("Cluster discovery required before registration")
        scheduler.validate(resources, profile["scheduler"], config["policy"])
        from .capacity import ADMISSION_WAIT_SECONDS, assert_capacity
        with store.transaction("host-job-capacity", wait=ADMISSION_WAIT_SECONDS):
            assert_capacity(store, config, scheduler)
            return _submit_input_admitted(store, scheduler, key, spec, fingerprint,
                                          config, resources, profile)



def run_registration(store: Store, key: str, config: dict) -> dict:
    """Execute only inside the authorized job, recording a hash receipt."""
    compute_only()
    key = ident(key)
    rec = store.get("input_jobs", key)
    if not rec or not rec.get("name"):
        raise Blocked("No approved source-data registration intent")
    current, current_name = identity(store, config)
    if not current or not current.isdigit() or current_name != rec["name"]:
        raise Blocked("Unrecognized input-registration allocation")
    # The scheduled job may start before the submit response is stored.
    for _ in range(15):
        rec = store.get("input_jobs", key)
        if rec.get("job_id") is not None:
            break
        time.sleep(2)
    if rec.get("job_id") != current:
        raise Blocked("Unreconciled input-registration job identifier")
    registry = Registry(store, config["roots"])
    artifact = registry.register_external(key, rec["path"], rec.get("expected_sha256"),
                                          source_job=current)
    with store.transaction("ingest-" + digest(key)[:24]):
        latest = store.get("input_jobs", key)
        if latest["fingerprint"] != rec["fingerprint"] or latest["job_id"] != current:
            raise Blocked("Registration contract changed during hashing")
        latest["status"] = "registered"
        latest["artifact"] = artifact
        latest["finished_at"] = time.time()
        store.put("input_jobs", key, latest)
    return artifact

def _submit_input_admitted(store, scheduler, key, spec, fingerprint,
                           config, resources, profile):
    work = store.root / "input_jobs_scripts" / key
    work.mkdir(parents=True, exist_ok=False)
    script = work / "register.sh"
    write_script(script, [config["python"], "-m", "amazonia.cli",
                          "_register_input", "--state", str(store.root), "--key", key])
    rec = {**spec, "fingerprint": fingerprint, "started_at": time.time(),
           "name": "azi-" + fingerprint[:28], "job_id": None,
           "status": "submitting"}
    store.put("input_jobs", key, rec)
    # A failed transport response does not prove that sbatch did not submit.
    rec["job_id"] = scheduler.submit(
        name=rec["name"], resources=resources, cwd=work,
        script=script, log=work / "register.log",
        profile=profile["scheduler"], policy=config["policy"])
    rec["status"] = "submitted"
    store.put("input_jobs", key, rec)
    return {"id": key, "job_id": rec["job_id"], "status": "submitted",
            "existing": False}

