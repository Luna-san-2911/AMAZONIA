"""A model endpoint that refuses a call, as one typed message for the user and the event stream.

Only an HTTP status and a bounded reason from a structured provider error are surfaced.
"""
from __future__ import annotations

import json
import re

from .step_log import scan_output
from .storage import Blocked

_FAILED = re.compile(r"^model call failed: ([45]\d{2})\b[^:]*:?\s*(.*)", re.S)
_TOKEN = re.compile(r"[A-Za-z0-9_\-.]{24,}")
_HEADER = re.compile(
    r"\b(?:authorization|bearer|cookie|headers?|[\w-]*api[-_ ]?key|[\w-]*token)\b"
    r"|\b(?:accept|host|origin|referer|[a-z][\w]*-[\w-]+)\s*:", re.I,
)
_SPACES = re.compile(r"\s+")
REASON_LIMIT = 120
BUDGET_WORDS = ("budget", "quota", "credit", "billing", "insufficient")


class ProviderRefused(Blocked):
    """The model endpoint answered a call with an HTTP error; no capability ran in that step."""

    def __init__(self, message, *, http_status, reason=""):
        super().__init__(message)
        self.http_status, self.reason = http_status, reason
        self.advice = _advice(http_status, reason)

    def as_dict(self):
        """The safe frontend and JSONL contract for a final provider response."""
        return {"http_status": self.http_status, "reason": self.reason,
                "message": str(self), "advice": self.advice}

    @property
    def retryable(self):
        """429 and 5xx may pass; any other 4xx is the same answer next time."""
        return self.http_status in (408, 429) or self.http_status >= 500


def _body_reason(body):
    """The provider's own words: `error.message`, else `error.type`/`code`, else an empty reason."""
    try:
        value = json.loads(body)
    except ValueError:
        return ""
    error = value.get("error") if isinstance(value, dict) else None
    if isinstance(error, str):
        return error
    if isinstance(error, dict):
        message, kind = error.get("message"), error.get("type") or error.get("code")
        if isinstance(message, str) and message:
            if isinstance(kind, str) and kind not in message:
                return f"{message} ({kind})"
            return message
        if isinstance(kind, str):
            return kind
    if isinstance(value, dict) and isinstance(value.get("message"), str):
        return value["message"]
    return ""


def scrub(text, secrets=()):
    """One short line without credential values, token-like words or control characters."""
    if _HEADER.search(text):
        return ""
    values = sorted({value for value in secrets if isinstance(value, str) and value},
                    key=len, reverse=True)
    if values:
        text = re.sub("|".join(map(re.escape, values)), "[redacted]", text)
    text = _TOKEN.sub("[redacted]", "".join(c if c.isprintable() else " " for c in text))
    text = _SPACES.sub(" ", text).strip()
    return text if len(text) <= REASON_LIMIT else text[:REASON_LIMIT - 1] + "…"


def _advice(status, reason):
    """What the operator can do, by status; never a command that changes a credential."""
    low = reason.lower()
    if status in (401, 403):
        return "The credential for this route was rejected: check the key configured for the model."
    if status == 429:
        return "The provider is rate limiting this key: wait, then continue."
    if status >= 500:
        return "The provider is failing on its side: try again later."
    if status in (402, 422) and any(word in low for word in BUDGET_WORDS):
        return "The provider budget or quota for this key is spent: ask its owner to raise it."
    if status == 404:
        return "The provider does not know this model or path: check the selected model."
    return "The provider rejected the request: check the selected model and its settings."


def refusal(response, *, secrets=(), abandon=False):
    """The ProviderRefused for a step's raw output, or None when it holds no model-call failure."""
    events, _ = scan_output(response)
    for event in reversed(events):
        message = event.get("message") if isinstance(event, dict) and event.get("type") == "error" else None
        found = _FAILED.search(message) if isinstance(message, str) else None
        if found:
            status = int(found.group(1))
            reason = scrub(_body_reason(found.group(2).strip()), secrets)
            next_step = " Once the provider accepts calls, send your request again."
            if not abandon:
                next_step = (" The checkpoint is preserved. Continue with `amazonia resume-turn` "
                             "or `/resume-turn` in chat once the provider accepts calls.")
            detail = f", {reason}" if reason else ""
            advice = _advice(status, reason)
            text = f"The model provider refused the call: HTTP {status}{detail}. {advice}{next_step}"
            refused = ProviderRefused(text, http_status=status, reason=reason)
            refused.advice = advice
            return refused
    return None
