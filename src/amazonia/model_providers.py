"""Ollama Cloud and Local model support without mutating AMAZONIA's Home Python.

Cloud: https://ollama.com/v1 (API key required).
Local: http://127.0.0.1:11434/v1 (no API key).
Only fixed official/local endpoints are allowed; model names are untrusted data.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import urllib.error
import urllib.request
from pathlib import Path

from .storage import Blocked, atomic_bytes

PROVIDERS = ("openai", "anthropic", "ollama-cloud", "ollama-local")
KEYS = {
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "ollama-cloud": "OLLAMA_API_KEY",
}
_CLOUD_TAGS = "https://ollama.com/api/tags"
_LOCAL_TAGS = "http://127.0.0.1:11434/api/tags"
_MODEL = re.compile(r"(openai|anthropic|ollama-cloud|ollama-local):([A-Za-z0-9][A-Za-z0-9_.:/-]{0,199})")


def parse_model(selection: str) -> tuple[str, str]:
    if not isinstance(selection, str):
        raise ValueError("Model must be provider:model")
    match = _MODEL.fullmatch(selection)
    if not match:
        raise ValueError("Use openai:model, anthropic:model, ollama-cloud:model or ollama-local:model")
    return match.group(1), match.group(2)


def is_windows() -> bool:
    return os.name == "nt"


def secret_path(state: Path, provider: str) -> Path:
    if provider not in KEYS:
        raise ValueError("This provider does not require an API key")
    return Path(state).expanduser() / (KEYS[provider] + ".secret")


def read_key(state: Path, provider: str) -> str:
    """Environment > Windows Credential Manager / Unix user-only file."""
    name = KEYS.get(provider)
    if not name:
        return ""
    existing = os.environ.get(name, "").strip()
    if existing:
        return existing
    if is_windows():
        try:
            keyring = importlib.import_module("keyring")
            return (keyring.get_password("AMAZONIA Home", name) or "").strip()
        except (ImportError, RuntimeError, OSError, ValueError) as exc:
            raise Blocked("Cannot read Windows Credential Manager. "
                          f"Install keyring or set {name} in the current PowerShell session.") from exc
    secret = secret_path(state, provider)
    if not secret.is_file():
        return ""
    if secret.is_symlink() or secret.stat().st_mode & 0o077:
        raise Blocked("Credential file permissions are unsafe; use a regular 0600 file")
    return secret.read_text(encoding="utf-8").strip()


def save_key(state: Path, provider: str, key: str) -> None:
    if provider not in KEYS or not isinstance(key, str) or not key.strip():
        raise ValueError("Expected a nonempty API key for a hosted provider")
    name = KEYS[provider]
    if is_windows():
        try:
            keyring = importlib.import_module("keyring")
            keyring.set_password("AMAZONIA Home", name, key.strip())
        except (ImportError, RuntimeError, OSError, ValueError) as exc:
            raise Blocked("Could not save the API key in Windows Credential Manager. "
                          f"Install keyring or set {name} in the current PowerShell session.") from exc
    else:
        target = secret_path(state, provider)
        if target.is_symlink():
            raise Blocked("Refusing to overwrite a credential symlink")
        atomic_bytes(target, key.strip().encode("utf-8"))


def available_models(provider: str, *, key: str = "", timeout: int = 5) -> list[str]:
    """Read Ollama's catalog; no generation requests or API charges."""
    if provider not in ("ollama-cloud", "ollama-local"):
        raise ValueError("Online model discovery is supported for Ollama Cloud and Local")
    if provider == "ollama-cloud" and not key:
        raise Blocked("Set OLLAMA_API_KEY before browsing Ollama Cloud models")
    url = _CLOUD_TAGS if provider == "ollama-cloud" else _LOCAL_TAGS
    headers = {"Accept": "application/json"}
    if provider == "ollama-cloud":
        headers["Authorization"] = "Bearer " + key
    try:
        request = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            raise Blocked("Ollama model catalog exceeded the maximum response size")
        catalog = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise Blocked(f"Ollama model catalog HTTP {exc.code}; verify connectivity and credentials") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeError) as exc:
        raise Blocked("Could not reach the Ollama model catalog. "
                      "Verify that Ollama is running (local), or check Cloud connectivity.") from None
    models = catalog.get("models", []) if isinstance(catalog, dict) else []
    names = sorted({item["name"] for item in models
                    if isinstance(item, dict) and isinstance(item.get("name"), str)
                    and _MODEL.fullmatch(provider + ":" + item["name"])})
    return names[:1000]


def resolve_model(selection: str, state: Path):
    """LangChain-compatible chat model; the existing providers remain unchanged."""
    provider, name = parse_model(selection)
    if provider in ("openai", "anthropic"):
        return selection
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise Blocked("Install AMAZONIA agent dependencies: python -m pip install -e '.[agents]'") from exc
    if provider == "ollama-cloud":
        key = read_key(state, provider)
        if not key:
            raise Blocked("Ollama Cloud API key missing. Run 'amazonia setup' or set OLLAMA_API_KEY")
        return ChatOpenAI(model=name, base_url="https://ollama.com/v1",
                          api_key=key, use_responses_api=False, stream_usage=False)
    return ChatOpenAI(model=name, base_url="http://127.0.0.1:11434/v1",
                      api_key="ollama", use_responses_api=False, stream_usage=False)
