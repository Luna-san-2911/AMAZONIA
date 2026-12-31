"""Curated messages and sanitized refusal reasons may cross the capability bridge."""
import difflib
import getpass
import re
import socket
from pathlib import Path

from .storage import Blocked, ident


# Privacy-safe refusal reasons: redact paths, the home directory, user and
# host names, addresses, URLs and secret-shaped values, and bound the length.
# Precompiled regex patterns
_CONTROL_CHARS = re.compile(r'[\x00-\x1f\x7f]')
_WHITESPACE = re.compile(r'\s+')

_URL = re.compile(r'\b(?:https?|ssh|git|ftp)://[^\s\'\"]+')
_EMAIL = re.compile(r'[\w.+\-]+@[\w\-]+(?:\.[\w\-]+)+')
_KEYVALUE_SECRET = re.compile(r'(?i)\b(\w*(?:token|secret|password|passwd|api_key|apikey|authorization)\w*\s*[=:]\s*)(?:bearer\s+)?[^\s\'\";,]+')
_BEARER = re.compile(r'(?i)\b(bearer\s+)[^\s\'\";,]+')
_TOKEN_PREFIXES = re.compile(r'\b(?:sk-|ghp_|gho_|github_pat_|xoxb-|xoxp-)[^\s\'\"]+')
_AWS_AKIA = re.compile(r'\bAKIA[A-Z0-9]{16}\b')
_SECRET_RUN = re.compile(r'[A-Za-z0-9+/=_-]{24,}')
_WIN_DRIVE = re.compile(r'\b[A-Za-z]:[\\/][^\s\'\"()\[\],;]*')
_UNC = re.compile(r'\\\\[^\s\'\"()\[\],;]+')
_POSIX_PATH = re.compile(r'(^|[\s\'\"(])/[^\s\'\"()\[\],;]+')
_HOME_RELATIVE = re.compile(r'~/[^\s\'\"()\[\],;]*')
_IPV4 = re.compile(r'\b(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}\b')
_HOSTPORT = re.compile(r'\b[\w-]+(?:\.[\w-]+)+:\d{2,5}\b')
_HEX = re.compile(r'(?<![\w-])[0-9a-fA-F]{32,}(?![\w-])')
_IPV6 = re.compile(r'(?<![\w:])[0-9A-Fa-f]{0,4}(?::[0-9A-Fa-f]{0,4}){2,7}(?![\w:])')
_CREDENTIALS = re.compile(
    r"(?i)(?:-----begin [a-z ]*private key-----"
    r"|hf_[a-z0-9_-]+|nvapi-[a-z0-9_-]+|AIza[a-z0-9_-]+"
    r"|glpat-[a-z0-9_-]+|gh[pousr]_[a-z0-9]{20,}"
    r"|github_pat_[a-z0-9_]+|xox[baprs]-[a-z0-9-]+"
    r"|sk-[a-z0-9_-]+|AKIA[A-Z0-9]{16}"
    r"|bearer\s+[a-z0-9._~-]+"
    r"|\b[a-z0-9_]*(?:token|secret|password|passwd|api_key|apikey|authorization)"
    r"[a-z0-9_]*\s*[=:]\s*[^\s\"';,]+)"
)


def looks_credential(text: object) -> bool:
    """Detect synthetic credentials without privacy-redacting ordinary research references."""
    if not isinstance(text, str):
        return True
    if _CREDENTIALS.search(text) or _HEX.search(text):
        return True
    if "/" not in text and "\\" not in text and ":" not in text:
        for match in _SECRET_RUN.finditer(text):
            value = match.group(0)
            mixed = (any(char.isupper() for char in value) and any(char.islower() for char in value)
                     and any(char.isdigit() for char in value))
            if mixed:
                return True
    return False


def _secret_run_repl(match):
    s = match.group(0)
    if any(c.isupper() for c in s) and any(c.islower() for c in s) and any(c.isdigit() for c in s):
        return '<secret>'
    return s


def safe_reason(text, limit=300):
    """Return a privacy-safe, length-bounded copy of an error message.

    Applies a series of transformations to redact sensitive information:
    1. Normalize whitespace and replace control characters.
    2. Replace home directory paths with <home>.
    3. Replace URLs with <url>.
    4. Replace email-like tokens with <address>.
    5. Replace secret-shaped values with <secret>.
    6. Replace absolute paths with <path>.
    7. Replace IPv4 addresses with <ip>.
    8. Replace current username and hostname with <user> and <host>.
    9. Strip, truncate to limit with ellipsis, or return None if empty.

    Args:
        text: The error message to sanitize.
        limit: Maximum length of the returned string (default 300).

    Returns:
        A sanitized string or None if the result is empty.
    """
    if not isinstance(text, str):
        return None

    # Step 1: Replace control characters with space and collapse whitespace
    text = _WHITESPACE.sub(' ', _CONTROL_CHARS.sub(' ', text))

    # Step 2: Replace home directory (and forward-slash variant) with <home>
    home_str = str(Path.home())
    home_str_forward = home_str.replace('\\', '/')
    home_variants = {home_str, home_str_forward}
    for variant in sorted(home_variants, key=len, reverse=True):
        if variant:  # avoid empty string
            text = re.sub(re.escape(variant), '<home>', text, flags=re.IGNORECASE)

    # Step 3: Replace URLs with <url>
    text = _URL.sub('<url>', text)

    # Step 4: Replace email-like tokens with <address>
    text = _EMAIL.sub('<address>', text)
    text = _HOSTPORT.sub('<host>', text)

    # Step 5: Replace secret-shaped values with <secret>
    text = _KEYVALUE_SECRET.sub(r'\1<secret>', text)
    text = _BEARER.sub(r'\1<secret>', text)
    text = _TOKEN_PREFIXES.sub('<secret>', text)
    text = _AWS_AKIA.sub('<secret>', text)
    text = _SECRET_RUN.sub(_secret_run_repl, text)
    text = _HEX.sub('<hex>', text)

    # Step 6: Replace absolute paths with <path>
    text = _WIN_DRIVE.sub('<path>', text)
    text = _UNC.sub('<path>', text)
    text = _POSIX_PATH.sub(r'\1<path>', text)
    text = _HOME_RELATIVE.sub('<path>', text)

    # Step 7: Replace IPv4 addresses with <ip>
    text = _IPV4.sub('<ip>', text)

    # Step 7b: Replace IPv6 addresses with <ip>
    def _ipv6_repl(match):
        s = match.group(0)
        if '::' in s or s.count(':') >= 5:
            return '<ip>'
        return s
    text = _IPV6.sub(_ipv6_repl, text)

    # Step 8: Replace username and hostname (if applicable)
    try:
        user = getpass.getuser()
        if len(user) >= 3:
            pattern = r'(?<!\w)' + re.escape(user) + r'(?!\w)'
            text = re.sub(pattern, '<user>', text, flags=re.IGNORECASE)
    except Exception:
        pass
    try:
        host = socket.gethostname()
        if len(host) >= 3:
            pattern = r'(?<!\w)' + re.escape(host) + r'(?!\w)'
            text = re.sub(pattern, '<host>', text, flags=re.IGNORECASE)
    except Exception:
        pass

    # Step 9: Strip, truncate, and check for empty
    text = text.strip()
    if not text:
        return None
    if len(text) > limit:
        text = text[:limit-1] + '…'
    return text


def _reason(exc):
    text = str(exc)
    m = re.match(r'([\w.+-]+ failed \(-?\d+\)): ', text)
    if m:
        return m.group(1) + '; its error output is not shown.'
    safe = safe_reason(text)
    if safe is None:
        return None
    words = re.findall(r'[A-Za-z]{2,}', re.sub(r'<\w+>', ' ', safe))
    return safe if len(words) >= 2 else None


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
        reason = _reason(exc)
        msg = reason if reason is not None else "Inspect the task scope and prior receipts before continuing."
        return ToolError("OPERATION_BLOCKED", msg).details
    if type(exc) is ValueError:
        reason = _reason(exc)
        if reason is None or reason.startswith('invalid literal') or reason.startswith('could not convert'):
            msg = "Check required fields, types and bounds against the tool schema."
        else:
            msg = reason
        return ToolError("INVALID_ARGUMENTS", msg, retryable=True).details
    return ToolError("INVALID_ARGUMENTS", "Check required fields, types and bounds against the tool schema.",
                     retryable=True).details
