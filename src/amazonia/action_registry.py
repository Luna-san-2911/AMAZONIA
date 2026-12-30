"""The registry of approved actions, derived from the folders of `action_defs`.

Each folder defines one action (`ACTION = ActionDef(...)`). This module discovers the
folders, validates them and exposes the maps the rest of the harness reads:
`action_names.ACTION_NAMES`, `action_effects.EFFECT_CLASS` / `NEVER_AUTO`,
`action_contracts.describe_action`, `action_preflight._CHECKS` and `action_dispatch._HANDLERS`
are views over it. docs/ACTIONS.md is generated from it:

    python -m amazonia.action_registry --write-docs
    python -m amazonia.action_registry --check

A malformed folder fails at load with a message that names the folder and the fix.
"""
from __future__ import annotations

import argparse
import importlib
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .action_defs.definition import (CLASSES, FLOOR, PACKAGE, ActionDef, ActionDefinitionError,
                                     folder_names)

DOCS = Path(__file__).resolve().parents[2] / "docs" / "ACTIONS.md"
STALE = "run python -m amazonia.action_registry --write-docs"


@dataclass(frozen=True)
class Registry:
    """The validated actions of one package, keyed by name (sorted)."""

    actions: dict[str, ActionDef]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(self.actions)

    @property
    def effect_class(self) -> dict[str, str]:
        return {name: a.effect_class for name, a in self.actions.items()}

    @property
    def never_auto(self) -> dict[str, str]:
        return {name: a.never_auto for name, a in self.actions.items() if a.never_auto}

    @property
    def preflight(self) -> dict:
        return {name: a.preflight for name, a in self.actions.items() if a.preflight}

    @property
    def dispatch(self) -> dict:
        return {name: a.dispatch for name, a in self.actions.items()}

    def contract(self, name: str) -> dict:
        """The describe_action parameters of one action."""
        parameters = self.actions[name].parameters()
        if not isinstance(parameters, dict) or not parameters:
            raise ActionDefinitionError(f"action_defs/{name}: the contract must build a non-empty dict "
                                        "of parameter names to descriptions")
        return parameters


def _invalid(folder: str, problem: str, fix: str) -> ActionDefinitionError:
    return ActionDefinitionError(f"action_defs/{folder}/__init__.py: {problem}. Fix: {fix}.")


def _load(package: str, folder: str) -> ActionDef:
    try:
        module = importlib.import_module(f"{package}.{folder}")
    except Exception as exc:  # noqa: BLE001 - re-raised with the folder named
        raise _invalid(folder, f"importing it failed ({type(exc).__name__}: {exc})",
                       "make the folder import cleanly") from exc
    action = getattr(module, "ACTION", None)
    if not isinstance(action, ActionDef):
        raise _invalid(folder, "it does not define ACTION", "end the file with ACTION = ActionDef(...)")
    return action


def _validate(folder: str, action: ActionDef) -> None:
    if action.name != folder:
        raise _invalid(folder, f"ACTION.name is {action.name!r}, not the folder name",
                       f"set name={folder!r} or rename the folder to {action.name!r}")
    if action.effect_class not in CLASSES:
        raise _invalid(folder, f"unknown effect class {action.effect_class!r}",
                       "use one of " + ", ".join(CLASSES))
    if action.never_auto is not None:
        if action.effect_class in FLOOR:
            raise _invalid(folder, f"never_auto is set on the floor class {action.effect_class!r}, which "
                           "always asks the owner already", "remove never_auto")
        if not isinstance(action.never_auto, str) or not action.never_auto.strip():
            raise _invalid(folder, "never_auto is empty", "give the reason a grant never auto-runs it, or None")
    if not (isinstance(action.contract, dict) and action.contract) and not callable(action.contract):
        raise _invalid(folder, "it has no contract", "set contract to a dict of parameter descriptions "
                       "or to a function that returns one")
    if action.preflight is not None and not callable(action.preflight):
        raise _invalid(folder, "preflight is not callable", "set preflight to a function or None")
    if not callable(action.dispatch):
        raise _invalid(folder, "it has no dispatch handler", "set dispatch=<function>(home, store, action, p)")


def build(package: str = PACKAGE) -> Registry:
    """Load and validate every action folder of a package; raises ActionDefinitionError."""
    actions = {}
    for folder in folder_names(package):
        action = _load(package, folder)
        _validate(folder, action)
        actions[folder] = action
    if not actions:
        raise ActionDefinitionError(f"{package} has no action folders")
    return Registry(actions)


@lru_cache(maxsize=1)
def registry() -> Registry:
    """The registry of the installed `amazonia.action_defs`, built once."""
    return build()


def render(reg: Registry | None = None) -> str:
    """docs/ACTIONS.md: the effect table and the NEVER_AUTO reasons."""
    reg = reg or registry()
    lines = ["# Approved actions", "",
             "Generated from the folders of `src/amazonia/action_defs/` by "
             "`python -m amazonia.action_registry --write-docs`; do not edit by hand. "
             "CI fails when this file is stale.", "",
             "| Class | Floor (always asks) | Actions |", "|---|---|---|"]
    effects = reg.effect_class
    for cls in CLASSES:
        names = [name for name in reg.names if effects[name] == cls]
        lines.append(f"| {cls} | {'yes' if cls in FLOOR else 'no'} | {', '.join(names)} |")
    lines += ["", "## Never auto-run", "",
              "A grant never auto-runs these actions, whatever its class; they wait for a terminal y/N.", ""]
    lines += [f"- `{name}` ({effects[name]}): {reason}" for name, reason in reg.never_auto.items()]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m amazonia.action_registry", description=__doc__.split("\n")[0])
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write-docs", action="store_true", help="write docs/ACTIONS.md")
    mode.add_argument("--check", action="store_true", help="fail when docs/ACTIONS.md is stale")
    parser.add_argument("--docs", type=Path, default=DOCS, help="the file to write or check")
    args = parser.parse_args(argv)
    text = render()
    if args.write_docs:
        args.docs.write_text(text, encoding="utf-8")
        print(f"wrote {args.docs}")
        return 0
    current = args.docs.read_text(encoding="utf-8") if args.docs.is_file() else None
    if current != text:
        print(f"{args.docs} is {'missing' if current is None else 'stale'}: {STALE}")
        return 1
    print(f"{args.docs} is current")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
