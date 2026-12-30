"""Load credentials for `amazonia acp` from a private file (T3 cannot pass a shell environment).

Only names AMAZONIA itself reads are accepted; anything else is counted and dropped, never
printed. Values are never echoed. The file must be a regular file, not a symlink, owned by
the current user, with no group or other permission bits.
"""
from __future__ import annotations

import os
import re
import stat

from .storage import Blocked

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
FIXED = {"AMAZONIA_MODEL", "AMAZONIA_LITERATURE_EMAIL", "AMAZONIA_S2_API_KEY", "AMAZONIA_NCBI_API_KEY"}
MAX_BYTES = 64 * 1024


def allowed(name):
    from .providers import KEYS
    return (name in FIXED or name in KEYS.values()
            or (name.startswith("AMAZONIA_BYOK_") and name.endswith("_API_KEY")))


def _read(path):
    """The file's text after the safety checks; never follows a symlink."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as exc:
        raise Blocked(f"Cannot open the env file safely ({exc.strerror or 'error'}); "
                      "it must be a regular file, not a symlink") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise Blocked("The env file must be a regular file")
        if info.st_uid != os.getuid():
            raise Blocked("The env file must be owned by the current user")
        if info.st_mode & 0o077:
            raise Blocked("The env file must not be readable by group or others: chmod 600 it")
        data = os.read(fd, MAX_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_BYTES:
        raise Blocked("The env file is too large")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        raise Blocked("The env file must be UTF-8 text") from None


def parse(text):
    """({name: value} for allowed names, number of lines rejected)."""
    found, rejected = {}, 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        name, sep, value = line.partition("=")
        name, value = name.strip(), value.strip()
        if not sep or not NAME.fullmatch(name) or not allowed(name):
            rejected += 1
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        found[name] = value
    return found, rejected


def load(path, environ=None):
    """Put the allowed variables of `path` into `environ` (default os.environ).

    Returns {"loaded": [names], "rejected": count}: names and a count, never values."""
    environ = os.environ if environ is None else environ
    found, rejected = parse(_read(str(path)))
    environ.update(found)
    return {"loaded": sorted(found), "rejected": rejected}
