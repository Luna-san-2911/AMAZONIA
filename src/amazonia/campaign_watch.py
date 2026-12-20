"""Opt-in Home polling of a single already approved campaign."""
import time

from .models import Campaign
from .ssh_sessions import SSHCheckFailed
from .storage import Blocked, ident


def supervise(home, campaign, polls):
    cid = ident(campaign)
    row = home.store.get("delegations", cid)
    if not row or row.get("status") not in {"dispatch_intent", "dispatched"}:
        raise Blocked("Campaign has no approved dispatch intent")
    contract = Campaign.load(row["contract"])
    if contract.id != cid or contract.fingerprint != row["fingerprint"] or not 1 <= polls <= 1440:
        raise Blocked("Check the campaign fingerprint and polling bound (1-1440)")
    host = home.host(contract.host)
    home.ssh_sessions.connect(host.ssh_alias)
    remote = home.remote_factory(host)
    for i in range(polls):
        try:
            remote.request("status")
        except SSHCheckFailed as exc:
            if exc.reason not in {"session_unavailable", "channel_unconfirmed"}:
                raise
            # Only retry the read. A lost response to an effect requires reconciliation.
            home.ssh_sessions.connect(host.ssh_alias)
            remote.request("status")
        result = remote.request("supervise_campaign", id=cid, fingerprint=contract.fingerprint)
        home.store.put("campaign_watch", cid, {"result": result, "observed_at": time.time(),
                                               "fingerprint": contract.fingerprint})
        if result.get("job_id") and row["status"] == "dispatch_intent":
            row = {**row, "status": "dispatched", "response": result}
            home.store.put("delegations", cid, row)
        if result.get("stop"):
            break
        if i + 1 < polls:
            time.sleep(60)
    return result
