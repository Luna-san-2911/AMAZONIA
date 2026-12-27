"""Shared workspace admission and stable protected-input fingerprints."""
import os
import re
import shutil
import stat
from pathlib import Path, PurePosixPath

from .storage import Blocked, checksum, digest
from .tool_errors import ToolError

BLOCKED_NAMES = {".git", ".hg", ".svn", ".ssh", ".aws", ".pi", ".egin", ".amazonia",
                 ".entire", ".venv", "node_modules", "__pycache__", "secrets",
                 ".obsidian", ".pytest_cache"}
SENSITIVE_SUFFIXES = (".pem", ".key", ".p12", ".secret", ".sqlite", ".db",
                      ".fastq", ".fq", ".bam", ".cram", ".bcf", ".vcf",
                      ".fasta", ".fa", ".fna", ".sif", ".h5ad", ".h5", ".rds", ".parquet", ".fastq.gz", ".fq.gz", ".vcf.gz")
MAX_FILES = 5000
MAX_SNAPSHOT = 100_000_000
TEST_DIRECTORIES = {"test", "tests", "spec", "specs", "__tests__", ".github"}
TEST_CONFIGS = {"conftest.py", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini", "setup.cfg",
                "package.json", "jest.config.js", "vitest.config.js", "makefile", "justfile"}


def verify_path_list(paths):
    if paths is None:
        return []
    if not isinstance(paths, list) or len(paths) > 32:
        raise ValueError("Provide up to 32 relative verification paths")
    for path in paths:
        if (not isinstance(path, str) or len(path) > 1000 or "\\" in path
                or any(part in {"", ".", ".."} or not allowed_name(part) for part in path.split("/"))):
            raise ValueError("Verification paths must be safe relative worktree paths")
    return paths


def verification_protection(root, tests, paths):
    selected = {PurePosixPath(workspace_path(root, path).relative_to(root).as_posix().casefold())
                for path in paths}
    for command in tests:
        executable = command[:1] if "/" in command[0] else []
        for argument in [*executable, *command[1:]]:
            value = argument.split("=", 1)[-1] if argument.startswith("--") else argument
            value = value.split("::", 1)[0]
            if value.startswith("./"):
                value = value[2:]
            try:
                path = workspace_path(root, value)
            except Blocked:
                continue
            if path != root:
                selected.add(PurePosixPath(path.relative_to(root).as_posix().casefold()))

    def protected(relative):
        path = PurePosixPath(relative.casefold())
        name = path.name
        return (bool(TEST_DIRECTORIES.intersection(path.parts[:-1]))
                or name in TEST_CONFIGS or name.startswith("test_")
                or name.endswith(("_test.py", "_test.go", "_spec.rb"))
                or ".test." in name or ".spec." in name
                or path in selected or any(parent in selected for parent in path.parents))

    return protected


def verification_digest(root, protected=None):
    records, total = {}, 0
    for path in entries(root):
        relative = path.relative_to(root).as_posix()
        if protected is None or protected(relative):
            total += path.stat().st_size
            if total > MAX_SNAPSHOT:
                raise Blocked("Verification inputs exceed the snapshot size limit")
            records[relative] = checksum(path)
    return digest(records)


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
                raise ToolError("PATH_NOT_FOUND", "Workspace path does not exist", retryable=True,
                                suggested_tools=("list_code_page", "search_code")) from None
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


def copy_snapshot(root, snapshot):
    """Copy only approved workspace entries into a fresh disposable directory."""
    snapshot.mkdir()
    total = 0
    for source in entries(root):
        total += source.stat().st_size
        if total > MAX_SNAPSHOT:
            raise Blocked("Managed test snapshot exceeds size limit; approve a specialized sandbox")
        dest = snapshot / source.relative_to(root)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, dest)
    return snapshot
