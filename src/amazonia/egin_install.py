"""Build and install the pinned Egin executable with a restricted tool boundary."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import subprocess
import sys
from pathlib import Path

from . import egin_prebuilt
from .egin_source_patches import PATCHES
from .egin_patch_identity import TRANSPORT_PATCHSET
from .egin_runtime import EGIN_REVISION, verified_binary
from .storage import Blocked, Store, checksum, atomic_bytes

_NAME = "egin.exe" if os.name == "nt" else "egin"
EGIN_SOURCE = "https://github.com/zaidmukaddam/egin.git"


def transport_patchset() -> str:
    """Identify the reviewed native boundary patch plus its no-download diff."""
    patch = Path(__file__).with_name("patches") / "egin-no-runtime-download.patch"
    material = {"revision": EGIN_REVISION, "patches": PATCHES,
                "runtime_patch_sha256": hashlib.sha256(patch.read_bytes()).hexdigest()}
    actual = hashlib.sha256(json.dumps(material, sort_keys=True, separators=(",", ":"),
                                        ensure_ascii=False).encode()).hexdigest()
    if actual != TRANSPORT_PATCHSET:
        raise RuntimeError("Egin transport patchset identity changed")
    return TRANSPORT_PATCHSET


def patch_checkout(root: Path) -> None:
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    if revision != EGIN_REVISION:
        raise RuntimeError("Unexpected Egin revision; do not apply the boundary patch")
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=root, text=True).strip():
        raise RuntimeError("Egin source checkout must be clean")
    changed = {}
    for relative, replacements in PATCHES.items():
        path = root / relative
        source = path.read_text(encoding="utf-8")
        for old, new in replacements:
            if source.count(old) != 1:
                raise RuntimeError("Egin source anchor mismatch: " + relative)
            source = source.replace(old, new, 1)
        changed[path] = source
    for path, source in changed.items():
        path.write_text(source, encoding="utf-8", newline="\n")


def _apply_runtime_patch(git_lf, source, patch, env):
    # Git for Windows can check out the packaged diff with CRLF. Pass LF
    # bytes on stdin so neither the checkout nor Windows text I/O alters it.
    data = patch.read_bytes().replace(b"\r\n", b"\n")
    subprocess.run([*git_lf, "apply", "-"], cwd=source, env=env, input=data,
                   check=True, timeout=30)


STRANDED = ("Warning: the Egin binary digest changed from {old} to {new}. Chats bound to the "
            "old binary cannot be migrated (the binding includes the binary digest); list them "
            "with amazonia sessions and archive them, or open them with the old binary.")


def install_egin(store: Store, *, reinstall: bool = False, prebuilt: Path | None = None,
                 build: bool = True) -> dict:
    """Install the reviewed revision: a hash-pinned prebuilt binary, else a Cargo build.

    This is an explicit operator installation. No model invocation or API
    credential is required. No Rust build tree is retained after success.
    An already verified binary is kept unless reinstall is set, because a new
    binary digest changes the binding of every saved Egin checkpoint.
    The prebuilt is transferred from Home and deleted afterward whatever the
    outcome. With build=False an unusable prebuilt raises Blocked instead of running Cargo.
    """
    try:
        return _install_egin(store, reinstall, prebuilt, build)
    finally:
        if prebuilt is not None and (prebuilt.is_symlink() or prebuilt.is_file()):
            prebuilt.unlink()


def _install_egin(store: Store, reinstall: bool, prebuilt: Path | None, build: bool) -> dict:
    if store.get("host", "config"):
        from .discovery import compute_only
        compute_only()
    with store.transaction("egin-install"):
        previous = store.get("runtime", "egin") or {}
        if previous and not reinstall:
            try:
                path, sha = verified_binary(store)
                subprocess.run([str(path), "--version"], check=True,
                               capture_output=True, timeout=15)
                return {"path": str(path), "sha256": sha, "revision": EGIN_REVISION}
            except (Blocked, OSError, subprocess.SubprocessError):
                pass
        record = _install(store, prebuilt, build)
        old = previous.get("sha256")
        if old and old != record["sha256"]:
            print(STRANDED.format(old=old[:12], new=record["sha256"][:12]), file=sys.stderr, flush=True)
            record["replaced_sha256"] = old
        return record


def _publish(store: Store, destination: Path, env, expected: str | None = None,
             source_patchset: str | None = None) -> dict:
    subprocess.run([str(destination), "--version"], cwd=destination.parent, env=env,
                   check=True, capture_output=True, timeout=15)
    record = {"path": str(destination), "revision": EGIN_REVISION,
              "sha256": checksum(destination)}
    if source_patchset is not None:
        record["source_patchset"] = source_patchset
    if expected is not None and record["sha256"] != expected:
        raise Blocked("Installed Egin digest differs from the pinned prebuilt digest")
    store.put("runtime", "egin", record)
    return record


def _install(store: Store, prebuilt: Path | None = None, build: bool = True) -> dict:
    folder = store.root / "runtime" / "egin"
    folder.mkdir(parents=True, exist_ok=True)
    if folder.is_symlink():
        raise Blocked("Refusing symlinked Egin installation directory")
    name = "egin.exe" if os.name == "nt" else "egin"
    destination = folder / name
    if destination.is_symlink():
        raise Blocked("Refusing symlinked Egin executable")
    # Preserve normal compiler/cache settings but avoid forwarding model credentials.
    env = {k: v for k, v in os.environ.items()
           if not any(marker in k.upper() for marker in
                      ("API_KEY", "TOKEN", "PASSWORD", "SECRET", "CREDENTIAL"))}
    # Stage beside the destination; the current binary is replaced only by bytes that
    # match the pin and run here.
    staged = folder / (".staged-" + name)
    staged.unlink(missing_ok=True)
    if prebuilt is not None:
        sha, reason = _take(prebuilt, staged)
    else:
        sha, reason = egin_prebuilt.fetch(staged), "no verified prebuilt download"
    if sha:
        try:
            subprocess.run([str(staged), "--version"], cwd=folder, env=env,
                           check=True, capture_output=True, timeout=15)
            if checksum(staged) != sha:
                raise OSError("staged Egin digest changed")
        except (OSError, subprocess.SubprocessError):
            # Verified bytes that do not run here (for example a newer glibc).
            reason = "the prebuilt binary does not run on this machine (glibc?)"
            staged.unlink(missing_ok=True)
        else:
            os.replace(staged, destination)
            return _publish(store, destination, env, expected=sha)
    if not build:
        raise Blocked("Prebuilt Egin not installed: " + reason)
    print("Prebuilt Egin not used (" + reason + "); building from source", file=sys.stderr, flush=True)
    return _build(store, folder, destination, env)


def _take(source: Path, staged: Path) -> tuple[str | None, str]:
    """Copy a transferred binary to staging only if it matches this host's own pin."""
    entry = egin_prebuilt.pinned()
    if entry is None:
        return None, "no prebuilt pin for this platform and Egin revision"
    if source.is_symlink() or not source.is_file():
        return None, "the transferred binary is missing"
    data = source.read_bytes()
    if hashlib.sha256(data).hexdigest() != entry["sha256"]:
        return None, "the transferred binary's sha256 differs from the pin"
    atomic_bytes(staged, data)
    if os.name != "nt":
        staged.chmod(0o700)
    return entry["sha256"], ""


def _build(store: Store, folder: Path, destination: Path, env) -> dict:
    cargo = shutil.which("cargo")
    git = shutil.which("git")
    if not cargo or not git:
        raise Blocked("Egin installation requires Git and a current Rust/Cargo toolchain; install them and retry")
    try:
        cpus = max(1, min(4, int(os.environ.get("SLURM_CPUS_PER_TASK", os.cpu_count() or 1))))
    except ValueError:
        cpus = 1
    env["CARGO_BUILD_JOBS"] = str(cpus)
    with tempfile.TemporaryDirectory(prefix="egin-build-", dir=folder) as tmp:
        source = Path(tmp) / "source"
        print("Preparing pinned Egin " + EGIN_REVISION[:12] + " ...", file=sys.stderr, flush=True)
        subprocess.run([git, "init", str(source)], env=env, check=True, timeout=30)
        subprocess.run([git, "remote", "add", "origin", EGIN_SOURCE], cwd=source,
                       env=env, check=True, timeout=30)
        subprocess.run([git, "fetch", "--depth=1", "origin", EGIN_REVISION], cwd=source,
                       env=env, check=True, timeout=300)
        # Keep the pinned source's LF line endings even with core.autocrlf
        # enabled in the user's Git configuration.
        git_lf = [git, "-c", "core.autocrlf=false", "-c", "core.eol=lf"]
        subprocess.run([*git_lf, "checkout", "--detach", "FETCH_HEAD"], cwd=source,
                       env=env, check=True, timeout=60)
        patch_checkout(source)
        # External mode never launches a microVM. Remove its build-time
        # hypervisor download and the three unused crates from Cargo.lock.
        patch = Path(__file__).with_name("patches") / "egin-no-runtime-download.patch"
        _apply_runtime_patch(git_lf, source, patch, env)
        subprocess.run([cargo, "build", "--locked", "--release", "--bin", "egin",
                        "--target-dir", str(source / "target")],
                       cwd=source, env=env, check=True, timeout=7200)
        name = "egin.exe" if os.name == "nt" else "egin"
        built = source / "target" / "release" / name
        if not built.is_file():
            raise Blocked("Pinned Egin build did not produce an executable")
        subprocess.run([str(built), "--version"], cwd=source, env=env,
                       check=True, timeout=15)
        atomic_bytes(destination, built.read_bytes())
        if os.name != "nt":
            destination.chmod(0o700)
        return _publish(store, destination, env, source_patchset=transport_patchset())
