"""Only curated messages and bounded diagnostics may cross the capability bridge."""
import difflib
import re

from .storage import Blocked, ident

MAX_ALLOWED = 64
# Every code a ToolError can carry; logs and traces keep only these (tests/test_trace.py checks).
CODES = frozenset({
    "CALL_BUDGET_EXHAUSTED", "DISCOVERY_PENDING", "EDIT_TARGET_AMBIGUOUS", "INVALID_ARGUMENTS",
    "INVALID_PATCH_SYNTAX", "IO_ERROR", "NO_PROGRESS", "OPERATION_BLOCKED", "PATH_NOT_FOUND",
    "PERMISSION_DENIED", "PROTECTED_INPUT", "TERMINAL_REQUIRED", "TOOL_NOT_AUTHORIZED",
    "TRANSPORT_INTERRUPTED", "UNKNOWN_HOST", "UNKNOWN_PROPOSAL"})
_TOKENS = re.compile(r"[a-z0-9]+")


class ToolError(Blocked):
    def __init__(self, code, message, *, retryable=False, suggested_tools=(), **details):
        super().__init__(message)
        self.details = {"code": code, "message": message, "retryable": retryable,
                        "suggested_tools": list(suggested_tools), **details}


def closest(value, choices, *, loose=True):
    """The one choice a model most likely meant; only ever a member of `choices`.

    `loose` suits closed vocabularies (schema enums, tool and action names).
    Identifiers of real targets (hosts, projects, proposals) use loose=False:
    only a case-insensitive match or a near-identical spelling, so a guess never
    points at a different real host or project.
    """
    if not isinstance(value, str) or not value or len(value) > 200:
        return None
    choices = [c for c in choices if isinstance(c, str)]
    folded = value.casefold()
    exact = [c for c in choices if c.casefold() == folded]
    near = difflib.get_close_matches(folded, [c.casefold() for c in choices], n=1,
                                     cutoff=0.75 if loose else 0.9)
    candidates = [exact, [c for c in choices if c.casefold() in near]]
    if loose:
        # A whole allowed value inside a sentence ("scope brief ..."), or a shared
        # word ("host" -> "register_host", "page_start" -> "page").
        words = set(_TOKENS.findall(folded))
        candidates.append([c for c in choices if c.casefold() in words
                           or words & set(_TOKENS.findall(c.casefold()))])
    for found in candidates:
        if len(found) == 1:
            return found[0]
        if found:
            return None
    return None


def hint(value, allowed, *, loose=True):
    """Bounded allowed values and a did-you-mean drawn from them, never the raw value."""
    allowed = [a for a in allowed if isinstance(a, str)]
    match = closest(value, allowed, loose=loose)
    return {"allowed": allowed[:MAX_ALLOWED], **({"did_you_mean": match} if match else {})}


class ArgumentError(ToolError, ValueError):
    """A retryable INVALID_ARGUMENTS error naming the offending field (still a ValueError)."""

    def __init__(self, field, message, *, allowed=(), value=None, loose=True, suggested_tools=(), **details):
        extra = hint(value, allowed, loose=loose) if allowed else {}
        super().__init__("INVALID_ARGUMENTS", message, retryable=True, suggested_tools=suggested_tools,
                         field=field, **extra, **details)


def require_id(value, field, message, *, suggested_tools=()):
    """Return a valid identifier or name the field that needs one."""
    try:
        return ident(value)
    except ValueError:
        raise ArgumentError(field, message, suggested_tools=suggested_tools) from None


def public_error(exc):
    if isinstance(exc, ToolError):
        return exc.details
    if isinstance(exc, PermissionError):
        return ToolError("PERMISSION_DENIED", "Check the approved scope and file permissions.").details
    if isinstance(exc, (TimeoutError, ConnectionError)):
        return ToolError("TRANSPORT_INTERRUPTED", "Check the recorded outcome before retrying.",
                         suggested_tools=("inspect_status", "action_history")).details
    if isinstance(exc, OSError):
        return ToolError("IO_ERROR", "Check storage and process availability before retrying.").details
    if isinstance(exc, Blocked):
        return ToolError("OPERATION_BLOCKED", "Inspect the task scope and prior receipts before continuing.").details
    return ToolError("INVALID_ARGUMENTS", "Check required fields, types and bounds against the tool schema.",
                     retryable=True).details
