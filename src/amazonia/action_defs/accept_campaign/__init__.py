"""accept_campaign: Accept a finished campaign on a Remote after review."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_summary import campaign_control


CONTRACT = {
    "host": "id",
    "id": "campaign",
    "fingerprint": "exact",
    "evidence": "reviewer/user evidence and limitations",
}


def summary(p, record):
    rows = campaign_control(p, record)
    rows += [f"Scientific evidence: {p['evidence'][:300]}",
             f"Fingerprint: {p['fingerprint']}"]
    return rows


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("accept", id=p["id"], fingerprint=p["fingerprint"], evidence=p["evidence"])


ACTION = ActionDef(
    name="accept_campaign",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("host", "id", "fingerprint", "evidence")),
)
