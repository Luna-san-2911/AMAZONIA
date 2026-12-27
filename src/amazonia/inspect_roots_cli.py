"""Terminal-only `amazonia inspect add-root|remove-root|list` (R39 F1.3).

Only the CLI imports this module, so no capability path can change the extra roots.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from .inspect_roots import CATEGORY, KEY, _configured, check_root, default_note, list_roots
from .storage import Store
from .tool_errors import ArgumentError


def _store_roots(store, change):
    with store.transaction(CATEGORY):
        store.put(CATEGORY, KEY, {"paths": change(_current(store))})
    return list_roots(store)


def add_root(store, raw) -> list[dict]:
    real = str(check_root(store, raw))
    return _store_roots(store, lambda paths: paths if real in paths else [*paths, real])


def _key(raw) -> str:
    """A comparable form of a root: resolved when possible, case folded on Windows."""
    path = Path(raw).expanduser()
    try:
        text = str(path.resolve(strict=True))
    except (OSError, RuntimeError):
        text = str(path.absolute())
    return text.casefold() if sys.platform == "win32" else text


def remove_root(store, raw) -> list[dict]:
    target = _key(raw)
    if target not in {_key(p) for p in _current(store)}:
        raise ArgumentError("path", "not a configured root; amazonia inspect list shows them")
    return _store_roots(store, lambda paths: [p for p in paths if _key(p) != target])


def _current(store):
    stored = _configured(store)
    return [row["path"] for row in list_roots(store)] if stored is None else stored


def add_parsers(sub) -> None:
    roots = sub.add_parser("inspect", help="List, add or remove extra roots that inspect_local may read")
    roots.add_argument("operation", choices=["list", "add-root", "remove-root"])
    roots.add_argument("path", nargs="?")
    roots.add_argument("--state", type=Path, default=Path.home() / ".amazonia")


def cli(args) -> int:
    store = Store(args.state)
    if args.operation != "list" and not args.path:
        raise ArgumentError("path", "Give the directory: amazonia inspect " + args.operation + " <path>")
    if args.operation == "add-root":
        rows = add_root(store, args.path)
    elif args.operation == "remove-root":
        rows = remove_root(store, args.path)
    else:
        rows = list_roots(store)
    view = {"roots": rows, "configured": _configured(store) is not None}
    note = default_note(store)
    if note:
        view["note"] = note
    print(json.dumps(view, indent=2))
    return 0

