"""The registry of approved actions, derived from the folders of `action_defs`.

Each folder defines one action (`ACTION = ActionDef(...)`). This module discovers the
folders, validates them and exposes the maps the rest of the harness reads:
`action_names.ACTION_NAMES`, `action_effects.EFFECT_CLASS` / `NEVER_AUTO`,
`action_contracts.describe_action`, `action_preflight._CHECKS` and `action_dispatch._HANDLERS`
are views over it. docs/ACTIONS.md is generated from it:

    python -m amazonia.action_registry --write-docs
    python -m amazonia.action_registry --check

Each folder also declares the parameter names it accepts (`ActionDef.params`). `check_parameters`
refuses a wrong name at propose, before any prepare step, and `undeclared_reads` scans an
action's preflight and dispatch for names it reads without declaring.

A malformed folder fails at load with a message that names the folder and the fix.
"""
from __future__ import annotations

import argparse
import ast
import importlib
import inspect
import re
import sys
import textwrap
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .action_defs.definition import (CLASSES, FLOOR, PACKAGE, Always, ActionDef, ActionDefinitionError,
                                     Params, folder_names)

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
    def request_gates(self) -> dict:
        """The test a user message must pass before each gated action may be proposed."""
        return {name: a.requested_by or _never for name, a in self.actions.items()
                if not isinstance(a.requested_by, Always)}

    @property
    def cap_exempt(self) -> dict[str, str]:
        return {name: a.cap_exempt for name, a in self.actions.items() if a.cap_exempt}

    @property
    def plan_evidence(self) -> frozenset[str]:
        return frozenset(name for name, a in self.actions.items() if a.plan_evidence)

    @property
    def preflight(self) -> dict:
        return {name: a.preflight for name, a in self.actions.items() if a.preflight}

    @property
    def dispatch(self) -> dict:
        return {name: a.dispatch for name, a in self.actions.items()}

    def contract(self, name: str) -> dict:
        """The describe_action parameters of one action; every key is a declared name or a note."""
        action = self.actions[name]
        parameters = action.parameters()
        if not isinstance(parameters, dict) or not parameters:
            raise ActionDefinitionError(f"action_defs/{name}: the contract must build a non-empty dict "
                                        "of parameter names to descriptions")
        unknown = [key for key in parameters if key not in action.params.declared | set(action.params.notes)]
        if unknown:
            raise _invalid(name, f"the contract describes {', '.join(unknown)}, which params does not declare",
                           "add the name to params.required or params.optional, or to params.notes when it "
                           "only documents a nested structure")
        return parameters

    def check_parameters(self, name: str, parameters: dict) -> None:
        """Refuse parameter names the action does not accept; ArgumentError lists the allowed names."""
        from .tool_errors import ArgumentError

        spec = self.actions[name].params
        accepted = spec.accepted
        suggested_tools = ("action_schema",)
        names = ", ".join(accepted)
        for key in parameters:
            shown = key if isinstance(key, str) and _SHORT_NAME.fullmatch(key) else None
            if key in spec.internal:
                raise ArgumentError(shown or "parameters", f"{shown} is set by the harness and is not a "
                                    f"parameter of {name}; allowed: {names}.", allowed=accepted,
                                    suggested_tools=suggested_tools)
            if key not in accepted:
                raise ArgumentError(shown or "parameters", (f"Unknown parameter {shown} for {name}; "
                                    if shown else f"Unknown parameter for {name}; ")
                                    + f"allowed: {names}.", allowed=accepted, value=shown,
                                    suggested_tools=suggested_tools)
        missing = [key for key in spec.required if key not in parameters]
        if missing:
            raise ArgumentError(missing[0], f"{name} requires the parameter {missing[0]}; required: "
                                f"{', '.join(spec.required)}; allowed: {names}.", allowed=accepted,
                                suggested_tools=suggested_tools)


_SHORT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")


def _invalid(folder: str, problem: str, fix: str) -> ActionDefinitionError:
    return ActionDefinitionError(f"action_defs/{folder}/__init__.py: {problem}. Fix: {fix}.")


def _never(folded):
    """An action that declares no request rule is never treated as requested."""
    return False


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
    _validate_policy(folder, action)
    if not (isinstance(action.contract, dict) and action.contract) and not callable(action.contract):
        raise _invalid(folder, "it has no contract", "set contract to a dict of parameter descriptions "
                       "or to a function that returns one")
    if action.preflight is not None and not callable(action.preflight):
        raise _invalid(folder, "preflight is not callable", "set preflight to a function or None")
    if not callable(action.dispatch):
        raise _invalid(folder, "it has no dispatch handler", "set dispatch=<function>(home, store, action, p)")
    if action.summary is not None and not callable(action.summary):
        raise _invalid(folder, "summary is not callable", "set summary to a function (p, record) -> list of lines, or None")
    if action.prepare is not None and not callable(action.prepare):
        raise _invalid(folder, "prepare is not callable", "set prepare to a function "
                       "(home, store, parameters, session) -> parameters, or None")
    if action.assess is not None and not callable(action.assess):
        raise _invalid(folder, "assess is not callable", "set assess to a function (params, result) -> "
                       "outcome, or None")
    if action.recheck is not None and not callable(action.recheck):
        raise _invalid(folder, "recheck is not callable", "set recheck to a function "
                       "(store, record, result) -> updates, or None")
    _validate_params(folder, action.params)


def _validate_policy(folder: str, action: ActionDef) -> None:
    """The per-action security declarations; a folder that omits them gets the strictest policy."""
    rule = action.grant_condition
    if rule is not None:
        if not isinstance(rule, Always) and not callable(rule):
            raise _invalid(folder, "grant_condition is not a function or Always(reason)",
                           "set grant_condition to a (home, store, parameters) -> bool function, "
                           "Always(reason), or None")
        if isinstance(rule, Always) and not rule.reason.strip():
            raise _invalid(folder, "grant_condition is Always with an empty reason",
                           "give the reason no condition is needed")
        if action.effect_class in FLOOR:
            raise _invalid(folder, f"grant_condition is set on the floor class {action.effect_class!r}, "
                           "which never runs under a grant", "remove grant_condition")
        if action.never_auto is not None:
            raise _invalid(folder, "grant_condition is set together with never_auto",
                           "a grant never runs this action; remove grant_condition")
    if action.cap_exempt is not None:
        if not isinstance(action.cap_exempt, str) or not action.cap_exempt.strip():
            raise _invalid(folder, "cap_exempt is not a non-empty reason", "give the reason, or None")
        if action.effect_class != "read":
            raise _invalid(folder, f"cap_exempt is set on the {action.effect_class!r} class, not read",
                           "only read-class actions may skip the per-turn cap; remove cap_exempt")
    requested = action.requested_by
    if requested is not None:
        if not isinstance(requested, Always) and not callable(requested):
            raise _invalid(folder, "requested_by is not a function or Always(reason)",
                           "set requested_by to a function of the folded message, ANY_TURN, or None")
        if isinstance(requested, Always) and not requested.reason.strip():
            raise _invalid(folder, "requested_by is Always with an empty reason",
                           "give the reason the request rule is not needed, or use ANY_TURN")
    if not isinstance(action.plan_evidence, bool):
        raise _invalid(folder, "plan_evidence is not a bool", "set plan_evidence to True or False")
    if action.plan_evidence and "project" not in action.params.declared:
        raise _invalid(folder, "plan_evidence is True but params does not declare project",
                       "declare project in params, or set plan_evidence=False")


def _validate_params(folder: str, params: Params) -> None:
    if not isinstance(params, Params):
        raise _invalid(folder, "params has the wrong type", "use Params(required=(...), optional=(...))")
    groups = {"required": params.required, "optional": params.optional, "internal": params.internal,
              "notes": params.notes}
    seen: dict[str, str] = {}
    for group, names in groups.items():
        if not isinstance(names, tuple):
            raise _invalid(folder, f"params.{group} is not a tuple", "declare names as a tuple")
        for name in names:
            if not isinstance(name, str) or not name.isidentifier():
                raise _invalid(folder, f"params.{group} has {name!r}, which is not a parameter name",
                               "use identifier strings")
            if group in {"required", "optional"} and name.startswith("_"):
                raise _invalid(folder, f"params.{group} includes the internal name {name}",
                               "move underscore-prefixed names to params.internal")
            if name in seen:
                raise _invalid(folder, f"params declares {name} in {seen[name]} and in {group}",
                               "declare each name once")
            seen[name] = group
    if not params.required:
        raise _invalid(folder, "params declares no required name",
                       "set params=Params(required=(...), optional=(...), internal=(...))")


def undeclared_reads(action: ActionDef) -> dict[str, set[str]]:
    """Find parameter keys an action reads without declaring.

    The result maps each handler role to the undeclared names; empty groups are left out.
    A read is `p["x"]`, `p.get("x")`, `p.pop("x")`, `"x" in p` or any of those on a copy made by
    `dict(p)`. A handler defined in the action's folder is scanned with every function of that
    file whose parameter uses the same name. A shared handler is scanned as itself.
    """
    found: dict[str, set[str]] = {}
    handlers = (("preflight", action.preflight, 2), ("dispatch", action.dispatch, 3),
                ("prepare", action.prepare, 2), ("summary", action.summary, 0))
    for role, function, parameter_position in handlers:
        if function is None:
            continue
        parameter = tuple(inspect.signature(function).parameters)[parameter_position]
        local = function.__module__.rsplit(".", 1)[-1] == action.name
        source = (inspect.getsource(sys.modules[function.__module__])
                  if local else textwrap.dedent(inspect.getsource(function)))
        missing = _reads(source, None if local else function.__name__, parameter) - action.params.declared
        if missing:
            found[role] = missing
    return found


def _reads(source: str, only: str | None, parameter: str) -> set[str]:
    """String keys read from the named parameter in all functions or the selected function."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.FunctionDef) or (only is not None and node.name != only):
            continue
        if parameter not in [arg.arg for arg in node.args.args]:
            continue
        aliases = {parameter}
        for inner in ast.walk(node):
            if (isinstance(inner, ast.Assign) and isinstance(inner.value, ast.Call)
                    and isinstance(inner.value.func, ast.Name) and inner.value.func.id == "dict"
                    and len(inner.value.args) == 1 and _is(inner.value.args[0], aliases)):
                aliases |= {t.id for t in inner.targets if isinstance(t, ast.Name)}
        for inner in ast.walk(node):
            key = _read_key(inner, aliases)
            if key is not None:
                names.add(key)
    return names


def _is(node, aliases) -> bool:
    return isinstance(node, ast.Name) and node.id in aliases


def _literal(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _read_key(node, aliases) -> str | None:
    if isinstance(node, ast.Subscript) and _is(node.value, aliases):
        return _literal(node.slice)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"get", "pop", "setdefault"} and _is(node.func.value, aliases) and node.args):
        return _literal(node.args[0])
    if (isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn))
            and _is(node.comparators[0], aliases)):
        return _literal(node.left)
    return None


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
    lines += ["", "## Automatic runs and requests", "",
              "| Action | Under a grant | Counts against the cap | May be proposed |", "|---|---|---|---|"]
    lines += [f"| `{name}` | {_grant_column(a)} | {_cap_column(a)} | {_request_column(a)} |"
              for name, a in reg.actions.items()]
    return "\n".join(lines) + "\n"


def _grant_column(action: ActionDef) -> str:
    rule = action.grant_condition
    if rule is None:
        if action.effect_class in FLOOR:
            return "asks: floor class"
        return "asks: never auto-run" if action.never_auto else "asks: no condition declared"
    if isinstance(rule, Always):
        return f"yes: {rule.reason}"
    return f"condition: {rule.__name__}"


def _cap_column(action: ActionDef) -> str:
    return f"no: {action.cap_exempt}" if action.cap_exempt else "yes"


def _request_column(action: ActionDef) -> str:
    rule = action.requested_by
    if rule is None:
        return "only after the user confirms"
    return "any turn" if isinstance(rule, Always) else f"when the message passes {rule.__name__}"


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
