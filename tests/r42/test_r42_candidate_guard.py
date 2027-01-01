from types import SimpleNamespace

import pytest

from amazonia.candidate_guard import LiveCandidateContext, RECONCILE, commit_candidate
from amazonia.memory import Vault
from amazonia.notes import read_all
from amazonia.storage import Store
from amazonia.user_turn import AUTO_RUNS_PER_TURN, record_user_turn, taint_after_egress, auto_runs_left


@pytest.fixture(autouse=True)
def _verified_local_storage_backend(tmp_path):
    from amazonia.scoped_files import BackendUnavailable, ScopedDirectory

    try:
        scope = ScopedDirectory(tmp_path, ())
    except BackendUnavailable as exc:
        pytest.skip(str(exc))
    else:
        scope.close()


def _setup(tmp_path, raw="For figures, I prefer viridis palette for heatmaps by default."):
    store = Store(tmp_path / "state")
    home = SimpleNamespace(store=store, vault=Vault(tmp_path / "vault", store))
    session = "candidate-session"
    record_user_turn(store, session, raw)
    context = LiveCandidateContext(session, 1, raw, "repo-1")
    start = raw.index("For figures")
    candidate = {
        "project": "repo-1", "name": "heatmap-palette", "type": "preference",
        "description": "Viridis palette heatmaps", "text": "Use viridis palette for heatmaps.",
        "support": {"start": start, "end": len(raw)},
    }
    return home, context, candidate


def test_guard_commits_through_notes_and_returns_only_bounded_receipt(tmp_path):
    home, context, candidate = _setup(tmp_path)
    result = commit_candidate(home, context, candidate)
    assert result["accepted"] is True
    assert result["operation"] == "save"
    assert result["line"].startswith("Memory: saved heatmap-palette")
    assert read_all(home.vault, "repo-1")[0]["evidence"] == "turn:1"
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN - 1
    assert "For figures" not in repr(result)


@pytest.mark.parametrize("stale", [True, False])
def test_guard_refuses_stale_or_tainted_turn_without_consuming_budget(tmp_path, stale):
    home, context, candidate = _setup(tmp_path)
    if stale:
        record_user_turn(home.store, context.session, "A replacement turn.")
    else:
        taint_after_egress(home.store, context.session, "search_literature")
    result = commit_candidate(home, context, candidate)
    assert result["accepted"] is False
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN
    assert read_all(home.vault, "repo-1") == []


def test_guard_reserves_budget_and_returns_fixed_reconciliation_on_writer_error(tmp_path, monkeypatch):
    home, context, candidate = _setup(tmp_path)

    def ambiguous(*args, **kwargs):
        raise OSError("private-path and raw-input must not escape")

    monkeypatch.setattr("amazonia.candidate_guard.notes.apply", ambiguous)
    result = commit_candidate(home, context, candidate)
    assert result == RECONCILE
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN - 1
    assert context.raw_input not in repr(result)
    assert "private-path" not in repr(result)


def test_read_only_note_check_refusal_happens_before_budget_reservation(tmp_path, monkeypatch):
    home, context, candidate = _setup(tmp_path)
    monkeypatch.setattr("amazonia.candidate_guard.notes.check", lambda *args: (_ for _ in ()).throw(
        RuntimeError("read-only refusal")))
    result = commit_candidate(home, context, candidate)
    assert result == {"accepted": False, "reason": "candidate_refused"}
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN


def test_shared_memory_candidate_is_scoped_to_the_current_live_turn(tmp_path):
    home, context, candidate = _setup(tmp_path)
    candidate["project"] = ""
    result = commit_candidate(home, context, candidate)
    assert result["accepted"] is True
    assert read_all(home.vault, "")
    assert read_all(home.vault, "repo-1") == []
