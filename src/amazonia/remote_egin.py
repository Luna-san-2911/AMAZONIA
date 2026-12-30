"""Prebuilt Linux Egin for the Remote bootstrap.

Home side: home_asset downloads the asset pinned for (EGIN_REVISION,
x86_64-unknown-linux-gnu) and checks it against the pin, and stage sends it to an
x86_64 Remote over the existing SSH channel, through the bounded SHA256-checked receiver
used for the wheels. Nodes need no internet access and the trust decision stays on Home.

Remote side: the bootstrap allocation runs `install-egin --prebuilt PATH --no-build`.
cli_install accepts only a staged `egin-*` file under `<root>/packages/<revision>/`,
checks its hash against the pin in the Remote's own wheel, runs `--version`, keeps an
already verified binary, and never runs Cargo. The outcome is recorded for `status`;
on failure the operator runs `install-egin` in a dedicated allocation (NEXT_STEP).
Without a pin, or on a non-x86_64 Remote, nothing is sent and the script is unchanged.
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path, PurePosixPath

from . import egin_prebuilt
from .egin_runtime import EGIN_REVISION
from .storage import Blocked, Store, checksum

TRIPLE = "x86_64-unknown-linux-gnu"
NAME = "egin-" + EGIN_REVISION[:12] + "-" + TRIPLE
NEXT_STEP = ("Egin is not installed on this Remote. In a dedicated compute allocation run: "
             "<remote python> -m amazonia.cli install-egin --state <remote state>")


def _warn(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def home_asset(store: Store) -> dict | None:
    """The pinned Linux binary in Home's cache, downloaded and verified if needed."""
    entry = egin_prebuilt.pinned(EGIN_REVISION, TRIPLE)
    if entry is None:
        return None
    folder = store.root / "runtime" / "egin-remote"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / NAME
    if folder.is_symlink() or path.is_symlink():
        raise Blocked("Refusing symlinked Remote Egin cache")
    if not (path.is_file() and checksum(path) == entry["sha256"]):
        path.unlink(missing_ok=True)
        try:
            if not egin_prebuilt.download(entry["url"], entry["sha256"], path):
                return None
        except (OSError, ValueError, http.client.HTTPException) as exc:
            _warn("Prebuilt Linux Egin unavailable (" + str(exc) + "); the Remote keeps its Cargo path")
            return None
    return {"path": str(path), "sha256": entry["sha256"], "size_bytes": path.stat().st_size}


def stage(remote, asset: dict | None) -> dict | None:
    """Send the verified asset to an x86_64 Remote; its receipt, or None for the old path."""
    if asset is None:
        return None
    r = remote._ssh(["uname", "-m"], timeout=30)
    if r.code or r.stdout.strip() != "x86_64":
        return None
    from .bootstrap_package import RECEIVE_CODE
    path = Path(asset["path"])
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != asset["sha256"] or len(payload) != asset["size_bytes"]:
        raise Blocked("Home Egin cache changed after verification")
    relative = str(PurePosixPath("packages") / remote.host.revision / NAME)
    host = remote.host
    reply = remote._ssh([host.bootstrap_python, "-c", RECEIVE_CODE, host.root, relative,
                         asset["sha256"], str(asset["size_bytes"])],
                        base64.b64encode(payload).decode("ascii"), timeout=600)
    target = str(PurePosixPath(host.root) / relative)
    try:
        ack = json.loads(reply.stdout) if not reply.code else {}
    except (ValueError, TypeError):
        ack = {}
    if (ack.get("path") != target or ack.get("sha256") != asset["sha256"]
            or ack.get("size_bytes") != asset["size_bytes"]):
        # The node re-hashes anything it finds, so an unconfirmed copy is harmless.
        _warn("Prebuilt Egin transfer unconfirmed; the Remote keeps its Cargo path")
        return None
    return ack


def install_lines(python: str, state: str, staged: dict | None) -> list[str]:
    """Bootstrap lines; none without a staged binary. A failure never fails the bootstrap."""
    if staged is None:
        return []
    command = (f"{shlex.quote(python)} -m amazonia.cli install-egin --state {shlex.quote(state)}"
               f" --prebuilt {shlex.quote(staged['path'])} --no-build")
    return [command + " || echo " + shlex.quote(NEXT_STEP) + " >&2"]


# Remote side ------------------------------------------------------------------------

def accept_prebuilt(store: Store, supplied: Path) -> Path:
    """The staged path, if it is an egin-* file under <root>/packages/<revision>/."""
    revision = (store.get("host", "config") or {}).get("revision", "")
    base = Path(os.path.abspath(store.root.parent / "packages" / revision))
    path = Path(os.path.abspath(supplied))
    if (not re.fullmatch(r"[0-9a-f]{40}", revision) or path.parent != base
            or not path.name.startswith("egin-") or any(
                p.is_symlink() for p in (path, base, base.parent)) or not path.is_file()):
        raise Blocked("Refusing a prebuilt Egin path outside the staged packages")
    return path


def cli_install(args) -> int:
    """`amazonia install-egin`; with --prebuilt the outcome is recorded for status."""
    from .egin_install import install_egin
    store = Store(args.state)
    if args.prebuilt is None:
        print(json.dumps(install_egin(store, reinstall=args.reinstall, build=not args.no_build)))
        return 0
    try:
        path = accept_prebuilt(store, args.prebuilt)
        record = install_egin(store, reinstall=args.reinstall, prebuilt=path,
                              build=not args.no_build)
    except (Blocked, OSError, subprocess.SubprocessError) as exc:
        result = {"status": "failed", "reason": str(exc), "next_step": NEXT_STEP}
        store.put("runtime", "egin_bootstrap", {**result, "at": time.time()})
        print(json.dumps(result))
        return 1
    store.put("runtime", "egin_bootstrap", {"status": "installed", "sha256": record["sha256"],
                                            "at": time.time()})
    print(json.dumps(record))
    return 0


def node_status(store: Store) -> dict:
    """Login-node view for the status RPC; the digest is re-verified in allocations."""
    receipt = store.get("runtime", "egin") or {}
    installed = (receipt.get("revision") == EGIN_REVISION
                 and len(receipt.get("sha256", "")) == 64)
    return {"installed": installed, "sha256": receipt.get("sha256") if installed else None,
            "bootstrap": store.get("runtime", "egin_bootstrap")}


# Home reconcile -----------------------------------------------------------------------

def reconcile(store: Store, host_id: str, host: dict, status) -> dict:
    """Record the Remote's Egin outcome in the host row; the fields `hosts` shows."""
    egin = status.get("egin") if isinstance(status, dict) else None
    if not isinstance(egin, dict):
        return {"egin": "unknown"} # A Remote without Egin status returns unknown.
    with store.transaction("hosts"):
        current = store.get("hosts", host_id)
        if current and current.get("host") == host:
            updated = {**current, "egin": egin}
            staged = current.get("staged_egin")
            if isinstance(staged, dict) and egin.get("bootstrap"):
                updated["staged_egin"] = {**staged, "consumed": True}
            if updated != current:
                store.put("hosts", host_id, updated)
    if egin.get("installed"):
        return {"egin": "installed", "egin_sha256": egin.get("sha256")}
    reason = (egin.get("bootstrap") or {}).get("reason")
    return {"egin": "missing", **({"egin_reason": reason} if reason else {}),
            "egin_next_step": NEXT_STEP}
