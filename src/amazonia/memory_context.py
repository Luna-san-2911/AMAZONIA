"""Bounded scoped reads of C1 project-memory notes."""

from __future__ import annotations

import re

from .note_format import MAX_INDEX, index_text
from .notes import folder, read_all
from .tool_errors import ArgumentError, ToolError

def read(home, project, query):
    """Read an index, one exact revision, or a scoped rank/link view."""
    if len(query) > 2000:
        raise ArgumentError("query", "Use a bounded memory query.")
    if query == "index":
        rows = read_all(home.vault, project)
        return {"index": index_text(rows, include_revisions=True),
                "unreadable": list(rows.unreadable),
                "unreadable_omitted": rows.unreadable_omitted}
    if query.startswith(("rank:", "links:")):
        rows = read_all(home.vault, project)
        if query.startswith("rank:"):
            return _rank(rows, project, query.removeprefix("rank:").strip())
        return _links(rows, project, query.removeprefix("links:").strip())
    name, separator, revision = query.rpartition("@")
    if separator and name and revision:
        rows = read_all(home.vault, project)
        row = next((item for item in rows if item["name"] == name), None)
        if row is None or row["revision"] != revision:
            raise ToolError("OPERATION_BLOCKED", "Memory note or revision is unavailable; read the index again",
                            retryable=True, action="read")
        return row
    raise ArgumentError("query", "Use memory:index, memory:<name>@<revision>, memory:rank:<terms>, or memory:links:<path>.")


def _rank(rows, project, terms):
    words = list(dict.fromkeys(re.findall(r"[^\W_]+", terms.casefold())))[:16]
    if not words:
        raise ArgumentError("query", "Rank queries need search terms.")
    ranked = []
    for row in rows:
        content = " ".join((row["name"], row["description"], row["why"], row["text"])).casefold()
        score = sum(content.count(word) for word in words)
        if score:
            ranked.append((score, row))
    ranked.sort(key=lambda item: (-item[0], item[1]["name"]))
    base = folder(project).as_posix()
    result = []
    remaining = MAX_INDEX
    for _, row in ranked[:8]:
        item = (f"Source: {base}/{row['name']}.md\n"
                f"Memory: {row['name']}@{row['revision']} ({row['type']})\n"
                f"{row['description']}\n{row['text'][:600]}")
        if len(item) + 2 > remaining:
            break
        result.append(item)
        remaining -= len(item) + 2
    return "\n\n".join(result)


def _links(rows, project, path):
    if not path:
        raise ArgumentError("query", "Links queries need a scoped note path.")
    base = folder(project).as_posix()
    candidates = {f"{base}/{row['name']}.md": row for row in rows}
    if path not in candidates:
        raise ToolError("OPERATION_BLOCKED", "Linked note is outside the current memory scope",
                        retryable=False, action="read")
    selected = candidates[path]
    names = {row["name"].casefold(): f"{base}/{row['name']}.md" for row in rows}

    def targets(row):
        found = set()
        for raw in re.findall(r"(?<!!)\[\[([^\[\]\r\n]{1,200})\]\]", row["text"]):
            target = raw.split("|", 1)[0].split("#", 1)[0].strip().removesuffix(".md")
            match = names.get(target.casefold())
            if match and match != path:
                found.add(match)
        return found

    outgoing = sorted(targets(selected))
    incoming = sorted(key for key, row in candidates.items() if key != path and path in targets(row))
    lines = ["Source: " + path, "Outgoing links", *(outgoing or ["None found in scope."]),
             "Backlinks", *(incoming or ["None found in scope."])]
    return "\n".join(lines)[:MAX_INDEX]
