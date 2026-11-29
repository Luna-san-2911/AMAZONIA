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
                        "amazonia/__init__.py"} <= names:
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
