"""Hash-pinned prebuilt Egin executables (R38 P4.5).

A prebuilt binary is accepted only when its SHA256 equals the value pinned here for the
current Egin revision and platform. Anything else (unknown platform, no entry, a refused
URL, a download error, a digest mismatch, an executable that does not run) returns None
and the caller builds from source with Cargo. A mismatching download is deleted and never
installed.

PINS is written by scripts/pin_egin_binaries.py from the assets of a release tag that the
egin-binaries workflow built. Rust builds are not bit-reproducible, so a prebuilt binary
has a different digest from a local Cargo build; since the Egin binding includes the
binary digest, egin_install never replaces an already verified binary unless asked to.
"""
from __future__ import annotations

import hashlib
import http.client
import os
import platform
import sys
import tempfile
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

from .egin_runtime import EGIN_REVISION

# (Egin revision, platform triple) -> {"url": ..., "sha256": ...}. Empty until a release
# tag's assets exist; see "Prebuilt Egin binaries" in docs/DEPLOYMENT.md.
# BEGIN PINS (written by scripts/pin_egin_binaries.py)
PINS: dict[tuple[str, str], dict[str, str]] = {
    ("72cf605ab91258336009d7f9c59a16310ea58330", "x86_64-pc-windows-msvc"): {
        "url": "https://github.com/Luna-san-2911/AMAZONIA/releases/download/v0.1.0a1-r38/egin-72cf605ab912-x86_64-pc-windows-msvc.exe",
        "sha256": "e33044290e789940b686e72c0bee6cf8efcba8a77932ea70dc57e566bd7199f0",
    },
    ("72cf605ab91258336009d7f9c59a16310ea58330", "x86_64-unknown-linux-gnu"): {
        "url": "https://github.com/Luna-san-2911/AMAZONIA/releases/download/v0.1.0a1-r38/egin-72cf605ab912-x86_64-unknown-linux-gnu",
        "sha256": "03cf8a07a6f13d11bdde82dc2bf985ebaed7a99a0d9fd2e487af5855ed9235ec",
    },
}
# END PINS

# GitHub release downloads redirect from github.com to its asset hosts; nothing else.
ALLOWED_HOSTS = frozenset({"github.com", "objects.githubusercontent.com",
                           "release-assets.githubusercontent.com"})
MAX_BYTES = 512 * 1024 * 1024
TIMEOUT = 60


def platform_triple() -> str | None:
    machine = platform.machine().lower()
    if machine not in ("x86_64", "amd64"):
        return None
    if sys.platform == "win32":
        return "x86_64-pc-windows-msvc"
    if sys.platform.startswith("linux"):
        return "x86_64-unknown-linux-gnu"
    return None


def check_url(url: str) -> None:
    """Refuse anything but HTTPS to GitHub release hosting."""
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ALLOWED_HOSTS or parts.port not in (None, 443):
        raise ValueError("Refusing Egin download URL: " + url)


class _CheckedRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def pinned(revision: str = EGIN_REVISION, triple: str | None = None):
    entry = PINS.get((revision, triple or platform_triple() or ""))
    if not entry or len(entry.get("sha256", "")) != 64:
        return None
    return entry


def download(url: str, sha256: str, destination: Path) -> bool:
    """Write the verified bytes to destination atomically; on any failure leave no file."""
    check_url(url)
    opener = urllib.request.build_opener(_CheckedRedirects)
    fd, name = tempfile.mkstemp(prefix=".download-", dir=destination.parent)
    try:
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(fd, "wb") as out, opener.open(url, timeout=TIMEOUT) as response:
            check_url(response.geturl())
            while chunk := response.read(1 << 20):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("Egin download too large")
                digest.update(chunk)
                out.write(chunk)
            out.flush()
            os.fsync(out.fileno())
        if digest.hexdigest() != sha256:
            print("Prebuilt Egin digest mismatch; deleted the download and building from source",
                  file=sys.stderr, flush=True)
            return False
        if os.name != "nt":
            os.chmod(name, 0o700)
        os.replace(name, destination)
        return True
    finally:
        if os.path.exists(name):
            os.unlink(name)


def fetch(destination: Path) -> str | None:
    """Write the pinned prebuilt binary to destination; its sha256, or None to use Cargo."""
    entry = pinned()
    if entry is None:
        return None
    try:
        print("Downloading pinned prebuilt Egin " + EGIN_REVISION[:12] + " ...",
              file=sys.stderr, flush=True)
        return entry["sha256"] if download(entry["url"], entry["sha256"], destination) else None
    except (OSError, ValueError, http.client.HTTPException) as exc:  # URLError is an OSError
        print("Prebuilt Egin unavailable (" + str(exc) + "); building from source",
              file=sys.stderr, flush=True)
        return None
