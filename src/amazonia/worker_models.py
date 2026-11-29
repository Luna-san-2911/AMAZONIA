"""Bind approved worker models to Home's provider; keys never enter records."""
from __future__ import annotations

import os
from .providers import KEYS, parse_model, read_credential, CLOUD_URL, LOCAL_URL
from .storage import Blocked, write_json


def child_model(selection):
    provider, name = parse_model(selection)
    key_name = KEYS.get(provider)
    secret = read_credential(provider) if key_name else None
    if key_name and not secret:
        raise Blocked("Configure " + key_name + " with amazonia setup")
    return provider, name, ({key_name: secret} if key_name else {})


def pi_model(selection, agent_dir):
    provider, name, secrets = child_model(selection)
    if provider in ("ollama-cloud", "ollama-local"):
        base = CLOUD_URL if provider == "ollama-cloud" else LOCAL_URL
        write_json(agent_dir / "models.json", {"providers": {provider: {
            "baseUrl": base + "/v1", "api": "openai-completions",
            "apiKey": "$OLLAMA_API_KEY" if provider == "ollama-cloud" else "ollama",
            "models": [{"id": name}],
        }}})
    return ["--provider", provider, "--model", name], secrets


def shinka_model(selection):
    provider, name, secrets = child_model(selection)
    if provider == "ollama-cloud":
        return "local/" + name + "@" + CLOUD_URL + "/v1?api_key_env=OLLAMA_API_KEY", secrets
    if provider == "ollama-local":
        return "local/" + name + "@" + LOCAL_URL + "/v1", {}
    return name, secrets


def approved_default(state, selection=None):
    from .onboarding import load_home
    if selection:
        parse_model(selection)
        return selection
    value = load_home(state)
    if not value:
        raise Blocked("Select a model with amazonia setup")
    return value
