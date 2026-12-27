"""The suspended-turn check shared by the turn queue and its clear command."""
from __future__ import annotations

from .storage import Blocked, digest


def checkpoint(store, session):
    """Digest of a safely suspended Home turn: running, nothing in flight."""
    binding = store.get("interactive_sessions", session, {})
    state = store.get("egin_sessions", binding.get("egin_id", session), {})
    if (binding.get("session") != session or state.get("status") != "running"
            or state.get("inflight")):
        raise Blocked("A safely suspended Home turn is required")
    return digest([binding["egin_id"], binding["model"], state])
