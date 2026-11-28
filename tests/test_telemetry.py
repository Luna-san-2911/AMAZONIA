"""Tamper-evident telemetry and privacy tests."""
import pytest
from amazonia.storage import Blocked, Store
from amazonia.telemetry import append_event, verify_chain, export_events


def test_local_ledger_records_numeric_evidence(tmp_path):
    store = Store(tmp_path / "state")
    append_event(store, "campaign_state", "test-campaign",
                 status="running", metrics={"active_steps": 2})
    append_event(store, "campaign_state", "test-campaign",
                 status="technical_complete", metrics={"active_steps": 0})
    assert verify_chain(store)["events"] == 2
    output = tmp_path / "evidence.jsonl"
    assert export_events(store, output)["events"] == 2
    assert len(output.read_text().splitlines()) == 2
    assert "active_steps" in output.read_text()


def test_ledger_detects_mutation(tmp_path):
    store = Store(tmp_path / "state")
    append_event(store, "action_outcome", "proposal1", status="completed")
    rec = store.get("telemetry_events", "000000000001")
    rec["status"] = "altered"
    store.put("telemetry_events", "000000000001", rec)
    with pytest.raises(Blocked):
        verify_chain(store)


def test_ledger_rejects_secrets_and_non_numeric_fields(tmp_path):
    store = Store(tmp_path / "state")
    with pytest.raises(ValueError):
        append_event(store, "code_task", "run1", status="ok",
                     metrics={"private_prompt": "secret"})
    with pytest.raises(ValueError):
        append_event(store, "code_task", "run1", status="ok",
                     metrics={"cost": float("nan")})
    with pytest.raises(ValueError):
        append_event(store, "unknown", "run1", status="ok")
