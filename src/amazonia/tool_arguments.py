"""Check MCP tool arguments against a capability schema and name what is wrong.

Errors are curated: they name schema fields and allowed values and never echo a
model-supplied value or Python's own TypeError text. The one exception is an
unknown parameter name, which is the model's own key: it is echoed as the field
only when it is a short identifier (at most 32 characters). A tool without
parameters ignores stray arguments instead (ignored_arguments).
"""
import json
import re

from .tool_errors import MAX_ALLOWED, ArgumentError

MAX_MESSAGE = 400
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,31}")
_KINDS = {"string": "a string", "boolean": "true or false", "integer": "an integer",
          "null": "null", "array": "a list", "object": "a JSON object"}


def _valid(schema, value):
    if not schema:
        return True
    if "anyOf" in schema:
        return any(_valid(s, value) for s in schema["anyOf"])
    kind = schema.get("type")
    ok = {
        "string": lambda: isinstance(value, str),
        "boolean": lambda: type(value) is bool,
        "integer": lambda: type(value) is int,
        "null": lambda: value is None,
        "array": lambda: isinstance(value, list) and all(_valid(schema.get("items", {}), x) for x in value),
        "object": lambda: isinstance(value, dict),
    }[kind]()
    return ok and ("enum" not in schema or value in schema["enum"])


def expected(schema):
    """A short description of what a schema accepts, e.g. 'a list of strings or null'."""
    if "anyOf" in schema:
        return " or ".join(dict.fromkeys(expected(s) for s in schema["anyOf"]))
    if "enum" in schema:
        return "one of the allowed values"
    kind = _KINDS.get(schema.get("type"), "a JSON value")
    items = schema.get("items")
    if items and schema.get("type") == "array":
        return kind + " of " + expected(items).removeprefix("an ").removeprefix("a ") + "s"
    return kind


def example(schema):
    """One valid value built from a schema: the first enum member, else a minimal value of the type."""
    if "anyOf" in schema:
        options = [o for o in schema["anyOf"] if o.get("type") != "null"] or schema["anyOf"]
        return example(options[0])
    if "enum" in schema:
        return schema["enum"][0]
    kind = schema.get("type")
    if kind == "array":
        return [example(schema["items"])] if schema.get("items") else []
    return {"string": "text", "boolean": True, "integer": 1, "null": None, "object": {}}.get(kind)


def _example_text(field, schema):
    return f' Example: {{"{field}": {json.dumps(example(schema))}}}'


def _bounded(message, limit=MAX_MESSAGE):
    return message if len(message) <= limit else message[:limit - 3].rstrip() + "..."


def _choices(schema):
    if "anyOf" in schema:
        return [value for option in schema["anyOf"] for value in _choices(option)]
    return list(schema.get("enum", ()))


def ignored_arguments(tool, schema, args):
    """For a tool without parameters, what a call's arguments carried that the tool ignores.

    None when the arguments are checked as usual: the tool has parameters, or the value is
    a non-empty non-object (a real mistake, rejected by check_arguments). Null and blank
    strings carry nothing and count as no arguments. The record never holds a value: only
    the number of keys and the first eight that are short identifiers.
    """
    if schema["properties"]:
        return None
    if args is None or (isinstance(args, str) and not args.strip()):
        return {"tool": tool, "keys": 0, "names": []}
    if not isinstance(args, dict) or not args:
        return None
    names = [key for key in args if isinstance(key, str) and _NAME.fullmatch(key)]
    return {"tool": tool, "keys": len(args), "names": names[:8]}


def check_arguments(tool, sig, schema, args, *, invalid=None):
    """Bind `args` to `sig` or raise an ArgumentError naming the first offending field.

    `invalid(field, value)` may supply the tool's own curated error for a value the schema
    rejects (egin_bridge.invalid_argument); None keeps the generic message.
    """
    accepted = list(schema["properties"])
    if not isinstance(args, dict):
        form = "a JSON string" if isinstance(args, str) else "a non-object value"
        raise ArgumentError("arguments", f"Send the arguments of {tool} as a JSON object, not {form}.",
                            parameters=accepted)
    unknown = [key for key in args if key not in schema["properties"]]
    if unknown:
        named = isinstance(unknown[0], str) and _NAME.fullmatch(unknown[0])
        field = unknown[0] if named else "arguments"
        names = ", ".join(accepted[:MAX_ALLOWED])
        message = (f"{tool} takes no parameters; call it with an empty object." if not accepted else
                   f"Unknown parameter {field} for {tool}; allowed: {names}." if named else
                   f"Unknown parameter for {tool}; allowed: {names}.")
        raise ArgumentError(field, message, allowed=accepted, value=field if named else None)
    missing = [key for key in schema["required"] if key not in args]
    if missing:
        field = missing[0]
        raise ArgumentError(field, _bounded(f"{tool} requires the parameter {field} ("
                            f"{expected(schema['properties'][field])})."
                            + _example_text(field, schema["properties"][field])), parameters=accepted,
                            allowed=_choices(schema["properties"][field]))
    for key, value in args.items():
        rule = schema["properties"][key]
        if not _valid(rule, value):
            custom = invalid(key, value) if invalid is not None else None
            if custom is not None:
                raise custom
            quoted = isinstance(value, str) and "integer" in expected(rule)
            message = _bounded(f"Parameter {key} of {tool} must be {expected(rule)}"
                               + (" (send a JSON number, not a quoted string)." if quoted else ".")
                               + _example_text(key, rule))
            raise ArgumentError(key, message, allowed=_choices(rule), value=value,
                                expected=expected(rule))
    return sig.bind(**args)


def check_int(tool, field, value, minimum, maximum=None):
    """`value` when it is an integer within bounds; else an ArgumentError naming the field and bound."""
    if type(value) is not int:
        raise ArgumentError(field, f"Parameter {field} of {tool} must be an integer.")
    shown = value if abs(value) < 10**15 else "an out-of-range number"
    for bound, wrong, word in ((minimum, value < minimum, "least"),
                               (maximum, maximum is not None and value > maximum, "most")):
        if wrong:
            raise ArgumentError(field, f"Parameter {field} of {tool} must be at {word} {bound} (got {shown}).",
                                minimum=minimum, maximum=maximum)
    return value
