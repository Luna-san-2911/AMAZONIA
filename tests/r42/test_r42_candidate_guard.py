from types import SimpleNamespace
import threading

import pytest

from amazonia.candidate_guard import (LiveCandidateContext, RECONCILE, begin_live_context,
                                      clear_live_context, commit_candidate)
from amazonia.memory import Vault
from amazonia.notes import read_all
from amazonia.storage import Store
from amazonia.tool_errors import ToolError
from amazonia.user_turn import (AUTO_RUNS_PER_TURN, OUTSIDE_RESULTS, auto_runs_left,
                                mark_outside_result, record_user_turn, taint_after_egress,
                                take_auto_run)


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


def test_live_authority_is_process_only_and_replacement_clears_the_previous_owner(tmp_path):
    home, context, _candidate = _setup(tmp_path)
    agent = SimpleNamespace(session="egin-candidate", cancelled=lambda: False)
    first = begin_live_context(home, agent, context.session, context.ordinal,
                               context.raw_input, context.active_project)
    assert first.held()
    second = begin_live_context(home, agent, context.session, context.ordinal,
                                context.raw_input, context.active_project)
    assert not first.held() and second.held()
    clear_live_context(agent, first)
    assert agent._live_candidate_context is second and second.held()
    clear_live_context(agent, second)
    assert agent._live_candidate_context is None and not second.held()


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


def test_outside_result_marker_blocks_only_its_session_and_current_turn(tmp_path):
    home, context, candidate = _setup(tmp_path)
    mark_outside_result(home.store, context.session, "review_result")
    assert commit_candidate(home, context, candidate)["accepted"] is False
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN

    other = LiveCandidateContext("other-session", 1, context.raw_input, context.active_project)
    record_user_turn(home.store, other.session, context.raw_input)
    assert commit_candidate(home, other, candidate)["accepted"] is True


def test_outside_result_marker_is_cleared_by_next_recorded_turn(tmp_path):
    home, context, candidate = _setup(tmp_path)
    mark_outside_result(home.store, context.session, "remote_reply")
    record_user_turn(home.store, context.session, "For figures, I prefer viridis palette for heatmaps by default.")
    fresh = LiveCandidateContext(context.session, 2, context.raw_input, context.active_project)
    assert commit_candidate(home, fresh, candidate)["accepted"] is True


def test_damaged_outside_result_marker_refuses_closed(tmp_path):
    home, context, candidate = _setup(tmp_path)
    home.store.put(OUTSIDE_RESULTS, context.session, {"turn": "1", "source": "review_result"})
    assert commit_candidate(home, context, candidate)["accepted"] is False
    assert auto_runs_left(home.store, context.session) == AUTO_RUNS_PER_TURN


def test_outside_marker_rejects_unregistered_or_content_like_source(tmp_path):
    home, context, _candidate = _setup(tmp_path)
    with pytest.raises(ToolError):
        mark_outside_result(home.store, context.session, "A result excerpt")
    assert home.store.get(OUTSIDE_RESULTS, context.session) is None


def test_candidate_commit_serializes_turn_reset_and_outside_mark_after_final_gate(tmp_path, monkeypatch):
    home, context, candidate = _setup(tmp_path)
    entered_writer = threading.Event()
    release_writer = threading.Event()
    reset_entering = threading.Event()
    marker_entering = threading.Event()
    reset_done = threading.Event()
    marker_done = threading.Event()
    original_transaction = home.store.transaction

    def transaction(name="registry", *, wait=0):
        if name == "approvals":
            if threading.current_thread().name == "reset":
                reset_entering.set()
            elif threading.current_thread().name == "outside-marker":
                marker_entering.set()
        return original_transaction(name, wait=wait)

    monkeypatch.setattr(home.store, "transaction", transaction)

    def writer(*args, **kwargs):
        entered_writer.set()
        assert release_writer.wait(5)
        return {"operation": "save", "project": "repo-1", "name": "heatmap-palette",
                "revision": "rev-1", "line": "Memory: saved heatmap-palette (rev-1)."}

    monkeypatch.setattr("amazonia.candidate_guard.notes.apply", writer)
    committed = []
    commit_thread = threading.Thread(target=lambda: committed.append(
        commit_candidate(home, context, candidate)), name="commit")
    commit_thread.start()
    assert entered_writer.wait(5)

    reset_thread = threading.Thread(target=lambda: (
        record_user_turn(home.store, context.session, "Replacement turn."), reset_done.set()), name="reset")
    marker_thread = threading.Thread(target=lambda: (
        mark_outside_result(home.store, context.session, "outside_read"), marker_done.set()),
        name="outside-marker")
    reset_thread.start()
    marker_thread.start()
    assert reset_entering.wait(5)
    assert marker_entering.wait(5)
    assert not reset_done.is_set()
    assert not marker_done.is_set()
    release_writer.set()
    for thread in (commit_thread, reset_thread, marker_thread):
        thread.join(5)
        assert not thread.is_alive()
    assert committed[0]["accepted"] is True
    assert reset_done.is_set() and marker_done.is_set()
    assert home.store.get(OUTSIDE_RESULTS, context.session)["turn"] in {1, 2}
    assert auto_runs_left(home.store, context.session) in {
        AUTO_RUNS_PER_TURN, AUTO_RUNS_PER_TURN - 1}


def test_candidate_cap_refusal_does_not_write_a_note(tmp_path):
    home, context, candidate = _setup(tmp_path)
    for _ in range(AUTO_RUNS_PER_TURN):
        with home.store.transaction("approvals"):
            assert take_auto_run(home.store, context.session, "other_action")
    assert commit_candidate(home, context, candidate)["accepted"] is False
    assert read_all(home.vault, "repo-1") == []
