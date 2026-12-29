"""Worktree write-ahead journal. The worker lock serializes cooperating writers."""
import ast
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from .line_endings import keep_endings
from .storage import Blocked, atomic_bytes, fsync_dir, ident, read_json, write_json
from .workspace_paths import workspace_path
from .tool_errors import ToolError


def _hash(text):
    return "" if text is None else sha256(text.encode("utf8")).hexdigest()


def _read(path):
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > 1_000_000:
        raise Blocked("Expected a bounded ordinary text file")
    text = path.read_bytes().decode("utf8")
    if "\0" in text:
        raise Blocked("Binary edits are unsupported")
    return text


def _write(path, text, mode):
    if text is None:
        path.unlink()
        fsync_dir(path.parent)
    else:
        atomic_bytes(path, text.encode("utf8"))
        if mode is not None:
            path.chmod(mode)


def _format(name, text, pretty, before):
    if text is None:
        return None
    if not isinstance(text, str) or "\0" in text or len(text.encode("utf8")) > 1_000_000:
        raise Blocked("Write requires bounded UTF-8 text")
    if name.endswith(".py"):
        ast.parse(text)
    if name.endswith(".json"):
        value = json.loads(text)
        if pretty:
            text = json.dumps(value, indent=2, ensure_ascii=False) + "\n"
    text = keep_endings(text, before)
    if len(text.encode("utf8")) > 1_000_000:
        raise Blocked("Formatted content exceeds the edit limit")
    return text


class EditJournal:
    def __init__(self, root, folder, allow):
        self.root, self.folder, self.allow = root, Path(folder), allow

    def _resolve(self, name):
        self.allow(name)
        return workspace_path(self.root, name, create=True)

    def _restore(self, file, record):
        rows = record["changes"]
        for row in rows:
            current = _hash(_read(self._resolve(row["path"])))
            if (_hash(row["before"]) != row["expected"] or
                    current not in {row["expected"], row["after"]}):
                raise Blocked("Rollback conflict. Inspect " + row["path"] + " before reconciliation")
        for row in reversed(rows):
            path = self._resolve(row["path"])
            current = _hash(_read(path))
            if current == row["expected"]:
                continue
            if current != row["after"]:
                raise Blocked("File changed during rollback")
            _write(path, row["before"], row["mode"])
        write_json(file, {**record, "status": "rolled_back"})

    def recover(self):
        for file in self.folder.glob("*.json"):
            record = read_json(file)
            if record["status"] in {"applying", "rolling_back"}:
                self._restore(file, record)

    def rollback(self, change):
        file = self.folder / (ident(change) + ".json")
        record = read_json(file)
        if not record or record["status"] != "committed":
            raise Blocked("Choose a committed change in this worktree")
        if any(_hash(_read(self._resolve(r["path"]))) != r["after"] for r in record["changes"]):
            raise Blocked("Rollback conflict. Undo later edits first")
        record["status"] = "rolling_back"
        write_json(file, record)
        self._restore(file, record)
        return {"status": "rolled_back", "change": change}

    def apply(self, changes, *, pretty=False, syntax=True, keep=True):
        if not isinstance(changes, list) or not 1 <= len(changes) <= 32:
            raise ValueError("Provide 1 to 32 file changes")
        self.recover()
        rows, outputs, seen = [], [], set()
        for item in changes:
            if not isinstance(item, dict) or set(item) != {"path", "sha256", "content"}:
                raise ValueError("Each change requires path, sha256 and content")
            name = item["path"]
            path = self._resolve(name)
            before = _read(path)
            if name.casefold() in seen or item["sha256"] != _hash(before):
                raise Blocked("Duplicate path or file changed. Inspect " + name + " again")
            seen.add(name.casefold())
            try:
                text = _format(name if syntax else "", item["content"], pretty, before if keep else None)
            except (SyntaxError, json.JSONDecodeError, RecursionError) as exc:
                raise ToolError("INVALID_PATCH_SYNTAX", "Correct the source syntax before applying this batch.",
                                retryable=True, suggested_tools=("read_code_range", "apply_patch"),
                                line=getattr(exc, "lineno", None), change_index=len(rows)) from None
            if text is None and before is None:
                raise Blocked("Cannot delete a missing file")
            rows.append({"path": name, "expected": _hash(before), "before": before,
                         "mode": path.stat().st_mode & 0o777 if before is not None else None,
                         "after": _hash(text)})
            outputs.append(text)
        change = "edit-" + uuid4().hex
        file = self.folder / (change + ".json")
        record = {"status": "applying", "changes": rows}
        write_json(file, record)
        try:
            for row, text in zip(rows, outputs):
                path = self._resolve(row["path"])
                if _hash(_read(path)) != row["expected"]:
                    raise Blocked("File changed during transaction")
                _write(path, text, row["mode"])
            if any(_hash(_read(self._resolve(r["path"]))) != r["after"] for r in rows):
                raise Blocked("Concurrent edit during transaction")
            write_json(file, {**record, "status": "committed"})
        except Exception:
            self._restore(file, record)
            raise
        return {"change": change, "files": {r["path"]: r["after"] for r in rows}}

    def save(self, path, content, expected=None):
        """Whole-file content keeps the file's endings; with `expected`, the caller already did."""
        keep = expected is None
        if expected is None:
            expected = _hash(_read(self._resolve(path)))
        return self.apply([{"path": path, "sha256": expected, "content": content}], syntax=False, keep=keep)["change"]
