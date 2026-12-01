"""Bounded provider connectivity probes used by guided setup.

Guided setup requests only a read-only probe; it never submits a prompt.
The inference helper remains available to approved internal callers, but
potentially billable inference requires separate explicit authorization.
No provider response body, token, or credential is printed or persisted.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request

from .providers import parse_model, read_credential, KEYS
from .storage import Blocked

MAX_RESPONSE = 128 * 1024
TIMEOUT = 20


def _request(url: str, headers: dict, *, payload: dict | None = None,
             timeout: int = TIMEOUT) -> dict:
    data = json.dumps(payload, separators=(",", ":")).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(
        url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(MAX_RESPONSE + 1)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise Blocked("Provider rejected authentication (HTTP " + str(exc.code) + ").") from None
        if exc.code == 429:
            raise Blocked("Provider rate limit reached (HTTP 429).") from None
        raise Blocked("Provider request failed (HTTP " + str(exc.code) +
                      "); check model compatibility and account access.") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise Blocked("Provider not reachable; check network access and endpoint availability.") from None
    if len(raw) > MAX_RESPONSE:
        raise Blocked("Provider response exceeded the safety limit.")
    try:
        obj = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError):
        raise Blocked("Provider returned an invalid JSON response.") from None
    if not isinstance(obj, dict):
        raise Blocked("Provider returned an unexpected response.")
    return obj


def verify_model(selected: str, *, inference: bool = False, timeout: int = TIMEOUT) -> str:
    """Run a bounded live request only when explicitly asked by the operator.

    Without inference, Ollama Cloud's public catalog proves reachability,
    NOT that the supplied API key is valid. All other provider model-listing
    endpoints require credentials; local Ollama has no authentication.
    """
    provider, model = parse_model(selected)
    key = read_credential(provider) if provider in KEYS else None
    if provider in KEYS and not key:
        raise Blocked(KEYS[provider] + " is unavailable; run 'amazonia setup' first.")
    if not 1 <= timeout <= 60:
        raise ValueError("Live request timeout must be 1-60 seconds")
    headers = {"Accept": "application/json"}
    if provider in ("openai", "ollama-cloud"):
        headers["Authorization"] = "Bearer " + key
    elif provider == "anthropic":
        headers["x-api-key"] = key
        headers["anthropic-version"] = "2023-06-01"

    if not inference:
        endpoints = {
            "openai": "https://api.openai.com/v1/models?limit=1",
            "anthropic": "https://api.anthropic.com/v1/models?limit=1",
            "ollama-cloud": "https://ollama.com/api/tags",
            "ollama-local": "http://127.0.0.1:11434/api/version",
        }
        result = _request(endpoints[provider], headers, timeout=timeout)
        if provider == "ollama-local":
            if not isinstance(result.get("version"), str):
                raise Blocked("Local Ollama returned no server version.")
            return "Local Ollama server reachable (no authentication required)."
        if provider == "ollama-cloud":
            if not isinstance(result.get("models"), list):
                raise Blocked("Ollama Cloud model catalog was not recognized.")
            return ("Ollama Cloud reachable; the catalog does not prove API-key "
                    "acceptance. Authentication requires a separately authorized inference request.")
        if not isinstance(result.get("data"), list):
            raise Blocked("Provider returned no recognized model list.")
        return "Provider authenticated (model-list endpoint)."

    headers["Content-Type"] = "application/json"
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        payload = {"model": model, "max_tokens": 1,
                   "messages": [{"role": "user", "content": "Reply OK."}]}
    elif provider in ("ollama-cloud", "ollama-local"):
        url = ("https://ollama.com" if provider == "ollama-cloud"
               else "http://127.0.0.1:11434") + "/api/chat"
        payload = {"model": model,
                   "messages": [{"role": "user", "content": "Reply OK."}],
                   "stream": False, "options": {"num_predict": 1}}
    else:
        url = "https://api.openai.com/v1/chat/completions"
        payload = {"model": model, "max_completion_tokens": 1,
                   "messages": [{"role": "user", "content": "Reply OK."}]}

    result = _request(url, headers, payload=payload, timeout=timeout)
    if provider == "anthropic":
        valid = result.get("type") == "message" and isinstance(result.get("content"), list)
    elif provider in ("ollama-cloud", "ollama-local"):
        valid = isinstance(result.get("message"), dict)
    else:
        valid = isinstance(result.get("choices"), list) and bool(result["choices"])
    if not valid:
        raise Blocked("Provider returned an unexpected inference response.")
    return "Authenticated inference succeeded (one bounded request)."
