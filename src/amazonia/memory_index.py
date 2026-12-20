"""Disposable full-text retrieval of one authorized Obsidian note scope."""
from __future__ import annotations

import hashlib
from itertools import islice
from pathlib import PurePosixPath
from posixpath import normpath
import re
import sqlite3
import stat
from threading import Lock

from .storage import Blocked
from .memory_relevance import hybrid_hits

MAX_SOURCE = 200_000
MAX_NOTES = 2_000
MAX_BYTES = 20_000_000


def active_note(text):
    header = text[:600].casefold()
    return not any(status in header for status in (
        "status: archived", "status: superseded", "status: duplicate observation",
    ))


def _text(path):
    with path.open("rb") as source:
        raw = source.read(MAX_SOURCE + 1)
    if len(raw) > MAX_SOURCE:
        raise Blocked("Note exceeds index source limit")
    return raw.decode("utf-8"), hashlib.sha256(raw).hexdigest()


def note_links(vault, base, name, candidates, limit):
    selected = vault.note_path(name)
    if base not in selected.parents or selected.suffix != ".md":
        raise Blocked("Linked note must be a Markdown source in the chosen scope")
    label = selected.relative_to(vault.root).as_posix()
    scope = PurePosixPath(base.relative_to(vault.root).as_posix())
    notes, names, size, limited = {}, {}, 0, False
    for index, candidate in enumerate(islice(candidates, MAX_NOTES + 1)):
        if index >= MAX_NOTES or size >= MAX_BYTES:
            limited = True
            break
        source = candidate.relative_to(vault.root).as_posix()
        try:
            path = vault.note_path(source)
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_SOURCE:
                continue
            text, _ = _text(path)
        except (Blocked, OSError, UnicodeError):
            continue
        size += info.st_size
        if active_note(text):
            notes[source] = re.findall(r"(?<!!)\[\[([^\[\]\r\n]{1,500})\]\]", text)
            names.setdefault(path.stem.casefold(), []).append(source)
    if label not in notes:
        return "The selected note is outside the current active link index. Open its source with path:<note>."

    def resolve(source, raw):
        target = raw.split("|", 1)[0].split("#", 1)[0].strip().replace("\\", "/")
        if not target or target.startswith("/") or ":" in target:
            return None
        target = target if target.endswith(".md") else target + ".md"
        parent = PurePosixPath(source).parent
        paths = {normpath(str(parent / target)), normpath(str(scope / target)), normpath(target)}
        matches = paths.intersection(notes)
        if len(matches) == 1:
            return matches.pop()
        if not matches and "/" not in target:
            named = names.get(PurePosixPath(target).stem.casefold(), [])
            if len(named) == 1:
                return named[0]
        return None

    outbound = sorted({other for raw in notes[label] if (other := resolve(label, raw)) and other != label})
    inbound = sorted(source for source, targets in notes.items() if source != label and
                     any(resolve(source, raw) == label for raw in targets))
    lines = ["Source: " + label]
    for heading, linked in (("Outgoing links", outbound), ("Backlinks", inbound)):
        lines.append(heading)
        lines.extend("Source: " + other for other in linked[:8])
        if not linked:
            lines.append("None found in scope.")
    if limited:
        lines.append("Link search reached the scope limit.")
    return "\n".join(lines)[:limit]


class RankedNotes:
    def __init__(self):
        self._lock = Lock()
        self._db = None
        self._scope = None
        self._rows = {}

    def _reset(self, scope):
        if self._db is not None:
            self._db.close()
        self._db = None
        self._scope, self._rows = scope, {}

    def _open(self):
        self._db = sqlite3.connect(":memory:", check_same_thread=False)
        self._db.execute("CREATE VIRTUAL TABLE notes USING fts5("
                         "label UNINDEXED, title, body, sha UNINDEXED, tokenize='porter unicode61')")

    def _sync(self, candidates, vault):
        rows, size, limited = {}, 0, False
        for index, candidate in enumerate(islice(candidates, MAX_NOTES + 1)):
            if index >= MAX_NOTES:
                limited = True
                break
            label = candidate.relative_to(vault.root).as_posix()
            try:
                path = vault.note_path(label)
                info = path.lstat()
                if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                        or info.st_size > MAX_SOURCE):
                    continue
                signature = (info.st_mtime_ns, info.st_ctime_ns, info.st_size, info.st_ino)
                if size + info.st_size > MAX_BYTES:
                    limited = True
                    break
                size += info.st_size
                previous = self._rows.get(label)
                if previous and previous[0] == signature:
                    rows[label] = previous
                    continue
                text, sha = _text(path)
            except (Blocked, OSError, UnicodeError):
                continue
            if previous:
                self._db.execute("DELETE FROM notes WHERE rowid = ?", (previous[1],))
            row = None
            if active_note(text):
                title = next((line.lstrip("# ").strip()[:250] for line in text[:1000].splitlines()
                              if line.startswith("# ")), path.stem)
                row = self._db.execute("INSERT INTO notes(label, title, body, sha) VALUES (?, ?, ?, ?)",
                                       (label, title, text, sha)).lastrowid
            rows[label] = signature, row
        for label in self._rows.keys() - rows.keys():
            self._db.execute("DELETE FROM notes WHERE rowid = ?", (self._rows[label][1],))
        self._rows = rows
        return limited

    def references(self, vault, base, candidates, query):
        """Use indexed labels directly. Markdown snippets cannot invent paths."""
        with self._lock:
            try:
                if self._scope != base:
                    self._reset(base)
                if self._db is None:
                    self._open()
                with self._db:
                    self._sync(candidates, vault)
                    hits = hybrid_hits(self._db, self._rows, query)
                    paths = {}
                    for label, sha, _ in hits:
                        if len(label) <= 220:
                            paths.setdefault(sha, label)
                    return list(paths.values())[:3]
            except sqlite3.Error:
                self._reset(base)
                return []

    def search(self, vault, scope, candidates, query, limit):
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.casefold())))[:32]
        if not terms:
            raise ValueError("Provide search terms after rank:")
        with self._lock:
            if self._scope != scope:
                self._reset(scope)
            try:
                if self._db is None:
                    self._open()
                with self._db:
                    limited = self._sync(candidates, vault)
                    hits = hybrid_hits(self._db, self._rows, query)
                    seen = set()
                    results = []
                    remaining = limit - 72 if limited else limit
                    for label, expected_sha, excerpt in hits:
                        try:
                            current, sha = _text(vault.note_path(label))
                        except (Blocked, OSError, UnicodeError):
                            continue
                        if sha != expected_sha or not active_note(current):
                            _, row = self._rows.pop(label)
                            self._db.execute("DELETE FROM notes WHERE rowid = ?", (row,))
                            continue
                        if sha in seen or len(results) >= 12:
                            continue
                        seen.add(sha)
                        prefix = f"Source: {label}\n"
                        if len(prefix) >= remaining:
                            break
                        item = prefix + excerpt[:min(720, remaining - len(prefix))]
                        results.append(item)
                        remaining -= len(item) + 2
                if limited:
                    results.append("Ranked index reached its scope limit. Use catalog for more notes.")
                return "\n\n".join(results)
            except sqlite3.Error:
                self._reset(scope)
                return None
