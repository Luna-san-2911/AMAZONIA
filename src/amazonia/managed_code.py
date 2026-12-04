"""Scoped worktree capabilities and isolated deterministic test execution."""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
from pathlib import Path

from .process import run
from .storage import Blocked, Store, atomic_bytes

BLOCKED_NAMES = {".git", ".hg", ".svn", ".ssh", ".aws", ".pi", ".egin", ".amazonia",
                 ".entire", ".venv", "node_modules", "__pycache__", "secrets",
                 ".obsidian", ".pytest_cache"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".secret", ".sqlite", ".db",
                      ".fastq", ".fq", ".bam", ".cram", ".bcf", ".vcf",
                      ".fasta", ".fa", ".fna", ".fastq.gz", ".fq.gz", ".vcf.gz")
MAX_FILE = 1_000_000
MAX_FILES = 5000
MAX_SNAPSHOT = 100_000_000
TEST_TAG = "amazonia-managed-tests:python312-v1"


def allowed_name(name):
    n = name.lower()
    return (n not in BLOCKED_NAMES and not n.startswith((".env", ".amazonia", "id_rsa", "id_ed25519"))
            and not n.endswith(SENSITIVE_SUFFIXES)
            and ":" not in name and not name.endswith((" ", "."))
            and not any(ord(c) < 32 for c in name)
            and not re.fullmatch(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\..*)?", n))


def _ordinary(path):
    """Reject symlinks, junctions, reparse points and hard-linked files."""
    info = path.lstat()
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400
            or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
            or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
        raise Blocked("Non-ordinary workspace entry is not accessible")


def workspace_path(root, relative, *, create=False):
    root = Path(root).resolve(strict=True)
    if not isinstance(relative, str) or len(relative) > 1000 or "\\" in relative or "\0" in relative:
        raise Blocked("Use a bounded, relative forward-slash path")
    if relative == ".":
        if create:
            raise Blocked("Cannot replace workspace root")
        return root
    parts = relative.split("/")
    if any(p in {"", ".", ".."} or not allowed_name(p) for p in parts):
        raise Blocked("Path is outside the allowed code workspace")
    current = root
    for part in parts:
        current = current / part
        try:
            _ordinary(current)
        except FileNotFoundError:
            if not create:
                raise Blocked("Workspace path does not exist") from None
    return current


def entries(root):
    count = 0
    for parent, dirs, names in os.walk(root, followlinks=False):
        safe = []
        for name in sorted(dirs):
            if allowed_name(name):
                try:
                    _ordinary(Path(parent) / name)
                    safe.append(name)
                except (Blocked, OSError):
                    pass
        dirs[:] = safe
        for name in sorted(names):
            if not allowed_name(name):
                continue
            path = Path(parent) / name
            try:
                _ordinary(path)
            except (Blocked, OSError):
                continue
            count += 1
            if count > MAX_FILES:
                raise Blocked("Workspace exceeds managed file-count limit")
            yield path


def clean_environment():
    # Do not forward arbitrary API, cloud, Git, proxy or SSH credentials to
    # generated code, subprocess helpers, Docker CLI or the test container.
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
               "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
               "LANG", "LC_ALL", "DOCKER_HOST", "DOCKER_CONTEXT",
               "DOCKER_CONFIG", "XDG_RUNTIME_DIR"}
    return {k: v for k, v in os.environ.items() if k.upper() in allowed}


def docker_available():
    docker = shutil.which("docker")
    if not docker:
        return False
    try:
        p = subprocess.run([docker, "info", "--format", "{{.OSType}}"],
                           env=clean_environment(), capture_output=True,
                           text=True, timeout=15)
        return p.returncode == 0 and p.stdout.strip() == "linux"
    except (OSError, subprocess.SubprocessError):
        return False


def provision_tests(store):
    """Explicit installer operation. No project files are in the build context."""
    if not docker_available():
        return False
    docker = shutil.which("docker")
    with tempfile.TemporaryDirectory(prefix="amazonia-test-image-") as tmp:
        file = Path(tmp) / "Dockerfile"
        file.write_text("FROM python:3.12-slim\n"
                        "RUN python -m pip install --no-cache-dir pytest==8.4.2\n"
                        "ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1\n",
                        encoding="utf-8")
        subprocess.run([docker, "build", "--tag", TEST_TAG, tmp], check=True,
                       timeout=600, env=clean_environment())
    image = subprocess.check_output([docker, "image", "inspect", "--format",
                                     "{{.Id}}", TEST_TAG], text=True,
                                    timeout=20, env=clean_environment()).strip()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image):
        raise Blocked("Managed test image has no valid immutable local ID")
    with tempfile.TemporaryDirectory(prefix="amazonia-test-smoke-") as tmp:
        result = offline_test(store, Path(tmp), ["python", "-c",
                     "import pytest; print('offline test runtime ready')"], timeout=60, image_id=image)
        if result.code:
            raise Blocked("Managed test sandbox smoke test failed")
    store.put("runtime", "test_image", {"id": image, "smoke_passed": True})
    return True


def offline_test(store, root, argv, *, timeout, limit=1_000_000, image_id=None):
    """Copy only approved code to a temporary mount; never execute it on Home."""
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and "\0" not in x for x in argv):
        raise ValueError("Approved test must be an argv array")
    if not 1 <= timeout <= 3600:
        raise ValueError("Invalid test timeout")
    rec = store.get("runtime", "test_image", {})
    image = image_id or (rec.get("id", "") if rec.get("smoke_passed") else "")
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or not docker_available():
        raise Blocked("Offline tests need a running Linux Docker engine; run amazonia setup sandbox")
    root = Path(root).resolve(strict=True)
    docker = shutil.which("docker")
    name = "amazonia-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="amazonia-offline-") as tmp:
        snapshot = Path(tmp) / "workspace"
        snapshot.mkdir()
        total = 0
        for source in entries(root):
            size = source.stat().st_size
            total += size
            if total > MAX_SNAPSHOT:
                raise Blocked("Managed test snapshot exceeds size limit; approve a specialized sandbox")
            dest = snapshot / source.relative_to(root)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
        # Docker Desktop presents Linux permissions independently of Windows
        # ACLs. Linux uses the invoking UID to avoid root-owned artifacts.
        uid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
        command = [docker, "run", "--rm", "--name", name, "--pull=never",
                   "--network=none", "--read-only", "--cap-drop=ALL",
                   "--security-opt=no-new-privileges", "--pids-limit=128",
                   "--memory=2g", "--cpus=2", "--user", uid,
                   "--tmpfs", "/tmp:rw,noexec,nosuid,size=128m",
                   "--tmpfs", f"/workspace:rw,nosuid,nodev,size=256m,uid={uid.split(':')[0]},gid={uid.split(':')[1]}",
                   "--mount", f"type=bind,source={snapshot},target=/source,readonly",
                   "--workdir", "/workspace", "--env", "HOME=/tmp",
                   image, "/bin/sh", "-c", 'cp -R /source/. /workspace/ && exec "$@"',
                   "amazonia-test", *argv]
        # A disconnected Docker client does not necessarily stop its container.
        # Always remove this exact unique container before deleting the snapshot.
        try:
            return run(command, timeout=timeout, limit=limit, env=clean_environment())
        finally:
            try:
                removed = subprocess.run([docker, "rm", "-f", name], timeout=20,
                                         env=clean_environment(), capture_output=True, text=True)
                if removed.returncode and "No such container" not in removed.stderr:
                    raise Blocked("Container cleanup unconfirmed; reconcile " + name)
            except (OSError, subprocess.SubprocessError):
                raise Blocked("Container cleanup unconfirmed; reconcile " + name) from None


def tool_call(config, tool, args):
    root = Path(config["workspace"]).resolve(strict=True)
    if tool == "list_code":
        if args:
            raise Blocked("List has no parameters")
        return "\n".join(str(p.relative_to(root).as_posix()) for p in entries(root))[:40000]
    if tool == "read_code":
        path = workspace_path(root, args["path"])
        if not path.is_file() or path.stat().st_size > MAX_FILE:
            raise Blocked("Read requires a bounded ordinary text file")
        text = path.read_text(encoding="utf-8")
        if "\0" in text:
            raise Blocked("Binary files are not supported")
        return text
    if tool == "write_code":
        if config["write"] is not True:
            raise Blocked("This task is read-only")
        path = workspace_path(root, args["path"], create=True)
        content = args["content"]
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE or "\0" in content:
            raise Blocked("Write requires bounded UTF-8 text")
        if path.is_dir():
            raise Blocked("Cannot replace a directory")
        # Do not mutate a hard-linked file; atomically replace only an ordinary path.
        atomic_bytes(path, content.encode("utf-8"))
        return "Saved " + args["path"]
    raise Blocked("Unknown managed coding tool")

def test_runtime_available(store):
    """Only a verified Docker image or explicitly pinned operator wrapper."""
    from .sandbox import configured_wrapper
    if configured_wrapper():
        return True
    return bool(store.get("runtime", "test_image", {}).get("smoke_passed")
                and docker_available())


def approved_test(store, root, argv, *, timeout, limit=1_000_000):
    """Run approved test argv; never run generated commands on the host."""
    from .sandbox import configured_wrapper
    wrapper = configured_wrapper()
    if wrapper:
        return run([str(wrapper), str(root), *argv], cwd=root, env=clean_environment(),
                   timeout=timeout, limit=limit)
    return offline_test(store, root, argv, timeout=timeout, limit=limit)


def worker_tools(root, writable):
    """Expose only scoped text-file tools; tests are independent of the model."""
    config = {"workspace": str(root), "write": writable}

    def list_code() -> str:
        """List approved ordinary text/code workspace paths."""
        return tool_call(config, "list_code", {})

    def read_code(path: str) -> str:
        """Read a bounded UTF-8 file at a relative worktree path."""
        return tool_call(config, "read_code", {"path": path})

    def write_code(path: str, content: str) -> str:
        """Atomically save UTF-8 code within the approved worktree."""
        return tool_call(config, "write_code", {"path": path, "content": content})

    return [list_code, read_code, write_code] if writable else [list_code, read_code]
