"""Repair the common, unambiguous shape mistakes in model tool arguments before validation.

Weak models send `{"parameters": "{...}"}`, `"Scope-Brief"` for an enum, `"3"` for an integer, a
bare string for a list, or null for an optional field. Each of those has exactly one sensible
reading, so the call is fixed and the result says so (`arguments_repaired`), which teaches the
right shape. Nothing here widens a schema or invents a value: required keys stay required, an
ambiguous enum stays an error, and objects are never rewritten beyond parsing a JSON string
(`propose.parameters` is fingerprinted on what the owner sees).

Codes: json_string, enum_match, scalar_to_list, int_string, null_dropped.
"""
import json
import re

from .tool_arguments import _valid

CODES = ("json_string", "enum_match", "scalar_to_list", "int_string", "null_dropped")
_INT = re.compile(r"-?[0-9]{1,15}")
_SEPARATORS = re.compile(r"[\s_-]+")
_MAX_TEXT = 200_000


def _fold(text):
    return _SEPARATORS.sub("", text.casefold())


def _json(text, kind):
    """The parsed list or dict of a JSON string, or None when it is not valid JSON of that type."""
    if len(text) > _MAX_TEXT:
        return None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, kind) else None


def _enum(rule, value):
    members = [m for m in rule.get("enum", ()) if isinstance(m, str)]
    found = [m for m in members if _fold(m) == _fold(value)]
    return found[0] if len(found) == 1 else None


def _bounded(rule, number):
    low, high = rule.get("minimum"), rule.get("maximum")
    return (low is None or number >= low) and (high is None or number <= high)


def _fix(rule, value):
    """(value, code): `value` mended for `rule`, or unchanged with code None. Never raises."""
    if not rule or _valid(rule, value):
        return value, None
    if "anyOf" in rule:
        fixes = [fixed for fixed in (_fix(option, value) for option in rule["anyOf"]) if fixed[1]]
        distinct = {json.dumps(v, sort_keys=True, default=str) for v, _ in fixes}
        return fixes[0] if fixes and len(distinct) == 1 else (value, None)
    kind = rule.get("type")
    if kind == "string" and isinstance(value, str) and "enum" in rule:
        member = _enum(rule, value)
        return (member, "enum_match") if member is not None else (value, None)
    if kind == "integer" and isinstance(value, str) and _INT.fullmatch(value):
        number = int(value)
        return (number, "int_string") if _bounded(rule, number) else (value, None)
    if kind in ("object", "array") and isinstance(value, str):
        parsed = _json(value, dict if kind == "object" else list)
        if kind == "object" or parsed is not None:
            if parsed is None:
                return value, None
            fixed = _items(rule, parsed)[0] if kind == "array" else parsed
            return (fixed, "json_string") if _valid(rule, fixed) else (value, None)
    if kind == "array":
        if isinstance(value, list):
            fixed, codes = _items(rule, value)
            return (fixed, codes[0]) if codes and _valid(rule, fixed) else (value, None)
        if isinstance(value, str) and value.lstrip()[:1] in ("[", "{"):
            return value, None  # broken or wrong-type JSON is not one string element
        item, _ = _fix(rule.get("items", {}), value)
        if _valid(rule.get("items", {}), item) and not isinstance(value, (list, type(None))):
            return [item], "scalar_to_list"
    return value, None


def _items(rule, values):
    codes, fixed = [], []
    for value in values:
        new, code = _fix(rule.get("items", {}), value)
        fixed.append(new)
        if code:
            codes.append(code)
    return fixed, codes


def repair(schema, arguments):
    """(arguments, codes): the arguments with every safe repair applied and one code per repair."""
    props, codes = schema["properties"], []
    # A whole arguments value sent as a JSON string stays an error: it is pinned and names the shape.
    if not props:
        return arguments, codes  # nothing to mend; a tool without parameters has its own handling
    if not isinstance(arguments, dict):
        return arguments, codes
    fixed = {}
    for key, value in arguments.items():
        rule = props.get(key) if isinstance(key, str) else None
        if rule is None:
            fixed[key] = value
        elif value is None and key not in schema["required"] and not _valid(rule, value):
            codes.append("null_dropped")
        else:
            value, code = _fix(rule, value)
            fixed[key] = value
            if code:
                codes.append(code)
    return (fixed if codes else arguments), codes
