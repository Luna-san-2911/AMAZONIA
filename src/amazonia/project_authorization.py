"""Research project authority: one immutable researcher-reviewed grant, many bounded campaigns.

The language model never authorizes itself. This module validates the *entire*
project grant and every generated campaign against its fixed method, filesystem,
resource and scientific-QC contracts. Only the trusted terminal can install or
change a grant. Unknown/ambiguous external effects are never blindly repeated.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from pathlib import Path, PurePosixPath

from .models import Campaign, Resources, Step
from .storage import Blocked, Store, digest, ident

HEX = re.compile(r"[0-9a-f]{64}\Z")
EXECUTABLE = re.compile(r"[A-Za-z0-9_.+-]{1,70}\Z")
FORBIDDEN = {"bash", "sh", "zsh", "fish", "sudo", "su", "rm", "rmdir",
             "scp", "ssh", "srun", "sbatch", "salloc", "scancel", "curl",
             "wget", "chmod", "chown", "git", "docker", "apptainer"}
TERMINAL = {"completed", "cancelled", "failed"}
ACTIVE = {"authorized", "running", "waiting", "waiting_science", "paused",
          "unresolved", "dispatch_intent", "dispatch_uncertain"}


def _positive(value, name, upper):
    if type(value) is not int or not 1 <= value <= upper:
        raise ValueError("Invalid bounded " + name)


@dataclass(frozen=True)
class ProjectGrant:
    id: str
    host: str
    objective: str
    workspace: str
    model: str
    method: str
    method_revision: str
    method_scope: str
    controller: Resources
    step_ceiling: Resources
    permitted_executables: list[str]
    code_projects: list[str]
    input_artifacts: list[str]
    max_cpu_minutes: int
    max_gpu_minutes: int
    max_campaigns: int = 24
    max_parallel: int = 2
    max_controller_runs: int = 3
    max_reasoning_turns: int = 100
    reasoning_steps_per_turn: int = 10
    poll_seconds: int = 60
    code_tests: list[list[str]] = field(default_factory=list)
    qc_validator: str = ""
    qc_validator_sha256: str = ""
    qc_criteria: list[dict] = field(default_factory=list)
    qc_resources: Resources | None = None
    # Read from grants already signed; these fields have no effect and stay for fingerprints.
    evaluation_cases: list[dict] = field(default_factory=list)
    auto_learning: bool = False
    entire_capture: bool = False

    def __post_init__(self):
        from .providers import parse_model
        from .code import validate_preflight
        from .scientific_qc import Criterion
        for value in (self.id, self.host, self.method):
            ident(value)
        parse_model(self.model)
        if not isinstance(self.objective, str) or not 10 <= len(self.objective.strip()) <= 12000:
            raise ValueError("Project objective must be explicit and bounded")
        if (not isinstance(self.method_scope, str) or not 8 <= len(self.method_scope.strip()) <= 2500
                or not HEX.fullmatch(self.method_revision)):
            raise ValueError("Pin the approved scientific method and biological scope")
        p = PurePosixPath(self.workspace)
        if not p.is_absolute() or ".." in p.parts or "\\" in self.workspace or not str(p).startswith("/"):
            raise ValueError("Absolute POSIX project workspace required")
        for resource in (self.controller, self.step_ceiling):
            if resource.gpus and resource is self.controller:
                raise ValueError("Persistent project controller must not reserve a GPU")
        _positive(self.max_cpu_minutes, "CPU budget", 100_000_000)
        if type(self.max_gpu_minutes) is not int or not 0 <= self.max_gpu_minutes <= 100_000_000:
            raise ValueError("Invalid GPU ceiling")
        for name, upper in (("max_campaigns", 256), ("max_parallel", 5),
                            ("max_controller_runs", 64), ("max_reasoning_turns", 1000),
                            ("reasoning_steps_per_turn", 30)):
            _positive(getattr(self, name), name, upper)
        if type(self.poll_seconds) is not int or not 30 <= self.poll_seconds <= 600:
            raise ValueError("Poll interval outside 30-600 seconds")
        if self.max_cpu_minutes < self.max_controller_runs * self.controller.cpus * self.controller.minutes:
            raise ValueError("The approved budget must cover all reserved controller successors")
        if (not isinstance(self.permitted_executables, list) or
                len(self.permitted_executables) > 32 or
                any(not isinstance(x, str) or not EXECUTABLE.fullmatch(x) or x in FORBIDDEN
                    for x in self.permitted_executables) or
                len(self.permitted_executables) != len(set(self.permitted_executables))):
            raise ValueError("Explicit bounded executable allowlist required")
        for name in self.code_projects + self.input_artifacts:
            ident(name)
        if self.code_projects and not self.code_tests:
            raise ValueError("Autonomous coding requires pinned independent tests")
        if self.entire_capture and not self.code_projects:
            raise ValueError("Entire capture requires a registered project Git repository")
        if len(set(self.code_projects)) != len(self.code_projects) or len(self.code_projects) > 10:
            raise ValueError("Invalid code-project scope")
        if len(set(self.input_artifacts)) != len(self.input_artifacts) or len(self.input_artifacts) > 48:
            raise ValueError("Invalid registered input list")
        tests = validate_preflight(self.code_tests)
        if tests != self.code_tests or len(tests) > 6:
            raise ValueError("Use up to six frozen independent code tests")
        if bool(self.qc_validator) != bool(self.qc_validator_sha256):
            raise ValueError("The QC validator and SHA256 must both be supplied")
        if self.qc_validator:
            if (not self.qc_validator.startswith("/") or ".." in PurePosixPath(self.qc_validator).parts
                    or not HEX.fullmatch(self.qc_validator_sha256) or
                    self.qc_resources is None or not self.qc_criteria):
                raise ValueError("A scientific evaluator requires pinned resources and numeric thresholds")
            for item in self.qc_criteria:
                Criterion(**item)
        elif self.qc_criteria or self.qc_resources is not None:
            raise ValueError("QC cannot change independently of a pinned validator")
        if type(self.auto_learning) is not bool or type(self.entire_capture) is not bool:
            raise ValueError("Learning and Entire capture must be explicitly authorized")
        if self.evaluation_cases:
            if not 3 <= len(self.evaluation_cases) <= 6:
                raise ValueError("Provide 3-6 independent evaluation cases")
            if {x.get("held_out") for x in self.evaluation_cases} != {True, False}:
                raise ValueError("Include regression and held-out cases")
            prompts = []
            for case in self.evaluation_cases:
                if (not isinstance(case, dict) or set(case) != {"prompt", "expected", "held_out"}
                        or not isinstance(case["prompt"], str) or not 1 <= len(case["prompt"]) <= 2000
                        or not isinstance(case["expected"], str) or not 1 <= len(case["expected"]) <= 160
                        or type(case["held_out"]) is not bool):
                    raise ValueError("Invalid independent evaluation case")
                prompts.append(case["prompt"])
            if len(set(prompts)) != len(prompts):
                raise ValueError("Independent evaluation prompts must be distinct")

    @classmethod
    def load(cls, value: dict):
        value = dict(value)
        value["controller"] = Resources(**value["controller"])
        value["step_ceiling"] = Resources(**value["step_ceiling"])
        if isinstance(value.get("qc_resources"), dict):
            value["qc_resources"] = Resources(**value["qc_resources"])
        return cls(**value)

    def record(self):
        return asdict(self)

    @property
    def fingerprint(self):
        return digest(self.record())


def authorization_conflict(store: Store, grant: ProjectGrant, fingerprint: str):
    """Why Home records forbid starting this project authorization; None when they allow it."""
    existing = store.get("autonomous_home_projects", grant.id)
    if existing and existing["fingerprint"] != fingerprint:
        return "Project authorization differs; create a reviewed new project revision"
    active = [r for r in store.items("autonomous_home_projects") if r.get("status") in ACTIVE]
    if not existing and len(active) >= 5:
        return "Maximum five concurrent autonomous projects"
    return None


def _within(value: str, parent: str):
    child, base = PurePosixPath(value), PurePosixPath(parent)
    return child == base or base in child.parents


def _path_tokens(grant: ProjectGrant, argv: list[str], store: Store, config: dict):
    """Reject explicit path references outside approved workspace and input receipts.

    Arguably path-like options without slash are allowed only as relative paths,
    which execute from the isolated campaign directory.
    """
    from .registry import Registry
    registry = Registry(store, config["roots"])
    allowed_input_paths = set()
    for aid in grant.input_artifacts:
        artifact = store.get("artifacts", aid)
        if not artifact:
            raise Blocked("Grant input is not registered")
        allowed_input_paths.add(artifact["path"])
    for token in argv[1:]:
        if (len(token) > 2048 or any(c in token for c in ("\0", "\n", "\r"))
                or "\x1b" in token):
            raise Blocked("Invalid project command argument")
        path = token.split("=", 1)[-1]
        if path.startswith("/"):
            if not (_within(path, grant.workspace) or
                    any(_within(path, x) for x in allowed_input_paths)):
                raise Blocked("Command references an unauthorized absolute path")
            registry.path(path)
        if ".." in PurePosixPath(path).parts or "\\" in path:
            raise Blocked("Command includes path traversal")


def _spent_reserved(store: Store, grant: ProjectGrant):
    """Conservatively reserve requested cost for all grant campaigns."""
    cpu = grant.max_controller_runs * grant.controller.cpus * grant.controller.minutes
    gpu = 0
    rows = []
    for row in store.items("autonomous_campaigns"):
        if row.get("grant") != grant.id:
            continue
        rows.append(row)
        cpu += row["reserved_cpu_minutes"]
        gpu += row["reserved_gpu_minutes"]
    return cpu, gpu, rows


def _campaign_plan(store: Store, grant: ProjectGrant, steps: list[dict], config: dict):
    from .execution import scheduler_for
    from .registry import Registry
    from .scientific_qc import QCPlan, Criterion
    from .skills import code_guidance
    if not isinstance(steps, list) or not 1 <= len(steps) <= 12:
        raise ValueError("A campaign has 1-12 finite steps")
    normalized, used_ids = [], set()
    for spec in steps:
        if not isinstance(spec, dict) or set(spec) != {"id", "kind", "argv", "resources", "depends", "outputs", "objective", "code_project", "skills"}:
            raise ValueError("Campaign step contract must contain all typed fields")
        ident(spec["id"])
        if spec["id"] in used_ids:
            raise ValueError("Duplicate campaign step")
        used_ids.add(spec["id"])
        resources = Resources(**spec["resources"])
        for attr in ("cpus", "memory_mb", "minutes", "gpus"):
            if getattr(resources, attr) > getattr(grant.step_ceiling, attr):
                raise Blocked("Step resource ceiling exceeded: " + attr)
        if (resources.partition, resources.account, resources.qos) != (
                grant.step_ceiling.partition, grant.step_ceiling.account, grant.step_ceiling.qos):
            raise Blocked("Unapproved partition/account/QOS")
        scheduler_for(store, config).validate(
            resources, store.get("host", "profile")["scheduler"], config["policy"])
        kind = spec["kind"]
        argv = spec["argv"]
        if kind == "command":
            if (not isinstance(argv, list) or not argv or not isinstance(argv[0], str)
                    or argv[0] not in grant.permitted_executables):
                raise Blocked("Command executable not included in project authorization")
            _path_tokens(grant, argv, store, config)
            if spec["code_project"] or spec["objective"] or spec["skills"]:
                raise Blocked("Command steps cannot contain coding instructions")
            normalized.append(Step(id=spec["id"], kind="command", argv=argv, resources=resources,
                                   depends=spec["depends"], outputs=spec["outputs"]))
        elif kind == "code":
            if (argv or spec["code_project"] not in grant.code_projects
                    or not grant.code_tests or spec["outputs"] != ["result.json"]):
                raise Blocked("Autonomous coding requires a registered Git project, approved tests and result receipt")
            if (not isinstance(spec["skills"], list) or len(spec["skills"]) > 5 or
                    any(not isinstance(x, str) for x in spec["skills"])):
                raise ValueError("Select at most five skills")
            scope = (grant.objective + "\n\nApproved scientific method "
                     + grant.method + " revision " + grant.method_revision
                     + "\nApplicability: " + grant.method_scope
                     + "\nThis worker cannot change the biological method or validation criteria.\n")
            normalized.append(Step(id=spec["id"], kind="code", argv=[], resources=resources,
                                   depends=spec["depends"], outputs=["result.json"],
                                   agent_project=spec["code_project"],
                                   agent_objective=scope + spec["objective"],
                                   agent_model=grant.model,
                                   agent_skills=spec["skills"],
                                   agent_guidance=code_guidance(store, spec["skills"],
                                                                grant.id, spec["objective"]),
                                   agent_tests=grant.code_tests))
        else:
            raise ValueError("Unknown project step kind")
    identity = "p-" + digest([grant.fingerprint, [asdict(s) for s in normalized]])[:36]
    workspace = str(PurePosixPath(grant.workspace) / "campaigns" / identity)
    project_controller = grant.controller
    cpu = sum(s.resources.cpus * s.resources.minutes * s.max_attempts for s in normalized)
    gpu = sum(s.resources.gpus * s.resources.minutes * s.max_attempts for s in normalized)
    if grant.qc_resources:
        cpu += grant.qc_resources.cpus * grant.qc_resources.minutes
    # Existing campaign controllers cost extra. Reserve a bounded finite controller.
    controller = Resources(partition=project_controller.partition,
                           account=project_controller.account, qos=project_controller.qos,
                           cpus=project_controller.cpus,
                           memory_mb=project_controller.memory_mb,
                           minutes=min(project_controller.minutes, 120), gpus=0)
    cpu += controller.cpus * controller.minutes * 2
    campaign = Campaign(id=identity, project=grant.id, host=grant.host,
                        workspace=workspace, controller=controller, steps=normalized,
                        input_artifacts=grant.input_artifacts,
                        objective=grant.objective,
                        max_cpu_minutes=cpu, max_gpu_minutes=gpu, max_parallel=grant.max_parallel,
                        context="Approved biological method: " + grant.method +
                                "\nMethod revision: " + grant.method_revision +
                                "\nScope: " + grant.method_scope +
                                "\nProject grant fingerprint: " + grant.fingerprint)
    qc = None
    if grant.qc_validator:
        qc = QCPlan(campaign=campaign.id, fingerprint=campaign.fingerprint,
                    validator=grant.qc_validator, validator_sha256=grant.qc_validator_sha256,
                    resources=grant.qc_resources,
                    criteria=[Criterion(**x) for x in grant.qc_criteria])
    return campaign, qc, cpu, gpu


def submit_plan(store: Store, grant: ProjectGrant, steps: list[dict], config: dict,
                *, scheduler=None):
    """One project authorization covers repeated finite, typed campaign proposals."""
    from .campaign import approve
    from .campaign_owners import launch, ensure_successor
    from .scientific_qc import register_qc_contract
    from .slurm import Slurm
    scheduler = scheduler or Slurm()
    campaign, qc, cpu, gpu = _campaign_plan(store, grant, steps, config)
    with store.transaction("autonomous-grant-" + digest(grant.id)[:24]):
        active = store.get("autonomous_projects", grant.id)
        if not active or active["fingerprint"] != grant.fingerprint or active["status"] in TERMINAL | {"paused", "unresolved", "waiting_science"}:
            raise Blocked("Project is not authorized to submit another campaign")
        used_cpu, used_gpu, rows = _spent_reserved(store, grant)
        previous = next((x for x in rows if x["campaign"] == campaign.id), None)
        if previous:
            if previous["fingerprint"] != campaign.fingerprint:
                raise Blocked("Campaign receipt changed")
            if previous.get("state") != "submitted":
                raise Blocked("Campaign submission intent is unresolved; reconcile the original job")
            return {"campaign": campaign.id, "status": "already_recorded"}
        if len(rows) >= grant.max_campaigns or used_cpu + cpu > grant.max_cpu_minutes or used_gpu + gpu > grant.max_gpu_minutes:
            raise Blocked("Approved project resource/campaign budget exhausted")
        concurrent = sum(store.get("states", x["campaign"], {}).get("status") not in (
                "technical_complete", "failed", "cancelled", "blocked") for x in rows)
        if concurrent >= grant.max_parallel:
            raise Blocked("Project already has its approved maximum active campaigns")
        approve(store, campaign, config["roots"])
        if qc is not None:
            register_qc_contract(store, config, qc.record())
        record = {"grant": grant.id, "campaign": campaign.id,
                  "fingerprint": campaign.fingerprint,
                  "reserved_cpu_minutes": cpu, "reserved_gpu_minutes": gpu,
                  "state": "submission_intent"}
        store.put("autonomous_campaigns", campaign.id, record)
    # A failed/ambiguous scheduler response leaves durable intent. We do not
    # silently retry this call with a different campaign identity.
    launched = launch(store, campaign.id, scheduler=scheduler)
    successor = ensure_successor(store, campaign.id, launched["job_id"], scheduler=scheduler)
    record["state"] = "submitted"
    store.put("autonomous_campaigns", campaign.id, record)
    return {"campaign": campaign.id, "submission": launched, "successor": successor,
            "reserved_cpu_minutes": cpu, "reserved_gpu_minutes": gpu}


def open_question(row: dict) -> dict | None:
    """The question a waiting project asked; its ID is stable until it is answered."""
    if row.get("status") != "waiting_science" or not row.get("decision"):
        return None
    return {"id": "q-" + digest([row["fingerprint"], row.get("resume_generation", 0),
                                 row["decision"]])[:20], "text": row["decision"]}


def project_status(store: Store, grant_id: str):
    grant_id = ident(grant_id)
    row = store.get("autonomous_projects", grant_id)
    if not row:
        raise Blocked("Unknown autonomous research project")
    result = dict(row)
    if open_question(row):
        result["question"] = open_question(row)
    result["campaigns"] = [
        {"id": x["campaign"], "submission": x["state"],
         "status": store.get("states", x["campaign"], {}).get("status", "planned"),
         "qc_passed": store.get("qc_receipts", x["campaign"], {}).get("passed", False),
         "accepted": bool(store.get("acceptances", x["campaign"]))}
        for x in store.items("autonomous_campaigns") if x.get("grant") == grant_id]
    return result


def project_summary(store: Store):
    return [project_status(store, x["id"]) for x in store.items("autonomous_projects")]
