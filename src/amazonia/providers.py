"""Verified, limited model-provider integration for AMAZONIA Home.

Hosted Ollama uses https://ollama.com/v1; local Ollama uses localhost:11434/v1.
Provider credentials never appear in stored model configuration or in logs.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import re
from dataclasses import dataclass
from urllib.parse import urlsplit, urlunsplit
import urllib.error
import urllib.request
import json

from .storage import Blocked

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
        "ollama-cloud": "OLLAMA_API_KEY"}
LOCAL_URL = "http://localhost:11434"
CLOUD_URL = "https://ollama.com"
# The owner's NaviGator gateway: the chat banner and the route context derive from this base.
NAVIGATOR_URL = "https://api.navigator.ai.ufl.edu/v1"
PROVIDERS = ("openai", "anthropic", "ollama-cloud", "ollama-local", "byok")
BYOK_PROTOCOLS = ("chat-completions", "anthropic-messages")
MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,191}")

@dataclass(frozen=True)
class BYOK:
    protocol: str
    base_url: str
    model: str


def normalize_endpoint(value: str) -> str:
    """Only credential-free HTTPS bases, or HTTP on explicit loopback."""
    if (not isinstance(value, str) or not value or len(value) > 512
            or any(not 33 <= ord(c) <= 126 for c in value)
            or any(c in value for c in "\\|?#%@")):
        raise Blocked("Use a base URL without credentials, query or fragment")
    try:
        url = urlsplit(value)
        host = url.hostname
        port = url.port
    except ValueError:
        raise Blocked("Invalid BYOK base URL") from None
    if not host or url.username is not None or url.password is not None:
        raise Blocked("Invalid BYOK base URL")
    try:
        loopback = ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = host == "localhost"
        if not re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?", host):
            raise Blocked("Invalid BYOK endpoint host") from None
    if url.scheme != "https" and not (url.scheme == "http" and loopback):
        raise Blocked("BYOK requires HTTPS except for local loopback")
    if (not re.fullmatch(r"[A-Za-z0-9._~/\-]*", url.path)
            or any(part in {".", ".."} for part in url.path.split("/"))
            or port == 0):
        raise Blocked("Invalid BYOK endpoint path or port")
    netloc = "[" + host + "]" if ":" in host else host
    if port is not None and port != (443 if url.scheme == "https" else 80):
        netloc += ":" + str(port)
    return urlunsplit((url.scheme, netloc, url.path.rstrip("/"), "", ""))


def valid_byok_model(model: str) -> bool:
    """Accept opaque provider IDs, including ~aliases, @presets and :suffixes."""
    return (isinstance(model, str) and 0 < len(model) <= 192
            and all(c.isprintable() and not c.isspace() for c in model)
            and "|" not in model and "://" not in model)


def gateway_base(value: str, protocol: str) -> str:
    """A bare host means the conventional API root, not a vendor-specific rule."""
    url = normalize_endpoint(value)
    if protocol == "chat-completions" and not urlsplit(url).path:
        return url + "/v1"
    return url


def byok_selection(protocol: str, base_url: str, model: str) -> str:
    if protocol not in BYOK_PROTOCOLS:
        raise Blocked("Select a supported BYOK API interface")
    if not valid_byok_model(model):
        raise Blocked("Enter the gateway's exact model or routing alias")
    url = normalize_endpoint(base_url)
    if (url.endswith(("/chat/completions", "/responses", "/messages"))
            or (protocol == "anthropic-messages" and url.endswith("/v1"))):
        raise Blocked("Enter the API base URL, not a request endpoint; Anthropic Messages appends /v1/messages")
    return "byok:" + protocol + ":" + url + "|" + model


def byok_route(selected: str) -> BYOK:
    """The full selection pins endpoint and protocol in existing approvals."""
    try:
        _, protocol, rest = selected.split(":", 2)
        url, model = rest.split("|", 1)
    except (AttributeError, ValueError):
        raise Blocked("Configure BYOK with amazonia setup model") from None
    if selected != byok_selection(protocol, url, model):
        raise Blocked("Use the canonical BYOK selection saved by setup")
    return BYOK(protocol, url, model)


def credential_scope(selected: str) -> str:
    provider, _ = parse_model(selected)
    return selected if provider == "byok" else provider


def credential_name(scope: str) -> str | None:
    if scope.startswith("byok:"):
        route = byok_route(scope)
        tag = hashlib.sha256((route.protocol + "|" + route.base_url).encode()).hexdigest()
        # Different endpoints and interfaces do not share credentials.
        return "AMAZONIA_BYOK_" + tag.upper() + "_API_KEY"
    return KEYS.get(scope)


def parse_model(selected: str) -> tuple[str, str]:
    if not isinstance(selected, str) or ":" not in selected:
        raise Blocked("Use provider:model, for example ollama-cloud:gemma4:31b")
    provider, name = selected.split(":", 1)
    if provider == "byok":
        return provider, byok_route(selected).model
    if provider not in PROVIDERS or not MODEL_ID.fullmatch(name) or "://" in name:
        raise Blocked("Invalid model or provider. Run amazonia setup")
    return provider, name

def read_credential(provider: str, *, step: bool = False) -> str | None:
    """The key for a scope. In a generated batch job only its key file counts (P5.1):
    the step path (`step=True`) raises with the fix, other callers see a missing key."""
    key = credential_name(provider)
    if not key:
        return None
    from .cluster_key import in_job, job_credential
    if in_job():
        navigator = key == credential_name(navigator_scope())
        if step:
            return job_credential(key, default=navigator)
        try:
            return job_credential(key, default=navigator)
        except Blocked:
            return None
    environment = os.environ.get(key)
    if environment:
        return environment
    try:
        import keyring
        return keyring.get_password("AMAZONIA", key) or None
    except Exception:
        # A missing/locked keyring never authorizes a plaintext fallback.
        return None

def navigator_scope() -> str:
    """The NaviGator BYOK scope; only its key lives in the default cluster key file."""
    return byok_selection("chat-completions", NAVIGATOR_URL, "navigator")


def credential_source(provider: str) -> str:
    """Where read_credential found the key, for setup messages."""
    key = credential_name(provider)
    from .cluster_key import in_job, key_file_path
    if key and in_job():
        return "key file " + str(key_file_path(key, default=key == credential_name(navigator_scope())))
    return "environment variable" if key and os.environ.get(key) else \
        "operating system credential vault"


def save_credential(provider: str, value: str):
    key = credential_name(provider)
    if not key:
        raise Blocked("This model provider does not use an API key")
    if not value or any(c in value for c in "\r\n\0"):
        raise Blocked("Invalid API key")
    try:
        import keyring
        keyring.set_password("AMAZONIA", key, value)
    except Exception as exc:
        raise Blocked("OS credential vault unavailable. Set " + key +
                      " in your environment instead; the key was not saved") from exc

def available_models(provider: str, *, timeout: int = 8) -> list[str]:
    """Query ONLY the two built-in Ollama endpoints; no arbitrary URLs or keys."""
    if provider not in ("ollama-local", "ollama-cloud"):
        raise Blocked("Automatic model discovery currently supports Ollama only")
    base = CLOUD_URL if provider == "ollama-cloud" else LOCAL_URL
    request = urllib.request.Request(base + "/api/tags",
                                     headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read(1_000_001)
    except (OSError, urllib.error.URLError, TimeoutError) as exc:
        raise Blocked("Could not reach Ollama model catalog; enter a model ID manually") from exc
    if len(data) > 1_000_000:
        raise Blocked("Model catalog response is too large")
    try:
        result = json.loads(data)
        models = result["models"]
        if not isinstance(models, list):
            raise TypeError()
        return sorted({entry["name"] for entry in models
                       if isinstance(entry, dict) and isinstance(entry.get("name"), str)
                       and MODEL_ID.fullmatch(entry["name"])})[:100]
    except (TypeError, KeyError, ValueError, AttributeError) as exc:
        raise Blocked("Unrecognized Ollama model catalog response") from exc
