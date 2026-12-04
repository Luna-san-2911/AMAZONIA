"""Optional Node runtime solely for the Obsidian Headless account client."""
from __future__ import annotations
import os
import platform
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path
from .storage import Blocked, checksum, contained

NODE_VERSION = "24.11.1"

def _node_paths(root):
    if os.name == "nt":
        return root / "node.exe", root / "node_modules/npm/bin/npm-cli.js"
    return root / "bin/node", root / "lib/node_modules/npm/bin/npm-cli.js"


def _existing_node():
    command = shutil.which("node")
    if not command:
        return None
    node = Path(command).resolve()
    try:
        version = subprocess.check_output([str(node), "--version"], text=True, timeout=10).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not version.startswith("v24."):
        return None
    npm = shutil.which("npm")
    candidates = [node.parent / "node_modules/npm/bin/npm-cli.js",
                  node.parent.parent / "lib/node_modules/npm/bin/npm-cli.js"]
    if npm and os.name != "nt":
        candidates.append(Path(npm).resolve())
    for candidate in candidates:
        if candidate.is_file() and candidate.suffix == ".js":
            return node, candidate.resolve()
    return None


def _download(url, target, limit):
    with urllib.request.urlopen(url, timeout=90) as response, target.open("wb") as out:
        total = 0
        while True:
            block = response.read(1024 * 1024)
            if not block:
                break
            total += len(block)
            if total > limit:
                raise Blocked("Node download exceeded expected size")
            out.write(block)


def _portable_node(root):
    machine = platform.machine().lower()
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
    system = {"Windows": "win", "Linux": "linux", "Darwin": "darwin"}.get(platform.system())
    if not system or not arch:
        raise Blocked("Install Node.js 24 for this platform before rerunning amazonia install")
    label = f"node-v{NODE_VERSION}-{system}-{arch}"
    destination = root / label
    node, npm = _node_paths(destination)
    if destination.exists():
        if not node.is_file() or not npm.is_file():
            raise Blocked("Existing Node runtime incomplete; reconcile before reinstalling")
        return node, npm
    root.mkdir(parents=True, exist_ok=True)
    suffix = ".zip" if system == "win" else ".tar.xz"
    name = label + suffix
    base = f"https://nodejs.org/dist/v{NODE_VERSION}/"
    with tempfile.TemporaryDirectory(prefix="node-", dir=root) as temp:
        tmp = Path(temp)
        sums = tmp / "SHASUMS256.txt"
        archive = tmp / name
        _download(base + "SHASUMS256.txt", sums, 100_000)
        rows = [line.split() for line in sums.read_text().splitlines()]
        hashes = [row[0] for row in rows if len(row) == 2 and row[1] == name]
        if len(hashes) != 1:
            raise Blocked("Official Node checksum missing")
        _download(base + name, archive, 100_000_000)
        if checksum(archive) != hashes[0]:
            raise Blocked("Node archive checksum mismatch")
        if system == "win":
            with zipfile.ZipFile(archive) as z:
                for member in z.infolist():
                    if not member.filename.startswith(label + "/"):
                        raise Blocked("Unexpected Node archive path")
                    contained(tmp, member.filename)
                z.extractall(tmp)
        else:
            with tarfile.open(archive) as tar:
                if any(not (x.name == label or x.name.startswith(label + "/")) for x in tar):
                    raise Blocked("Unexpected Node archive path")
                tar.extractall(tmp, filter="data")
        candidate = tmp / label
        n, p = _node_paths(candidate)
        if not n.is_file() or not p.is_file():
            raise Blocked("Node archive is incomplete")
        candidate.rename(destination)
    return node, npm


def obsidian_node(store):
    return _existing_node() or _portable_node(store.root / "runtime" / "clients")
