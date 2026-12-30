"""register_input: Register a read-only research input file on a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params
from ...request_words import asks_to_register
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_outcome import scheduled


CONTRACT = {
    "host": "remote host ID",
    "key": "permanent source ID",
    "path": "existing read-only source file under authorized root",
    "expected_sha256": "optional known SHA256",
    "resources": "approved CPU Resources fields",
}


def summary(p, record):
    rows = []
    rows += [f"Host: {p['host']}",
             f"Immutable input ID: {p['key']}",
             f"Existing source path: {p['path']}",
             "Verification: SHA256 on scheduled compute node",
             f"Expected checksum: {p.get('expected_sha256') or 'compute and record'}"]
    r = p["resources"]
    rows.append(f"Hashing allocation: {r['cpus']} CPUs, "
                f"{r['memory_mb']} MB, {r['minutes']} minutes")
    return rows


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
    requested_by=asks_to_register,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "key", "path", "resources"), optional=("expected_sha256",)),
    assess=scheduled("input"),
)
