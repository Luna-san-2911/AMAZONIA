"""submit_scientific_qc: Submit a scientific QC plan to a Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_preflight import host_known


CONTRACT = {"host": "registered host", "id": "campaign", "plan": "validated scientific QC plan"}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("submit_qc", plan=p["plan"])


ACTION = ActionDef(
    name="submit_scientific_qc",
    effect_class="cluster",
    never_auto=None,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
)
