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



def test_diagnostic_failure_does_not_invalidate_completed_user_action(tmp_path, monkeypatch):
    from amazonia.home import Home
    from amazonia.actions import Actions
    import amazonia.telemetry as tele
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    proposal = actions.propose("remember", {"project": "coffee", "text": "Verified note"},
                               "scientist")
    monkeypatch.setattr(tele, "append_event",
                        lambda *a, **k: (_ for _ in ()).throw(Blocked("event ledger corrupt")))
    result = actions.execute(proposal["id"], "scientist", proposal["fingerprint"])
    assert result["line"]
    from amazonia.notes import read_all
    assert any(row["text"] == "Verified note" for row in read_all(home.vault, "coffee"))
    assert actions.get(proposal["id"], "scientist")["status"] == "completed"
    warning = home.store.items("telemetry_warnings")
    assert len(warning) == 1
    assert warning[0]["status"] == "audit_unavailable"
    assert "Verified note" not in str(warning[0])



def test_agent_activity_is_bounded_and_excludes_raw_prompts(tmp_path):
    from amazonia.telemetry import recent_activity
    store = Store(tmp_path / "state")
    append_event(store, "code_task", "worktree-001", status="failed",
                 metrics={"exit_code": 1, "elapsed_seconds": 2.5})
    append_event(store, "evolution", "evolution-001", status="candidates_unverified",
                 metrics={"evaluations_ceiling": 3})
    view = recent_activity(store, limit=1)
    assert view["ledger"]["verified"]
    assert view["ledger"]["total"] == 2
    assert len(view["events"]) == 1
    assert view["events"][0]["kind"] == "evolution"
    assert "No prompts" in view["privacy"]
    assert len(recent_activity(store, kind="code_task")["events"]) == 1
    with pytest.raises(ValueError):
        recent_activity(store, limit=1000)
    with pytest.raises(ValueError):
        recent_activity(store, kind="private_transcript")
