"""register_input: Register a read-only research input file on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_outcome import scheduled


CONTRACT = {
    "host": "remote host ID",
    "key": "permanent source ID",
    "path": "existing read-only source file under authorized root",
    "expected_sha256": "optional known SHA256",
    "resources": "approved CPU Resources fields",
}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request(
        "register_input",
        key=p["key"],
        path=p["path"],
        resources=p["resources"],
        expected_sha256=p.get("expected_sha256"),
    )


ACTION = ActionDef(
    name="register_input",
    effect_class="project-setup",
    never_auto=("registers research input data on a Remote"),
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "key", "path", "resources"), optional=("expected_sha256",)),
    assess=scheduled("input"),
)
