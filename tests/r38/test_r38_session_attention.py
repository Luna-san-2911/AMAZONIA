"""`amazonia sessions` flags stranded and stuck chats with one exact next command,
counts them in a summary line and filters them with --stuck. Listing stays read-only.

The chats come from the migration check fixtures (tests/fixtures/r38_p35_generate.py).
"""
import json
import sys
from copy import deepcopy

import pytest

from amazonia import cli, turn_queue
from amazonia.session_archive import archive, restore
from amazonia.session_registry import ARCHIVE_MARKERS, open_interactive
from amazonia.session_attention import listing
from amazonia.storage import Blocked, digest, local_lock

from .test_r38_migration import LOADED, agent, keys  # noqa: F401  (keys: fixture)
from .test_r38_session_archive import (CERTAIN, EXPECTED, crash_on_put, make_current_uncertain,  # noqa: F401
                                       seeded, snapshot)

RUNNABLE = {name for name, status in EXPECTED.items() if status == "migratable"}
STATE = " --state <dir>"


def rows(store):
    return {row["id"]: row for row in listing(store)}


def test_every_chat_that_cannot_run_is_flagged_with_one_command(home, seeded):  # noqa: F811
    before = snapshot(home.store)
    found = rows(home.store)
    assert {name for name, row in found.items() if row["attention"]} == set(EXPECTED) - RUNNABLE
    for name, row in found.items():
        assert (row["next"] is None) == (name in RUNNABLE)
    for name in CERTAIN:
        assert found[name]["next"] == f"amazonia sessions --archive {name} --yes{STATE}"
    for name in ("r37-generic-uncertain", "pr33-generic-inflight"):  # never archive before reconciling
        assert found[name]["next"] == f"amazonia trace {name}{STATE}"
        assert "/work in the previous release, then amazonia sessions --archive" in found[name]["attention"][0]["why"]
    assert str(home.store.root) not in json.dumps(found)
    assert snapshot(home.store) == before


def test_a_blocked_queue_row_needs_work_in_the_chat(home, seeded):  # noqa: F811
    name = "r37-generic-paused"
    home.store.put("turn_queue", name, {"session": name, "status": "blocked",
                                        "reason": "slice_failed_requires_reconciliation"})
    row = rows(home.store)[name]
    assert [flag["flag"] for flag in row["attention"]] == ["queue_slice_failed_requires_reconciliation",
                                                           "queue_clear_after_reconcile"]
    assert row["attention"][1]["next"] == f"amazonia turn-queue clear {name} --reconciled{STATE}"
    assert row["next"] == "/work" and row["in"] == f"amazonia chat --session {name}{STATE}"


def test_a_queue_slice_left_running_is_reported_not_retried(home, seeded):  # noqa: F811
    name = "r36-generic-paused"
    queued = {"session": name, "status": "running", "reason": "slice_reserved"}
    home.store.put("turn_queue", name, queued)
    row = rows(home.store)[name]
    assert row["next"] == f"amazonia turn-queue show {name}{STATE}"
    assert home.store.get("turn_queue", name) == queued
    assert not (home.store.root / "queue_locks").exists()  # the lock probe creates no file


def test_a_held_queue_lock_is_a_running_slice_and_show_does_not_demote_it(home, seeded):  # noqa: F811
    name = "r36-generic-paused"
    queued = {"session": name, "status": "running", "reason": "slice_reserved"}
    home.store.put("turn_queue", name, queued)
    with local_lock(home.store.root / "queue_locks" / (name + ".lock"), "held by the test"):
        assert rows(home.store)[name]["attention"] == []
        with pytest.raises(Blocked, match="Queue owner is busy"):
            turn_queue.operate(home, name, "show")
    assert home.store.get("turn_queue", name) == queued


@pytest.mark.parametrize("reason, command", [
    ("cumulative_limit_reached", "/resume"), ("route_no_longer_covered", "/resume"),
    ("clock_moved_backwards", "/resume"), ("checkpoint_changed", "/work"), ("a_reason_from_a_later_release", "/work")])
def test_only_known_safe_queue_stops_resume(home, seeded, reason, command):  # noqa: F811
    name = "r37-generic-paused"
    home.store.put("turn_queue", name, {"session": name, "status": "blocked", "reason": reason})
    assert rows(home.store)[name]["next"] == command


def test_an_unfinished_ssh_check_and_a_proposal_to_reconcile(home, seeded):  # noqa: F811
    home.store.put("ssh_verification", "r37-generic-settled", {"alias": "lab", "status": "blocked"})
    row = rows(home.store)["r37-generic-settled"]
    assert row["next"] == "/resume" and row["attention"][0]["flag"] == "ssh_check_unfinished"
    proposal = deepcopy(next(iter(LOADED["R37"]["records"]["proposals"].values())))
    proposal.update(id="p-reconcile", session="r36-generic-settled", status="needs_reconciliation")
    home.store.put("proposals", "p-reconcile", proposal)
    assert rows(home.store)["r36-generic-settled"]["next"] == "/work p-reconcile"


def test_a_legacy_checkpoint_lock_is_flagged_and_never_removed(home, seeded):  # noqa: F811
    name = "r37-generic-settled"
    held = home.store.root / "locks" / ("egin-" + digest(seeded[name])[:32])
    held.mkdir(parents=True)
    row = rows(home.store)[name]
    assert row["attention"][0]["flag"] == "legacy_lock_unresolved" and row["next"] == f"amazonia trace {name}{STATE}"
    assert held.is_dir()


def test_cli_prints_a_summary_and_filters_stuck_chats(home, seeded, monkeypatch, capsys):  # noqa: F811
    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root), *argv])
        assert cli.main() == 0
        out = capsys.readouterr()
        return json.loads(out.out), out.err

    listed, summary = run()
    stuck = len(EXPECTED) - len(RUNNABLE)
    assert len(listed) == len(EXPECTED)
    assert summary.strip() == f"{stuck} of {len(EXPECTED)} chats need attention (amazonia sessions --stuck)"
    listed, summary = run("--stuck")
    assert {row["id"] for row in listed} == set(EXPECTED) - RUNNABLE
    assert summary.strip() == f"{stuck} of {len(EXPECTED)} chats need attention"
    listed, summary = run("--stuck", "--session", "pr33-generic-paused")
    assert [row["id"] for row in listed] == ["pr33-generic-paused"]
    assert summary.strip() == "1 of 1 chats need attention"
    listed, _ = run("--stuck", "--session", "r37-generic-settled")
    assert listed == []


def test_stuck_is_refused_with_the_archive_options(home, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root), "--stuck", "--archived"])
    assert cli.main() == 1
    assert "--stuck" in capsys.readouterr().err


def test_current_binding_steps_in_flight_and_an_open_chat(home, seeded):  # noqa: F811
    name, key = "r37-generic-settled", seeded["r37-generic-settled"]
    agent(home, key, "ollama-local:fixture", []).turn("Next?", max_steps=2)
    state = home.store.get("egin_sessions", key)
    home.store.put("egin_sessions", key, {**state, "inflight": True, "status": "running",
                                          "local_inflight_step": "b" * 32})
    row = rows(home.store)[name]
    assert row["migration"] == "in_flight_current" and row["next"] == "/resume"
    assert row["in"] == f"amazonia chat --session {name}{STATE}"
    uncertain = "r36-generic-settled"
    make_current_uncertain(home, seeded[uncertain])
    assert rows(home.store)[uncertain]["next"] == "/work"
    with open_interactive(home.store, name, "ollama-local:fixture"):  # running in a terminal
        row = rows(home.store)[name]
        assert row["active"] and row["attention"] == [] and row["next"] is None


def test_an_unfinished_restore_names_its_archive(home, seeded, monkeypatch):  # noqa: F811
    name = "pr33-generic-paused"
    entry, = archive(home.store, name, yes=True)["archived"]
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS
                        and value.get("state") == "restored")
    with pytest.raises(OSError):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    row = rows(home.store)[name]
    assert row["migration"] == "restore_pending"
    assert row["next"] == f"amazonia sessions --restore {entry['archive_id']} --yes{STATE}"


def test_an_archived_uncertain_predecessor_is_flagged_on_the_new_chat(home, seeded, monkeypatch):  # noqa: F811
    from .conftest import pin_clock
    from .test_r38_session_archive import PROPOSAL
    pin_clock(monkeypatch, home.store, PROPOSAL)  # the stored proposal is not expired here (proposal expiry)
    name = "r37-generic-uncertain"
    archive(home.store, name, yes=True)
    with open_interactive(home.store, name, "ollama-local:fixture"):
        pass
    row = rows(home.store)[name]
    assert row["migration"] == "not_started"
    assert [flag["flag"] for flag in row["attention"]] == ["archived_chat_uncertain"]
    assert row["next"] == f"amazonia sessions --archived{STATE}"
