"""Validate the installed Remote revision before any worker uses it."""
import re

from .storage import Blocked, Store


def config_for(store: Store) -> dict:
    config = store.get("host", "config")
    if not config:
        raise Blocked("Remote installation not configured")
    revision = config.get("revision", "")
    schema = store.get("host", "state_schema")
    if (not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not isinstance(schema, dict) or schema.get("version") != 1
            or schema.get("installed_revision") != revision):
        raise Blocked("Unverified remote Git revision/state schema; migration required")
    return config


def is_remote(store: Store) -> bool:
    """A cluster Remote installation: its store holds host/config. Home stores never do."""
    return store.get("host", "config") is not None
