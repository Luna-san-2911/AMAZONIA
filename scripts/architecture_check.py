"""Reproducible structural inventory and dependency checks for the agent package."""
import argparse
import ast
from collections import defaultdict
import hashlib
import json
from pathlib import Path


def inventory(root):
    modules = {}
    definitions = {}
    references = []
    functions = []
    bodies = defaultdict(list)
    for path in sorted((root / "src/amazonia").rglob("*.py")):
        name = ".".join(path.relative_to(root / "src/amazonia").with_suffix("").parts)
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        imports = set()
        definitions[name] = {item.name for item in tree.body
                             if isinstance(item, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef))}
        for item in tree.body:
            if isinstance(item, (ast.Import, ast.ImportFrom)):
                definitions[name].update(a.asname or a.name.split(".")[0] for a in item.names)
            if isinstance(item, (ast.Assign, ast.AnnAssign)):
                definitions[name].update(n.id for n in ast.walk(item)
                                         if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level:
                if node.module:
                    imports.add(node.module)
                    references.extend((name, node.module, item.name) for item in node.names)
                else:
                    imports.update(item.name for item in node.names)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                size = node.end_lineno - node.lineno + 1
                branches = sum(isinstance(item, (ast.If, ast.For, ast.While, ast.ExceptHandler))
                               for item in ast.walk(node))
                label = name + "." + node.name
                functions.append({"name": label, "lines": size, "branches": branches})
                if size >= 12:
                    key = ast.dump(ast.Module(body=node.body, type_ignores=[]))
                    bodies[hashlib.sha256(key.encode()).hexdigest()].append(label)
        modules[name] = {"lines": len(source.splitlines()), "imports": sorted(imports)}
    # Include deferred imports. A strongly connected component signals coupling,
    # even when lazy loading prevents an import-time exception.
    seen, order = set(), []
    reverse = defaultdict(set)

    def visit(name):
        if name in seen:
            return
        seen.add(name)
        for other in modules[name]["imports"]:
            if other in modules:
                reverse[other].add(name)
                visit(other)
        order.append(name)

    for name in modules:
        visit(name)
    groups = []
    while order:
        pending = [order.pop()]
        group = []
        while pending:
            name = pending.pop()
            if name in seen:
                seen.remove(name)
                group.append(name)
                pending.extend(reverse[name])
        if len(group) > 1:
            groups.append(sorted(group))
    missing = [(source, module, item) for source, module, item in references
               if module not in definitions or item not in definitions[module]]
    return {"modules": modules, "cycles": groups, "missing_imports": missing,
            "duplicates": [group for group in bodies.values() if len(group) > 1],
            "functions": sorted(functions, key=lambda row: -row["lines"])}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, default=Path("."))
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = inventory(args.root)
    print(json.dumps(result, indent=2))
    if args.check:
        if result["cycles"] or result["missing_imports"]:
            raise SystemExit(f"Review dependencies: {result['cycles']} {result['missing_imports']}")
        for leaf in ("storage", "process", "tool_errors", "task_runtime"):
            unrelated = set(result["modules"][leaf]["imports"]) - {"storage", "telemetry"}
            if unrelated:
                raise SystemExit(f"{leaf} depends on higher layers: {sorted(unrelated)}")
        for module, metrics in result["modules"].items():
            if metrics["lines"] > 400:
                raise SystemExit(f"Review module responsibilities: {module} ({metrics['lines']} lines)")
        for function in result["functions"]:
            if function["lines"] > 165 or function["branches"] > 42:
                raise SystemExit(f"Review function complexity: {function}")
