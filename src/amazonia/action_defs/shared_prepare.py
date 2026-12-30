"""Prepare steps that several actions share; an action with its own step defines it in its folder.

A prepare step is `(home, store, parameters, session) -> parameters`. It runs at propose,
after the parameter names are checked and before the proposal is fingerprinted, so the owner
approves exactly what it returns.
"""

from __future__ import annotations

from ..storage import PreconditionFailed, ident


def selected_model(home, store, parameters):
    """The model of a request: the one it names, else the chat's, else the configured default."""
    from ..onboarding import load_home

    return parameters.get("model") or getattr(home, "active_model", None) or load_home(store.root)


def with_selected_model(home, store, parameters):
    """The parameters with the model that will run them frozen in, when one is selected."""
    selected = selected_model(home, store, parameters)
    if not selected:
        return parameters
    from ..providers import parse_model

    parse_model(selected)
    return {**parameters, "model": selected}


def remote_project(home, store, parameters, session):
    """A project action on a registered Remote host."""
    home.host(ident(parameters["host"]))
    ident(parameters["project"])
    return parameters


def policy_registered(message):
    """A prepare step that requires the evolution policy to exist; `message` is the refusal."""

    def prepare(home, store, parameters, session):
        if not store.get("evolution_policies", ident(parameters["policy_id"])):
            raise PreconditionFailed(message)
        return with_selected_model(home, store, parameters)

    return prepare
