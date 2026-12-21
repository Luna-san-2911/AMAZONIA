"""Report top-level package dependencies without importing application code."""
import ast
from graphlib import TopologicalSorter
from pathlib import Path


def dependencies(root):
    files = {path.stem: path for path in root.glob("*.py")}
    graph = {}
    for name, path in files.items():
        edges = set()
        for node in ast.parse(path.read_bytes(), filename=str(path)).body:
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                if node.module:
                    edges.add(node.module.split(".")[0])
                else:
                    edges.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module == "amazonia":
                edges.update(alias.name for alias in node.names)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                for module in modules:
                    if module.startswith("amazonia."):
                        edges.add(module.split(".")[1])
        graph[name] = edges.intersection(files)
    return graph


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1] / "src" / "amazonia"
    graph = dependencies(root)
    print(len(graph), "modules,", sum(map(len, graph.values())), "edges")
    for name in sorted(graph):
        print(name, "imports", len(graph[name]), "used by", sum(name in v for v in graph.values()))
    list(TopologicalSorter(graph).static_order())
    print("No top-level import cycles")
