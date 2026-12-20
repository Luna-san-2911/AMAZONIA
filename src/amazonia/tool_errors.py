"""Only curated messages and bounded diagnostics may cross the capability bridge."""
from .storage import Blocked


class ToolError(Blocked):
    def __init__(self, code, message, *, retryable=False, suggested_tools=(), **details):
        super().__init__(message)
        self.details = {"code": code, "message": message, "retryable": retryable,
                        "suggested_tools": list(suggested_tools), **details}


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
