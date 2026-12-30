"""The shape of an action folder and the leaf helpers that need no handler imports.

Every action folder and `action_names` (the Home specs) import this module, so it stays
free of handler, storage and model imports.
"""

from __future__ import annotations

from dataclasses import dataclass, fields
from importlib import resources
from typing import Callable

CLASSES = (
    "read",
    "local-write",
    "egress-query",
    "project-setup",
    "remote-maintenance",
    "pause",
    "cluster",
    "cost",
    "self-change",
    "publish-credentials",
    "local-exec",
)
FLOOR = frozenset({"cluster", "cost", "self-change", "publish-credentials", "local-exec"})
PACKAGE = "amazonia.action_defs"


class ActionDefinitionError(RuntimeError):
    """An action folder is malformed; the message names the folder and the fix."""


@dataclass(frozen=True)
class Params:
    """The parameter names of one action, as a type.

    required, optional: names the model may send; propose refuses any other name and any
        missing required name.
    internal: names the harness adds (or reads from older stored proposals) after propose,
        such as `fingerprint`; the model may never send them.
    notes: keys of the describe_action contract that document a nested structure or a limit
        and are not parameters.
    """

    required: tuple[str, ...] = ()
    optional: tuple[str, ...] = ()
    internal: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def accepted(self) -> tuple[str, ...]:
        """Every name the model may send."""
        return self.required + self.optional

    @property
    def declared(self) -> frozenset[str]:
        """Every name a preflight, dispatch or prepare step may read."""
        return frozenset(self.required + self.optional + self.internal)


@dataclass(frozen=True)
class Always:
    """An explicit statement that no condition applies; `reason` says why that is safe."""

    reason: str


ANY_TURN = Always("the terminal approval of the proposal is enough")


MEMORY_KINDS = frozenset({"project", "decision", "research", "code", "test", "campaign"})
MEMORY_OUTCOMES = frozenset({"registered", "saved", "collected", "submitted", "completed",
                             "verified", "accepted", "failed", "unconfirmed", "observed"})
# Outcomes that claim an independently verified result; only a proof function can support them.
MEMORY_PROVEN = frozenset({"verified", "accepted"})


@dataclass(frozen=True)
class Memory:
    """How a completed action appears in its project's memory.

    scope: `(store, p) -> (project, retry scope)`, or None when the project is unknown.
    event: the (kind, outcome) recorded on success, or None to record failures only.
    proof: `(p, result) -> (outcome, evidence reference)`. Only a "verified" or "accepted"
        outcome with a non-empty reference is recorded as independently verified.
        None: recorded without verification.
    failure_kind: the kind recorded for an uncertain or failed run.
    confirmed_failure: `(store, p, exc) -> bool`, true only for a proven local failure.
    """

    scope: Callable
    event: tuple[str, str] | None = None
    proof: Callable | None = None
    failure_kind: str = "project"
    confirmed_failure: Callable | None = None


@dataclass(frozen=True)
class Untracked:
    """An explicit statement that project memory does not record the action, with the reason."""

    reason: str


@dataclass(frozen=True)
class ActionDef:
    """Everything the harness knows about one action; `name` must equal the folder name.

    effect_class: one of CLASSES; floor classes always ask the owner.
    never_auto: why a grant never auto-runs this action, or None to allow grants. Floor
        classes never auto-run, so they must leave it None.
    grant_condition: check `(home, store, parameters) -> bool` at execution before a class grant may run
        the action, or `Always(reason)` when none is needed. None: a grant never runs it, the owner is asked.
    cap_exempt: why a grant auto-run does not count against the per-turn cap. None: it counts.
    requested_by: test of the case-folded user message that must hold before the model may propose the
        action, or ANY_TURN. None: proposing is refused until the user answers a refusal with a short yes.
    plan_evidence: a receipt of this action may be linked to a project plan task.
    contract: the describe_action parameters as a dict, or a zero-argument function that
        returns one (use a function when building the dict needs a heavy import).
    preflight: read-only check `(home, store, parameters)` run before the first effect, or
        None when the action has no local check.
    dispatch: the effect `(home, store, action, parameters)`, run only after approval.
    summary: `(p, record) -> lines` shown to the owner before approval. None: every parameter is
        shown, each cut at 200 characters. An exception is not caught: no summary, no approval.
    params: the parameter names the action reads (see Params); the contract keys are a subset.
    assess: `(parameters, result) -> outcomes.record(...)`, the evidence that the objective was met.
        None: the outcome is unverified until independent evidence exists.
    recheck: `(store, record, result) -> updates` when a receipt is read, to withdraw a verification
        whose evidence changed. It may return only `result` and `verification`, and can never
        return a verified outcome.
    prepare: `(home, store, parameters, session) -> parameters`, run at propose after the names
        are checked and before the proposal is fingerprinted; it validates the request and
        freezes Home-owned context into the parameters. None when the request needs no step.
    memory: a Memory or Untracked(reason) for every action that declares project or projects;
        None for an action that declares neither.
    """

    name: str = ""
    effect_class: str = ""
    never_auto: str | None = None
    grant_condition: Callable | Always | None = None
    cap_exempt: str | None = None
    requested_by: Callable[[str], bool] | Always | None = None
    plan_evidence: bool = False
    contract: dict | Callable[[], dict] | None = None
    preflight: Callable | None = None
    dispatch: Callable | None = None
    summary: Callable[[dict, dict], list[str]] | None = None
    params: Params = Params()
    assess: Callable[[dict, object], dict] | None = None
    recheck: Callable[[object, dict, dict], dict] | None = None
    prepare: Callable | None = None
    memory: Memory | Untracked | None = None

    def parameters(self) -> dict:
        """The contract as a dict."""
        return self.contract() if callable(self.contract) else self.contract


def field_names(cls) -> list[str]:
    """Dataclass field names, for contracts that must follow a record type."""
    return [f.name for f in fields(cls)]


def folder_names(package: str = PACKAGE) -> tuple[str, ...]:
    """Sorted names of the action folders of a package, found without importing them."""
    root = resources.files(package)
    return tuple(
        sorted(
            entry.name
            for entry in root.iterdir()
            if entry.is_dir()
            and not entry.name.startswith(("_", "."))
            and entry.joinpath("__init__.py").is_file()
        )
    )
