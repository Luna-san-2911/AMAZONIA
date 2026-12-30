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
class ActionDef:
    """Everything the harness knows about one action; `name` must equal the folder name.

    effect_class: one of CLASSES; floor classes always ask the owner.
    never_auto: why a grant never auto-runs this action, or None to allow grants. Floor
        classes never auto-run, so they must leave it None.
    contract: the describe_action parameters as a dict, or a zero-argument function that
        returns one (use a function when building the dict needs a heavy import).
    preflight: read-only check `(home, store, parameters)` run before the first effect, or
        None when the action has no local check.
    dispatch: the effect `(home, store, action, parameters)`, run only after approval.
    """

    name: str = ""
    effect_class: str = ""
    never_auto: str | None = None
    contract: dict | Callable[[], dict] | None = None
    preflight: Callable | None = None
    dispatch: Callable | None = None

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
