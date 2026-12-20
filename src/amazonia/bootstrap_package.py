"""Home-built, content-addressed release wheel for a private HPC Remote.

The operator installs AMAZONIA on Home once. Home builds from the exact
approved Git commit and transfers only a small wheel; no credentials, GitHub
clone or source checkout are needed on a compute node.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from zipfile import ZipFile

from . import __version__
from .process import checked
from .storage import Blocked, Store, atomic_bytes, checksum

SOURCE_URL = "https://github.com/Luna-san-2911/AMAZONIA.git"
MAX_WHEEL_BYTES = 8_000_000
REVISION_RE = re.compile(r"[0-9a-f]{40}\Z")
WHEEL_NAME_RE = re.compile(r"amazonia_research-[A-Za-z0-9_.+-]+-py3-none-any\.whl\Z")
PACKAGING_WHEEL = "packaging-26.4-py3-none-any.whl"
PACKAGING_SHA256 = "81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2"
PACKAGING_URL = ("https://files.pythonhosted.org/packages/ba/7b/"
                 "5504f91c9c2733f693d7759e50ede5d27119d4da7e5836c46d3b5ff81d56/"
                 + PACKAGING_WHEEL)


def runtime_dependency(store: Store, revision: str) -> dict:
    """Cache the hash-pinned pure Python runtime dependency on Home."""
    import hashlib
    from urllib.request import urlopen

    path = store.root / "installation_bundles" / PACKAGING_SHA256 / PACKAGING_WHEEL
    if path.is_symlink():
        raise Blocked("Refuse symlinked runtime dependency wheel")
    if not path.exists():
        with urlopen(PACKAGING_URL, timeout=20) as response:
            content = response.read(250_001)
        if len(content) > 250_000 or hashlib.sha256(content).hexdigest() != PACKAGING_SHA256:
            raise Blocked("Downloaded runtime dependency wheel differs from its pinned checksum")
        atomic_bytes(path, content)
    if not path.is_file() or checksum(path) != PACKAGING_SHA256:
        raise Blocked("Cached runtime dependency wheel differs from its pinned checksum")
    return {"revision": revision, "name": path.name, "path": str(path),
            "sha256": PACKAGING_SHA256, "size_bytes": path.stat().st_size}


def source_checkout(source_repo: str | None = None) -> str:
    """Prefer locally installed editable checkout; otherwise clone on Home."""
    if source_repo:
        p = Path(source_repo).expanduser().resolve(strict=True)
        if not p.is_dir():
            raise Blocked("Local AMAZONIA source must be a directory")
        origin = checked(["git", "-C", str(p), "remote", "get-url", "origin"]).strip()
        valid = {"https://github.com/Luna-san-2911/AMAZONIA.git",
                 "https://github.com/Luna-san-2911/AMAZONIA",
                 "git@github.com:Luna-san-2911/AMAZONIA.git",
                 "git@github.com:Luna-san-2911/AMAZONIA"}
        if origin not in valid:
            raise Blocked("Local installer checkout must be AMAZONIA with the expected origin")
        return str(p)
    editable = Path(__file__).resolve().parents[2]
    if (editable / ".git").exists() and (editable / "pyproject.toml").is_file():
        try:
            return source_checkout(str(editable))
        except (Blocked, OSError):
            pass
    return SOURCE_URL


def build_bundle(store: Store, revision: str, *, source_repo: str | None = None) -> dict:
    """Build a wheel on Home using an isolated checkout of an immutable SHA."""
    if not REVISION_RE.fullmatch(revision):
        raise ValueError("Remote installer requires a full reviewed Git SHA")
    previous = store.get("installation_bundles", revision)
    if previous:
        wheel = Path(previous["path"]).resolve(strict=True)
        if wheel.is_symlink() or not wheel.is_file() or checksum(wheel) != previous["sha256"]:
            raise Blocked("Recorded installer wheel changed; do not silently regenerate")
        return previous
    cache = store.root / "installation_bundles"
    cache.mkdir(parents=True, exist_ok=True)
    with store.transaction("bundle-" + revision[:20]):
        previous = store.get("installation_bundles", revision)
        if previous:
            wheel = Path(previous["path"]).resolve(strict=True)
            if checksum(wheel) != previous["sha256"]:
                raise Blocked("Recorded wheel differs from release checksum")
            return previous
        with tempfile.TemporaryDirectory(prefix="release-", dir=cache) as td:
            tmp = Path(td)
            checkout = tmp / "source"
            output = tmp / "dist"
            output.mkdir()
            origin = source_checkout(source_repo)
            checked(["git", "clone", "--no-checkout", origin, str(checkout)], timeout=180,
                    limit=200_000)
            checked(["git", "-C", str(checkout), "checkout", "--detach", revision],
                    timeout=60, limit=200_000)
            if checked(["git", "-C", str(checkout), "rev-parse", "HEAD"]).strip() != revision:
                raise Blocked("Build checkout not at approved SHA")
            checked([sys.executable, "-m", "pip", "wheel", "--no-deps",
                     "--wheel-dir", str(output), str(checkout)],
                    timeout=300, limit=300_000)
            found = list(output.glob("*.whl"))
            if len(found) != 1 or not WHEEL_NAME_RE.fullmatch(found[0].name):
                raise Blocked("Expected one pure-Python AMAZONIA release wheel")
            wheel = found[0]
            if not 0 < wheel.stat().st_size <= MAX_WHEEL_BYTES:
                raise Blocked("Installer wheel exceeds the bounded Home transfer limit")
            with ZipFile(wheel) as archive:
                names = set(archive.namelist())
                if not {"amazonia/cli.py", "amazonia/remote.py",
                        "amazonia/__init__.py", "amazonia/egin_install.py",
                        "amazonia/egin_runtime.py", "amazonia/agent/agent.toml",
                        "amazonia/agent/instructions.md", "amazonia/agent/connections/amazonia.toml",
                        "amazonia/agent/skills/hpc/SKILL.md"} <= names:
                    raise Blocked("Installer wheel missing essential runtime modules")
                init = archive.read("amazonia/__init__.py").decode("utf-8")
                if f'__version__ = "{__version__}"' not in init:
                    raise Blocked("Home/Remote package versions differ")
                if archive.testzip() is not None:
                    raise Blocked("Installer wheel ZIP integrity test failed")
            destination = cache / revision / wheel.name
            if destination.exists():
                raise Blocked("Unregistered installer wheel exists; reconcile before build")
            atomic_bytes(destination, wheel.read_bytes())
            record = {"revision": revision, "path": str(destination),
                      "name": wheel.name, "sha256": checksum(destination),
                      "size_bytes": destination.stat().st_size,
                      "origin": SOURCE_URL, "built_at": time.time()}
            store.put("installation_bundles", revision, record)
            return record


# Runs as a small, bounded transfer receiver on the SSH login node.
# No pip, Git, environmental probing, raw-data search or LLM execution here.
RECEIVE_CODE = """
import base64, binascii, hashlib, json, os, pathlib, sys, tempfile
root = pathlib.Path(sys.argv[1])
relative = pathlib.PurePosixPath(sys.argv[2])
expected, limit = sys.argv[3], int(sys.argv[4])
if (not relative.parts or relative.is_absolute() or '..' in relative.parts
    or not relative.parts[0] == 'packages' or len(relative.parts) != 3
    or root == pathlib.Path('/') or root.is_symlink()):
    raise SystemExit('invalid installation path')
for part in (root, root / 'packages', root.joinpath(*relative.parts[:2])):
    if part.is_symlink():
        raise SystemExit('symlinked installation directory is forbidden')
    part.mkdir(mode=0o700, parents=True, exist_ok=True)
    if part.is_symlink() or not part.is_dir():
        raise SystemExit('unsafe installation directory')
target = root.joinpath(*relative.parts)
if target.is_symlink():
    raise SystemExit('symlinked installation package is forbidden')
encoded = sys.stdin.buffer.read(((limit + 2) // 3) * 4 + 2)
try:
    content = base64.b64decode(encoded, validate=True)
except binascii.Error:
    raise SystemExit('invalid encoded installation payload')
if len(content) != limit or hashlib.sha256(content).hexdigest() != expected:
    raise SystemExit('installation payload checksum or length differs')
if target.exists():
    if not target.is_file() or target.stat().st_size != limit:
        raise SystemExit('existing installation payload differs')
    with target.open('rb') as f:
        if hashlib.sha256(f.read()).hexdigest() != expected:
            raise SystemExit('existing installation payload SHA256 differs')
else:
    fd, tmp = tempfile.mkstemp(prefix='.amazonia-stage-', dir=str(target.parent))
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, target)
        if os.name != 'nt':
            dirfd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
print(json.dumps({'path': str(target), 'sha256': expected, 'size_bytes': limit}))
"""


def staged_relative_path(bundle: dict) -> str:
    """Only the release wheel or pinned runtime wheel under the approved revision."""
    from pathlib import PurePosixPath
    name, sha256 = bundle.get("name", ""), bundle.get("sha256", "")
    dependency = name == PACKAGING_WHEEL and sha256 == PACKAGING_SHA256
    if (not REVISION_RE.fullmatch(bundle.get("revision", ""))
            or not (WHEEL_NAME_RE.fullmatch(name) or dependency)
            or not re.fullmatch(r"[a-f0-9]{64}", sha256)):
        raise Blocked("Invalid pinned installation package identity")
    size = bundle.get("size_bytes")
    if type(size) is not int or not 0 < size <= MAX_WHEEL_BYTES:
        raise Blocked("Invalid bounded installation package size")
    return str(PurePosixPath("packages") / bundle["revision"] / bundle["name"])
