"""Replay synthetic malformed tool calls through the bridge's validation, before and after repair.

No model, no network and no capability is invoked: each call is only checked against the schema
the way Capabilities.invoke checks it (check_arguments), once as sent and once after
argument_repair.repair. The corpus is built from the eight Home capability schemas and the worker
capability schemas: for every parameter it makes one mistake per applicable repair code plus
common mistakes that must stay errors. Prints per-kind and total INVALID_ARGUMENTS rates.

    PYTHONPATH=src python scripts/r40_reliability.py [--json]
"""
import argparse
import json
import tempfile
from collections import defaultdict
from pathlib import Path

from amazonia.actions import Actions
from amazonia.argument_repair import repair
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home
from amazonia.tool_arguments import check_arguments, example
from amazonia.tool_errors import ToolError
from amazonia.workspace_tools import worker_tools


def capability_sets(root):
    """Name -> Capabilities for the Home tools and the worker tools, built on empty temporary state."""
    home = Home(root / "state", root / "vault", remote_factory=lambda host: None)
    work = root / "work"
    work.mkdir()
    return {"home": Capabilities(create_tools(home, Actions(home), "r40")),
            "worker": Capabilities(worker_tools(work, True))}


def valid_base(schema):
    return {key: example(schema["properties"][key]) for key in schema["required"]}


def mutations(schema):
    """Yield (kind, arguments, repairable) for one tool schema; every call is invalid as sent."""
    base = valid_base(schema)
    for key, rule in schema["properties"].items():
        good = example(rule)
        options = rule.get("anyOf", [rule])
        kinds = {o.get("type") for o in options}
        enum = next((o["enum"] for o in options if "enum" in o), None)

        def with_(value, base=base, key=key):
            return {**base, key: value}

        if "object" in kinds:
            yield "json_string", with_(json.dumps(good if isinstance(good, dict) else {})), True
            yield "object_broken_json", with_("{not json"), False
            yield "object_as_list", with_([1]), False
        if "array" in kinds:
            yield "json_string", with_(json.dumps(good if isinstance(good, list) else [])), True
            if good:
                yield "scalar_to_list", with_(good[0]), True
            yield "array_wrong_item", with_([{"x": 1}]), False
        if enum:
            first = enum[0] if enum[0] else next((m for m in enum if m), "")
            if first:
                yield "enum_match", with_(first.upper().replace("_", "-")), True
                yield "enum_match", with_(" " + first.replace("_", " ") + " "), True
            yield "enum_unknown", with_("definitely_not_a_member"), False
        if "integer" in kinds:
            yield "int_string", with_("7"), True
            yield "int_float_string", with_("7.5"), False
            yield "int_float", with_(7.5), False
        if key not in schema["required"] and "null" not in kinds:
            yield "null_dropped", with_(None), True
        if key in schema["required"]:
            yield "missing_required", {k: v for k, v in base.items() if k != key}, False
        if kinds <= {"string"} and not enum:
            yield "string_as_number", with_(12), False
    yield "unknown_key", {**base, "bogus_field": 1}, False


def verdict(name, entry, arguments):
    """True when the bridge's validation rejects `arguments` with INVALID_ARGUMENTS."""
    fn, sig, schema = entry
    try:
        check_arguments(name, sig, schema, arguments, invalid=getattr(fn, "invalid_argument", None))
    except ToolError as exc:
        return exc.details["code"] == "INVALID_ARGUMENTS"
    return False


def run():
    kinds = defaultdict(lambda: [0, 0, 0])  # kind -> [calls, invalid before, invalid after]
    with tempfile.TemporaryDirectory() as tmp:
        for group, caps in capability_sets(Path(tmp)).items():
            for name, entry in caps.functions.items():
                if not entry[2]["properties"]:
                    continue
                for kind, arguments, _ in mutations(entry[2]):
                    fixed, _ = repair(entry[2], arguments)
                    row = kinds[(kind, "repairable" if kind in REPAIR_KINDS else "not repairable")]
                    row[0] += 1
                    row[1] += verdict(name, entry, arguments)
                    row[2] += verdict(name, entry, fixed)
    return kinds


REPAIR_KINDS = {"json_string", "enum_match", "scalar_to_list", "int_string", "null_dropped"}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    kinds = run()
    total = [sum(row[i] for row in kinds.values()) for i in range(3)]
    if args.json:
        print(json.dumps({"kinds": {f"{k[0]}": v for k, v in sorted(kinds.items())}, "total": total}))
        return
    print(f"{'kind':22} {'class':15} {'calls':>5} {'invalid before':>15} {'invalid after':>14}")
    for (kind, label), (calls, before, after) in sorted(kinds.items()):
        print(f"{kind:22} {label:15} {calls:5} {before:6} ({before / calls:4.0%})   {after:6} ({after / calls:4.0%})")
    calls, before, after = total
    print(f"{'TOTAL':22} {'':15} {calls:5} {before:6} ({before / calls:4.0%})   {after:6} ({after / calls:4.0%})")


if __name__ == "__main__":
    main()
