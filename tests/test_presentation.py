"""Review summary never modifies scientific approval receipts."""
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.presentation import describe, exact_parameters
from amazonia.models import Campaign, Step, Resources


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
