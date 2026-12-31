"""Descriptor-relative operations for supported local Linux filesystems.

Open directory handles pin object identity, and all entry operations remain
relative to those handles. Parent-entry replacement is detected at each
boundary. An independent rename of an already-open directory can still move
that object during an operation; writes remain attached to that object. The
store lock serializes cooperating writers but cannot block an independent
filesystem actor. The configured root and its outer ancestors are
operator-controlled, and scope directories must stay in place during writes.
Windows and unknown or network filesystem backends fail closed because
equivalent handle and rename guarantees are not established.
"""
from __future__ import annotations

import os
import secrets
import stat
import sys
from pathlib import Path

from .storage import Blocked, mark_effect


MAX_READ = 1_000_000
MAX_ENTRIES = 256
MAX_TOTAL_READ = 4_000_000
SUPPORTED_FILESYSTEMS = frozenset({"ext4", "xfs", "btrfs", "tmpfs", "overlay"})


class BackendUnavailable(Blocked):
    """The platform cannot establish the scoped storage contract."""


def _same_identity(left, right):
    return left.st_dev == right.st_dev and left.st_ino == right.st_ino


def _filesystem_type(fd):
    try:
        info = os.fstat(fd)
        device = f"{os.major(info.st_dev)}:{os.minor(info.st_dev)}"
        matches = set()
        for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8").splitlines():
            fields = line.split()
            if fields[2] == device:
                matches.add(line.split(" - ", 1)[1].split()[0])
        return next(iter(matches)) if len(matches) == 1 else ""
    except (OSError, ValueError, IndexError):
        return ""


def _mount_id(fd):
    try:
        for line in Path(f"/proc/self/fdinfo/{fd}").read_text(encoding="ascii").splitlines():
            if line.startswith("mnt_id:"):
                return int(line.split(":", 1)[1])
    except (OSError, ValueError):
        pass
    raise Blocked("Memory storage mount identity is unavailable")


def _component(value):
    if not isinstance(value, str):
        raise Blocked("Memory path component is invalid")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise Blocked("Memory path component is invalid") from None
    if (not value or value in {".", ".."} or len(encoded) > 255
            or any(char in value for char in "/\\:") or value.endswith((".", " "))
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise Blocked("Memory path component is invalid")
    base = value.casefold().split(".", 1)[0].rstrip(" ")
    if base in {"con", "prn", "aux", "nul"} or any(
            base == f"{prefix}{number}" for prefix in ("com", "lpt") for number in "123456789"):
        raise Blocked("Memory path component is reserved")
    return value


def _open_directory(parent, name, *, create):
    name = _component(name)
    _check_alias(parent, name)
    if create:
        try:
            mark_effect("write")
            os.mkdir(name, mode=0o700, dir_fd=parent)
        except FileExistsError:
            pass
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
    flags |= getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        entry = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        raise
    if not stat.S_ISDIR(entry.st_mode):
        raise Blocked("Memory scope component is not a directory")
    try:
        fd = os.open(name, flags, dir_fd=parent)
    except OSError:
        raise Blocked("Memory scope component changed") from None
    try:
        info = os.fstat(fd)
        if not stat.S_ISDIR(info.st_mode) or not _same_identity(entry, info):
            raise Blocked("Memory scope component changed")
        if _mount_id(fd) != _mount_id(parent):
            raise Blocked("Memory scope crosses a mount boundary")
    except BaseException:
        os.close(fd)
        raise
    return fd


def _check_alias(directory_fd, name):
    name = _component(name)
    wanted = name.casefold()
    try:
        with os.scandir(directory_fd) as entries:
            for number, entry in enumerate(entries, start=1):
                if number > MAX_ENTRIES:
                    raise Blocked("Memory folder has too many entries to inspect safely")
                if entry.name != name and entry.name.casefold() == wanted:
                    raise Blocked("Memory scope has a case-insensitive name collision")
    except OSError as exc:
        raise Blocked("Memory folder cannot be inspected safely") from exc


class ScopedDirectory:
    def __init__(self, root: Path, parts, *, create=False):
        if not isinstance(parts, (tuple, list)):
            raise Blocked("Memory scope components are invalid")
        checked_parts = tuple(_component(part) for part in parts)
        if (not sys.platform.startswith("linux") or not getattr(os, "O_NOFOLLOW", 0)
                or not getattr(os, "O_PATH", 0)
                or not {os.open, os.stat, os.mkdir, os.unlink, os.rename}.issubset(os.supports_dir_fd)):
            raise BackendUnavailable("Memory storage requires descriptor-relative filesystem support")
        self.root = root.expanduser()
        self.parts = checked_parts
        self._fds = []
        self._open(create=create)

    def _open(self, *, create):
        try:
            root = os.open(self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                           | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
            self._fds.append(root)
            filesystem = _filesystem_type(root)
            if not filesystem:
                raise Blocked("Memory storage filesystem could not be identified")
            if filesystem not in SUPPORTED_FILESYSTEMS:
                raise BackendUnavailable("Memory storage filesystem backend is unsupported")
            _mount_id(root)
            for part in self.parts:
                self._fds.append(_open_directory(self.fd, part, create=create))
        except BaseException:
            self.close()
            raise

    def close(self):
        for fd in reversed(self._fds):
            os.close(fd)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    @property
    def fd(self):
        return self._fds[-1]

    def child(self, name, *, create=False):
        name = _component(name)
        self.verify()
        child = object.__new__(ScopedDirectory)
        child.root = self.root
        child.parts = self.parts + (name,)
        child._fds = [os.dup(fd) for fd in self._fds]
        try:
            child._fds.append(_open_directory(child.fd, name, create=create))
            child.verify()
            return child
        except BaseException:
            child.close()
            raise

    def verify(self):
        for index, part in enumerate(self.parts, start=1):
            parent = self._fds[index - 1]
            try:
                found = os.stat(part, dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                raise Blocked("Memory directory identity changed") from None
            if not stat.S_ISDIR(found.st_mode):
                raise Blocked("Memory directory identity changed")
            if not _same_identity(found, os.fstat(self._fds[index])):
                raise Blocked("Memory directory identity changed")

    def list_regular(self):
        self.verify()
        rows = []
        names = []
        try:
            with os.scandir(self.fd) as entries:
                for entry in entries:
                    names.append(entry.name)
                    if len(names) > MAX_ENTRIES:
                        raise Blocked("Memory folder has too many entries to inspect safely")
        except OSError as exc:
            raise Blocked("Memory folder cannot be inspected safely") from exc
        relevant = [name for name in names if name.casefold().endswith(".md")]
        folded = [name.casefold() for name in relevant]
        if len(folded) != len(set(folded)):
            raise Blocked("Memory scope has case-insensitive name collisions")
        total = 0
        for name in sorted(relevant):
            name = _component(name)
            if not name.endswith(".md") or name == "MEMORY.md":
                continue
            try:
                value = self.read(name)
            except Blocked:
                rows.append((name, None))
            except (FileNotFoundError, OSError):
                rows.append((name, None))
            else:
                total += len(value)
                if total > MAX_TOTAL_READ:
                    raise Blocked("Memory folder exceeds the safe read bound")
                rows.append((name, value))
        self.verify()
        return rows

    def _read_regular(self, name):
        name = _component(name)
        probe_flags = os.O_PATH | os.O_NOFOLLOW
        probe = os.open(name, probe_flags | getattr(os, "O_CLOEXEC", 0), dir_fd=self.fd)
        try:
            inspected = os.fstat(probe)
            if _mount_id(probe) != _mount_id(self._fds[0]):
                raise Blocked("Memory entry crosses a mount boundary")
            if not stat.S_ISREG(inspected.st_mode) or inspected.st_nlink != 1 or inspected.st_size > MAX_READ:
                raise Blocked("Memory entry is not a bounded unlinked regular file")
            try:
                fd = os.open(f"/proc/self/fd/{probe}", os.O_RDONLY | getattr(os, "O_NONBLOCK", 0)
                             | getattr(os, "O_CLOEXEC", 0))
            except OSError as exc:
                raise Blocked("Memory storage cannot reopen a pinned note") from exc
        finally:
            os.close(probe)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_READ:
                raise Blocked("Memory entry is not a bounded unlinked regular file")
            if not _same_identity(inspected, info):
                raise Blocked("Memory entry changed during read")
            with os.fdopen(fd, "rb", closefd=False) as handle:
                value = handle.read(MAX_READ + 1)
            if len(value) > MAX_READ:
                raise Blocked("Memory entry is too large")
            return value
        finally:
            os.close(fd)

    def read(self, name):
        name = _component(name)
        self.verify()
        _check_alias(self.fd, name)
        return self._read_regular(name)

    def exists_regular(self, name):
        name = _component(name)
        self.verify()
        _check_alias(self.fd, name)
        return self._leaf_regular(name)

    def _leaf_regular(self, name):
        try:
            probe = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC,
                            dir_fd=self.fd)
        except (FileNotFoundError, NotADirectoryError):
            return False
        try:
            info = os.fstat(probe)
            if _mount_id(probe) != _mount_id(self._fds[0]):
                raise Blocked("Memory entry crosses a mount boundary")
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Blocked("Memory entry is linked or nonregular")
        finally:
            os.close(probe)
        return True

    def write_atomic(self, name, value):
        name = _component(name)
        if not isinstance(value, bytes):
            raise Blocked("Memory bytes are required")
        self.verify()
        _check_alias(self.fd, name)
        self._leaf_regular(name)
        mark_effect("write")
        temp = ".write-" + secrets.token_hex(16)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(temp, flags, 0o600, dir_fd=self.fd)
        try:
            view = memoryview(value)
            while view:
                written = os.write(fd, view)
                view = view[written:]
            os.fsync(fd)
        except BaseException:
            os.close(fd)
            try:
                os.unlink(temp, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            raise
        else:
            os.close(fd)
        try:
            os.replace(temp, name, src_dir_fd=self.fd, dst_dir_fd=self.fd)
            os.fsync(self.fd)
        except BaseException:
            try:
                os.unlink(temp, dir_fd=self.fd)
            except FileNotFoundError:
                pass
            raise
        self.verify()

    def unlink(self, name):
        name = _component(name)
        self.verify()
        _check_alias(self.fd, name)
        self._leaf_regular(name)
        mark_effect("write")
        os.unlink(name, dir_fd=self.fd)
        os.fsync(self.fd)
        self.verify()
