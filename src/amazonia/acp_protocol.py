"""ACP wire vocabulary: protocol constants, the JSON-RPC error, and pure helpers that shape
tool calls and prompt text for a client. No I/O and no AMAZONIA state."""
from __future__ import annotations

PROTOCOL_VERSION = 1
MAX_APPROVALS_PER_PROMPT = 10
APPROVAL_WAIT_DEFAULT, APPROVAL_WAIT_MAX, APPROVAL_POLL = 1800.0, 86400.0, 2.0
INVALID_PARAMS, METHOD_NOT_FOUND, INTERNAL, PARSE_ERROR, BUSY = -32602, -32601, -32603, -32700, -32000
# Home capability names that only read; every other call is `other` (no edit/fetch kinds exist in Home).
READ_TOOLS = frozenset({"inspect_status", "action_history", "action_schema", "read_context",
                        "software_context", "skill_library"})



class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code, self.message = code, message


def tool_kind(name):
    return "read" if name in READ_TOOLS else "other"


def tool_title(name, arguments, limit=90):
    """The tool name and a short summary of simple arguments, for a client's list."""
    parts = []
    for key, value in (arguments or {}).items():
        if isinstance(value, (str, int, float, bool)) and value != "":
            parts.append(f"{key}={str(value)[:30]}")
        if len(parts) == 2:
            break
    title = name + (" " + " ".join(parts) if parts else "")
    return title if len(title) <= limit else title[:limit - 1] + "…"


def prompt_text(blocks):
    """The user message from a prompt's text and resource_link blocks; other blocks are not offered."""
    if not isinstance(blocks, list):
        raise RpcError(INVALID_PARAMS, "prompt must be a list of content blocks")
    parts = []
    for block in blocks:
        if not isinstance(block, dict):
            continue
        if block.get("type") == "text" and isinstance(block.get("text"), str):
            parts.append(block["text"])
        elif block.get("type") == "resource_link" and isinstance(block.get("uri"), str):
            parts.append(f"Linked resource: {block.get('name') or block['uri']} ({block['uri']})")
    text = "\n\n".join(p for p in parts if p.strip()).strip()
    if not text:
        raise RpcError(INVALID_PARAMS, "The prompt has no text")
    return text


def text_content(text):
    return [{"type": "content", "content": {"type": "text", "text": text}}]
