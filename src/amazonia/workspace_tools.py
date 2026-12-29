"""Bounded repository inspection and journaled edits for approved worktrees."""
from __future__ import annotations

from pathlib import Path
from typing import Literal
import warnings

from .egin_bridge import model_text, replay_safe_read
from .line_endings import keep_endings, lf, mixed_endings, replace_excerpt
from .process import clean_environment, run
from .storage import Blocked, atomic_bytes, canonical, checksum
from .tool_arguments import check_int
from .tool_errors import ArgumentError, ToolError
from .workspace_text import git_text, search_text
from .workspace_paths import entries, workspace_path

MAX_FILE = 1_000_000
MAX_INSPECT_FILE = 8_000_000
MAX_TOOL_TEXT = 8_000


def tool_call(config, tool, args):
    root = Path(config["workspace"]).resolve(strict=True)
    if tool == "list_code":
        if args:
            raise Blocked("List has no parameters")
        return "\n".join(str(p.relative_to(root).as_posix()) for p in entries(root))[:40000]
    if tool == "read_code":
        path = workspace_path(root, args["path"])
        return lf(_read_source(path, MAX_FILE))
    if tool == "write_code":
        if config["write"] is not True:
            raise Blocked("This task is read-only")
        path = workspace_path(root, args["path"], create=True)
        content = args["content"]
        if isinstance(content, str) and path.is_file() and path.stat().st_size <= MAX_FILE:
            content = keep_endings(content, path.read_bytes().decode("utf-8", errors="replace"))
        if not isinstance(content, str) or len(content.encode("utf-8")) > MAX_FILE or "\0" in content:
            raise Blocked("Write requires bounded UTF-8 text")
        if path.is_dir():
            raise Blocked("Cannot replace a directory")
        # Do not mutate a hard-linked file; atomically replace only an ordinary path.
        atomic_bytes(path, content.encode("utf-8"))
        return "Saved " + args["path"]
    raise Blocked("Unknown managed coding tool")

def _read_source(path, maximum):
    if not path.is_file() or path.stat().st_size > maximum:
        raise Blocked("Expected an ordinary text file within the inspection limit")
    with path.open("rb") as handle:
        content = handle.read(maximum + 1)
    if len(content) > maximum or b"\0" in content:
        raise Blocked("Expected bounded UTF-8 source text")
    return content.decode("utf-8")


def _file_text(text):
    return text or "(empty file)"


def _range_text(result):
    """One JSON line of metadata, then the selected source with LF line endings."""
    meta = {key: value for key, value in result.items() if key != "text"}
    return canonical(meta).decode("utf-8") + "\n" + result["text"]


def _syntax_note(path, content):
    """Name the syntax error of a saved Python file. Compiles only; the code never runs."""
    if not path.endswith(".py"):
        return ""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(content.removeprefix("\ufeff"), path, "exec", dont_inherit=True)
    except SyntaxError as exc:
        return f"\nSaved, but Python cannot parse it. SyntaxError at line {exc.lineno}: {exc.msg}. Fix it."
    except (ValueError, RecursionError, MemoryError) as exc:
        return f"\nSaved, but Python could not check its syntax ({type(exc).__name__})."
    return ""


def _scope_paths(root, scope):
    base = workspace_path(root, scope)
    return list(entries(base)) if base.is_dir() else [base]


def _page_args(tool, offset, limit, maximum, offset_field="offset", offset_minimum=0):
    check_int(tool, offset_field, offset, offset_minimum)
    check_int(tool, "limit", limit, 1, maximum)


def worker_tools(root, writable, *, protected=None, journal=None):
    """Expose bounded inspection and edits inside one registered worktree."""
    root = Path(root).resolve(strict=True)
    config = {"workspace": str(root), "write": writable}

    @replay_safe_read
    def list_code() -> str:
        """List approved ordinary text/code workspace paths."""
        return tool_call(config, "list_code", {})

    @replay_safe_read
    @model_text(_file_text)
    def read_code(path: str) -> str:
        """Read a bounded UTF-8 file at a relative worktree path."""
        return tool_call(config, "read_code", {"path": path})

    @replay_safe_read
    def list_code_page(scope: str = ".", offset: int = 0, limit: int = 100) -> dict:
        """List scoped source paths recursively. Use next_offset for the next page."""
        _page_args("list_code_page", offset, limit, 100)
        paths = _scope_paths(root, scope)
        page = []
        size = 0
        for path in paths[offset:offset + limit]:
            relative = path.relative_to(root).as_posix()
            size += len(relative.encode("utf-8"))
            if size > MAX_TOOL_TEXT:
                break
            page.append(relative)
        end = offset + len(page)
        return {"paths": page, "next_offset": end if end < len(paths) else None}

    @replay_safe_read
    @model_text(_range_text)
    def read_code_range(path: str, start_line: int = 1, limit: int = 100) -> dict:
        """Read up to 200 numbered UTF-8 lines. Returns a continuation and source digest."""
        _page_args("read_code_range", start_line, limit, 200, "start_line", 1)
        text = _read_source(workspace_path(root, path), MAX_INSPECT_FILE)
        lines = lf(text).splitlines(keepends=True)
        page = []
        size = 0
        for line in lines[start_line - 1:start_line - 1 + limit]:
            size += len(line.encode("utf-8"))
            if size > MAX_TOOL_TEXT:
                if not page:
                    raise Blocked("This line exceeds the output limit; search for a short excerpt instead")
                break
            page.append(line)
        from hashlib import sha256
        end = start_line + len(page)
        return {"path": path, "start_line": start_line, "text": "".join(page),
                "next_line": end if end <= len(lines) else None,
                "sha256": sha256(text.encode("utf-8")).hexdigest()}

    @replay_safe_read
    @model_text(search_text)
    def search_code(query: str, scope: str = ".", file_offset: int = 0,
                    after_line: int = 0, limit: int = 30) -> dict:
        """Find literal text or symbols in source. Continue with next_file and next_after_line."""
        _page_args("search_code", file_offset, limit, 30, "file_offset")
        check_int("search_code", "after_line", after_line, 0)
        if not 1 <= len(query) <= 250:
            raise ArgumentError("query", f"Parameter query of search_code must be 1 to 250 characters (got {len(query)}).")
        if "\0" in query or "\n" in query:
            raise ArgumentError("query", "Parameter query of search_code must be one literal line "
                                         "without line breaks or NUL characters.")
        paths = _scope_paths(root, scope)
        hits, scanned, skipped, output = [], 0, 0, 0
        for index in range(file_offset, len(paths)):
            path = paths[index]
            try:
                size = path.stat().st_size
                if scanned and scanned + size > MAX_INSPECT_FILE * 2 and size <= MAX_INSPECT_FILE:
                    return {"matches": hits, "next_file": index, "next_after_line": 0, "skipped": skipped}
                text = _read_source(path, MAX_INSPECT_FILE)
            except (Blocked, OSError, UnicodeError):
                skipped += 1
                continue
            scanned += size
            first = after_line if index == file_offset else 0
            relative = path.relative_to(root).as_posix()
            for number, line in enumerate(text.splitlines(), start=1):
                if number <= first:
                    continue
                position = line.find(query)
                if position < 0:
                    continue
                hit = {"path": relative, "line": number,
                       "text": line[max(0, position - 60):position + 250]}
                output += len(canonical(hit))
                if output > MAX_TOOL_TEXT:
                    return {"matches": hits, "next_file": index, "next_after_line": number - 1, "skipped": skipped}
                hits.append(hit)
                if len(hits) == limit:
                    return {"matches": hits, "next_file": index, "next_after_line": number, "skipped": skipped}
        return {"matches": hits, "next_file": None, "next_after_line": None, "skipped": skipped}

    @replay_safe_read
    @model_text(git_text)
    def inspect_git(operation: Literal["status", "diff", "history"], path: str = "",
                    offset: int = 0) -> dict:
        """Read worktree status, file-scoped diff, or recent commits. No staging or Git writes."""
        check_int("inspect_git", "offset", offset, 0)
        if path:
            workspace_path(root, path, create=True)
        command = ["git", "-C", str(root), "--no-pager", "--literal-pathspecs", "--no-optional-locks",
                   "-c", "core.fsmonitor=false"]
        env = clean_environment()
        if operation == "status":
            argv = ["status", "--porcelain", "--ignore-submodules=all"]
        elif operation == "diff" and path and path != ".":
            argv = ["diff", "--no-ext-diff", "--no-textconv", "--ignore-submodules=all", "--no-renames"]
            names = run([*command, *argv, "--name-only", "-z", "HEAD", "--", path], timeout=15, env=env)
            if names.code or names.stdout.rstrip("\0").split("\0") not in ([path], [""]):
                raise Blocked("Diff requires one authorized file rather than a directory")
            argv.append("HEAD")
        elif operation == "history":
            argv = ["log", "--no-show-signature", "--no-notes", "-20", "--format=%h %s"]
        else:
            raise ArgumentError("path", "Parameter path of inspect_git must name one relative file for operation diff.")
        if path:
            argv += ["--", path]
        result = run([*command, *argv], timeout=15, env=env)
        if result.code:
            raise Blocked("Git inspection failed; check the registered worktree")
        end = offset + MAX_TOOL_TEXT // 3
        return {"text": result.stdout[offset:end], "next_offset": end if end < len(result.stdout) else None}

    @replay_safe_read
    def inspect_artifact(path: str, page: int = 1, preview: bool = False, include_text: bool = False) -> dict:
        """Inspect bounded image or PDF evidence locally. Request a page or luminance preview when needed."""
        from .artifact_inspection import inspect_file
        result = inspect_file(workspace_path(root, path), page=page, preview=preview, include_text=include_text)
        return {"path": path, **result}

    tools = [list_code, read_code, list_code_page, read_code_range, search_code, inspect_git, inspect_artifact]
    if journal is not None:
        @replay_safe_read
        def repository_context(operation: Literal["map", "definition", "reference", "dependency", "call", "callees", "search"],
                               query: str = "", scope: str = ".", offset: int = 0) -> dict:
            """Map manifests, tests and AGENTS.md or search Python symbols. Call lists callers. Names may be ambiguous."""
            from .repository_index import inspect_repository
            return inspect_repository(root, operation, query, scope, offset)
        tools.append(repository_context)
    return tools + _edit_tools(root, config, protected, journal) if writable else tools


def _edit_tools(root, config, protected, journal):
    def allow_edit(path):
        if protected and protected(path):
            raise ToolError("PROTECTED_INPUT", "This file is a protected verification input for the approved tests")

    from .edit_guard import EditGuard, kind
    guard = EditGuard()

    edits = None
    if journal is not None:
        from .edit_journal import EditJournal
        edits = EditJournal(root, journal, allow_edit)
        edits.recover()

    def _before(path):
        target = workspace_path(root, path, create=True)
        if not target.is_file():
            return (True, None)
        try:
            text = _read_source(target, MAX_FILE)
            return (True, text)
        except (Blocked, UnicodeDecodeError):
            return (False, None)

    def write_code(path: str, content: str) -> str:
        """Atomically save UTF-8 code within the approved worktree."""
        allow_edit(path)
        checked, before = _before(path)
        if checked and isinstance(content, str):
            guard.check(path, before, content, whole_file=True)
        return _save(path, content)

    def _save(path, content, expected=None):
        if edits:
            if not isinstance(content, str):
                raise Blocked("Write requires bounded UTF-8 text")
            saved = "Saved " + path + " " + edits.save(path, content, expected)
        else:
            saved = tool_call(config, "write_code", {"path": path, "content": content})
        return saved + _syntax_note(path, content)

    def edit_code(path: str, old: str, new: str) -> str:
        """Atomically replace one exact, unique text excerpt in an existing file."""
        allow_edit(path)
        text = _read_source(workspace_path(root, path), MAX_FILE)
        matches, edited = replace_excerpt(text, old, new)
        if matches != 1:
            if matches:
                mixed = " This file mixes CRLF and LF line endings; they are compared as one." if mixed_endings(text) else ""
                message = (f"Edit target matches {matches} places; widen `old` with surrounding lines "
                           f"so that it matches exactly once.{mixed}")
            else:
                message = "Edit target must match exactly once; read the relevant range again"
            raise ToolError("EDIT_TARGET_AMBIGUOUS" if matches else "EDIT_TARGET_MISSING", message,
                            retryable=True, matches=matches, suggested_tools=("search_code", "read_code_range"))
        guard.check(path, text, edited)
        from hashlib import sha256
        return _save(path, edited, sha256(text.encode("utf8")).hexdigest())

    def move_code(path: str, destination: str) -> str:
        """Move one allowed file to a new relative path without overwriting another file."""
        allow_edit(path)
        allow_edit(destination)
        source = workspace_path(root, path)
        target = workspace_path(root, destination, create=True)
        if not source.is_file() or target.exists():
            raise Blocked("Move requires one source file and a new destination")
        if kind(destination) is not None:
            try:
                text = _read_source(source, MAX_FILE)
            except (Blocked, UnicodeDecodeError):
                text = None
            if text is not None:
                guard.check(destination, text, text, before_name=path)
        if edits:
            expected = checksum(source)
            change = edits.apply([{"path": destination, "sha256": "", "content": _read_source(source, MAX_FILE)},
                                  {"path": path, "sha256": expected, "content": None}], syntax=False)
            return "Moved " + destination + " " + change["change"]
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
        return "Moved " + destination

    def remove_code(path: str, sha256: str) -> str:
        """Delete one inspected text file if its current SHA-256 matches the supplied digest."""
        allow_edit(path)
        target = workspace_path(root, path)
        _read_source(target, MAX_FILE)
        if checksum(target) != sha256:
            raise Blocked("File changed; inspect it again before deleting")
        if edits:
            return "Removed " + path + " " + edits.save(path, None, sha256)
        target.unlink()
        return "Removed " + path

    def apply_patch(changes: list[dict], format_json: bool = False) -> dict:
        """Atomic batch of path, sha256 (empty for new), content (null deletes). Parse Python and JSON first."""
        return edits.apply(changes, pretty=format_json)

    def rollback_change(change: str) -> dict:
        """Undo one committed edit ID if no affected file has changed."""
        return edits.rollback(change)

    tools = [write_code, edit_code, move_code, remove_code]
    return tools + [apply_patch, rollback_change] if edits else tools
