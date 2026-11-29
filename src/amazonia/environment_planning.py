"""Plan compatible, minimal *candidate* environments for several programs.

A Conda solve on the target architecture is still mandatory: Python constraints
and exact package pins cannot establish ABI/CUDA or transitive compatibility.
No installers or model calls are performed by this module.
"""
from __future__ import annotations

import re

from .software import normalize, recipe_id
from .storage import Blocked, ident

_PYTHON_VERSIONS = ("3.11", "3.12", "3.10", "3.13", "3.14", "3.15", "3.9")
_VERSION = re.compile(r"([0-9]+)\.([0-9]+)")
_CLAUSE = re.compile(r"(>=|<=|==|!=|>|<)([0-9]+)\.([0-9]+)")

def _version(value):
    if not isinstance(value, str) or not _VERSION.fullmatch(value):
        raise ValueError("Python candidate must be an explicit major.minor version")
    return tuple(int(x) for x in value.split("."))

def _accepts(requirement, version):
    """Evaluate a deliberate, bounded subset of Python version specifiers."""
    if requirement == "none":
        return True
    if not isinstance(requirement, str) or not requirement.strip():
        raise ValueError("Provide verified python_requires or 'none' for Python-free tools")
    clauses = requirement.replace(" ", "").split(",")
    if not clauses or any(not _CLAUSE.fullmatch(x) for x in clauses):
        raise ValueError("Use explicit Python specifiers such as >=3.9,<3.11")
    current = _version(version)
    for clause in clauses:
        match = _CLAUSE.fullmatch(clause)
        operator = match.group(1)
        expected = (int(match.group(2)), int(match.group(3)))
        if not {
            "==": current == expected, "!=": current != expected,
            ">=": current >= expected, "<=": current <= expected,
            ">": current > expected, "<": current < expected,
        }[operator]:
            return False
    return True

def _normalize_tool(spec, candidates):
    if not isinstance(spec, dict) or set(spec) != {
            "name", "packages", "python_requires", "tests"} and set(spec) != {
            "name", "packages", "python_requires", "tests", "timeout"}:
        raise ValueError("Each tool must declare name, packages, verified Python requirements and tests")
    name = ident(spec["name"])
    recipe = normalize({"backend": "conda", "packages": spec["packages"],
                        "tests": spec["tests"], "timeout": spec.get("timeout", 1800)})
    if any(pkg.split("=")[0].lower() == "python" for pkg in recipe["packages"]):
        raise ValueError("Set Python constraints in python_requires, not a per-tool package pin")
    available = [c for c in candidates if _accepts(spec["python_requires"], c)]
    if not available:
        raise Blocked(f"No candidate Python version satisfies {name}; inspect upstream requirements")
    return {"name": name, "recipe": recipe, "candidates": available,
            "python_requires": spec["python_requires"]}

def _compatible(group, tool):
    if not set(group["candidates"]) & set(tool["candidates"]):
        return False
    versions = {x.split("=")[0].lower(): x for item in group["tools"]
                for x in item["recipe"]["packages"]}
    for pkg in tool["recipe"]["packages"]:
        name = pkg.split("=")[0].lower()
        if name in versions and versions[name] != pkg:
            return False
    return sum(len(x["recipe"]["tests"]) for x in group["tools"]) + len(tool["recipe"]["tests"]) <= 20

def plan_toolsets(tools, python_candidates=None):
    """Find the fewest compatible proposed environments for up to 10 tools.

    Exact pinned package clashes and stated Python constraints are checked
    before planning. This is not a guarantee that any Conda solver can satisfy
    the proposed environment on a particular compute node.
    """
    if not isinstance(tools, list) or not 1 <= len(tools) <= 10:
        raise ValueError("Provide 1–10 tool requirements")
    candidates = list(_PYTHON_VERSIONS if python_candidates is None else python_candidates)
    if (not 1 <= len(candidates) <= 12 or
            len(set(candidates)) != len(candidates)):
        raise ValueError("Provide 1–12 distinct Python version candidates")
    for candidate in candidates:
        _version(candidate)
    items = [_normalize_tool(x, candidates) for x in tools]
    if len({item["name"] for item in items}) != len(items):
        raise ValueError("Duplicate software tool names")
    items.sort(key=lambda x: (len(x["candidates"]), x["name"]))

    best = None

    def search(i, groups):
        nonlocal best
        if best is not None and len(groups) >= len(best):
            return
        if i == len(items):
            best = [{"tools": list(g["tools"]), "candidates": list(g["candidates"])}
                    for g in groups]
            return
        tool = items[i]
        for group in groups:
            if not _compatible(group, tool):
                continue
            old_candidates = group["candidates"]
            group["candidates"] = [x for x in old_candidates if x in tool["candidates"]]
            group["tools"].append(tool)
            search(i + 1, groups)
            group["tools"].pop()
            group["candidates"] = old_candidates
        groups.append({"tools": [tool], "candidates": tool["candidates"]})
        search(i + 1, groups)
        groups.pop()

    search(0, [])
    if best is None:
        raise Blocked("No compatible environment grouping was found")
    planned = []
    for group in best:
        python = group["candidates"][0]
        packages = {x.split("=")[0].lower(): x for item in group["tools"]
                    for x in item["recipe"]["packages"]}
        # Pin the Python used by these tools, not the AMAZONIA interpreter.
        packages["python"] = "python=" + python
        tests = [t for item in group["tools"] for t in item["recipe"]["tests"]]
        timeout = max(item["recipe"]["timeout"] for item in group["tools"])
        recipe = normalize({"backend": "conda", "packages": list(packages.values()),
                            "tests": tests, "timeout": timeout})
        planned.append({"tools": sorted(t["name"] for t in group["tools"]),
                        "python": python, "recipe": recipe, "id": recipe_id(recipe),
                        "status": "candidate_requires_target_host_solve"})
    planned.sort(key=lambda group: group["tools"])
    return {"environments": planned, "environment_count": len(planned),
            "verified": False, "limited_to": "Declared Python constraints and pinned package conflicts",
            "next_step": "Solve on the target host, smoke-test, then register each environment"}
