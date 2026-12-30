"""Independent scientific QC in a scheduled compute allocation.

A successful SLURM exit or a researcher's textual acceptance is not evidence
that numerical biological requirements passed. Each QC run is bound to an
approved immutable evaluator, artifact receipts and quantitative thresholds.
"""
from __future__ import annotations

import math
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .campaign import Runner, load_contract
from .discovery import compute_only
from .models import Resources
from .process import run
from .registry import Registry
from .slurm import Slurm, write_script
from .execution import scheduler_for, identity
from .storage import Blocked, Store, checksum, digest, ident, read_json, write_json

HASH = re.compile(r"[a-f0-9]{64}\Z")
OPS = {"min", "max", "equal"}


@dataclass(frozen=True)
class Criterion:
    metric: str
    operator: str
    threshold: float

    def __post_init__(self):
        ident(self.metric)
        if self.operator not in OPS:
            raise ValueError("Unsupported scientific QC comparison")
        if type(self.threshold) not in (float, int) or not math.isfinite(self.threshold):
            raise ValueError("Scientific QC threshold must be finite")


@dataclass(frozen=True)
class QCPlan:
    campaign: str
    fingerprint: str
    validator: str
    validator_sha256: str
    resources: Resources
    criteria: list[Criterion] = field(default_factory=list)
    args: list[str] = field(default_factory=list)

    def __post_init__(self):
        ident(self.campaign)
        if not HASH.fullmatch(self.fingerprint) or not HASH.fullmatch(self.validator_sha256):
            raise ValueError("Exact campaign and independent validator hashes required")
        if not self.validator.startswith("/") or ".." in Path(self.validator).parts:
            raise ValueError("QC validator must be an absolute authorized path")
        if self.resources.gpus or self.resources.minutes < 2:
            raise ValueError("QC requires a bounded CPU allocation of at least two minutes")
        if not self.criteria or len(self.criteria) > 100:
            raise ValueError("At least one approved QC threshold required")
        if len(set(x.metric for x in self.criteria)) != len(self.criteria):
            raise ValueError("Duplicate QC metrics")
        if len(self.args) > 20 or any(not isinstance(x, str) or "\0" in x or len(x) > 2000 for x in self.args):
            raise ValueError("Invalid QC validator arguments")

    @classmethod
    def load(cls, value: dict):
        return cls(**{**value,
                      "resources": Resources(**value["resources"]),
                      "criteria": [Criterion(**row) for row in value["criteria"]]})

    def record(self):
        return asdict(self)

    @property
    def fingerprint_sha256(self):
        return digest(self.record())



def register_qc_contract(store: Store, config: dict, payload: dict) -> dict:
    """Persist QC requirements as part of the one-time campaign approval.

    It intentionally does NOT execute or hash the validator on the login
    node. The actual independent QC will be performed on a compute allocation.
    """
    plan = QCPlan.load(payload)
    campaign = load_contract(store, plan.campaign)
    if campaign.fingerprint != plan.fingerprint or campaign.host != config["id"]:
        raise Blocked("QC plan and immutable campaign contract do not match")
    validator = Registry(store, config["roots"]).path(plan.validator)
    if validator.is_symlink() or not validator.is_file() or validator.suffix != ".py":
        raise Blocked("Independent QC validator is not an authorized Python file")
    if Registry(store, config["roots"]).path(campaign.workspace) in validator.parents:
        raise Blocked("Independent evaluator must be outside the campaign workspace")
    with store.transaction("qc-" + digest(plan.campaign)[:24]):
        old = store.get("qc_plans", plan.campaign)
        if old is not None and old != plan.record():
            raise Blocked("Previously approved scientific QC contract differs")
        if old is None:
            store.put("qc_plans", plan.campaign, plan.record())
    return {"campaign": plan.campaign, "plan_sha256": plan.fingerprint_sha256,
            "status": "registered_for_compute_qc"}


def plan_qc(store: Store, config: dict, payload: dict, *, scheduler: Slurm | None = None) -> dict:
    """Submit at most one independently approved QC job; metadata only on login."""
    scheduler = scheduler or scheduler_for(store, config)
    plan = QCPlan.load(payload)
    campaign = load_contract(store, plan.campaign)
    if campaign.fingerprint != plan.fingerprint or campaign.host != config["id"]:
        raise Blocked("QC plan is not bound to this approved campaign and host")
    register_qc_contract(store, config, plan.record())
    reg = Registry(store, config["roots"])
    script = reg.path(plan.validator)
    if not script.is_file() or script.is_symlink() or script.suffix != ".py":
        raise Blocked("Independent QC validator must be a registered-path Python script")
    if reg.path(campaign.workspace) in script.parents:
        raise Blocked("QC evaluator must live outside campaign workspace")
    state = store.get("states", campaign.id)
    if not state or state["status"] != "technical_complete":
        raise Blocked("Independent QC only follows technical completion")
    if not state.get("artifacts"):
        raise Blocked("No output artifacts available for independent evaluation")
    scheduler.validate(plan.resources, store.get("host", "profile")["scheduler"], config["policy"])
    with store.transaction("qc-" + digest(plan.campaign)[:24]):
        old_plan = store.get("qc_plans", campaign.id)
        if old_plan and old_plan != plan.record():
            raise Blocked("Existing scientific QC contract differs")
        if not old_plan:
            store.put("qc_plans", campaign.id, plan.record())
        existing = store.get("qc_jobs", campaign.id)
        if existing:
            if existing["plan_sha256"] != plan.fingerprint_sha256:
                raise Blocked("QC plan changed")
            if not existing.get("job_id"):
                found = scheduler.find_submission(existing["name"], existing["started_at"])
                if not found:
                    raise Blocked("Uncertain QC submission; do not resubmit")
                existing["job_id"] = found
                store.put("qc_jobs", campaign.id, existing)
            return {"job_id": existing["job_id"], "existing": True}
        spent_cpu, spent_gpu = Runner(store, campaign, config, scheduler).spend()
        if (spent_cpu + plan.resources.cpus * plan.resources.minutes > campaign.max_cpu_minutes
                or spent_gpu + plan.resources.gpus * plan.resources.minutes > campaign.max_gpu_minutes):
            raise Blocked("Insufficient campaign budget for independent scientific QC")
        # Hold the host-wide capacity reservation across the persisted submit
        # intent and sbatch to prevent concurrent controller admission.
        from .capacity import ADMISSION_WAIT_SECONDS, assert_capacity
        with store.transaction("host-job-capacity", wait=ADMISSION_WAIT_SECONDS):
            assert_capacity(store, config, scheduler)
            return _submit_qc_admitted(store, scheduler, campaign, plan, config)



def run_qc(store: Store, config: dict, campaign_id: str) -> dict:
    """Measure immutable campaign outputs with a separate pinned QC evaluator."""
    compute_only()
    cid = ident(campaign_id)
    campaign = load_contract(store, cid)
    if campaign.host != config["id"]:
        raise Blocked("QC worker host differs from campaign host")
    request = store.get("qc_jobs", cid)
    plan_row = store.get("qc_plans", cid)
    if not request or not plan_row:
        raise Blocked("No accepted independent QC contract")
    plan = QCPlan.load(plan_row)
    if request["plan_sha256"] != plan.fingerprint_sha256:
        raise Blocked("QC contract changed")
    jid, current_name = identity(store, config)
    if not jid.isdigit() or current_name != request["name"]:
        raise Blocked("Unregistered QC allocation")
    for _ in range(15):
        request = store.get("qc_jobs", cid)
        if request["job_id"]:
            break
        time.sleep(2)
    if request["job_id"] != jid:
        raise Blocked("QC scheduler receipt was not persisted")
    reg = Registry(store, config["roots"])
    validator = reg.path(plan.validator)
    if validator.is_symlink() or checksum(validator) != plan.validator_sha256:
        raise Blocked("Independent QC evaluator changed")
    state = store.get("states", cid)
    if not state or state["status"] != "technical_complete" or state["fingerprint"] != campaign.fingerprint:
        raise Blocked("Campaign no longer in validated technical-complete state")
    artifacts = {}
    for item in state["artifacts"]:
        verified = reg.path(item["path"])
        if not verified.is_file() or verified.is_symlink() or checksum(verified) != item["sha256"]:
            raise Blocked("Campaign output changed before QC")
        artifacts[item["id"]] = {"path": str(verified), "sha256": item["sha256"]}
    if not artifacts:
        raise Blocked("No research outputs to validate")
    work = Path(request["work"]).resolve(strict=True)
    if Path.cwd().resolve() != work:
        raise Blocked("QC worker directory mismatch")
    manifest = work / "artifacts.json"
    report = work / "independent-qc.json"
    write_json(manifest, {"artifacts": artifacts, "campaign": cid,
                          "fingerprint": campaign.fingerprint})
    if report.exists():
        raise Blocked("Unreconciled scientific QC report already exists")
    argv = [config["python"], str(validator), str(manifest), str(report), *plan.args]
    result = run(argv, cwd=work, timeout=plan.resources.minutes * 60 - 30, limit=100_000)
    if result.code:
        raise Blocked("Independent scientific validator exited nonzero")
    if report.is_symlink() or not report.is_file() or report.stat().st_size > 2_000_000:
        raise Blocked("QC evaluator output missing or unsafe")
    values = read_json(report)
    if not isinstance(values, dict) or not isinstance(values.get("metrics"), dict):
        raise Blocked("Independent QC output must contain measurable metrics")
    if values.get("artifacts") != {k: v["sha256"] for k, v in artifacts.items()}:
        raise Blocked("Independent QC was not bound to exact artifact hashes")
    outcomes = {}
    for criterion in plan.criteria:
        value = values["metrics"].get(criterion.metric)
        if type(value) not in (int, float) or not math.isfinite(value):
            raise Blocked("Missing or invalid independent QC metric: " + criterion.metric)
        good = (value >= criterion.threshold if criterion.operator == "min" else
                value <= criterion.threshold if criterion.operator == "max" else
                value == criterion.threshold)
        outcomes[criterion.metric] = {"value": value, "threshold": criterion.threshold,
                                      "operator": criterion.operator, "passed": good}
    if checksum(validator) != plan.validator_sha256:
        raise Blocked("Validator changed while scientific QC was running")
    for item in artifacts.values():
        if checksum(Path(item["path"])) != item["sha256"]:
            raise Blocked("Artifact changed during scientific QC")
    receipt = {"campaign": cid, "fingerprint": campaign.fingerprint,
               "plan_sha256": plan.fingerprint_sha256,
               "validator_sha256": plan.validator_sha256,
               "job_id": jid, "report_sha256": checksum(report),
               "artifacts": {k: v["sha256"] for k, v in artifacts.items()},
               "metrics": outcomes,
               "passed": all(x["passed"] for x in outcomes.values()),
               "checked_at": time.time()}
    with store.transaction("qc-receipts"):
        if store.get("qc_receipts", cid):
            raise Blocked("A QC receipt already exists; manual reconciliation required")
        store.put("qc_receipts", cid, receipt)
    return receipt

def _submit_qc_admitted(store: Store, scheduler: Slurm, campaign, plan: QCPlan, config: dict) -> dict:
    work = store.root / "qc_workers" / campaign.id
    work.mkdir(parents=True, exist_ok=False)
    script_path = work / "verify.sh"
    write_script(script_path, [config["python"], "-m", "amazonia.cli",
                               "_scientific_qc", "--state", str(store.root),
                               "--campaign", campaign.id])
    receipt = {"id": campaign.id, "plan_sha256": plan.fingerprint_sha256,
               "name": "azq-" + plan.fingerprint_sha256[:28],
               "started_at": time.time(), "job_id": None,
               "resources": asdict(plan.resources), "work": str(work)}
    store.put("qc_jobs", campaign.id, receipt)
    receipt["job_id"] = scheduler.submit(
        name=receipt["name"], resources=plan.resources, cwd=work,
        script=script_path, log=work / "verify.log",
        profile=store.get("host", "profile")["scheduler"], policy=config["policy"])
    store.put("qc_jobs", campaign.id, receipt)
    return {"job_id": receipt["job_id"], "existing": False}

