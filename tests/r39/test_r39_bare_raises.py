"""F1.1 guard: no new bare `raise ValueError(...)` / `raise Blocked(...)` in capability modules.

A bare ValueError or Blocked crosses the capability bridge only as the generic text of
`tool_errors.public_error`, so the model cannot correct its call. New code raises
`ArgumentError` (naming the field) or `ToolError` (a curated code and message).

Capability modules: every `amazonia` module or subpackage in the static import closure
(module-level and deferred imports: `from .x import y`, `from . import x`, `from amazonia
import x`, `from amazonia.x import y`, `import amazonia.x`, and relative imports inside
subpackages) of
- `core_tools` (the Home MCP capabilities given to Egin),
- `actions` (proposal, approval and execution),
- `action_dispatch` and `action_preflight` (the views that run an approved action), and
- every folder of `action_defs` (the effect and the read-only checks of each action; the
  registry loads them by name, so no import names them).
An import closure over-approximates what a call can reach; that is deliberate, because a
raise deep in a helper (storage, ssh, slurm) reaches the model exactly like one in a tool.
The CLI, chat, setup and SSH-onboarding modules fall outside the closure on their own.

EXCLUDED is empty, on purpose. Install and bootstrap modules inside the closure are
reached from capability code: `onboarding` from `actions.propose` and preflight (model
lookup), `bootstrap_package`, `egin_install` and `egin_prebuilt` from Remote deployment
(`remote_egin`, `remote_transport`), `installation` from `evolution`. Add an entry only for
a module that never runs under a capability, with the reason as its value.

Not caught: a raise of a prebuilt exception (`err = ValueError(); raise err`), a re-raise
(`raise`), an exception raised by the standard library or by a call such as `ident()`, and
a raise of a subclass of ValueError or Blocked other than those two names.

The existing sites are counted per module in fixtures/bare_raises.json, so moving a
function within a module does not fail. The scan must equal the list for every module: a
new site fails, and a converted site fails until the list is updated. The list total must
equal TOTAL_CEILING, which only ever goes down. Regenerate the list with
`python tests/r39/test_r39_bare_raises.py`; it refuses to write a total above the ceiling.
"""
from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "src" / "amazonia"
ALLOWED = Path(__file__).with_name("fixtures") / "bare_raises.json"
ENTRY_POINTS = ("core_tools", "actions", "action_dispatch", "action_preflight")
EXCLUDED: dict[str, str] = {}
BARE = {"ValueError", "Blocked"}
TOTAL_CEILING = 1171


def _file(module, package=None):
    """The source file of a dotted module name ("" is the package), or None."""
    package = package or PACKAGE
    base = package.joinpath(*module.split(".")) if module else package
    for candidate in (base.with_suffix(".py") if module else None, base / "__init__.py"):
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _tree(module, package=None):
    return ast.parse(_file(module, package).read_text(encoding="utf-8-sig"))


def _references(module, package=None):
    """(imported amazonia module name, is_required) pairs of one module's imports."""
    package = package or PACKAGE
    is_package = _file(module, package).name == "__init__.py"
    parts = module.split(".") if module else []
    here = parts if is_package else parts[:-1]
    for node in ast.walk(_tree(module, package)):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "amazonia" or alias.name.startswith("amazonia."):
                    yield alias.name[len("amazonia."):] if "." in alias.name else "", True
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = here[:len(here) - (node.level - 1)] if node.level > 1 else here
                target = ".".join([*base, *(node.module.split(".") if node.module else [])])
            elif node.module == "amazonia" or (node.module or "").startswith("amazonia."):
                target = node.module[len("amazonia."):] if "." in node.module else ""
            else:
                continue
            yield target, True
            for alias in node.names:
                name = f"{target}.{alias.name}" if target else alias.name
                # `from pkg import x`: x is a submodule when a file exists; else a name, which
                # must then be a module only for `from . import x` / `from amazonia import x`.
                yield name, not target and alias.name != "*" and not _defines(package, alias.name)


def _defines(package, name):
    init = package / "__init__.py"
    if not init.is_file():
        return False
    tree = ast.parse(init.read_text(encoding="utf-8-sig"))
    return any(isinstance(t, ast.Name) and t.id == name
               for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
               for t in (node.targets if isinstance(node, ast.Assign) else [node.target]))


def unmapped_imports(package=None):
    """Imports that name an amazonia module the scanner cannot map to a file."""
    package = package or PACKAGE
    missing = set()
    for module in capability_modules(package):
        for name, required in _references(module, package):
            if required and _file(name, package) is None:
                missing.add(f"{module or '<package>'} -> {name}")
    return sorted(missing)


def capability_modules(package=None, entry_points=None):
    package = package or PACKAGE
    seen, todo = set(), list(entry_points or ENTRY_POINTS)
    if entry_points is None and (package / "action_defs").is_dir():
        todo += [f"action_defs.{folder.name}" for folder in sorted((package / "action_defs").iterdir())
                 if (folder / "__init__.py").is_file()]
    while todo:
        module = todo.pop()
        if module in seen or module in EXCLUDED or _file(module, package) is None:
            continue
        seen.add(module)
        todo.extend(name for name, _ in _references(module, package))
    return sorted(seen)


def _bare_name(exc):
    target = exc.func if isinstance(exc, ast.Call) else exc
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return None


def bare_raises(package=None, entry_points=None):
    package = package or PACKAGE
    sites = Counter()
    for module in capability_modules(package, entry_points):
        for node in ast.walk(_tree(module, package)):
            if isinstance(node, ast.Raise) and node.exc is not None and _bare_name(node.exc) in BARE:
                sites[module or "<package>"] += 1
    return dict(sorted(sites.items()))


def test_entry_points_and_known_capability_modules_are_scanned():
    modules = capability_modules()
    assert set(ENTRY_POINTS) | {"local_inspection", "egin_bridge", "tool_errors", "storage"} <= set(modules)
    assert not {"cli", "chat", "setup_steps"} & set(modules)


def test_every_amazonia_import_maps_to_a_file():
    assert unmapped_imports() == []


def test_exclusions_are_real_modules_with_a_reason():
    for module, reason in EXCLUDED.items():
        assert _file(module) is not None and len(reason) > 20, module


def test_no_new_bare_raise_and_the_allow_list_only_shrinks():
    allowed = json.loads(ALLOWED.read_text(encoding="utf-8"))
    actual = bare_raises()
    added = {k: (allowed.get(k, 0), v) for k, v in actual.items() if v > allowed.get(k, 0)}
    assert not added, ("New bare ValueError/Blocked raises in capability code (listed, found); raise "
                       "a typed Blocked or PreconditionFailed for refusals, ToolError for model-visible tool failures, "
                       "or ArgumentError for bad arguments. After converting existing sites, update the ratchet with "
                       f"python tests/r39/test_r39_bare_raises.py. Found {added}")
    for module in sorted(set(allowed) | set(actual)):
        assert actual.get(module, 0) == allowed.get(module, 0), (
            f"{module}: sites were converted; shrink tests/r39/fixtures/bare_raises.json")
    assert sum(allowed.values()) == TOTAL_CEILING, (
        f"The allow-list totals {sum(allowed.values())}; lower TOTAL_CEILING to match (never raise it)")


def test_local_inspection_has_no_bare_raise():
    assert "local_inspection" not in bare_raises()


def test_scanner_follows_every_import_form(tmp_path):
    pkg = tmp_path / "amazonia"
    (pkg / "agent").mkdir(parents=True)
    (pkg / "__init__.py").write_text("VERSION = 1\n")
    (pkg / "entry.py").write_text(
        "from amazonia import absolute\nfrom . import sibling\nimport amazonia.dotted\n"
        "from .agent import deep\ndef f():\n    from amazonia.lazy import x\n"
        "    raise ValueError('x')\n")
    for name in ("absolute", "sibling", "dotted", "lazy"):
        (pkg / f"{name}.py").write_text("def g():\n    raise storage.Blocked('y')\n")
    (pkg / "agent" / "__init__.py").write_text("from ..sibling import g\n")
    (pkg / "agent" / "deep.py").write_text("err = ValueError()\nraise err\nraise ArgumentError('f', 'm')\n")
    assert bare_raises(pkg, ("entry",)) == {"absolute": 1, "dotted": 1, "entry": 1, "lazy": 1, "sibling": 1}
    assert "agent.deep" in capability_modules(pkg, ("entry",))


def test_unmappable_import_is_reported(tmp_path, monkeypatch):
    pkg = tmp_path / "amazonia"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("")
    for name in ENTRY_POINTS:
        (pkg / f"{name}.py").write_text("from . import vanished\nfrom .gone import y\nfrom amazonia import also_gone\n")
    assert unmapped_imports(pkg) == [f"{m} -> {n}" for m in sorted(ENTRY_POINTS)
                                     for n in ("also_gone", "gone", "vanished")]


if __name__ == "__main__":
    found = bare_raises()
    if sum(found.values()) > TOTAL_CEILING:
        raise SystemExit(f"Refusing to write: {sum(found.values())} bare raises exceed TOTAL_CEILING "
                         f"{TOTAL_CEILING}; convert the new sites instead")
    with open(ALLOWED, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(found, indent=1) + "\n")
