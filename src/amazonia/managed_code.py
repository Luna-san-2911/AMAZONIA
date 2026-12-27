"""Isolated deterministic test execution and compatibility exports for worktree tools."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from .cluster_sandbox import ClusterSandbox, cluster_endpoint, configured
from .process import clean_environment, run
from .remote_config import is_remote
from .storage import Blocked
from .workspace_tools import MAX_FILE, MAX_INSPECT_FILE, MAX_TOOL_TEXT, tool_call, worker_tools
from .workspace_paths import (MAX_FILES, allowed_name, copy_snapshot, verification_digest,
                              verification_protection, verify_path_list, workspace_path)

TEST_TAG = "amazonia-managed-tests:python312-v1"


def _docker_environment(endpoint):
    env = clean_environment()
    if endpoint:
        return {key: value for key, value in env.items()
                if key.upper() not in {"DOCKER_HOST", "DOCKER_CONTEXT"}}
    return env


def docker_available(endpoint=None):
    docker = shutil.which("docker")
    if not docker:
        return False
    try:
        prefix = [docker, "--host", endpoint] if endpoint else [docker]
        p = subprocess.run([*prefix, "info", "--format", "{{.OSType}}"],
                           env=_docker_environment(endpoint), capture_output=True,
                           text=True, timeout=15)
        return p.returncode == 0 and p.stdout.strip() == "linux"
    except (OSError, subprocess.SubprocessError):
        return False


def exploration_endpoint(store):
    """Exploratory commands need a verified local Docker sandbox."""
    if is_remote(store):
        return cluster_endpoint(store)  # never Docker on a cluster Remote (P5.5)
    rec = store.get("runtime", "test_image", {})
    if not rec.get("smoke_passed") or not re.fullmatch(r"sha256:[a-f0-9]{64}", rec.get("id", "")):
        return None
    docker = shutil.which("docker")
    if not docker:
        return None
    env = clean_environment()
    try:
        endpoint = env.get("DOCKER_HOST") if not env.get("DOCKER_CONTEXT") else None
        if not endpoint:
            context = [env["DOCKER_CONTEXT"]] if env.get("DOCKER_CONTEXT") else []
            endpoint = subprocess.check_output(
                [docker, "context", "inspect", "--format", "{{.Endpoints.docker.Host}}", *context],
                env=env, text=True, timeout=10, stderr=subprocess.DEVNULL).strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if endpoint.startswith(("unix://", "npipe://")) and docker_available(endpoint):
        return endpoint
    return None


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


def offline_test(store, root, argv, *, timeout, limit=1_000_000, image_id=None, endpoint=None, interactive=None):
    """Copy only approved code to a temporary mount; never execute it on Home."""
    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) and "\0" not in x for x in argv):
        raise ValueError("Approved test must be an argv array")
    if not 1 <= timeout <= 3600:
        raise ValueError("Invalid test timeout")
    if isinstance(endpoint, ClusterSandbox):  # an operator Apptainer wrapper on a cluster Remote
        return endpoint.run_isolated(root, argv, timeout=timeout, limit=limit, interactive=interactive)
    rec = store.get("runtime", "test_image", {})
    image = image_id or (rec.get("id", "") if rec.get("smoke_passed") else "")
    available = docker_available(endpoint) if endpoint else docker_available()
    if not re.fullmatch(r"sha256:[a-f0-9]{64}", image) or not available:
        raise Blocked("Offline tests need a running Linux Docker engine; run amazonia setup sandbox")
    root = Path(root).resolve(strict=True)
    docker = shutil.which("docker")
    prefix = [docker, "--host", endpoint] if endpoint else [docker]
    environment = _docker_environment(endpoint)
    name = "amazonia-test-" + uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="amazonia-offline-") as tmp:
        snapshot = copy_snapshot(root, Path(tmp) / "workspace")
        # Docker Desktop presents Linux permissions independently of Windows
        # ACLs. Linux uses the invoking UID to avoid root-owned artifacts.
        uid = f"{os.getuid()}:{os.getgid()}" if hasattr(os, "getuid") else "1000:1000"
        command = [*prefix, "run", "--rm", "--name", name, "--pull=never",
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
            if interactive is not None:
                command.insert(len(prefix) + 1, "-i")
                return interactive(command, timeout=timeout, limit=limit, env=environment)
            return run(command, timeout=timeout, limit=limit, env=environment)
        finally:
            try:
                removed = subprocess.run([*prefix, "rm", "-f", name], timeout=20,
                                         env=environment, capture_output=True, text=True)
                if removed.returncode and "No such container" not in removed.stderr:
                    raise Blocked("Container cleanup unconfirmed; reconcile " + name)
            except (OSError, subprocess.SubprocessError):
                raise Blocked("Container cleanup unconfirmed; reconcile " + name) from None


def test_runtime_available(store):
    """Only a verified Docker image or explicitly pinned operator wrapper."""
    from .sandbox import configured_wrapper
    if is_remote(store):  # only the operator wrapper on a cluster Remote: no Docker, no env wrapper
        return configured(store)
    if configured_wrapper():
        return True
    return bool(store.get("runtime", "test_image", {}).get("smoke_passed")
                and docker_available())


def approved_test(store, root, argv, *, timeout, limit=1_000_000):
    """Run approved test argv; never run generated commands on the host."""
    from .sandbox import configured_wrapper
    if is_remote(store):  # only the operator wrapper on a cluster Remote: no Docker, no env wrapper
        return cluster_endpoint(store).run_isolated(root, argv, timeout=timeout, limit=limit)
    wrapper = configured_wrapper()
    if wrapper:
        return run([str(wrapper), str(root), *argv], cwd=root, env=clean_environment(),
                   timeout=timeout, limit=limit)
    return offline_test(store, root, argv, timeout=timeout, limit=limit)
