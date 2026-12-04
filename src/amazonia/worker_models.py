"""Bind approved worker models to Home's provider; keys never enter records."""
from __future__ import annotations

from .providers import KEYS, parse_model, read_credential, CLOUD_URL, LOCAL_URL
from .storage import Blocked


def child_model(selection):
    provider, name = parse_model(selection)
    key_name = KEYS.get(provider)
    secret = read_credential(provider) if key_name else None
    if key_name and not secret:
        raise Blocked("Configure " + key_name + " with amazonia setup")
    return provider, name, ({key_name: secret} if key_name else {})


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
    value = load_home(state, selection)
    if not value:
        raise Blocked("Select a model with amazonia setup")
    return value
