"""Immutable campaign contracts and deterministic DAG validation."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import PurePosixPath
from .storage import ident, digest


def positive(value: int, name: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} must be a positive integer")


def relative(value: str) -> str:
    path = PurePosixPath(value)
    if path.is_absolute() or ".." in path.parts or "\\" in value or not path.parts:
        raise ValueError(f"Expected a relative path, got {value!r}")
    return value


@dataclass(frozen=True)
class Resources:
    partition: str
    cpus: int
    memory_mb: int
    minutes: int
    account: str = ""
    qos: str = ""
    gpus: int = 0

    def __post_init__(self):
        ident(self.partition)
        for x in (self.account, self.qos):
            if x:
                ident(x)
        for n in ("cpus", "memory_mb", "minutes"):
            positive(getattr(self, n), n)
        if type(self.gpus) is not int or self.gpus < 0:
            raise ValueError("gpus must be nonnegative integer")


@dataclass(frozen=True)
class Step:
    id: str
    argv: list[str]
    resources: Resources
    depends: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    max_attempts: int = 1
    # Approved ceilings, not budgets the controller can increase.
    max_memory_mb: int | None = None
    max_minutes: int | None = None
    kind: str = "command"
    agent_project: str = ""
    agent_objective: str = ""
    agent_model: str = ""
    agent_skills: list[str] = field(default_factory=list)
    # Omitted from old records when empty; existing campaign digests survive.
    agent_guidance: str = ""
    agent_tests: list[list[str]] = field(default_factory=list)
    software_recovery: list[dict] = field(default_factory=list)
    software_environment: str = ""
    preflight_tests: list[list[str]] = field(default_factory=list)
    preflight_resources: Resources | None = None

    def __post_init__(self):
        ident(self.id)
        if self.kind not in {"command", "code"}:
            raise ValueError("Unknown step kind")
        if (not isinstance(self.agent_guidance, str) or len(self.agent_guidance) > 16000
                or (self.agent_guidance and self.kind != "code")):
            raise ValueError("Only code steps may carry bounded approved guidance")
        if self.kind == "command":
            if self.agent_tests:
                raise ValueError("Only coding steps may use approved code tests")
            if not self.argv or any(not isinstance(x, str) or "\0" in x for x in self.argv):
                raise ValueError("Command step argv must be nonempty strings")
        else:
            if self.argv or not self.agent_objective.strip() or len(self.agent_objective) > 40000:
                raise ValueError("Code agent requires a bounded objective and no raw argv")
            ident(self.agent_project)
            if self.resources.minutes < 3:
                raise ValueError("Code-agent job needs at least three minutes to preserve evidence")
            if self.outputs != ["result.json"]:
                raise ValueError("Code agent must publish a single result.json receipt")
            from .code import validate_preflight
            if validate_preflight(self.agent_tests) != self.agent_tests or len(self.agent_tests) > 6:
                raise ValueError("Code tests must be bounded and immutable")
            if len(self.agent_skills) > 5:
                raise ValueError("At most five packaged skills per agent step")
            for name in self.agent_skills:
                ident(name)
        if len(set(self.depends)) != len(self.depends):
            raise ValueError("Duplicate dependency")
        for x in self.depends:
            ident(x)
        for x in self.outputs:
            relative(x)
        if len(set(self.outputs)) != len(self.outputs):
            raise ValueError("Duplicate output")
        if self.software_environment:
            if not self.software_environment.startswith("env-") or len(self.software_environment) != 44 or any(ch not in "0123456789abcdef" for ch in self.software_environment[4:]):
                raise ValueError("Software environment must be a registered recipe ID")
        if self.preflight_tests or self.preflight_resources:
            from .code import validate_preflight
            tests = validate_preflight(self.preflight_tests)
            if not tests or self.preflight_resources is None or self.kind != "command":
                raise ValueError("Compute preflight requires command step, tests and resources")
            for test in tests:
                if test[0].rsplit("/", 1)[-1] in {"sbatch", "srun", "scancel", "salloc",
                        "ssh", "scp", "sudo", "bash", "sh", "zsh", "docker"}:
                    raise ValueError("Preflight cannot directly submit jobs or run arbitrary shells")
            if self.preflight_resources.gpus > self.resources.gpus:
                raise ValueError("Preflight GPU request must not exceed production request")
            if self.preflight_resources.cpus > self.resources.cpus:
                raise ValueError("Preflight CPU request must not exceed production request")
            if self.preflight_resources.memory_mb > self.resources.memory_mb:
                raise ValueError("Preflight memory must not exceed production request")
        positive(self.max_attempts, "max_attempts")
        if self.software_recovery:
            from .dependency_recovery import normalize_rules
            if self.kind != "command" or self.max_attempts < 2:
                raise ValueError("Software recovery requires a command step and at least two attempts")
            rules = normalize_rules(self.software_recovery)
            for rule in rules:
                if "recipe" in rule:
                    required = self.resources.minutes + (rule["recipe"]["timeout"] + 59) // 60 + 1
                    if (self.max_minutes or self.resources.minutes) < required:
                        raise ValueError("Recovery walltime ceiling must include installation and original command")
            object.__setattr__(self, "software_recovery", rules)
        for n, base in [("max_memory_mb", self.resources.memory_mb),
                        ("max_minutes", self.resources.minutes)]:
            val = getattr(self, n)
            if val is not None:
                positive(val, n)
                if val < base:
                    raise ValueError("Recovery ceiling below initial request")


@dataclass(frozen=True)
class Campaign:
    id: str
    objective: str
    project: str
    host: str
    workspace: str
    controller: Resources
    steps: list[Step]
    max_cpu_minutes: int
    max_gpu_minutes: int = 0
    max_parallel: int = 1
    input_artifacts: list[str] = field(default_factory=list)
    depends_on: list[str] = field(default_factory=list)
    context: str = ""
    version: str = "0.1.0a1"
    protocol: int = 1

    def __post_init__(self):
        for v in (self.id, self.project, self.host):
            ident(v)
        if not self.objective.strip() or not self.workspace.startswith("/"):
            raise ValueError("Objective and absolute workspace required")
        positive(self.max_cpu_minutes, "max_cpu_minutes")
        positive(self.max_parallel, "max_parallel")
        if type(self.max_gpu_minutes) is not int or self.max_gpu_minutes < 0:
            raise ValueError("Invalid GPU budget")
        if self.protocol != 1:
            raise ValueError("Unsupported protocol")
        if not self.steps:
            raise ValueError("At least one step required")
        ids = {s.id for s in self.steps}
        if len(ids) != len(self.steps):
            raise ValueError("Duplicate step id")
        for s in self.steps:
            if not set(s.depends) <= ids or s.id in s.depends:
                raise ValueError("Invalid step dependency")
        remaining = {s.id: set(s.depends) for s in self.steps}
        while remaining:
            ready = {k for k, deps in remaining.items() if not deps}
            if not ready:
                raise ValueError("Cyclic step graph")
            remaining = {k: v-ready for k, v in remaining.items() if k not in ready}
        for a in self.input_artifacts + self.depends_on:
            ident(a)
        if self.id in self.depends_on:
            raise ValueError("Self dependency")
        # Outputs live in separate per-step, per-attempt directories.
        # Repeated basenames across steps are safe and common; duplicate
        # paths *within* one step are rejected by Step validation.

    def record(self):
        result = asdict(self)
        for step in result["steps"]:
            if not step["agent_guidance"]:
                step.pop("agent_guidance")
            if not step["agent_tests"]:
                step.pop("agent_tests")
            if not step["software_recovery"]:
                step.pop("software_recovery")
            if not step["software_environment"]:
                step.pop("software_environment")
            if not step["preflight_tests"]:
                step.pop("preflight_tests")
                step.pop("preflight_resources")
        return result

    @property
    def fingerprint(self):
        return digest(self.record())

    @classmethod
    def load(cls, data: dict) -> Campaign:
        data = dict(data)
        data["controller"] = Resources(**data["controller"])
        data["steps"] = [
            Step(**{**s, "resources": Resources(**s["resources"]),
                    "preflight_resources": (Resources(**s["preflight_resources"])
                          if isinstance(s.get("preflight_resources"), dict) else None)})
            for s in data["steps"]]
        return cls(**data)
