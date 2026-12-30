"""register_host: Register a Remote host with its roots, resources and policy."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, field_names, ANY_TURN
from ...effects import require


def contract() -> dict:
    """Field names come from the dataclasses, so they cannot drift from what the handler builds."""
    from ...models import Resources
    from ...remote import Host

    return {
        "host": field_names(Host),
        "resources": field_names(Resources),
        "roots": ["absolute remote paths"],
        "policy": {
            "partitions": {
                "partition-name": {
                    "cpus": "int",
                    "memory_mb": "int",
                    "minutes": "int",
                    "gpus": "int",
                    "accounts": ["confirmed account, or empty string"],
                    "qos": ["confirmed qos, or empty string"],
                }
            }
        },
    }


def summary(p, record):
    rows = []
    host = p["host"]
    rows += [f"SSH alias: {host['ssh_alias']}", f"Host ID: {host['id']}",
             f"Pinned revision: {host['revision']}",
             f"Authorized roots: {', '.join(p['roots'])}"]
    return rows


def preflight(home, store, p):
    from ...models import Resources
    from ...remote import Host

    require(lambda: (Host(**p["host"]), Resources(**p["resources"])))


def dispatch(home, store, action, p):
    from ...remote import Host
    from ...models import Resources

    return home.register_host(
        Host(**p["host"]), roots=p["roots"], resources=Resources(**p["resources"]), policy=p["policy"]
    )


def prepare(home, store, parameters, session):
    from ...models import Resources
    from ...remote_transport import Host

    Host(**parameters["host"])
    Resources(**parameters["resources"])
    return parameters


ACTION = ActionDef(
    name="register_host",
    effect_class="project-setup",
    never_auto=("adds a Remote that later actions can reach; nothing checks the request before it runs"),
    requested_by=ANY_TURN,
    contract=contract,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "resources", "roots", "policy")),
    prepare=prepare,
)
