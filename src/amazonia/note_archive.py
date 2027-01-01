"""Validated archive reads used to review a terminal note restoration."""
from __future__ import annotations

from . import note_format, notes
from .tool_errors import ArgumentError, ToolError


def read_archived(vault, project, name):
    """Return a validated archived note for terminal undo review, when present."""
    if not note_format.valid_name(name):
        raise ArgumentError("name", "Invalid or reserved memory note name")
    base = archive = None
    try:
        base, archive = notes._scope(vault, project, create=False, optional_archive=True)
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
