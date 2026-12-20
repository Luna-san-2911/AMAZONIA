"""Bounded source-only repository index. Never import the project being studied."""
import ast
import re

from .workspace_paths import entries, workspace_path

MANIFESTS = {"pyproject.toml": "python", "requirements.txt": "pip", "setup.py": "python",
             "Pipfile": "pipenv", "package.json": "node", "Cargo.toml": "cargo", "go.mod": "go",
             "pom.xml": "maven", "build.gradle": "gradle", "Makefile": "make", "CMakeLists.txt": "cmake",
             "tox.ini": "tox", "pytest.ini": "pytest", "tsconfig.json": "typescript",
             "Dockerfile": "docker", "environment.yml": "conda", "uv.lock": "uv"}
DEFS = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def _symbols(tree, scope=""):
    for node in ast.iter_child_nodes(tree):
        inner = scope
        if isinstance(node, DEFS):
            inner = ".".join(filter(None, (scope, node.name)))
            yield "definition", node.name, node.lineno, inner
        elif isinstance(node, ast.Import):
            for alias in node.names:
                yield "dependency", alias.name, node.lineno, scope
        elif isinstance(node, ast.ImportFrom):
            yield "dependency", "." * node.level + (node.module or ""), node.lineno, scope
            for alias in node.names:
                yield "reference", alias.name, node.lineno, scope
        elif isinstance(node, ast.Call):
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name:
                yield "call", name, node.lineno, scope
        elif isinstance(node, (ast.Attribute, ast.Name)):
            yield "reference", getattr(node, "id", getattr(node, "attr", "")), node.lineno, scope
        yield from _symbols(node, inner)


def _tokens(value):
    return set(re.findall(r"[a-z0-9]+", re.sub("([a-z])([A-Z])", r"\1 \2", value).lower()))


def _match(kind, name, parent, query, operation):
    if operation == "search":
        return kind == "definition" and _tokens(query) <= _tokens(parent)
    if operation == "callees":
        return kind == "call" and parent.split(".")[-1] == query
    return kind == operation and (not query or query in {name, parent})


def inspect_repository(root, operation, query="", scope=".", offset=0):
    if type(offset) is not int or offset < 0 or len(query) > 300:
        raise ValueError("Use a short query and nonnegative offset")
    base = workspace_path(root, scope)
    hits, skipped, scanned, count = [], 0, 0, 0
    paths = entries(base) if base.is_dir() else [base]
    for file in paths:
        rel = file.relative_to(root).as_posix()
        if operation == "map":
            kind = MANIFESTS.get(file.name)
            if file.name == "AGENTS.md":
                kind = "instructions"
            elif re.search(r"(^|/)(tests?/|test_)|(_test\.|\.spec\.|\.test\.)", rel):
                kind = "test"
            elif ".github/workflows/" in rel:
                kind = "ci"
            elif not kind:
                kind = "source"
            items = [(kind, file.name, 1, "")]
        elif file.suffix == ".py":
            size = file.stat().st_size
            if size > 512_000 or size + scanned > 8_000_000:
                skipped += 1
                continue
            scanned += size
            try:
                tree = ast.parse(file.read_bytes())
                items = [row for row in _symbols(tree) if _match(*row[:2], row[3], query, operation)]
            except (SyntaxError, UnicodeError, RecursionError, ValueError):
                skipped += 1
                continue
        else:
            continue
        for kind, name, line, parent in items:
            if count >= offset:
                if len(hits) == 60:
                    return {"items": hits, "next_offset": count, "skipped": skipped}
                hits.append({"path": rel, "kind": kind, "name": name[:180], "line": line,
                             "scope": parent[:240]})
            count += 1
    return {"items": hits, "next_offset": None, "skipped": skipped}
