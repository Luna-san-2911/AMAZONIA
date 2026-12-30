"""Find the parameter names an action reads without declaring them.

`undeclared_reads` scans an action's preflight, dispatch, prepare, summary and project memory
handlers with `ast` and returns the keys they read that `ActionDef.params` does not declare.
"""
from __future__ import annotations

import ast
import inspect
import sys
import textwrap

from .action_defs.definition import ActionDef, Memory


def undeclared_reads(action: ActionDef) -> dict[str, set[str]]:
    """Find parameter keys an action reads without declaring.

    The result maps each handler role to the undeclared names; empty groups are left out.
    A read is `p["x"]`, `p.get("x")`, `p.pop("x")`, `"x" in p` or any of those on a copy made by
    `dict(p)`. A handler defined in the action's folder is scanned with every function of that
    file whose parameter uses the same name. A shared handler is scanned as itself.
    """
    found: dict[str, set[str]] = {}
    memory = action.memory if isinstance(action.memory, Memory) else None
    handlers = (("preflight", action.preflight, 2), ("dispatch", action.dispatch, 3),
                ("prepare", action.prepare, 2), ("summary", action.summary, 0),
                ("memory scope", memory and memory.scope, 1), ("memory proof", memory and memory.proof, 0),
                ("memory failure check", memory and memory.confirmed_failure, 1))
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
