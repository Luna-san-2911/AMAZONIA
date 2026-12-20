"""Approval-bound artifact and regression requirements for a coding worktree."""
import ast
import json
import math
import re

from .storage import Blocked, checksum
from .workspace_paths import verify_path_list, workspace_path


def requirements(write, tests, regression_paths=None, output_checks=None):
    paths = verify_path_list(regression_paths)
    outputs = [] if output_checks is None else output_checks
    if not isinstance(outputs, list) or len(outputs) > 16:
        raise ValueError("Provide at most 16 output checks")
    if (paths or outputs) and not (write and tests):
        raise ValueError("New tests and output checks require approved writes and independent tests")
    if len(set(p.casefold() for p in paths)) != len(paths):
        raise ValueError("Duplicate regression test path")
    for name in paths:
        if not any(name in argv[1:] for argv in tests):
            raise ValueError("Include each new regression path explicitly in a reviewed test command")
        if not re.fullmatch(r"tests/(?:[a-zA-Z0-9_-]+/)*test_[a-zA-Z0-9_]+\.py", name):
            raise ValueError("New regression tests must be tests/test_*.py files")
    if len(json.dumps(outputs, allow_nan=False)) > 12000:
        raise ValueError("Use bounded output checks")
    for spec in outputs:
        if not isinstance(spec, dict) or not {"path", "format"} <= spec.keys() <= {
                "path", "format", "sha256", "contains", "equals", "sum_from"}:
            raise ValueError("Invalid output check")
        verify_path_list([spec["path"]])
        if spec["format"] not in ("json", "text") or len(spec) < 3:
            raise ValueError("Specify json or text and at least one content check")
        if "sha256" in spec and (not isinstance(spec["sha256"], str) or
                                 not re.fullmatch("[0-9a-f]{64}", spec["sha256"])):
            raise ValueError("Invalid expected file hash")
        if "contains" in spec and not (isinstance(spec["contains"], str) and spec["contains"].strip()):
            raise ValueError("Specify required text")
        if "sum_from" in spec:
            verify_path_list([spec["sum_from"]])
            if spec["format"] != "json" or spec["sum_from"] == spec["path"]:
                raise ValueError("Sum verification requires separate input and JSON output")
    return paths, outputs


def scoped_protection(root, protected, regressions, *, new):
    for name in regressions:
        if new and workspace_path(root, name, create=True).exists():
            raise Blocked("Cannot authorize an existing test for replacement")
    return lambda name: name not in regressions and protected(name)


def _text(path):
    if not path.is_file() or not 0 < path.stat().st_size <= 1_000_000:
        raise ValueError("Expected nonempty output up to 1 MB")
    return path.read_text(encoding="utf8")


def _artifact(root, spec):
    path = workspace_path(root, spec["path"])
    text = _text(path)
    value = json.loads(text) if spec["format"] == "json" else text
    if spec["format"] == "json":
        json.dumps(value, allow_nan=False)
    observed = checksum(path)
    passed = observed == spec.get("sha256", observed) and spec.get("contains", "") in text
    if "equals" in spec:
        passed &= json.dumps(value, sort_keys=True) == json.dumps(spec["equals"], sort_keys=True)
    result = {"path": spec["path"], "sha256": observed, "format": spec["format"]}
    if "sum_from" in spec:
        source = workspace_path(root, spec["sum_from"])
        numbers = json.loads(_text(source))
        if not isinstance(numbers, list) or not numbers or not all(
                type(n) in (float, int) and math.isfinite(n) for n in numbers):
            raise ValueError("Expected a nonempty finite numeric vector")
        total = sum(numbers) if all(type(n) is int for n in numbers) else math.fsum(numbers)
        passed &= type(value) in (int, float) and value == total
        result.update(input_sha256=checksum(source), expected_sum=total)
    return {**result, "passed": passed}


def inspect_outputs(root, regressions, outputs):
    results = []
    for spec in [*({"path": name, "format": "test"} for name in regressions), *outputs]:
        try:
            if spec["format"] == "test":
                path = workspace_path(root, spec["path"])
                tree = ast.parse(_text(path))
                cases = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                         and n.name.startswith("test_") and any(isinstance(x, ast.Assert) for x in ast.walk(n))]
                results.append({**spec, "sha256": checksum(path), "passed": bool(cases)})
            else:
                results.append(_artifact(root, spec))
        except (Blocked, ValueError, OSError, SyntaxError, OverflowError, RecursionError) as exc:
            results.append({"path": spec["path"], "passed": False, "error": type(exc).__name__})
    return results
