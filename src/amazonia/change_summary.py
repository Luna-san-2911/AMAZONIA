"""What a code_task run actually changed, for its result (read-only; nothing is executed).

`begin` saves the files already changed against HEAD when a run starts, so `report` lists
only this run's changes; diff_stat stays cumulative since the base and includes untracked,
non-ignored files. Git is only queried (no index or object writes), Python is only parsed.
"""
from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import re
from pathlib import Path

from .process import GIT_READ, read_git, run
from .storage import write_json

MAX_FILES, MAX_NAMES, MAX_CHARS, MAX_STAT = 20, 12, 4000, 3000
_SCANNED, _FILE_BYTES, _START_BYTES = 200, 500_000, 4_000_000
# Text the runtime appends to the approved objective (action_dispatch); it is not the request.
_APPENDED = ("\n\nSelected guidance (advisory", "\n\nApproved reusable scientific method")
_REQUEST = re.compile(
    r"\b(?:add|write|create|include|append|extend|update)(?:s|ed|ing)?\b[^.;:\n]{0,60}?\btests?(?:\b|_\w)"
    r"|\btests?\b[^.;\n]{0,30}?\b(?:added|appended|written)\b|\bwith (?:unit )?tests\b|^\s*tests?\s*:"
    r"|\b(?:agrega|añade|escribe)\b[^.;\n]{0,60}?\b(?:tests?|pruebas?)\b", re.IGNORECASE | re.MULTILINE)
_NEGATED = re.compile(r"\b(?:not|never|without|no need to|don't|cannot|can't)\b[^.;\n]{0,20}$", re.IGNORECASE)
_TEST_FILE = re.compile(r"(?:^|/)(?:test_[^/]*|[^/]*(?:_test|_spec|\.test|\.spec))\.\w+$"
                        r"|(?:^|/)(?:tests?|__tests__)/(?:[^/]+/)*(?!__init__|conftest)[^/]+"
                        r"\.(?:py|js|jsx|ts|tsx|rs|go|java|rb|sh|r|jl|c|cpp)$", re.IGNORECASE)


def tests_requested(objective):
    for marker in _APPENDED:
        objective = objective.split(marker)[0]
    return any(not _NEGATED.search(objective[max(0, m.start() - 30):m.start()])
               for m in _REQUEST.finditer(objective))


def _names(root, *args):
    return [name for name in read_git(root, *args).split("\0") if name]


def _untracked(root):
    return _names(root, "ls-files", "--others", "--exclude-standard", "-z")


def _changed(root):
    return sorted({*_names(root, "diff", "--no-renames", "--name-only", "-z", "HEAD", "--"), *_untracked(root)})


def _state(data):
    """None: absent. str: text with LF endings. dict: binary (digest) or too large to load."""
    if data is None:
        return None
    if len(data) <= _FILE_BYTES and b"\0" not in data:
        return data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return {"sha256": hashlib.sha256(data).hexdigest()}


def _current(root, name):
    path = root / name
    if path.is_symlink():  # never follow a link out of the worktree
        return {"link": os.readlink(path)}
    if not path.is_file() or not path.resolve().is_relative_to(root.resolve()):
        return None
    info = path.stat()
    if info.st_size > _FILE_BYTES:  # a research output can be gigabytes: never load it
        return {"large": [info.st_size, info.st_mtime_ns]}
    return _state(path.read_bytes())


def _at_head(root, name):
    """The committed content, or None for a file HEAD does not have."""
    if not read_git(root, "ls-tree", "--name-only", "HEAD", "--", name):
        return None
    if int(read_git(root, "cat-file", "-s", "HEAD:" + name)) > _FILE_BYTES:
        return {"large": name}  # its output could pass the process limit and lose the whole summary
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    blob = run([*GIT_READ, str(root), "cat-file", "blob", "HEAD:" + name], env=env, limit=_FILE_BYTES * 4)
    return None if blob.code else _state(blob.stdout.encode("utf-8"))


def _start_path(store, work, cursor):
    return store.root / "code_runs" / work["id"] / f"start-r{cursor.get('run', 0)}.json"


def begin(store, work, cursor, objective, tests):
    """A new run's first record: whether tests were asked for, and what already differs from HEAD."""
    cursor["asked_tests"] = bool(tests) or tests_requested(objective)
    try:
        root, states, size = Path(work["path"]), {}, 0
        for name in _changed(root):
            state = _current(root, name)
            size += len(state) if isinstance(state, str) else 0
            if size > _START_BYTES:
                return
            states[name] = state
        write_json(_start_path(store, work, cursor), states)
    except Exception:  # noqa: BLE001 - reporting never blocks a run; report() then says "since the base"
        _start_path(store, work, cursor).unlink(missing_ok=True)


def _definitions(source):
    """{qualified name: structure without nested definitions}, from the syntax tree only."""
    kinds, found = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef), {}

    def shape(node):
        if isinstance(node, list):
            return "[" + ",".join(shape(item) for item in node if not isinstance(item, kinds)) + "]"
        if isinstance(node, ast.AST):
            return type(node).__name__ + "(" + ",".join(shape(value) for _, value in ast.iter_fields(node)) + ")"
        return repr(node)

    def visit(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, kinds):
                found[prefix + child.name] = shape(child)
                visit(child, prefix + child.name + ".")
            else:
                visit(child, prefix)

    visit(ast.parse(source), "")
    return found


def _python(before, after):
    try:
        new = _definitions(after or "")
    except SyntaxError as exc:
        return {"syntax_error": f"does not parse: line {exc.lineno}"}
    except (ValueError, RecursionError, MemoryError):
        return {}
    try:
        old = _definitions(before or "")
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return {}  # the old names are unknown, so claim none as added
    groups = {"defs_added": new.keys() - old.keys(), "defs_removed": old.keys() - new.keys(),
              "defs_changed": {name for name in new.keys() & old.keys() if new[name] != old[name]}}
    return {kind: sorted(names) for kind, names in groups.items() if names}


def _row(name, before, after):
    status = "added" if before is None else "deleted" if after is None else "modified"
    row = {"path": name[:200], "status": status}
    if isinstance(before, dict) or isinstance(after, dict):
        return {**row, "lines": "not counted (binary, link or large file)"}
    lines = difflib.unified_diff((before or "").splitlines(), (after or "").splitlines(), lineterm="", n=0)
    body = [line[:1] for line in list(lines)[2:]]
    row.update(added=body.count("+"), removed=body.count("-"))
    if name.endswith(".py"):
        row.update(_python(before, after))
    return row


def _bounded(rows, total):
    """At most MAX_FILES files, MAX_NAMES names per list and MAX_CHARS of JSON."""
    cut = total > MAX_FILES
    rows = rows[:MAX_FILES]
    for row in rows:
        for kind in ("defs_added", "defs_changed", "defs_removed"):
            names = row.get(kind, [])
            if len(names) > MAX_NAMES:
                row[kind], row["names_omitted"], cut = names[:MAX_NAMES], True, True
    out = {"files": rows, "files_total": total}
    while rows and len(json.dumps(out)) > MAX_CHARS - 100:
        cut = True
        named = [row for row in rows if any(key.startswith("defs_") for key in row)]
        if named:
            for key in [key for key in named[-1] if key.startswith("defs_")]:
                del named[-1][key]
            named[-1]["names_omitted"] = True
        else:
            rows.pop()
    return {**out, "truncated": True} if cut else out


def _diff_stat(root):
    """`git diff HEAD --stat` plus one line per untracked, non-ignored file."""
    lines = read_git(root, "diff", "--no-ext-diff", "--no-textconv", "HEAD", "--stat").splitlines()
    untracked = _untracked(root)
    for name in untracked[:_SCANNED]:
        state = _current(root, name)
        count = f"{len(state.splitlines())} +" if isinstance(state, str) else "binary, link or large"
        lines.append(f" {name} | {count} (new, untracked)")
    text = "\n".join(lines)
    if len(text) <= MAX_STAT and len(untracked) <= _SCANNED:
        return text
    return text[:MAX_STAT - 40].rsplit("\n", 1)[0] + "\n... (truncated)"


def _report(store, work, cursor):
    root = Path(work["path"])
    try:
        start = json.loads(_start_path(store, work, cursor).read_text(encoding="utf-8"))
        scope = "this run"
    except (OSError, ValueError):  # e.g. a run begun by an earlier release
        start, scope = {}, "since the worktree base"
    rows, total, test_changed = [], 0, False
    names = sorted({*_changed(root), *start})
    for name in names[:_SCANNED]:
        before = start[name] if name in start else _at_head(root, name)
        after = _current(root, name)
        if before == after:
            continue
        total += 1
        row = _row(name, before, after)
        test_changed = test_changed or bool(_TEST_FILE.search(name) and after is not None and row.get("added", 1))
        if len(rows) < MAX_FILES:
            rows.append(row)
    changes = {"scope": scope, **_bounded(rows, total)}
    notes = []
    if len(names) > _SCANNED:
        changes["truncated"] = True
    elif not total:
        notes.append(f"No file changed ({scope}). Do not report any edit or fix as made.")
    if cursor.get("asked_tests") and not test_changed and len(names) <= _SCANNED:
        notes.append(f"Tests were asked for, but no test file changed ({scope}). "
                     "Do not report tests as added or updated; say they are missing.")
    return {"diff_stat": _diff_stat(root), "changes": changes, "notes": notes}


def report(store, work, cursor):
    """The result's diff_stat, changes and notes. The run already happened, so never raise."""
    try:
        return _report(store, work, cursor)
    except Exception as exc:  # noqa: BLE001
        return {"diff_stat": "", "changes": {"unavailable": type(exc).__name__},
                "notes": ["The change summary failed; inspect the worktree before reporting what changed."]}
