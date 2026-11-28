"""Review summary never modifies scientific approval receipts."""
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.presentation import describe, exact_parameters
from amazonia.models import Campaign, Step, Resources
import pytest


def test_campaign_summary_keeps_fingerprint_and_science(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    c = Campaign(id="test", project="berry", host="hpc",
                 objective="Curate independently validated blueberry chromosomes",
                 workspace=str(tmp_path / "work"), controller=Resources("cpu", 1, 100, 10),
                 steps=[Step("align", ["echo", "hello"], Resources("cpu", 1, 100, 10),
                             outputs=["done.txt"])],
                 max_cpu_minutes=100, max_parallel=1)
    # The approval itself needs a registered host, but formatting should be
    # an independent deterministic operation.
    rec = {"id": "p-001", "action": "submit_campaign",
           "fingerprint": c.fingerprint, "parameters":
           {"contract": c.record(), "fingerprint": c.fingerprint}}
    shown = describe(rec)
    assert c.objective in shown
    assert "Approved total CPU minutes" in shown
    assert c.fingerprint in shown
    assert c.fingerprint in exact_parameters(rec)


def test_details_show_full_unchanged_parameters(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    rec = actions.propose("remember", {"project": "berry", "text": "experimental note"},
                          "testsession")
    output = describe(rec)
    assert rec["id"] in output
    assert "details " + rec["id"] in output
    assert "experimental note" in exact_parameters(rec)
    assert actions.get(rec["id"], "testsession")["fingerprint"] == rec["fingerprint"]



def test_human_acceptance_summary_is_grounded_in_remote_qc_not_agent_text(tmp_path):
    from amazonia.presentation import trusted_qc_review
    from amazonia.storage import Blocked
    from amazonia.remote import Host
    from amazonia.process import Result

    class FakeRemote:
        evidence = {}
        def __init__(self, host):
            self.host = host
        def request(self, operation, **arguments):
            assert operation == "qc_status"
            return self.evidence

    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=FakeRemote)
    host = Host("cluster", "alias", "/remote/amazonia", "a"*40)
    home.store.put("hosts", "cluster", {"host": {
        "id": host.id, "ssh_alias": host.ssh_alias, "root": host.root,
        "revision": host.revision}})
    approval = {"action": "accept_campaign", "parameters": {
        "host": "cluster", "id": "campaign", "fingerprint": "a"*64,
        "evidence": "The model says all metrics passed."}}
    with pytest.raises(Blocked, match="No independently"):
        trusted_qc_review(home, approval)
    FakeRemote.evidence = {"receipt": {"passed": True,
        "fingerprint": "b"*64, "metrics": {
            "bridges": {"passed": True, "value": 3,
                        "operator": "min", "threshold": 3}}}}
    FakeRemote.evidence["scheduler_status"] = {"state": "COMPLETED",
                                                "exit_code": "0:0"}
    with pytest.raises(Blocked, match="fingerprint"):
        trusted_qc_review(home, approval)
    FakeRemote.evidence["receipt"]["fingerprint"] = "a"*64
    shown = trusted_qc_review(home, approval)
    assert "measured 3" in shown
    assert "PASS" in shown
