"""Operator-declared covered model routes for unattended turn-queue slices.

Only the trusted terminal installs or removes a declaration (`amazonia covered-route`).
A declaration binds one exact model selection to its provider endpoint host and to step
and hour caps. The queue re-checks it before every slice: a revocation, a new
declaration, a lower cap or a changed endpoint blocks a queued session at its next tick.
Stored records and output name the endpoint host only, never a URL path or credential.

Why the model cannot declare a route: none of the eight Home capabilities, no action and
no proposal imports this module or writes its table (tests/r38 checks the import closure),
and the Egin process runs in external-tools-only mode, so its only reach into Home is
those capabilities. The seal digest only detects corruption or a careless hand edit; it is
not a signature. Anyone who can write the Home state directory can forge a declaration, so
no model-driven process may have write access to <state>.
"""
from __future__ import annotations

import json
import re
import sys
import time
from urllib.parse import urlsplit

from . import egin_runtime
from .providers import byok_route, parse_model
from .readable_outputs import when
from .storage import Blocked, Store, digest

TABLE, KEY = "covered_routes", "terminal"
MAX_STEPS, MAX_HOURS = 10000, 24
ID_LENGTH = 12
FIELDS = ("model", "selection_sha256", "endpoint_host", "max_steps", "max_hours",
          "declared_from", "declared_at")
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


def cloud_offload(selection: str) -> bool:
    """An ollama-local cloud tag (name:cloud, name:120b-cloud) runs on ollama.com and spends credits."""
    return selection.startswith("ollama-local:") and re.search(r"[:-]cloud$", selection, re.I) is not None


def free_route(selection: str) -> bool:
    """Only a local model on the loopback Ollama daemon costs nothing; no network check is made."""
    return (isinstance(selection, str) and selection.startswith("ollama-local:")
            and not cloud_offload(selection)
            and urlsplit(egin_runtime.LOCAL_URL).hostname in LOOPBACK)


def endpoint_host(selection: str) -> str:
    """Host, and an explicit port, of the selection's provider endpoint."""
    url = urlsplit(egin_runtime.endpoint_url(selection))
    if not url.hostname:
        raise Blocked("This route has no provider endpoint host")
    host = "[" + url.hostname + "]" if ":" in url.hostname else url.hostname
    return host + (":" + str(url.port) if url.port else "")


def route_label(selection: str) -> str:
    """The selection as stored and shown; a BYOK base URL is reduced to its host."""
    provider, model = parse_model(selection)
    if provider != "byok":
        return selection
    return "byok:" + byok_route(selection).protocol + ":" + endpoint_host(selection) + "|" + model


def route_id(selection: str) -> str:
    """The short ID `show` prints and `revoke` accepts."""
    return digest(selection)[:ID_LENGTH]


def caps_text(max_steps: int, max_hours: int) -> str:
    return (f"{max_steps} step{'' if max_steps == 1 else 's'} and "
            f"{max_hours} hour{'' if max_hours == 1 else 's'}")


def check_caps(max_steps, max_hours) -> None:
    if any(type(n) is not int or not 1 <= n <= limit
           for n, limit in ((max_steps, MAX_STEPS), (max_hours, MAX_HOURS))):
        raise ValueError(f"Use 1-{MAX_STEPS} steps and 1-{MAX_HOURS} hours for a covered route")


def _seal(entry: dict) -> str:
    return digest([entry[field] for field in FIELDS])


def _valid(key, entry) -> bool:
    try:
        check_caps(entry["max_steps"], entry["max_hours"])
        return (entry["declared_from"] == "terminal" and entry["selection_sha256"] == key
                and entry["digest"] == _seal(entry))
    except (KeyError, TypeError, ValueError):
        return False


def _routes(store: Store) -> dict:
    """Valid declarations by selection digest; a damaged entry covers nothing."""
    record = store.get(TABLE, KEY, {})
    routes = record.get("routes") if isinstance(record, dict) else None
    if not isinstance(routes, dict):
        return {}
    return {key: entry for key, entry in routes.items() if _valid(key, entry)}


def declaration(store: Store, selection: str) -> dict | None:
    """The declaration covering this exact selection at its current endpoint host, or None."""
    try:
        entry = _routes(store).get(digest(selection))
        if entry is None or entry["endpoint_host"] != endpoint_host(selection):
            return None
    except (Blocked, ValueError, TypeError, KeyError):
        return None
    return entry


def _save(store: Store, change) -> None:
    with store.transaction(TABLE):
        routes = _routes(store)
        change(routes)
        store.put(TABLE, KEY, {"routes": routes})


def declare(store: Store, selection: str, *, max_steps: int, max_hours: int) -> dict:
    """Terminal only: install or replace the declaration for one exact selection."""
    check_caps(max_steps, max_hours)
    entry = {"model": route_label(selection), "selection_sha256": digest(selection),
             "endpoint_host": endpoint_host(selection), "max_steps": max_steps,
             "max_hours": max_hours, "declared_from": "terminal", "declared_at": time.time()}
    entry["digest"] = _seal(entry)
    _save(store, lambda routes: routes.update({entry["selection_sha256"]: entry}))
    return entry


def revoke(store: Store, target: str | None) -> dict:
    """Terminal only: remove one declaration by selection or short ID, or all when target is None.

    A queued session on a revoked route blocks at its next tick.
    """
    removed = []

    def change(routes):
        if target is None:
            keys = list(routes)
        elif re.fullmatch(r"[0-9a-f]{%d}" % ID_LENGTH, target):
            keys = [key for key in routes if key.startswith(target)]
        else:
            keys = [digest(target)]
        removed.extend(entry for entry in (routes.pop(key, None) for key in keys) if entry)

    _save(store, change)
    return {"revoked": [{"id": e["selection_sha256"][:ID_LENGTH], "model": e["model"]} for e in removed]}


def public(entry: dict) -> dict:
    stamp = when(entry["declared_at"])
    return {"id": entry["selection_sha256"][:ID_LENGTH],
            **{field: entry[field] for field in FIELDS if field not in {"selection_sha256", "declared_at"}},
            "declared_at": f"{stamp[0]} ({stamp[1]})" if stamp else entry["declared_at"]}


def confirmation(selection: str, max_steps: int, max_hours: int) -> str:
    host = endpoint_host(selection)
    offload = " (Ollama runs this cloud model on ollama.com)" if cloud_offload(selection) else ""
    return "\n".join([
        "Declare a covered route for unattended turn-queue slices",
        "  Route:          " + route_label(selection),
        "  Endpoint host:  " + host + offload,
        f"  Caps:           at most {caps_text(max_steps, max_hours)} for each queued session",
        f"Queued slices on this route may spend money or credits on the provider at {host} without "
        "asking again, up to these caps for every session you enqueue.",
        "Spending is limited only by step and hour counts, not by tokens or price.",
        "The model cannot declare, change or revoke this route. "
        "Revoke it with: amazonia covered-route revoke " + route_id(selection),
    ])


def cli(args) -> int:
    store = Store(args.state)
    limits = args.max_steps is not None or args.max_hours is not None
    if args.operation == "show":
        if args.model or limits or args.yes or args.all:
            raise ValueError("Show takes no model, caps, --yes or --all")
        print(json.dumps({"routes": [public(e) for e in _routes(store).values()]}, indent=2))
        return 0
    if args.operation == "revoke":
        if limits or args.yes or bool(args.model) == args.all:
            raise ValueError("Revoke takes a model selection or its ID from show, or --all")
        result = revoke(store, None if args.all else args.model)
        print(json.dumps(result, indent=2))
        return 0 if result["revoked"] else 1
    if not args.model or args.all:
        raise ValueError("Declare one model selection, for example ollama-cloud:gemma4:31b")
    check_caps(args.max_steps, args.max_hours)
    if not args.yes and not sys.stdin.isatty():
        raise Blocked("Declaring a covered route requires an interactive terminal; "
                      "pass --yes to confirm from a script")
    print(confirmation(args.model, args.max_steps, args.max_hours))
    if not args.yes:
        try:
            answer = input("Declare this route covered? [y/N]: ")
        except EOFError:
            # Windows reports NUL as a terminal; an empty stream never confirms.
            answer = ""
        if answer.strip().lower() not in {"y", "yes"}:
            print("Not declared.")
            return 1
    entry = declare(store, args.model, max_steps=args.max_steps, max_hours=args.max_hours)
    print(json.dumps(public(entry), indent=2))
    return 0
