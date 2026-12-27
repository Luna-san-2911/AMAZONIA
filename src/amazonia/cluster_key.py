"""Model key delivery to SLURM compute nodes (P5.1).

Jobs are submitted with ``sbatch --export=NONE``; the generated script sets only the
non-secret variables below, plus ``AMAZONIA_IN_JOB=1``. On that batch path the model
key is read from a file the user created themselves, at each Egin turn, and handed
to the Egin child only through its process environment.

Files, all in one directory and with the same checks (regular file, not a symlink,
owned by the current user, no group/other permission bits):
- NaviGator: ``AMAZONIA_MODEL_KEY_FILE`` when set, otherwise ``~/.amazonia/model-key``;
- any other credential name N: ``model-key.N`` next to it.
"""
from __future__ import annotations

import errno
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit

from .storage import Blocked

PATH_VARIABLE = "AMAZONIA_MODEL_KEY_FILE"
JOB_VARIABLE = "AMAZONIA_IN_JOB"
DEFAULT_PATH = "~/.amazonia/model-key"
# Non-secret network settings forwarded into job scripts and the Egin child.
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY",
                   "https_proxy", "http_proxy", "no_proxy")
CA_VARIABLES = ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE")
NETWORK_VARIABLES = PROXY_VARIABLES + CA_VARIABLES
_MAX_BYTES = 4096
_lstat, _fstat = os.lstat, os.fstat  # test seams for POSIX modes on Windows


def in_job() -> bool:
    """The batch step path: a generated job script set AMAZONIA_IN_JOB=1 inside SLURM."""
    return os.environ.get(JOB_VARIABLE) == "1" and bool(os.environ.get("SLURM_JOB_ID"))


def absolute_path(raw: str) -> str:
    """One `~` rule for the reader and the script writer: expand, then require absolute."""
    if not raw or any(c in raw for c in "\r\n\0"):
        raise Blocked(PATH_VARIABLE + " must be an absolute path")
    path = os.path.expanduser(raw)
    if not (path.startswith("/") or os.path.isabs(path)):
        raise Blocked(PATH_VARIABLE + " must be an absolute path")
    return path


def key_file_path(name: str | None = None, *, default: bool = True) -> Path:
    """The key file for one credential; the default file serves NaviGator only."""
    base = Path(absolute_path(os.environ.get(PATH_VARIABLE) or DEFAULT_PATH))
    if default or name is None:
        return base
    if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name):
        raise Blocked("Invalid credential name")
    return base.with_name("model-key." + name)


def _setup_hint(path) -> str:
    return (f"Create it on the cluster as yourself: mkdir -p {Path(path).parent} && "
            f"chmod 700 {Path(path).parent}; umask 077; cat > {path} "
            "(paste the key, then Ctrl-D), then chmod 600 " + str(path))


def _uid() -> int:
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        raise Blocked("A cluster key file requires a POSIX compute node")
    return getuid()


def check_owner_mode(st, path) -> None:
    """Refuse a key file another user owns or whose mode bits grant group/others access."""
    uid = _uid()
    if st.st_uid != uid:
        raise Blocked(f"Model key file {path} is owned by uid {st.st_uid}, not by you "
                      f"(uid {uid}). " + _setup_hint(path))
    if stat.S_IMODE(st.st_mode) & 0o077:
        raise Blocked(f"Model key file {path} has group or other permission bits "
                      f"(mode {stat.S_IMODE(st.st_mode):04o}). Run: chmod 600 {path}; "
                      f"chmod 700 {Path(path).parent}")


def _read_capped(fd) -> bytes:
    chunks, size = [], 0
    while size <= _MAX_BYTES:
        try:
            chunk = os.read(fd, _MAX_BYTES + 1 - size)
        except BlockingIOError:
            break
        if not chunk:
            break
        chunks.append(chunk)
        size += len(chunk)
    return b"".join(chunks)


def read_key_file(path: Path | None = None) -> str:
    """Read and validate one key file; error messages never contain its content."""
    path = path or key_file_path()
    try:
        before = _lstat(path)
    except FileNotFoundError:
        raise Blocked(f"Model key file {path} is missing. " + _setup_hint(path)) from None
    except OSError as exc:
        raise Blocked(f"Model key file {path} is unreadable ({type(exc).__name__})") from None
    if stat.S_ISLNK(before.st_mode):
        raise Blocked(f"Model key file {path} is a symlink; use the real file path. "
                      + _setup_hint(path))
    if not stat.S_ISREG(before.st_mode):
        raise Blocked(f"Model key file {path} is not a regular file. " + _setup_hint(path))
    check_owner_mode(before, path)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        reason = "a symlink" if exc.errno == errno.ELOOP else type(exc).__name__
        raise Blocked(f"Model key file {path} is unreadable ({reason})") from None
    try:
        after = _fstat(fd)
        if (after.st_dev, after.st_ino) != (before.st_dev, before.st_ino):
            raise Blocked(f"Model key file {path} changed while it was being read; retry")
        check_owner_mode(after, path)
        data = _read_capped(fd)
    finally:
        os.close(fd)
    if len(data) > _MAX_BYTES:
        raise Blocked(f"Model key file {path} is too large to be an API key")
    try:
        key = data.decode("utf-8").strip()
    except UnicodeDecodeError:
        raise Blocked(f"Model key file {path} is not UTF-8 text") from None
    if not key or any(c in key for c in "\r\n\0"):
        raise Blocked(f"Model key file {path} must hold exactly one key on one line")
    return key


def job_credential(name: str, *, default: bool) -> str:
    """The batch-step key for one credential name, with a hint when its env var is ignored."""
    try:
        return read_key_file(key_file_path(name, default=default))
    except Blocked as exc:
        if os.environ.get(name):
            raise Blocked(f"{exc} ({name} is set in the environment but is ignored in a "
                          "batch job; jobs read the key only from the key file)") from None
        raise


def _network_value(name: str, value: str) -> str:
    if any(c in value for c in "\r\n\0"):
        raise Blocked(f"{name} contains a control character")
    if name in PROXY_VARIABLES and name.lower() != "no_proxy":
        for part in value.split(","):
            if "@" in (urlsplit(part.strip()).netloc or part):
                raise Blocked(f"{name} contains credentials (user:password@); use a proxy "
                              "without userinfo")
    return value


def script_exports() -> dict[str, str]:
    """Non-secret variables every generated job script sets explicitly."""
    exports = {JOB_VARIABLE: "1"}
    raw = os.environ.get(PATH_VARIABLE)
    if raw:
        exports[PATH_VARIABLE] = absolute_path(raw)
    for name in NETWORK_VARIABLES:
        value = os.environ.get(name)
        if value:
            exports[name] = _network_value(name, value)
    return exports


_SECRET_WORDS = ("KEY", "TOKEN", "SECRET", "PASSWORD", "CREDENTIAL")


def refuse_secret_export(name: str) -> None:
    """Job scripts are stored on disk and may be kept by SLURM: no secrets."""
    if name != PATH_VARIABLE and any(w in name.upper() for w in _SECRET_WORDS):
        raise ValueError("Job scripts must not export credential variables")
