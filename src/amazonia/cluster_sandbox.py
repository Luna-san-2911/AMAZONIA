"""Cluster sandbox policy (R38 P5.5): model-selected commands on a cluster Remote.

A Remote installation (``remote_config.is_remote``) never uses Docker for model-selected
commands or approved tests. Exploration there is off unless the operator configured an
Apptainer/Singularity wrapper with ``amazonia cluster-sandbox set`` at a login-node
terminal. The setting lives in the Remote store as ``host/cluster_sandbox``; no Home
action, Remote RPC operation or ``host/config`` field writes it.

This is not a boundary against the Remote's own uid: any process running as the
installation's user, a job included, can write the store file directly. The command
refuses inside jobs and needs a controlling terminal, and use-time checks re-verify the
files, so a stale or tampered setting fails closed rather than widening what runs.

``set`` runs an isolation probe through the wrapper and refuses unless the Remote state
directory, the key file and $HOME are absent inside the container and ``/proc/net/dev``
lists only ``lo``. The probe result is stored with the setting; use time refuses without
a matching probe.

Before every run: the wrapper must be root-owned (a user-owned one only when ``set`` was
given ``--allow-user-wrapper``, recorded in the setting); wrapper and image are absolute,
regular, not symlinks, resolve to themselves, not group/world-writable, and neither is
any ancestor directory, except a root-owned sticky directory such as /tmp, where other
users can add entries but cannot rename or remove ours. The pinned image is copied once
per sha into a 0700 cache under the Remote state (refused early when free space is below
the image size), that copy is re-hashed before every run, and only it runs.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import shlex
import shutil
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

from .process import run
from .storage import Blocked, Store
from .workspace_paths import copy_snapshot

KEY = ("host", "cluster_sandbox")
CONFIRM = "enable"
JOB_VARIABLES = ("SLURM_JOB_ID", "AMAZONIA_IN_JOB")
ISOLATION = ("--containall", "--cleanenv", "--no-home", "--no-mount", "bind-paths,hostfs,cwd",
             "--writable-tmpfs", "--net", "--network", "none")
ENVIRONMENT = {"PATH": "/usr/local/bin:/usr/bin:/bin", "LANG": "C.UTF-8"}
OFF = ("run_experiment is off on this cluster Remote: no operator Apptainer wrapper is "
       "configured. An operator can enable it at a login-node terminal with "
       "`amazonia cluster-sandbox set --wrapper <apptainer> --image <image.sif> "
       "--image-sha256 <digest>`; see 'Cluster sandbox policy' in docs/DEPLOYMENT.md")
_lstat = os.lstat  # test seam for POSIX modes on Windows


def safe(text) -> str:
    return "".join(f"\\u{ord(c):04x}" if unicodedata.category(c) in {"Cc", "Cf", "Zl", "Zp"}
                   else c for c in str(text))


class _Terminal:
    def __init__(self, stream):
        self.stream = stream

    def write(self, text):
        self.stream.write(text)
        self.stream.flush()

    def read_line(self, prompt):
        self.write(prompt)
        line = self.stream.readline()
        if not line:
            raise EOFError
        return line.rstrip("\r\n")


def open_terminal():
    """The controlling terminal only: never argv or stdin, so a job cannot script it."""
    if os.name == "nt":
        raise Blocked("cluster-sandbox runs on the Linux cluster login node only")
    try:
        return _Terminal(open("/dev/tty", "r+", encoding="utf-8"))
    except OSError:
        raise Blocked("cluster-sandbox set needs a controlling terminal (plain SSH or the "
                      "Open OnDemand shell)") from None


def _uid():
    return os.getuid() if hasattr(os, "getuid") else 0


def _absolute(raw, what):
    if not isinstance(raw, str) or not raw or any(c in raw for c in "\r\n\0") \
            or not (raw.startswith("/") or os.path.isabs(raw)):
        raise Blocked(f"Cluster sandbox {what} must be an absolute path")
    return raw


def validate(config) -> dict:
    """Shape only: absolute paths, a mandatory sha256 pin and the recorded flags."""
    if not isinstance(config, dict):
        raise Blocked("Cluster sandbox configuration is invalid")
    sha = config.get("image_sha256")
    if not (isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha)):
        raise Blocked("Cluster sandbox needs --image-sha256 with 64 lowercase hex digits")
    if type(config.get("allow_user_wrapper", False)) is not bool:
        raise Blocked("Cluster sandbox configuration is invalid")
    return {"wrapper": _absolute(config.get("wrapper"), "wrapper"),
            "image": _absolute(config.get("image"), "image"), "image_sha256": sha,
            "allow_user_wrapper": config.get("allow_user_wrapper", False),
            "probe": config.get("probe")}


def _ancestors_safe(path, what):
    for parent in Path(path).parents:
        info = _lstat(str(parent))
        if info.st_mode & (stat.S_IWOTH | stat.S_IWGRP) and not (
                info.st_mode & stat.S_ISVTX and info.st_uid == 0):
            raise Blocked(f"Cluster sandbox {what} directory {parent} is group- or world-writable")


def _trusted_file(raw, what, *, owners, executable=False):
    path = os.path.normpath(raw)
    try:
        info = _lstat(path)
    except OSError:
        raise Blocked(f"Cluster sandbox {what} {raw} does not exist") from None
    if stat.S_ISLNK(info.st_mode) or os.path.realpath(path) != path:
        raise Blocked(f"Cluster sandbox {what} {raw} is or passes through a symlink")
    if not stat.S_ISREG(info.st_mode) or (executable and not os.access(path, os.X_OK)):
        raise Blocked(f"Cluster sandbox {what} {raw} is not a regular"
                      + (" executable" if executable else "") + " file")
    if info.st_uid not in owners:
        raise Blocked(f"Cluster sandbox {what} {raw} is not owned by "
                      + ("root" if owners == {0} else "root or you")
                      + ("; set it again with --allow-user-wrapper to accept a wrapper you own"
                         if what == "wrapper" and owners == {0} else ""))
    if info.st_mode & (stat.S_IWOTH | stat.S_IWGRP):
        raise Blocked(f"Cluster sandbox {what} {path} is group- or world-writable")
    _ancestors_safe(path, what)
    return path


def verify(config, *, probed=True) -> dict:
    """The use-time check; raises Blocked on any doubt."""
    config = validate(config)
    wrapper_owners = {0, _uid()} if config["allow_user_wrapper"] else {0}
    wrapper = _trusted_file(config["wrapper"], "wrapper", owners=wrapper_owners, executable=True)
    image = _trusted_file(config["image"], "image", owners={0, _uid()})
    config = {**config, "wrapper": wrapper, "image": image}
    probe = config["probe"]
    if probed and not (isinstance(probe, dict) and probe.get("passed") is True
                       and probe.get("isolation") == list(ISOLATION)
                       and probe.get("wrapper") == wrapper
                       and probe.get("image_sha256") == config["image_sha256"]):
        raise Blocked("Cluster sandbox has no passing isolation probe for this wrapper, image "
                      "and flags; run amazonia cluster-sandbox set again")
    return config


def _hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def image_cache(store: Store) -> Path:
    """A private 0700 directory under the Remote state holding one copy per pinned sha."""
    cache = Path(store.root) / "sandbox-images"
    cache.mkdir(mode=0o700, exist_ok=True)
    os.chmod(cache, 0o700)
    return cache


def _pinned_copy(store, config):
    """The cached copy of the pinned image, re-hashed before every run; only it ever runs."""
    sha = config["image_sha256"]
    cache = image_cache(store)
    target = cache / (sha + ".sif")
    if target.is_file() and not target.is_symlink():
        if hmac.compare_digest(_hash(target), sha):
            return str(target)
        target.unlink()  # a damaged or replaced copy is rebuilt from the checked source
    size = os.stat(config["image"]).st_size
    free = _free_bytes(cache)
    if free < size:
        raise Blocked(f"Cluster sandbox image cache {cache} has {free} bytes free and the image "
                      f"needs {size}; free space in the Remote state before running experiments")
    partial = cache / (sha + ".partial")
    partial.unlink(missing_ok=True)
    h = hashlib.sha256()
    with open(config["image"], "rb") as source, open(partial, "xb") as dest:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            h.update(block)
            dest.write(block)
    if not hmac.compare_digest(h.hexdigest(), sha):
        partial.unlink()
        raise Blocked("Cluster sandbox image sha256 does not match the operator pin; "
                      "reconcile before running experiments")
    os.replace(partial, target)
    return str(target)


def _free_bytes(path):
    return shutil.disk_usage(path).free


def command(config, snapshot, image, argv):
    return [config["wrapper"], "exec", *ISOLATION, "--bind", f"{snapshot}:/workspace",
            "--pwd", "/workspace", image, *argv]


def execute(store, config, root, argv, *, timeout, limit, interactive=None):
    root = Path(root).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="amazonia-apptainer-") as tmp:
        if any(c in os.path.splitdrive(tmp)[1] for c in ":,"):  # bind syntax separators
            raise Blocked("Cluster sandbox temporary path contains ':' or ','; set TMPDIR")
        image = _pinned_copy(store, config)
        snapshot = copy_snapshot(root, Path(tmp) / "workspace")
        env = {**ENVIRONMENT, "HOME": tmp}
        argv = command(config, snapshot, image, argv)
        if interactive is not None:
            return interactive(argv, timeout=timeout, limit=limit, env=env)
        return run(argv, cwd=snapshot, timeout=timeout, limit=limit, env=env)


class ClusterSandbox:
    """The exploration endpoint on a Remote; managed_code.offline_test delegates here."""

    def __init__(self, store: Store):
        self.store = store
        verify(self.config())

    def config(self):
        config = self.store.get(*KEY)
        if config is None:
            raise Blocked(OFF)
        return config

    def run_isolated(self, root, argv, *, timeout, limit, interactive=None):
        config = verify(self.config())  # again: files may have changed since the turn began
        return execute(self.store, config, root, argv, timeout=timeout, limit=limit, interactive=interactive)


def cluster_endpoint(store: Store) -> ClusterSandbox:
    return ClusterSandbox(store)


def configured(store: Store) -> bool:
    try:
        verify(store.get(*KEY) or {})
        return True
    except Blocked:
        return False


def probe(store: Store, config, extra=()) -> dict:
    """Run the isolation probe; refuse unless private paths are absent and only lo exists.

    Strictly absent: the Remote state, its installation root, the key file and its
    directory, every authorized project root and each operator ``--probe-absent`` path.
    $HOME may exist only as an empty directory (an Apptainer mount point under --no-home).
    """
    from .cluster_key import key_file_path
    state = Path(store.root).resolve()
    key = key_file_path()
    roots = (store.get("host", "config") or {}).get("roots") or []
    private = list(dict.fromkeys(
        [str(state), str(state.parent), str(key), str(key.parent), *map(str, roots),
         *(_absolute(p, "probe path") for p in extra)]))
    script = "".join(f"[ -e {shlex.quote(p)} ] && echo present:{shlex.quote(p)}; " for p in private)
    home = shlex.quote(str(Path.home()))
    script += (f"if [ -e {home} ]; then if [ -d {home} ] && out=$(ls -A {home}) && [ -z \"$out\" ]; "
               f"then :; else echo present:{home}; fi; fi; ")
    script += "echo netdev-begin; cat /proc/net/dev"
    with tempfile.TemporaryDirectory(prefix="amazonia-probe-") as empty:
        result = execute(store, config, empty, ["/bin/sh", "-c", script], timeout=120, limit=64_000)
    lines = result.stdout.splitlines()
    present = [line[len("present:"):] for line in lines if line.startswith("present:")]
    devices = lines[lines.index("netdev-begin") + 1:] if "netdev-begin" in lines else []
    interfaces = sorted(line.split(":", 1)[0].strip() for line in devices if ":" in line)
    if result.code or present or interfaces != ["lo"]:
        raise Blocked("Cluster sandbox isolation probe failed: "
                      + (f"exit {result.code}; " if result.code else "")
                      + (f"visible inside: {', '.join(present)}; " if present else "")
                      + f"network interfaces: {', '.join(interfaces) or 'unreadable'}")
    return {"passed": True, "isolation": list(ISOLATION), "wrapper": config["wrapper"],
            "image_sha256": config["image_sha256"], "absent": private, "home": str(Path.home()),
            "operator_paths": list(extra), "interfaces": interfaces}


# --- operator command (login-node terminal only) -----------------------------------------

def set_command(store: Store, wrapper, image, sha, *, allow_user_wrapper=False, probe_absent=(), env=None,
                terminal_factory=None, err=None) -> int:
    env = os.environ if env is None else env
    out = err or sys.stderr
    try:
        if any(env.get(name) for name in JOB_VARIABLES):
            raise Blocked("cluster-sandbox refuses to run inside a batch job; "
                          "configure it from your own login-node terminal")
        config = verify({"wrapper": wrapper, "image": image, "image_sha256": sha,
                         "allow_user_wrapper": allow_user_wrapper}, probed=False)
        tty = (terminal_factory or open_terminal)()
        config["probe"] = probe(store, config, probe_absent)
        tty.write("Isolation probe passed. Model-selected commands will run through:\n  "
                  + safe(" ".join([config["wrapper"], "exec", *ISOLATION, config["image"]]))
                  + "\nImage sha256: " + sha
                  + ("\nWrapper owned by you (--allow-user-wrapper)" if allow_user_wrapper else "")
                  + "\n")
        if tty.read_line(f"Type {CONFIRM} to allow run_experiment on this Remote: ").strip() != CONFIRM:
            raise Blocked("Confirmation did not match")
        store.put("host", "cluster_sandbox", validate(config))
    except EOFError:
        out.write("AMAZONIA: no confirmation was typed. Nothing changed.\n")
        return 1
    except (Blocked, ValueError, OSError) as exc:
        out.write("AMAZONIA: " + safe(exc) + ". Nothing changed.\n")
        return 1
    print("Cluster sandbox enabled; checked again before every experiment.")
    return 0


def add_parsers(sub) -> None:
    parser = sub.add_parser("cluster-sandbox",
                            help="On the cluster login node: show, set or clear the operator "
                                 "Apptainer wrapper for run_experiment")
    parser.add_argument("action", choices=("show", "set", "clear"))
    parser.add_argument("--wrapper", default=None, help="Absolute path of apptainer or singularity")
    parser.add_argument("--image", default=None, help="Absolute path of the .sif image")
    parser.add_argument("--image-sha256", default=None, help="Required pin of the image digest")
    parser.add_argument("--allow-user-wrapper", action="store_true",
                        help="Accept a wrapper owned by you instead of root (recorded)")
    parser.add_argument("--probe-absent", action="append", default=[], metavar="PATH",
                        help="Also require this absolute host path to be absent inside the "
                             "container (repeatable; stored with the probe)")
    parser.add_argument("--state", type=Path, default=None,
                        help="Remote state directory (default: <root>/state of this installation)")


def show_text(store: Store) -> str:
    config = store.get(*KEY)
    if config is None:
        return OFF
    try:
        verify(config)
        state = "usable"
    except Blocked as exc:
        state = "refused: " + str(exc)
    rows = [("wrapper", config.get("wrapper")), ("image", config.get("image")),
            ("image sha256", config.get("image_sha256")),
            ("user-owned wrapper allowed", bool(config.get("allow_user_wrapper"))), ("state", state)]
    return "\n".join(f"{name} {safe(value)}" for name, value in rows)


def cli(args, store: Store) -> int:
    if args.action == "show":
        print(show_text(store))
        return 0
    if any(os.environ.get(name) for name in JOB_VARIABLES):
        raise Blocked("cluster-sandbox refuses to run inside a batch job")
    if args.action == "clear":
        if store.get(*KEY) is not None:
            store.delete(*KEY)
        print("Cluster sandbox cleared; run_experiment is off on this Remote.")
        return 0
    if not args.wrapper or not args.image or not args.image_sha256:
        raise Blocked("cluster-sandbox set needs --wrapper, --image and --image-sha256")
    return set_command(store, args.wrapper, args.image, args.image_sha256,
                       allow_user_wrapper=args.allow_user_wrapper, probe_absent=args.probe_absent)
