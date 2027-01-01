"""Bounded Markdown note codec and generated memory index."""
import hashlib
import base64
import json
import re
from datetime import date

from .tool_errors import looks_credential


MAX_DESCRIPTION, MAX_TEXT, MAX_WHY, MAX_EVIDENCE, MAX_INDEX, MAX_FILE = 140, 1200, 400, 300, 2400, 1_000_000
TYPES = frozenset({"preference", "correction", "project", "reference"})
SOURCES = frozenset({"researcher", "experiment", "literature", "tool", "observation",
                     "derived", "reference", "project", "user"})
MARKER = "<!-- Generated from the notes in this folder. Edit a note, not this file. -->"
DEVICES = {"con", "prn", "aux", "nul"} | {f"{prefix}{number}" for prefix in ("com", "lpt")
                                                for number in "123456789"}


def valid_name(name):
    return (isinstance(name, str) and bool(re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}", name))
            and name != "memory" and name not in DEVICES and not looks_credential(name))


def parse(raw, name):
    if len(raw) > MAX_FILE:
        raise ValueError("Note is too large")
    text = raw.decode("utf-8")
    if not text.startswith("---\n"):
        raise ValueError("Missing front matter")
    end = text.find("\n---\n", 4)
    if end < 0:
        raise ValueError("Missing front matter terminator")
    fields = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            raise ValueError("Invalid front matter line")
        key, value = line.split(":", 1)
        key = key.strip()
        if key in fields:
            raise ValueError("Duplicate front matter field")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            if value[0] == "\"":
                try:
                    value = json.loads(value)
                except json.JSONDecodeError:
                    raise ValueError("Invalid quoted front matter") from None
            else:
                value = value[1:-1]
        fields[key] = value
    required = {"type", "description", "source", "evidence", "updated"}
    if not required.issubset(fields) or set(fields) - required - {"why", "text_length"}:
        raise ValueError("Invalid front matter fields")
    body = text[end + 6:]
    why = fields.get("why", "")
    if "text_length" in fields:
        try:
            length = int(fields["text_length"])
        except (TypeError, ValueError):
            raise ValueError("Invalid text length") from None
        if length < 1 or length > MAX_TEXT:
            raise ValueError("Invalid text length")
        body = body[:length]
        tail = text[end + 6 + length:]
        if tail != "\n" and tail != "\n\n":
            raise ValueError("Unexpected text after note body")
        if len(body) != length:
            raise ValueError("Truncated note body")
    else:
        if body.endswith("\n"):
            body = body[:-1]
        if "\n\nWhy: " in body:
            body, why = body.rsplit("\n\nWhy: ", 1)
    invalid = (not valid_name(name)
               or not isinstance(fields["type"], str) or fields["type"] not in TYPES
               or not isinstance(fields["description"], str)
               or not fields["description"].strip()
               or len(fields["description"]) > MAX_DESCRIPTION or "<" in fields["description"]
               or not isinstance(fields["source"], str) or fields["source"] not in SOURCES
               or not isinstance(fields["evidence"], str) or len(fields["evidence"]) > MAX_EVIDENCE
               or not valid_evidence(fields["evidence"])
               or not isinstance(why, str) or len(why) > MAX_WHY or not body.strip()
               or len(body) > MAX_TEXT or not isinstance(fields["updated"], str)
               or any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF
                      for char in fields["description"] + fields["source"] + fields["evidence"] + why)
               or any(ord(char) < 32 and char not in "\n\t" for char in body)
               or "\n" in fields["description"] or "\r" in fields["description"]
               or "\n" in fields["source"] or "\r" in fields["source"]
               or any(char in why for char in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029")
               or any(char in fields["description"] for char in "\v\f\x1c\x1d\x1e\x85\u2028\u2029")
               or any(char in fields["source"] for char in "\v\f\x1c\x1d\x1e\x85\u2028\u2029")
               or any(looks_credential(value) for value in (
                   fields["description"], fields["source"], fields["evidence"], why, body))
               or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", fields["updated"]))
    if invalid:
        raise ValueError("Invalid note fields")
    try:
        date.fromisoformat(fields["updated"])
    except ValueError:
        raise ValueError("Invalid note date") from None
    return {"text": body, "why": why, "bytes": raw,
            "revision": hashlib.sha256(raw).hexdigest()[:16], "name": name,
            "type": fields["type"], "description": fields["description"],
            "source": fields["source"], "evidence": fields["evidence"], "updated": fields["updated"]}


def valid_evidence(value):
    if not value or re.fullmatch(r"(?:turn:[1-9][0-9]{0,8}|receipt:[A-Za-z0-9][A-Za-z0-9._-]{0,127})", value):
        return True
    if re.fullmatch(r"doi:10\.[0-9]{4,9}/[A-Za-z0-9._;()/:+-]{1,180}", value):
        return True
    if not re.fullmatch(r"path:/[A-Za-z0-9_./ -]{1,220}", value):
        return False
    return all(part not in {"", ".", ".."} for part in value[6:].split("/"))


class ReadAllResult(list):
    def __init__(self, rows, unreadable=(), unreadable_omitted=0):
        super().__init__(rows)
        self.unreadable = list(unreadable)
        self.unreadable_omitted = unreadable_omitted


def unreadable_name(name):
    if re.fullmatch(r"[a-z0-9][a-z0-9-]{0,59}\.md", name) and not looks_credential(name):
        return name
    return "protected-entry"


def pending_name(name):
    return "." + name + ".pending"


def pending_bytes(operation, before, target, archive_before):
    return json.dumps({"operation": operation,
                       "before": base64.b64encode(before).decode("ascii") if before is not None else None,
                       "target": hashlib.sha256(target).hexdigest() if target is not None else None,
                       "archive_before": (hashlib.sha256(archive_before).hexdigest()
                                          if archive_before is not None else None)},
                      separators=(",", ":")).encode("ascii")


def render(request):
    def quote(value):
        return json.dumps(str(value), ensure_ascii=False)
    lines = ["---", f"type: {request['type']}", f"description: {quote(request['description'])}",
             f"source: {quote(request['source'])}", f"evidence: {quote(request['evidence'])}",
             f"why: {quote(request['why'])}", f"text_length: {len(request['text'])}",
             f"updated: {date.today().isoformat()}", "---", "", request["text"]]
    lines.append("")
    return "\n".join(lines).encode("utf-8")


def _entry(row, include_revisions):
    description = row["description"].replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")
    name = row["name"] + ("@" + row["revision"] if include_revisions else "")
    return f"- {name} ({row['type']}): {description}"


def index_text(rows, *, include_revisions=False, escape_entry=None):
    entries = [_entry(row, include_revisions)
               for row in sorted(rows, key=lambda row: str(row["updated"]), reverse=True)]
    continuation = "use memory:rank:<terms>" if include_revisions else "read_context memory"
    if escape_entry:
        entries = [escape_entry(entry) for entry in entries]
        continuation = escape_entry(continuation)
    for count in range(len(entries), -1, -1):
        omitted = len(entries) - count
        lines = [MARKER, *entries[:count]]
        if omitted:
            lines.append(f"... {omitted} more: {continuation}")
        candidate = "\n".join(lines) + "\n"
        if len(candidate) <= MAX_INDEX:
            return candidate
    return MARKER[:MAX_INDEX]
