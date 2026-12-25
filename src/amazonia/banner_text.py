"""Terminal text helpers shared by the chat banner, guided setup and /mode.

Terminal output only: one printable line per value, rows that fit in 100 characters,
a placeholder for a non-default state directory, and sections that read as unavailable
instead of failing.
"""
from __future__ import annotations

import sys
import textwrap
from pathlib import Path

from .chat_terminal import _terminal_text
from .storage import Blocked

EXPECTED = (Blocked, OSError, ValueError, KeyError, TypeError, AttributeError)
LABEL, WIDTH = 11, 100
SEPARATOR = "  |  "
TEXT = WIDTH - 2 - LABEL


def clean(value, limit=80) -> str:
    """One printable line: terminal escapes removed, line breaks folded."""
    text = " ".join(_terminal_text(str(value)).split())
    return text if len(text) <= limit else text[:limit - 3] + "..."


def _encoding() -> str:
    encoding = getattr(sys.stdout, "encoding", None) or "ascii"
    try:
        "".encode(encoding)
    except LookupError:
        return "ascii"
    return encoding


def dot() -> str:
    """A middle dot where stdout can encode it; an ASCII console gets a hyphen."""
    try:
        "\u00b7".encode(_encoding())
        return " \u00b7 "
    except UnicodeEncodeError:
        return " - "


def printable(text) -> str:
    """Characters stdout cannot encode become '?', so printing never raises at chat start."""
    encoding = _encoding()
    return text.encode(encoding, "replace").decode(encoding)


def state_flag(store) -> str:
    """Terminal commands name a non-default state directory as a placeholder, never its path."""
    try:
        default = (Path.home() / ".amazonia").resolve()
    except RuntimeError:  # No resolvable home directory: name the flag.
        return " --state <dir>"
    return "" if Path(store.root).resolve() == default else " --state <dir>"


def section(section, *args, **kwargs):
    try:
        return section(*args, **kwargs)
    except EXPECTED as exc:
        # A banner line is never worth failing chat start; its source is shown elsewhere.
        return [f"unavailable ({type(exc).__name__})"]


def fit(text, width):
    """Pack '  |  ' segments into rows of `width`; word-wrap only a segment longer than a row."""
    rows = []
    for segment in text.split(SEPARATOR):
        if rows and len(rows[-1]) + len(SEPARATOR) + len(segment) <= width:
            rows[-1] += SEPARATOR + segment
        else:
            rows.extend(textwrap.wrap(segment, width, break_on_hyphens=False) or [""])
    return rows


def rows(label, texts):
    """Label the first row; every row fits in the 100-character width."""
    rows = []
    for text in texts:
        for part in fit(text, TEXT):
            rows.append("  " + (label if not rows else "").ljust(LABEL) + part)
    return rows
