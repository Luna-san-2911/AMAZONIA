"""Verified, limited model-provider integration for AMAZONIA Home.

Hosted Ollama uses https://ollama.com/v1; local Ollama uses localhost:11434/v1.
Provider credentials never appear in stored model configuration or in logs.
"""
from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
import json

from .storage import Blocked

KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY",
        "ollama-cloud": "OLLAMA_API_KEY"}
LOCAL_URL = "http://localhost:11434"
CLOUD_URL = "https://ollama.com"
PROVIDERS = ("openai", "anthropic", "ollama-cloud", "ollama-local")
MODEL_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:/+-]{0,191}")

def parse_model(selected: str) -> tuple[str, str]:
    if not isinstance(selected, str) or ":" not in selected:
        raise Blocked("Use provider:model, for example ollama-cloud:gemma4:31b")
    provider, name = selected.split(":", 1)
    if provider not in PROVIDERS or not MODEL_ID.fullmatch(name) or "://" in name:
        raise Blocked("Invalid model or provider. Run amazonia setup")
    return provider, name

def read_credential(provider: str) -> str | None:
    key = KEYS.get(provider)
    if not key:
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

def save_credential(provider: str, value: str):
    key = KEYS.get(provider)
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

def make_model(selected: str):
    provider, name = parse_model(selected)
    if provider == "anthropic":
        key = read_credential(provider)
        if not key:
            raise Blocked("ANTHROPIC_API_KEY not configured; run amazonia setup")
        try:
            from langchain_anthropic import ChatAnthropic
        except ImportError as exc:
            raise Blocked("Install AMAZONIA agent extras: pip install -e '.[agents]'") from exc
        return ChatAnthropic(model=name, api_key=key)
    if provider == "ollama-cloud" and not read_credential(provider):
        raise Blocked("OLLAMA_API_KEY not configured; run amazonia setup")
    if provider == "openai" and not read_credential(provider):
        raise Blocked("OPENAI_API_KEY not configured; run amazonia setup")
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise Blocked("Install AMAZONIA agent extras: pip install -e '.[agents]'") from exc
    if provider == "openai":
        key = read_credential(provider)
        if not key:
            raise Blocked("OPENAI_API_KEY not configured; run amazonia setup")
        return ChatOpenAI(model=name, api_key=key)
    if provider == "ollama-cloud":
        api_key = read_credential(provider)
        if not api_key:
            raise Blocked("OLLAMA_API_KEY not configured; run amazonia setup")
        return ChatOpenAI(model=name, base_url=CLOUD_URL + "/v1", api_key=api_key)
    # OpenAI client requires a non-empty placeholder even for unauthenticated
    # local Ollama. It is not a real secret and is never sent to cloud.
    return ChatOpenAI(model=name, base_url=LOCAL_URL + "/v1", api_key="ollama-local")
