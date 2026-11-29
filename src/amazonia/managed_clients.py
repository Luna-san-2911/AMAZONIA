"""Opt-in, per-user installations of verified account CLIs.

Neither installer needs administrator privileges or executes a downloaded
shell/PowerShell installer. Release archives are pinned to official GitHub
URLs and SHA-256 digests. The selected executable alone is extracted.
Credentials and login happen later in the vendor's own CLI.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath

from .storage import Blocked, Store, contained

OB_VERSION = "0.0.14"
MAX_DOWNLOAD = 120_000_000
MAX_BINARY = 100_000_000

# Pinned, vendor-published stable releases. Update versions and digests
# together, after reviewing the official release provenance.
RELEASES = {
    "gh": {
        "repository": "cli/cli", "tag": "v2.106.0",
        "version": "2.106.0",
        "artifacts": {
            ("win", "amd64"): ("gh_2.106.0_windows_amd64.zip", "d406f442ca0baa3d3e9c695e9cded1aa48e67dad3294b8947e5ab84f980b4844"),
            ("win", "arm64"): ("gh_2.106.0_windows_arm64.zip", "6099b15d88eb96b7955050e84bd002432f9572857402d7f342c87cfaeaa83082"),
            ("linux", "amd64"): ("gh_2.106.0_linux_amd64.tar.gz", "a476449fa9625413c54a3734eded62e9e480e49f421ff08e7f3b3879c059a033"),
            ("linux", "arm64"): ("gh_2.106.0_linux_arm64.tar.gz", "5e8a0c51e1a8345f36bd0b8bb88604b6a5388df16f3ab3e3b9b6d794fa223a67"),
        },
    },
    "entire": {
        "repository": "entireio/cli", "tag": "v0.13.5",
        "version": "0.13.5",
        "artifacts": {
            ("win", "amd64"): ("entire_windows_amd64.zip", "e6f28517a58bac19d4860ccd61b08e02485b5b89d26a352a8bece0ef1ab26687"),
            ("win", "arm64"): ("entire_windows_arm64.zip", "b0d63cbd4d9ec93e94c4bd4c23424ccc668ed50eff73debfc84c00625a4e43ce"),
            ("linux", "amd64"): ("entire_linux_amd64.tar.gz", "b32753f75e2b9deab57b501d790cec74878fca9df687acd3eded8e1248ba8b9f"),
            ("linux", "arm64"): ("entire_linux_arm64.tar.gz", "25f9ef3bf5ddd6d5ac0bb89410d0f60dba94239c63b0e046c60b8823203a6b49"),
        },
    },
}


def platform_id(os_name=None, architecture=None):
    system = sys.platform if os_name is None else os_name
    machine = platform.machine() if architecture is None else architecture
    os_key = "win" if system.startswith("win") else "linux" if system.startswith("linux") else None
    arch = {"amd64": "amd64", "x86_64": "amd64", "arm64": "arm64", "aarch64": "arm64"}.get(machine.lower())
    if os_key is None or arch is None:
        raise Blocked("Managed account installers support Windows/Linux x64 and arm64; install this CLI manually on your system")
    return os_key, arch


def _client_path(state, kind):
    store = Store(state)
    rec = store.get("runtime", "client_" + kind, {})
    argv = rec.get("argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
        return None
    try:
        last = Path(argv[-1]).resolve(strict=True)
        contained(store.root, last)
        if not last.is_file():
            return None
        if kind == "ob" and (len(argv) != 2 or not Path(argv[0]).is_file()):
            return None
        if kind != "ob" and len(argv) != 1:
            return None
    except (OSError, Blocked):
        return None
    return argv


def client_command(state, kind):
    """Resolve managed installations first, then a preexisting system binary."""
    if kind not in ("gh", "entire", "ob"):
        raise ValueError("Unsupported account CLI")
    recorded = _client_path(state, kind)
    if recorded:
        return recorded
    system = shutil.which(kind)
    return [system] if system else None


def _download_verified(url, expected_sha, dest):
    if (not url.startswith("https://github.com/")
            or not re.fullmatch(r"[0-9a-f]{64}", expected_sha)):
        raise Blocked("Untrusted release URL or checksum")
    hasher = hashlib.sha256()
    total = 0
    request = urllib.request.Request(url, headers={"User-Agent": "AMAZONIA-installer/1"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response, dest.open("wb") as out:
            if not response.geturl().startswith("https://"):
                raise Blocked("Refusing a release archive redirected outside HTTPS")
            while True:
                block = response.read(1024 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_DOWNLOAD:
                    raise Blocked("Official release archive is unexpectedly large")
                hasher.update(block)
                out.write(block)
    except OSError as exc:
        raise Blocked("Could not download official release (network or TLS failure)") from exc
    if hasher.hexdigest() != expected_sha:
        raise Blocked("Release SHA-256 mismatch; refusing to install")


def _extract_binary(archive, dest, executable):
    """Extract only the intended executable, never unpack other archive files."""
    extracted = 0
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            matches = [entry for entry in z.infolist()
                       if not entry.is_dir() and PurePosixPath(entry.filename).name == executable]
            if len(matches) != 1:
                raise Blocked("Release does not contain exactly one expected executable")
            member = matches[0]
            if ((member.external_attr >> 16) & 0o170000) == stat.S_IFLNK:
                raise Blocked("Refusing a symlinked executable in release")
            if member.file_size > MAX_BINARY:
                raise Blocked("Release executable too large")
            with z.open(member) as source, dest.open("wb") as output:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    extracted += len(block)
                    if extracted > MAX_BINARY:
                        raise Blocked("Release executable exceeds limit")
                    output.write(block)
    else:
        with tarfile.open(archive, "r:gz") as tar:
            matches = [item for item in tar.getmembers()
                       if PurePosixPath(item.name).name == executable]
            if len(matches) != 1 or not matches[0].isfile() or matches[0].size > MAX_BINARY:
                raise Blocked("Unexpected executable in official release archive")
            source = tar.extractfile(matches[0])
            if source is None:
                raise Blocked("Missing executable in archive")
            with source, dest.open("wb") as output:
                while True:
                    block = source.read(1024 * 1024)
                    if not block:
                        break
                    extracted += len(block)
                    if extracted > MAX_BINARY:
                        raise Blocked("Release executable exceeds limit")
                    output.write(block)
    if not extracted:
        raise Blocked("Empty release executable")
    dest.chmod(0o700)


def _verified_program(argv, *, timeout=30, env=None):
    try:
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                text=True, timeout=timeout, check=False, env=env)
        return result.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _install_release(state, kind, *, repair=False):
    config = RELEASES[kind]
    os_key, arch = platform_id()
    name, expected = config["artifacts"][(os_key, arch)]
    location = f"https://github.com/{config['repository']}/releases/download/{config['tag']}/{name}"
    store = Store(state)
    parent = store.root / "runtime" / "clients"
    parent.mkdir(parents=True, exist_ok=True)
    exe = kind + (".exe" if os_key == "win" else "")
    target = parent / (kind + "-" + config["tag"]) / exe
    health = ([str(target), "--version"] if kind == "gh"
              else [str(target), "version"])
    backup = target.with_name(target.name + ".previous")
    # A kill between backup and promotion must not permanently break setup.
    # Trust only a previously executable backup, never arbitrary partial bytes.
    if backup.exists() or backup.is_symlink():
        if backup.is_symlink() or target.is_symlink():
            raise Blocked("Refusing to recover symlinked managed CLI")
        if target.is_file() and _verified_program(health):
            backup.unlink()
        else:
            backup_probe = ([str(backup), "--version"] if kind == "gh"
                            else [str(backup), "version"])
            if not backup.is_file() or not _verified_program(backup_probe):
                raise Blocked("Interrupted CLI replacement has no verified rollback; inspect manually")
            if target.exists():
                if not target.is_file():
                    raise Blocked("Unexpected managed CLI target; inspect manually")
                target.unlink()
            backup.replace(target)
    healthy = target.is_file() and _verified_program(health)
    if target.is_file() and not healthy and not repair:
        raise Blocked("Existing managed " + kind + " failed verification; retry setup to approve repair")
    if not healthy:
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise Blocked("Unexpected managed CLI installation path")
        with tempfile.TemporaryDirectory(prefix="account-release-", dir=parent) as temp:
            temp_path = Path(temp)
            archive = temp_path / name
            _download_verified(location, expected, archive)
            binary = temp_path / exe
            _extract_binary(archive, binary, exe)
            probe = [str(binary), "--version"] if kind == "gh" else [str(binary), "version"]
            if not _verified_program(probe):
                raise Blocked("Downloaded " + kind + " executable failed its version check")
            target.parent.mkdir(mode=0o700, exist_ok=True)
            backup = target.with_name(target.name + ".previous")
            if backup.exists() or backup.is_symlink():
                raise Blocked("A previous interrupted CLI replacement needs reconciliation")
            if target.exists():
                target.replace(backup)
            try:
                binary.replace(target)
                if not _verified_program([str(target), "--version"] if kind == "gh"
                                         else [str(target), "version"]):
                    raise Blocked("Installed executable failed its final health check")
            except Exception:
                if target.exists():
                    target.unlink()
                if backup.exists():
                    backup.replace(target)
                raise
            if backup.exists():
                backup.unlink()
    store.put("runtime", "client_" + kind, {"argv": [str(target)], "version": config["version"]})
    return [str(target)]


def _install_obsidian(state, *, repair=False):
    store = Store(state)
    from .installation import _existing_node, _node_paths
    record = store.get("runtime", "installation", {})
    node_text = record.get("pi", [None])[0]
    node = Path(node_text) if node_text else None
    if node is None or not node.is_file():
        pair = _existing_node()
        if not pair:
            raise Blocked("AMAZONIA Node.js 24 missing; run 'amazonia install' before connecting Obsidian")
        node, npm = pair
    else:
        root = node.parent if os.name == "nt" else node.parent.parent
        _node, npm = _node_paths(root)
    if not npm.is_file():
        raise Blocked("Managed npm runtime missing; run 'amazonia install' to repair")
    folder = store.root / "runtime" / "clients" / ("obsidian-headless-" + OB_VERSION)
    package = folder / "node_modules" / "obsidian-headless"
    cli = package / "cli.js"
    healthy = cli.is_file() and _verified_program([str(node), str(cli), "--help"])
    if cli.is_file() and not healthy and not repair:
        raise Blocked("Existing Obsidian Headless failed verification; approve repair in setup")
    if not healthy:
        # npm may have left a partial folder after a terminated installation.
        # Remove only this version-scoped, managed package directory.
        if folder.is_symlink() or package.is_symlink():
            raise Blocked("Refusing to repair symlinked Obsidian installation")
        if folder.exists():
            import shutil as _shutil
            _shutil.rmtree(folder)
        folder.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        env["PATH"] = str(node.parent) + os.pathsep + env.get("PATH", "")
        try:
            subprocess.run([str(node), str(npm), "install", "--prefix", str(folder),
                            "--no-audit", "--no-fund", "--save-exact",
                            "obsidian-headless@" + OB_VERSION],
                           check=True, timeout=900, env=env)
        except (OSError, subprocess.SubprocessError) as exc:
            raise Blocked("Obsidian Headless npm installation failed; local vault is unchanged") from exc
    try:
        metadata = json.loads((package / "package.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Blocked("Obsidian Headless package metadata missing") from exc
    if metadata.get("name") != "obsidian-headless" or metadata.get("version") != OB_VERSION:
        raise Blocked("Installed Obsidian Headless version mismatch")
    argv = [str(node), str(cli)]
    if not cli.is_file() or not _verified_program([*argv, "--help"]):
        raise Blocked("Obsidian Headless did not pass its CLI smoke test")
    store.put("runtime", "client_ob", {"argv": argv, "version": OB_VERSION})
    return argv


def install_client(state, kind, *, repair=False):
    """Call only after a user has expressly approved this CLI installation."""
    if kind == "ob":
        return _install_obsidian(state, repair=repair)
    if kind in RELEASES:
        return _install_release(state, kind, repair=repair)
    raise ValueError("Unsupported account installer")
