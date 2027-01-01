"""Bind approved worker models to Home's provider; keys never enter records."""
from __future__ import annotations

from .providers import (parse_model, read_credential, credential_name, credential_scope,
                        CLOUD_URL, LOCAL_URL)
from .storage import Blocked


def child_model(selection):
    provider, name = parse_model(selection)
    scope = credential_scope(selection)
    key_name = credential_name(scope)
    secret = read_credential(scope) if key_name else None
    if key_name and not secret:
        raise Blocked("Configure " + key_name + " with amazonia setup")
    return provider, name, ({key_name: secret} if key_name else {})


def approved_default(state, selection=None):
    from .onboarding import load_home
    if selection:
        parse_model(selection)
    value = load_home(state, selection)
    if not value:
        raise Blocked("Select a model with amazonia setup")
    return value
