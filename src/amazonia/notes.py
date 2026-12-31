"""Confinement, validation and rebuildable Markdown memory notes."""
import base64
import hashlib
import json
import re
from pathlib import Path

from . import note_format
from .scoped_files import BackendUnavailable, ScopedDirectory
from .storage import Blocked, digest, ident
from .tool_errors import ArgumentError, ToolError, looks_credential

MAX_DESCRIPTION, MAX_TEXT, MAX_WHY, MAX_EVIDENCE = (note_format.MAX_DESCRIPTION, note_format.MAX_TEXT,
                                                       note_format.MAX_WHY, note_format.MAX_EVIDENCE)
MAX_NOTES = 64
TYPES, SOURCES = note_format.TYPES, note_format.SOURCES
DEVICES = note_format.DEVICES
FIELDS = frozenset({"project", "operation", "type", "description", "name", "source", "evidence",
                    "why", "text", "revision", "expected_revision"})
MARKER = note_format.MARKER

def _project(project):
    if project in (None, ""):
        return ""
    if not isinstance(project, str):
        raise ArgumentError("project", "Project must be an identifier")
    try:
        project = ident(project)
    except ValueError:
        raise ArgumentError("project", "Invalid project identifier") from None
    base = project.casefold().split(".", 1)[0].rstrip(" ")
    if project.endswith(".") or base in DEVICES or looks_credential(project):
        raise ArgumentError("project", "Invalid project identifier")
    return project

def folder(project):
    project = _project(project)
    return Path("Projects") / project / "_AMAZONIA" / "Memory" if project else Path("_AMAZONIA") / "Memory"

def _scope(vault, project, *, create=False, optional_archive=False):
    base = folder(project)
    scope = None
    try:
        scope = ScopedDirectory(vault.root, base.parts, create=create)
        try:
            return scope, scope.child("archive", create=create)
        except FileNotFoundError:
            if optional_archive:
                return scope, None
            raise
    except (Blocked, OSError) as exc:
        if scope is not None:
            scope.close()
        if isinstance(exc, FileNotFoundError) and not create:
            raise
        raise ToolError("PROTECTED_INPUT", "Memory path is protected or unavailable",
                        **_availability(exc)) from exc

def normalize(request):
    if not isinstance(request, dict):
        raise ArgumentError("request", "Memory request must be a record")
    unknown = set(request) - FIELDS
    if unknown:
        raise ArgumentError("request", "Unknown memory field", allowed=sorted(FIELDS),
                            value=next(iter(unknown)))
    result = dict(request)
    result.setdefault("operation", "save")
    result.setdefault("type", "project")
    text = result.get("text", "")
    if isinstance(text, str) and any(0xD800 <= ord(char) <= 0xDFFF for char in text):
        raise ArgumentError("text", "Text must be valid Unicode")
    description = result.get("description")
    if description is None:
        description = (text.splitlines()[0].strip() if isinstance(text, str) and text.strip() else "")[:MAX_DESCRIPTION]
    result.setdefault("description", description)
    result.setdefault("source", "researcher")
    result.setdefault("evidence", "")
    result.setdefault("why", "")
    if "name" not in result:
        slug = re.sub(r"[^a-z0-9]+", "-", str(description).lower()).strip("-")[:54].strip("-") or "note"
        suffix = digest(text)[:6] if isinstance(text, str) else "invalid"
        result["name"] = slug + "-" + suffix
    result.setdefault("revision", result.get("expected_revision", ""))
    result.setdefault("project", "")
    return result

def read_all(vault, project="", *, scope=None):
    """Return readable notes; unreadable lists safe visible .md names or protected-entry."""
    project = _project(project)
    base = folder(project)
    owned = scope is None
    if owned:
        try:
            scope = ScopedDirectory(vault.root, base.parts, create=False)
        except FileNotFoundError:
            return note_format.ReadAllResult([])
        except (Blocked, OSError) as exc:
            raise ToolError("PROTECTED_INPUT", "Memory storage is protected or unavailable", **_availability(exc)) from exc
    rows, unreadable = [], []
    try:
        for name, raw in scope.list_regular():
            if raw is None:
                unreadable.append(note_format.unreadable_name(name))
                continue
            try:
                rows.append(note_format.parse(raw, name.removesuffix(".md")))
            except (UnicodeDecodeError, ValueError):
                unreadable.append(note_format.unreadable_name(name))
    except (Blocked, OSError) as exc:
        raise ToolError("PROTECTED_INPUT", "Memory storage is protected or unavailable", **_availability(exc)) from exc
    finally:
        if owned:
            scope.close()
    return note_format.ReadAllResult(rows, unreadable[:16], max(0, len(unreadable) - 16))

def read_archived(vault, project, name):
    """Return a validated archived note for terminal undo review, when present."""
    if not note_format.valid_name(name):
        raise ArgumentError("name", "Invalid or reserved memory note name")
    base = archive = None
    try:
        base, archive = _scope(vault, project, create=False, optional_archive=True)
        if archive is None or not archive.exists_regular(name + ".md"):
            return None
        try:
            return note_format.parse(archive.read(name + ".md"), name)
        except (UnicodeDecodeError, ValueError):
            raise ToolError("OPERATION_BLOCKED", "Memory archive is unreadable") from None
    except FileNotFoundError:
        return None
    finally:
        if archive is not None:
            archive.close()
        if base is not None:
            base.close()

def _availability(exc):
    return {"availability": "unavailable"} if isinstance(exc, BackendUnavailable) else {}

def _line(value, name, limit, *, allow_empty=False):
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        raise ArgumentError(name, f"{name} must be text")
    if len(value) > limit or any(char in value for char in "\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029"):
        raise ArgumentError(name, f"{name} exceeds its limit or is not one line")
    if any(ord(char) < 32 or 0xD800 <= ord(char) <= 0xDFFF for char in value):
        raise ArgumentError(name, f"{name} contains control characters")
    return value

def check(vault, request, *, base=None, archive=None):
    request = normalize(request)
    project = _project(request["project"])
    operation = request["operation"]
    if not isinstance(operation, str) or operation not in {"save", "forget", "undo"}:
        raise ArgumentError("operation", "Unknown memory operation",
                            allowed=["save", "forget", "undo"], value=operation)
    name = request.get("name")
    if looks_credential(name):
        raise ToolError("PROTECTED_INPUT", "Credential-shaped text is not accepted")
    if not note_format.valid_name(name):
        raise ArgumentError("name", "Invalid or reserved memory note name")
    if not isinstance(request.get("revision", ""), str):
        raise ArgumentError("revision", "Revision must be text")
    if operation == "save":
        if not isinstance(request["type"], str) or request["type"] not in TYPES:
            raise ArgumentError("type", "Unknown memory type", allowed=sorted(TYPES), value=request["type"])
        description = _line(request["description"], "description", MAX_DESCRIPTION)
        if "<" in description:
            raise ArgumentError("description", "Description cannot contain <")
        text = request.get("text")
        if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
            raise ArgumentError("text", "Text must contain 1 to 1200 characters")
        if any(ord(char) < 32 and char not in "\n\t" for char in text):
            raise ArgumentError("text", "Text contains control characters")
        if not text.strip():
            raise ArgumentError("text", "Text cannot be whitespace-only")
        source = _line(request["source"], "source", 120)
        if source not in SOURCES:
            raise ArgumentError("source", "Unknown memory evidence source")
        why = _line(request["why"], "why", MAX_WHY, allow_empty=True)
        evidence = _line(request["evidence"], "evidence", MAX_EVIDENCE, allow_empty=True)
        if not note_format.valid_evidence(evidence):
            raise ArgumentError("evidence", "Evidence must be a structured reference")
        protected = (text, description, source, evidence, why)
        if any(looks_credential(value) for value in protected):
            raise ToolError("PROTECTED_INPUT", "Credential-shaped text is not accepted")
    notes = read_all(vault, project, scope=base) if base is not None else read_all(vault, project)
    if notes.unreadable_omitted:
        raise ToolError("OPERATION_BLOCKED", "Memory folder cannot be checked safely")
    if name + ".md" in notes.unreadable or name in notes.unreadable:
        raise ToolError("OPERATION_BLOCKED", "Memory name is unreadable or malformed")
    count = len(notes) + len(notes.unreadable)
    prior = next((row for row in notes if row["name"] == name), None)
    if operation == "save":
        if prior:
            if request.get("revision") != prior["revision"]:
                raise ToolError("OPERATION_BLOCKED", "Memory note changed; read it, then update it",
                                retryable=True, action="read", name=name)
        elif request.get("revision", ""):
            raise ToolError("OPERATION_BLOCKED", "A revision cannot recreate a missing memory note",
                            retryable=True, action="read", name=name)
        elif count >= MAX_NOTES:
            raise ToolError("OPERATION_BLOCKED", "Memory folder has 64 notes")
        else:
            duplicate = next((row for row in notes
                              if re.sub(r"\s+", " ", row["text"].strip()).casefold()
                              == re.sub(r"\s+", " ", text.strip()).casefold()), None)
            if duplicate:
                raise ToolError("OPERATION_BLOCKED",
                                f"Equivalent text already exists in memory note {duplicate['name']}",
                                retryable=True, action="read", name=duplicate["name"])
        return request
    if operation == "forget":
        if not prior or request.get("revision") != prior["revision"]:
            raise ToolError("OPERATION_BLOCKED", "Memory revision changed; read it, then forget it",
                            retryable=True, action="read", name=name)
        request["description"] = prior["description"]
        return request
    own_scopes = archive is None
    if own_scopes:
        try:
            base, archive = _scope(vault, project, create=False)
        except (ToolError, FileNotFoundError, NotADirectoryError):
            raise ToolError("OPERATION_BLOCKED", "Memory note has no archived version") from None
    try:
        if not archive.exists_regular(name + ".md"):
            raise ToolError("OPERATION_BLOCKED", "Memory note has no archived version")
        archived = note_format.parse(archive.read(name + ".md"), name)
    except (Blocked, FileNotFoundError, OSError, UnicodeDecodeError, ValueError):
        raise ToolError("OPERATION_BLOCKED", "Memory archive is unreadable") from None
    finally:
        if own_scopes:
            base.close()
            archive.close()
    if not prior and count >= MAX_NOTES:
        raise ToolError("OPERATION_BLOCKED", "Memory folder is at capacity")
    expected = prior["revision"] if prior else archived["revision"]
    if request.get("revision") != expected:
        raise ToolError("OPERATION_BLOCKED", "Memory revision changed; read it, then undo it",
                        retryable=True, action="read", name=name)
    request["description"] = archived["description"]
    return request

def _rebuild(vault, project, base):
    try:
        if base.exists_regular("MEMORY.md"):
            old = base.read("MEMORY.md")
            if not old.startswith((MARKER + "\n").encode("utf-8")):
                return
    except (Blocked, FileNotFoundError, OSError):
        return
    text = note_format.index_text(read_all(vault, project, scope=base)).encode("utf-8")
    if not base.exists_regular("MEMORY.md") or old != text:
        base.write_atomic("MEMORY.md", text)

def _validated_bytes(raw, name, label):
    try:
        note_format.parse(raw, name)
    except (UnicodeDecodeError, ValueError):
        raise ToolError("OPERATION_BLOCKED", f"Memory {label} is unreadable") from None
    return raw

def _recover_pending(base, archive, name):
    pending = note_format.pending_name(name)
    if not archive.exists_regular(pending):
        return
    try:
        record = json.loads(archive.read(pending).decode("ascii"))
        if (set(record) != {"operation", "before", "target", "archive_before"}
                or record["operation"] not in {"save", "forget", "undo"}):
            raise ValueError
        before = (base64.b64decode(record["before"], validate=True)
                  if isinstance(record["before"], str) else None)
        if record["before"] is not None and before is None:
            raise ValueError
        if before is not None:
            _validated_bytes(before, name, "pending note")
        target = record["target"]
        if target is not None and not re.fullmatch(r"[0-9a-f]{64}", target):
            raise ValueError
        archive_before = record["archive_before"]
        if archive_before is not None and not re.fullmatch(r"[0-9a-f]{64}", archive_before):
            raise ValueError
        operation = record["operation"]
        if ((operation == "forget") != (target is None)
                or (operation in {"save", "forget"} and before is None)):
            raise ValueError
    except (ValueError, UnicodeDecodeError, TypeError):
        raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs reconciliation") from None
    current = base.read(name + ".md") if base.exists_regular(name + ".md") else None
    archive_name = name + ".md"
    archive_current = archive.read(archive_name) if archive.exists_regular(archive_name) else None
    archive_digest = hashlib.sha256(archive_current).hexdigest() if archive_current is not None else None
    original_digest = hashlib.sha256(before).hexdigest() if before is not None else None
    if archive_digest not in {archive_before, original_digest}:
        raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs reconciliation")
    if current == before:
        if archive_digest != archive_before:
            raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs reconciliation")
        archive.unlink(pending)
        return
    committed = current is None and target is None
    if current is not None and target is not None:
        committed = hashlib.sha256(current).hexdigest() == target
    if not committed:
        raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs reconciliation")
    if before is not None and archive_digest != hashlib.sha256(before).hexdigest():
        archive.write_atomic(archive_name, before)
    archive.unlink(pending)

def _write_pending(archive, name, operation, before, target, archive_before):
    if archive.exists_regular(note_format.pending_name(name)):
        raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs reconciliation")
    archive.write_atomic(note_format.pending_name(name),
                         note_format.pending_bytes(operation, before, target, archive_before))

def reconcile(vault, project="", name=None):
    try:
        return _reconcile(vault, project, name)
    except ToolError:
        raise
    except (Blocked, OSError) as exc:
        raise ToolError("PROTECTED_INPUT", "Memory reconciliation could not safely complete",
                        **_availability(exc)) from exc


def _reconcile(vault, project="", name=None):
    """Resolve one validated note's interrupted transaction and rebuild its generated index."""
    project = _project(project)
    if looks_credential(name):
        raise ArgumentError("name", "Name is reserved")
    if not note_format.valid_name(name):
        raise ArgumentError("name", "Invalid or reserved memory note name")
    with vault.store.transaction("memory"):
        base, archive = _scope(vault, project, create=False)
        try:
            _recover_pending(base, archive, name)
            _rebuild(vault, project, base)
        finally:
            base.close()
            archive.close()

def apply(vault, request):
    try:
        return _apply(vault, request)
    except ToolError:
        raise
    except (Blocked, OSError) as exc:
        raise ToolError("PROTECTED_INPUT", "Memory storage could not safely complete") from exc

def _apply(vault, request):
    request = normalize(request)
    project = _project(request["project"])
    base_path = folder(project)
    check(vault, request)
    with vault.store.transaction("memory"):
        # Refusal paths use only existing objects and never reconcile another request's work.
        try:
            base, archive = _scope(vault, project, optional_archive=True)
        except FileNotFoundError:
            if request["operation"] != "save" or request.get("revision", ""):
                raise ToolError("OPERATION_BLOCKED", "Memory note does not exist") from None
            base, archive = _scope(vault, project, create=True)
        try:
            checked = check(vault, request, base=base, archive=archive)
            name = checked["name"]
            if archive is None:
                base.exists_regular(name + ".md")
                archive = base.child("archive", create=True)
            if archive.exists_regular(note_format.pending_name(name)):
                raise ToolError("OPERATION_BLOCKED", "Interrupted memory update needs explicit reconciliation")
            if checked["operation"] == "save":
                target = note_format.render(checked)
                if base.exists_regular(name + ".md"):
                    old = _validated_bytes(base.read(name + ".md"), name, "note")
                    archived = (_validated_bytes(archive.read(name + ".md"), name, "archive")
                                if archive.exists_regular(name + ".md") else None)
                    _write_pending(archive, name, "save", old, target, archived)
                base.write_atomic(name + ".md", target)
                if archive.exists_regular(note_format.pending_name(name)):
                    _recover_pending(base, archive, name)
                revision_source = base.read(name + ".md")
            elif checked["operation"] == "forget":
                old = _validated_bytes(base.read(name + ".md"), name, "note")
                archived = (_validated_bytes(archive.read(name + ".md"), name, "archive")
                            if archive.exists_regular(name + ".md") else None)
                _write_pending(archive, name, "forget", old, None, archived)
                base.unlink(name + ".md")
                _recover_pending(base, archive, name)
                revision_source = archive.read(name + ".md")
            else:
                archived = _validated_bytes(archive.read(name + ".md"), name, "archive")
                if base.exists_regular(name + ".md"):
                    current = _validated_bytes(base.read(name + ".md"), name, "note")
                    _write_pending(archive, name, "undo", current, archived, archived)
                    base.write_atomic(name + ".md", archived)
                else:
                    _write_pending(archive, name, "undo", None, archived, archived)
                    base.write_atomic(name + ".md", archived)
                _recover_pending(base, archive, name)
                revision_source = base.read(name + ".md")
            _rebuild(vault, project, base)
            base.verify()
            archive.verify()
            revision = hashlib.sha256(revision_source).hexdigest()[:16]
            scope_name = "shared" if not project else project
            kind = checked["type"] if checked["operation"] == "save" else "memory"
            past = {"save": "saved", "forget": "forgot", "undo": "restored"}[checked["operation"]]
            line = f"Memory: {past} {name} ({kind}, {scope_name}): {checked.get('description', name)}"
            result = {"operation": checked["operation"], "project": project, "name": name,
                      "path": str(base_path / (name + ".md")).replace("\\", "/"),
                      "revision": revision, "line": line}
        finally:
            base.close()
            if archive is not None:
                archive.close()
    return result

def index(vault, project=""):
    project = _project(project)
    return note_format.index_text(read_all(vault, project))
