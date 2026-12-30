"""`amazonia sessions` shows each chat's migration status; --archive moves aside the
chats that cannot migrate, reversibly and crash-safely; a queued continuation on such a chat
stops visibly; /resume does not offer a turn this release refuses.

The records come from tests/fixtures/r38_p35_generate.py, run with archived sources 61a2ebf,
746ccda and def6b7b (PR #33). Only 61a2ebf has a NaviGator Nemotron route fixture.
"""
import base64
import json
import sys

import pytest

from amazonia import chat_resume, cli, hub, session_archive, trace, turn_continuation, turn_queue
from amazonia.egin_runtime import EGIN_REVISION
from amazonia.session_archive import ARCHIVE, archive, archived, restore
from amazonia.session_registry import ARCHIVE_MARKERS, open_interactive
from amazonia.session_status import survey
from amazonia.storage import Blocked, checksum, digest

from .conftest import pin_clock

from .test_r38_migration import LOADED, agent, keys, runner, seed  # noqa: F401  (keys: fixture)

EXPECTED = {
    "r37-generic-settled": "migratable", "r37-generic-paused": "migratable", "r37-generic-inflight": "in_flight",
    "r37-generic-uncertain": "in_flight_uncertain",
    "r37-navigator-settled": "migratable", "r37-navigator-paused": "migratable",
    "r37-navigator-inflight": "in_flight",
    "r36-generic-settled": "migratable", "r36-generic-paused": "migratable", "r36-generic-inflight": "in_flight",
    "pr33-generic-settled": "migratable", "pr33-generic-paused": "not_migratable",
    # PR #33 recorded no local step, so its interrupted step may have had an effect.
    "pr33-generic-inflight": "in_flight_uncertain",
}
UNMIGRATABLE = {n for n, s in EXPECTED.items() if s != "migratable"}
CERTAIN = {n for n in UNMIGRATABLE if EXPECTED[n] != "in_flight_uncertain"}


@pytest.fixture
def seeded(home, binary, keys, monkeypatch):  # noqa: F811
    found = {}
    for release in LOADED:
        found.update(seed(home.store, release))
    # As installed (amazonia install), not by an override: a bulk archive refuses an override.
    home.store.put("runtime", "egin", {"revision": EGIN_REVISION, "path": str(binary), "sha256": checksum(binary)})
    monkeypatch.delenv("AMAZONIA_EGIN_BIN")
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256")
    return found


def value(copy):
    return json.loads(base64.b64decode(copy["raw"]))


def snapshot(store):
    return {p.relative_to(store.root).as_posix(): p.read_bytes() for p in store.root.rglob("*.json")
            if p.parts[-2] not in {"interactive_locks", "local_egin_locks", "queue_locks"}}


def statuses(store):
    return {row["id"]: row["migration"] for row in survey(store)}


def live(snap):
    return {k: v for k, v in snap.items() if not k.startswith((ARCHIVE + "/", ARCHIVE_MARKERS + "/"))}


# Listing


def test_sessions_lists_the_migration_status_without_changing_anything(home, seeded):
    before = snapshot(home.store)
    rows = survey(home.store)
    assert {r["id"]: r["migration"] for r in rows} == EXPECTED
    assert {r["queue"] for r in rows} == {None}
    assert snapshot(home.store) == before


def test_listing_after_a_turn_shows_migrated_and_unknown(home, seeded):
    agent(home, seeded["r37-generic-settled"], "ollama-local:fixture", []).turn("Next?", max_steps=2)
    state = home.store.get("egin_sessions", seeded["r36-generic-settled"])
    state["binding"] = "0" * 64
    home.store.put("egin_sessions", seeded["r36-generic-settled"], state)
    with open_interactive(home.store, "fresh", "ollama-local:fixture") as fresh:
        agent(home, fresh, "ollama-local:fixture", []).turn("Hello", max_steps=2)
    found = statuses(home.store)
    assert found["r37-generic-settled"] == "migrated" and found["fresh"] == "current"
    assert found["r36-generic-settled"] == "unknown_definition"


def test_an_unverified_binary_is_reported_not_guessed(home, seeded, monkeypatch):
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", "0" * 64)
    assert set(statuses(home.store).values()) == {"unverifiable"}
    with pytest.raises(Blocked, match="override"):
        archive(home.store, "", all_unmigratable=True, include_uncertain=True, yes=True)


def test_a_bulk_archive_refuses_a_binary_override_or_an_all_unknown_store(home, seeded, binary, monkeypatch):
    """L3: under an override, or when every chat looks unknown, the binary changed, not the chats."""
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(binary))
    with pytest.raises(Blocked, match="override"):
        archive(home.store, "", all_unmigratable=True, include_uncertain=True)
    # A chat named on its own is still archived under the override.
    assert archive(home.store, "r37-generic-inflight")["would_archive"]
    monkeypatch.delenv("AMAZONIA_EGIN_BIN")
    monkeypatch.delenv("AMAZONIA_EGIN_SHA256")
    for name in UNMIGRATABLE - {"pr33-generic-paused"}:  # in flight: these are not judged by binding
        archive(home.store, name, yes=True)
    for name, key in seeded.items():
        state = home.store.get("egin_sessions", key)
        home.store.put("egin_sessions", key, {**state, "binding": "0" * 64})
    assert set(statuses(home.store).values()) == {"unknown_definition"}
    with pytest.raises(Blocked, match="Every chat is unknown_definition"):
        archive(home.store, "", all_unmigratable=True, include_uncertain=True, yes=True)
    assert {row["session"] for row in archived(home.store)} == UNMIGRATABLE - {"pr33-generic-paused"}


# Archive and restore


def test_archive_is_a_dry_run_unless_confirmed(home, seeded):
    before = snapshot(home.store)
    result = archive(home.store, "", all_unmigratable=True)
    assert {row["session"] for row in result["would_archive"]} == CERTAIN
    assert {row["session"] for row in result["skipped"]} == UNMIGRATABLE - CERTAIN
    assert "--yes" in result["confirm"] and snapshot(home.store) == before


def test_uncertain_chats_need_their_name_or_include_uncertain(home, seeded):
    result = archive(home.store, "", all_unmigratable=True, yes=True)
    assert {row["session"] for row in result["archived"]} == CERTAIN
    assert all("/work" in row["reason"] for row in result["skipped"])
    entry, = archive(home.store, "r37-generic-uncertain", yes=True)["archived"]
    assert "/work" in entry["warning"] and "/resume" not in entry["warning"]
    state = LOADED["R37"]["records"]["egin_sessions"][entry["egin_checkpoint"]]
    assert entry["in_flight"]["step"] == entry["in_flight"]["effect_intent_step"] == state["local_inflight_step"]
    assert entry["in_flight"]["tool_receipts_session_sha256"] == digest(entry["egin_checkpoint"])
    rest = archive(home.store, "", all_unmigratable=True, include_uncertain=True, yes=True)
    assert [row["session"] for row in rest["archived"]] == ["pr33-generic-inflight"]


NAMED = {"hub_steering": {"id": "m1", "pending": True, "text": "old", "observed_at": 1.0},
         "session_focus": {"project": "fixture"}, "memory_sessions": {"project": "fixture", "brief": "old"},
         "learning_sessions": {"fingerprint": "old", "role": "core", "project": ""}}


def test_archive_moves_only_name_keyed_records_and_is_safe_twice(home, seeded):
    for category, value in NAMED.items():
        home.store.put(category, "r37-generic-inflight", value)
    home.store.put("egin_step_log", seeded["r37-generic-inflight"], {"version": 1, "steps": []})
    before = snapshot(home.store)
    result = archive(home.store, "", all_unmigratable=True, include_uncertain=True, yes=True)
    assert {row["session"] for row in result["archived"]} == UNMIGRATABLE and result["skipped"] == []
    assert statuses(home.store) == {n: s for n, s in EXPECTED.items() if n not in UNMIGRATABLE}
    rows = home.store.items(ARCHIVE)
    assert len(rows) == len(UNMIGRATABLE) and {row["state"] for row in rows} == {"complete"}
    for row in rows:
        assert row["archived_at"] and row["reason"] and "interactive_sessions" in row["records"]
        for category, copy in row["records"].items():
            assert before[f"{category}/{row['session']}.json"] == base64.b64decode(copy["raw"])
            assert not home.store.path(category, row["session"]).exists()
        # The Egin records stay in place under the old checkpoint ID.
        assert home.store.get("egin_sessions", row["egin_checkpoint"]) is not None
    moved = next(row for row in rows if row["session"] == "r37-generic-inflight")["records"]
    assert set(moved) == set(NAMED) | {"interactive_sessions"}
    assert home.store.get("egin_step_log", seeded["r37-generic-inflight"]) is not None
    assert home.store.items("proposals") and home.store.items("tool_receipts")
    saved = snapshot(home.store)
    assert archive(home.store, "", all_unmigratable=True, yes=True) == {"archived": [], "skipped": []}
    assert snapshot(home.store) == saved and len(archived(home.store)) == len(UNMIGRATABLE)


def test_unfinished_tool_calls_are_listed_without_arguments(home, seeded):
    key = seeded["r37-generic-uncertain"]
    home.store.put("tool_receipts", "call-unfinished", {"session_sha256": digest(key), "tool": "propose",
                                                         "arguments_sha256": "a" * 64, "status": "started",
                                                         "started_at": 5.0})
    archive(home.store, "r37-generic-uncertain", yes=True)
    entry, = archived(home.store)
    assert entry["in_flight"]["unfinished_tool_calls"] == [
        {"tool": "propose", "started_at": 5.0, "receipt": "call-unfinished"}]
    assert "arguments" not in json.dumps(entry["in_flight"]) and "records" not in entry


def test_the_fresh_chat_shares_nothing_with_the_archived_one(home, seeded):
    name = "r37-generic-inflight"
    for category, value in NAMED.items():
        home.store.put(category, name, value)
    old = home.store.get("egin_sessions", seeded[name])
    entry, = archive(home.store, name, yes=True)["archived"]
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        agent(home, key, "ollama-local:fixture", []).turn("Start over", max_steps=2)
    assert key != seeded[name] and home.store.get("egin_sessions", seeded[name]) == old
    assert home.store.get("egin_sessions", key)["id"] != old["id"]
    for category in NAMED:
        assert home.store.get(category, name) != NAMED[category]
    with pytest.raises(Blocked, match="in use again"):
        restore(home.store, entry["archive_id"], yes=True)
    with pytest.raises(Blocked, match="current"):
        archive(home.store, name, yes=True)


def test_trace_reads_an_archived_chat(home, seeded):
    name = "r37-generic-inflight"
    home.store.put("egin_step_log", seeded[name], {"version": 1, "session": seeded[name], "next": 1, "steps": []})
    archive(home.store, name, yes=True)
    assert trace.resolve(home.store, name) == seeded[name]
    assert trace.resolve(home.store, seeded[name]) == seeded[name]


def test_restore_is_a_dry_run_unless_confirmed_and_reversible(home, seeded):
    name = "pr33-generic-paused"
    before = snapshot(home.store)
    entry, = archive(home.store, name, yes=True)["archived"]
    assert "would_restore" in restore(home.store, entry["archive_id"])
    assert home.store.get("interactive_sessions", name) is None
    assert restore(home.store, entry["archive_id"], yes=True)["restored"] == entry["archive_id"]
    assert live(snapshot(home.store)) == before
    assert restore(home.store, entry["archive_id"], yes=True)["restored_at"]
    assert statuses(home.store)[name] == "not_migratable"
    again, = archive(home.store, name, yes=True)["archived"]
    assert again["archive_id"] != entry["archive_id"] and again["round"] == 1 and "history" not in again
    restore(home.store, again["archive_id"], yes=True)
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key == seeded[name]  # the restored chat has its own checkpoint again


def test_restore_after_the_fresh_chat_was_archived_too(home, seeded):
    name = "pr33-generic-paused"
    first, = archive(home.store, name, yes=True)["archived"]
    with open_interactive(home.store, name, "ollama-local:fixture") as fresh:
        agent(home, fresh, "ollama-local:fixture", []).turn("Start over", max_steps=2)
    with pytest.raises(Blocked, match="--force"):
        archive(home.store, name, yes=True)  # it is current: only --force frees the name
    second, = archive(home.store, name, yes=True, force=True)["archived"]
    assert second["egin_checkpoint"] == fresh != seeded[name] and second["forced"]
    assert second["migration"] == "current" and "--force" in second["reason"]
    restore(home.store, first["archive_id"], yes=True)
    assert home.store.get("interactive_sessions", name)["egin_id"] == seeded[name]
    with pytest.raises(Blocked, match="in use again"):
        restore(home.store, second["archive_id"], yes=True)


def test_only_chats_that_cannot_migrate_are_archived(home, seeded):
    for name in ("r37-generic-settled", "r37-navigator-paused"):
        with pytest.raises(Blocked, match="migratable"):
            archive(home.store, name, yes=True)
    with pytest.raises(Blocked, match="No Home session"):
        archive(home.store, "missing", yes=True)
    with pytest.raises(ValueError):
        archive(home.store, "r37-generic-inflight", all_unmigratable=True)


def test_an_open_chat_is_skipped(home, seeded):
    with open_interactive(home.store, "r36-generic-inflight", "ollama-local:fixture"):
        result = archive(home.store, "", all_unmigratable=True, yes=True)
    assert [row["session"] for row in result["skipped"]][0] == "r36-generic-inflight"
    assert home.store.get("interactive_sessions", "r36-generic-inflight") is not None


# Crash safety


class Calls(list):
    undo = None


def crash_after(monkeypatch, count, error=OSError):
    real, calls = session_archive.remove, Calls()

    def remove(store, category, key):
        if len(calls) == count:
            raise error("synthetic crash before removing " + category)
        calls.append(category)
        real(store, category, key)
    monkeypatch.setattr(session_archive, "remove", remove)
    calls.undo = lambda: monkeypatch.setattr(session_archive, "remove", real)
    return calls


def crash_on_put(monkeypatch, store, when):
    real = store.put

    def put(category, key, value):
        if when(category, value):
            raise OSError("synthetic crash writing " + category)
        real(category, key, value)
    monkeypatch.setattr(store, "put", put)
    return lambda: monkeypatch.setattr(store, "put", real)


@pytest.mark.parametrize("count", [0, 1, 2])
def test_an_interrupted_archive_finishes_on_a_rerun_and_restores(home, seeded, monkeypatch, count):
    name = "r37-generic-inflight"
    home.store.put("session_focus", name, {"project": "fixture"})
    home.store.put("hub_steering", name, {"id": "x", "pending": False, "observed_at": 1.0})
    before = snapshot(home.store)
    calls = crash_after(monkeypatch, count)
    undo = calls.undo
    with pytest.raises(OSError):
        archive(home.store, name, yes=True)
    assert len(calls) == count and home.store.get("interactive_sessions", name) is not None
    entry, = home.store.items(ARCHIVE)
    assert entry["state"] == "pending" and statuses(home.store)[name] == "archive_pending"
    with pytest.raises(Blocked, match="--archive " + name + " --yes"):
        with open_interactive(home.store, name, "ollama-local:fixture"):
            pass
    undo()
    done, = archive(home.store, name, yes=True)["archived"]
    assert done["state"] == "complete" and name not in statuses(home.store)
    restore(home.store, done["archive_id"], yes=True)
    assert live(snapshot(home.store)) == before


def test_a_hub_post_or_queue_tick_while_pending_is_refused_and_the_rerun_finishes(home, seeded, monkeypatch):
    """A name-keyed write while pending must not wedge the chat."""
    name = "r37-generic-inflight"
    home.store.put("hub_steering", name, {"id": "x", "pending": False, "observed_at": 1})
    undo = crash_after(monkeypatch, 0).undo
    with pytest.raises(OSError):
        archive(home.store, name, yes=True)
    undo()
    with pytest.raises(Blocked, match="--archive " + name + " --yes"):
        hub.queue_steering(home.store, name, "hello")
    with pytest.raises(Blocked, match="--archive " + name + " --yes"):
        turn_queue.operate(home, name, "tick")
    # Even a record rewritten behind the locks' back is refreshed into the copy, not a dead end.
    home.store.put("hub_steering", name, {"id": "y", "pending": True, "text": "late", "observed_at": 2})
    done, = archive(home.store, name, yes=True)["archived"]
    saved = home.store.get(ARCHIVE, done["archive_id"])
    assert value(saved["records"]["hub_steering"])["id"] == "y"
    assert [value(row)["id"] for row in saved["superseded"]] == ["x"]
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key != seeded[name]


def test_a_crash_between_entry_and_marker_is_finished_once(home, seeded, monkeypatch):
    """The re-run reuses the pending entry (deterministic ID)."""
    name = "r37-generic-inflight"
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS)
    with pytest.raises(OSError):
        archive(home.store, name, yes=True)
    undo()
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key == seeded[name]  # nothing moved yet; the chat is still itself
    archive(home.store, name, yes=True)
    assert [row["state"] for row in archived(home.store)] == ["complete"]


def test_an_archive_interrupted_after_the_last_removal_finishes(home, seeded, monkeypatch):
    name = "r36-generic-inflight"
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE
                 and value.get("state") == "complete")
    with pytest.raises(OSError):
        archive(home.store, name, yes=True)
    undo()
    assert name not in statuses(home.store)
    result = archive(home.store, "", all_unmigratable=True)
    assert [row["session"] for row in result["would_archive"] if "archived_at" in row] == [name]
    # A fresh chat under the name meanwhile: finishing the old archive never touches its records.
    with open_interactive(home.store, name, "ollama-local:fixture") as fresh:
        pass
    home.store.put("session_focus", name, {"project": "fresh"})
    archive(home.store, "", all_unmigratable=True, yes=True)
    assert {row["state"] for row in archived(home.store)} == {"complete"}
    assert home.store.get("session_focus", name) == {"project": "fresh"}
    assert home.store.get("interactive_sessions", name)["egin_id"] == fresh


def test_a_crash_during_restore_never_hands_the_old_checkpoint_to_a_new_chat(home, seeded, monkeypatch):
    """A restore that stops at its first write leaves the entry `restoring`; the name opens a fresh chat."""
    name = "pr33-generic-paused"
    entry, = archive(home.store, name, yes=True)["archived"]
    real = session_archive.write

    def write(store, category, key, raw):
        raise OSError("synthetic crash writing " + category)
    monkeypatch.setattr(session_archive, "write", write)
    with pytest.raises(OSError):
        restore(home.store, entry["archive_id"], yes=True)
    monkeypatch.setattr(session_archive, "write", real)
    assert home.store.get(ARCHIVE, entry["archive_id"])["state"] == "restoring"
    with open_interactive(home.store, name, "openai:other-model") as key:
        assert key != seeded[name]


def test_a_crash_after_restoring_the_interactive_record_says_restore_again(home, seeded, monkeypatch):
    name = "pr33-generic-paused"
    entry, = archive(home.store, name, yes=True)["archived"]
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS
                 and value.get("state") == "restored")
    with pytest.raises(OSError):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    assert statuses(home.store)[name] == "restore_pending"
    with pytest.raises(Blocked, match="--restore " + entry["archive_id"]):
        with open_interactive(home.store, name, "ollama-local:fixture"):
            pass
    restore(home.store, entry["archive_id"], yes=True)
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key == seeded[name]


def test_per_chat_errors_skip_one_chat_and_continue(home, seeded, monkeypatch):
    calls = crash_after(monkeypatch, 0, PermissionError)
    result = archive(home.store, "", all_unmigratable=True, yes=True)
    assert calls == [] and result["archived"] == [] and len(result["skipped"]) == len(CERTAIN) + 2
    assert {row["reason"] for row in result["skipped"] if "synthetic" in row["reason"]} == set()
    assert all(str(home.store.root) not in row["reason"] for row in result["skipped"])
    calls.undo()
    real = session_archive._archive_one

    def broken(store, row, yes, known, forced=False):
        if row["id"] == "r37-generic-inflight":
            raise KeyError("corrupt record")
        return real(store, row, yes, known, forced)
    monkeypatch.setattr(session_archive, "_archive_one", broken)
    result = archive(home.store, "", all_unmigratable=True, yes=True)
    skipped = {row["session"]: row["reason"] for row in result["skipped"]}
    assert skipped["r37-generic-inflight"].startswith("KeyError: ") and "corrupt" not in skipped["r37-generic-inflight"]
    assert len(result["archived"]) == len(CERTAIN) - 1


# CLI


def test_cli_sessions_archive(home, seeded, monkeypatch, capsys):
    def run(*argv):
        monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root), *argv])
        code = cli.main()
        out = capsys.readouterr()
        return code, (json.loads(out.out) if out.out else out.err)

    code, rows = run()
    assert code == 0 and {r["id"]: r["migration"] for r in rows} == EXPECTED
    code, result = run("--archive", "--all-unmigratable")
    assert code == 0 and "would_archive" in result
    code, result = run("--archive", "r37-navigator-inflight", "--yes")
    assert [r["session"] for r in result["archived"]] == ["r37-navigator-inflight"]
    code, rows = run("--archived")
    assert [r["session"] for r in rows] == ["r37-navigator-inflight"] and "records" not in rows[0]
    code, result = run("--restore", rows[0]["archive_id"], "--yes")
    assert result["session"] == "r37-navigator-inflight"


@pytest.mark.parametrize("argv", [
    ["--archive", "x", "--restore", "a-1"], ["--archived", "--archive"], ["--session", "x", "--archived"],
    ["--all-unmigratable"], ["--archive", "x", "--all-unmigratable"], ["--include-uncertain"],
    ["--archive", "--include-uncertain"], ["--yes"], ["--archived", "--yes"]])
def test_cli_refuses_conflicting_options(home, monkeypatch, capsys, argv):
    monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root), *argv])
    assert cli.main() == 1
    assert "AMAZONIA:" in capsys.readouterr().err


# /resume and the turn queue


@pytest.mark.parametrize("name, offered", [("r37-generic-paused", True), ("pr33-generic-paused", False),
                                           ("r37-generic-inflight", False), ("r37-generic-uncertain", False)])
def test_resume_offers_only_a_turn_this_release_can_run(home, seeded, name, offered):
    found, attention = chat_resume.survey(home.store, name)
    turns = [row for row in found if row["kind"] == "turn"]
    assert bool(turns) == offered
    if not offered:
        row, = [row for row in attention if row["kind"] == "turn"]
        assert "amazonia sessions --archive " + name in row["state"]


@pytest.fixture
def slices(monkeypatch):
    seen = []

    class Session(turn_continuation.EginSession):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs, runner=runner(seen))

    monkeypatch.setattr(turn_continuation, "EginSession", Session)
    return seen


def test_a_queued_paused_r37_chat_migrates_and_runs(home, seeded, slices):
    name = "r37-generic-paused"
    assert turn_queue.operate(home, name, "enqueue", steps=2, seconds=60, hours=1)["status"] == "queued"
    assert survey(home.store, name)[0]["queue"] == "queued"
    row = turn_queue.operate(home, name, "tick")
    assert row["status"] == "completed" and len(slices) == 1, row["reason"]
    assert home.store.get("egin_sessions", seeded[name])["previous_definition"]["release"] == "R37"


@pytest.mark.parametrize("change, hint", [(None, "--archive pr33-generic-paused"),
                                          ("binding", "the Egin binary or settings changed")])
def test_a_queued_chat_that_cannot_migrate_stops_visibly(home, seeded, slices, change, hint):
    name = "pr33-generic-paused"
    if change:
        state = home.store.get("egin_sessions", seeded[name])
        home.store.put("egin_sessions", seeded[name], {**state, "binding": "0" * 64})
    turn_queue.operate(home, name, "enqueue", steps=2, seconds=60, hours=1)
    before = home.store.get("egin_sessions", seeded[name])
    row = turn_queue.operate(home, name, "tick")
    assert (row["status"], row["reason"]) == ("blocked", "checkpoint_cannot_migrate")
    assert hint in row["next"] and row["steps_left"] == 2 and row["seconds_left"] == 60
    assert slices == [] and home.store.get("egin_sessions", seeded[name]) == before
    assert turn_queue.operate(home, name, "tick") == row  # it stays blocked, never retried
    assert survey(home.store, name)[0]["queue"] == "blocked"
    result = archive(home.store, name, yes=True)["archived"][0]
    assert home.store.get("turn_queue", name) is None
    assert set(home.store.get(ARCHIVE, result["archive_id"])["records"]) == {"turn_queue", "interactive_sessions"}


# Every write of two archive rounds and their restores can crash


class Crash(Exception):
    pass


def every_write(monkeypatch, store, at):
    """Crash before the at-th archive write (store.put, write, remove); returns the count and undo."""
    seen = []
    originals = (store.put, session_archive.write, session_archive.remove)

    def counted(real):
        def call(*args):
            if len(seen) == at:
                raise Crash(f"synthetic crash at write {at}")
            seen.append(args[-3] if real is originals[0] else args[1])
            return real(*args)
        return call
    monkeypatch.setattr(store, "put", counted(originals[0]))
    monkeypatch.setattr(session_archive, "write", counted(originals[1]))
    monkeypatch.setattr(session_archive, "remove", counted(originals[2]))

    def undo():
        monkeypatch.setattr(store, "put", originals[0])
        monkeypatch.setattr(session_archive, "write", originals[1])
        monkeypatch.setattr(session_archive, "remove", originals[2])
    return seen, undo


def consistent(store, name, before):
    """Nothing of an archived chat is visible to a chat that could open now: with no interactive
    record no name-keyed record is left, and an interactive record that does not refuse has all
    of the chat's records exactly as they were."""
    from amazonia.session_registry import unfinished
    keyed = {c: store.path(c, name) for c in session_archive.NAME_KEYED}
    if not keyed["interactive_sessions"].exists():
        assert not any(path.exists() for path in keyed.values()), "a fresh chat would inherit records"
    elif unfinished(store, name) is None:
        assert {c: p.read_bytes() for c, p in keyed.items() if p.exists()} == before


def test_a_crash_at_any_write_of_two_rounds_always_finishes_on_a_rerun(home, seeded, monkeypatch, tmp_path):
    import shutil
    name = "pr33-generic-paused"
    for category, record in NAMED.items():
        home.store.put(category, name, record)
    home.store.put("proposals", "p-own", {"id": "p-own", "action": "remember", "parameters": {}, "session": name,
                                          "fingerprint": "f" * 64, "status": "pending", "created_at": 1.0})
    root, template = home.store.root, tmp_path / "template"
    shutil.copytree(root, template)
    before = {c: home.store.path(c, name).read_bytes() for c in session_archive.NAME_KEYED
              if home.store.path(c, name).exists()}
    ids = [session_archive._entry_id(name, seeded[name], n) for n in (0, 1)]
    phases = [lambda: archive(home.store, name, yes=True), lambda: restore(home.store, ids[0], yes=True),
              lambda: archive(home.store, name, yes=True), lambda: restore(home.store, ids[1], yes=True)]
    cases = 0
    for crashed in range(len(phases)):
        at = 0
        while True:
            shutil.rmtree(root)
            shutil.copytree(template, root)
            for phase in phases[:crashed]:
                phase()
            seen, undo = every_write(monkeypatch, home.store, at)
            try:
                phases[crashed]()
            except Crash:
                pass
            else:
                undo()
                break  # this phase has fewer writes than at: every write was crashed once
            finally:
                undo()
            cases += 1
            consistent(home.store, name, before)
            phases[crashed]()  # the re-run always finishes
            for phase in phases[crashed + 1:]:
                phase()
            assert {c: home.store.path(c, name).read_bytes() for c in session_archive.NAME_KEYED
                    if home.store.path(c, name).exists()} == before
            assert [(row["round"], row["state"]) for row in sorted(archived(home.store), key=lambda r: r["round"])
                    ] == [(0, "restored"), (1, "restored")]
            assert home.store.get(ARCHIVE_MARKERS, seeded[name])["state"] == "restored"
            with open_interactive(home.store, name, "ollama-local:fixture") as key:
                assert key == seeded[name]
            at += 1
    assert cases > 30


def test_a_second_round_crash_before_its_marker_reruns_and_restores(home, seeded, monkeypatch):
    """Archive round 1's entry is written, its marker not."""
    name = "pr33-generic-paused"
    first, = archive(home.store, name, yes=True)["archived"]
    restore(home.store, first["archive_id"], yes=True)
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS)
    with pytest.raises(OSError):
        archive(home.store, name, yes=True)
    undo()
    assert statuses(home.store)[name] == "not_migratable"  # the marker still says round 0 restored
    pending, = [row for row in archived(home.store) if row["state"] == "pending"]
    restore(home.store, pending["archive_id"], yes=True)  # restoring the unmoved round is harmless
    again, = archive(home.store, name, yes=True)["archived"]
    assert again["round"] == 2 and again["state"] == "complete"
    restore(home.store, again["archive_id"], yes=True)
    assert home.store.get("interactive_sessions", name)["egin_id"] == seeded[name]


def test_a_restore_crash_before_the_interactive_record_leaves_nothing_to_inherit(home, seeded, monkeypatch):
    """Restore writes the interactive record first."""
    name = "r37-generic-inflight"
    for category, record in NAMED.items():
        home.store.put(category, name, record)
    entry, = archive(home.store, name, include_uncertain=True, yes=True)["archived"]
    seen, undo = every_write(monkeypatch, home.store, 2)  # marker, entry, then the interactive record
    with pytest.raises(Crash):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    assert seen == [ARCHIVE_MARKERS, ARCHIVE]
    assert all(home.store.get(category, name) is None for category in session_archive.NAME_KEYED)
    assert home.store.get(ARCHIVE, entry["archive_id"])["state"] == "restoring"
    assert [row["state"] for row in archived(home.store)] == ["restoring"]
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key != seeded[name]
        assert all(home.store.get(category, name) is None for category in NAMED)
    with pytest.raises(Blocked, match="in use again"):
        restore(home.store, entry["archive_id"], yes=True)


def test_a_restore_crash_after_the_interactive_record_refuses_until_restored(home, seeded, monkeypatch):
    name = "r37-generic-inflight"
    for category, record in NAMED.items():
        home.store.put(category, name, record)
    entry, = archive(home.store, name, include_uncertain=True, yes=True)["archived"]
    seen, undo = every_write(monkeypatch, home.store, 3)
    with pytest.raises(Crash):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    assert seen[-1] == "interactive_sessions" and home.store.get("session_focus", name) is None
    for attempt in (lambda: open_interactive(home.store, name, "ollama-local:fixture").__enter__(),
                    lambda: hub.queue_steering(home.store, name, "hello"),
                    lambda: turn_queue.operate(home, name, "tick")):
        with pytest.raises(Blocked, match="--restore " + entry["archive_id"]):
            attempt()
    restore(home.store, entry["archive_id"], yes=True)
    assert {c: home.store.get(c, name) for c in NAMED} == NAMED


def test_a_hub_post_racing_an_archive_is_refused_under_the_inbox_lock(home, seeded, monkeypatch):
    """The chat is archived between the first check and the lock."""
    import contextlib
    name = "r37-generic-inflight"
    real = hub._inbox_lock

    @contextlib.contextmanager
    def racing(store, session):
        archive(store, name, yes=True)
        with real(store, session):
            yield
    monkeypatch.setattr(hub, "_inbox_lock", racing)
    with pytest.raises(Blocked, match="Unknown conversation"):
        hub.queue_steering(home.store, name, "for the old chat")
    assert home.store.get("hub_steering", name) is None


def test_restore_refuses_a_name_keyed_record_it_does_not_hold(home, seeded):
    """L2: a record under the name without an archived copy belongs to someone else."""
    name = "pr33-generic-paused"
    entry, = archive(home.store, name, yes=True)["archived"]
    home.store.put("session_focus", name, {"project": "other"})
    before = snapshot(home.store)
    with pytest.raises(Blocked, match="session_focus"):
        restore(home.store, entry["archive_id"], yes=True)
    assert snapshot(home.store) == before


def test_an_unparsable_record_is_archived_and_restored_byte_for_byte(home, seeded):
    """L4: copies are the raw bytes (base64) with their SHA-256."""
    name = "pr33-generic-paused"
    path = home.store.path("learning_sessions", name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"{not json\r\n\x00")
    entry, = archive(home.store, name, yes=True)["archived"]
    copy = home.store.get(ARCHIVE, entry["archive_id"])["records"]["learning_sessions"]
    assert base64.b64decode(copy["raw"]) == b"{not json\r\n\x00" and not path.exists()
    restore(home.store, entry["archive_id"], yes=True)
    assert path.read_bytes() == b"{not json\r\n\x00"


def test_rounds_are_counted_from_entry_files_and_an_existing_entry_is_never_overwritten(home, seeded):
    """L5."""
    name = "pr33-generic-paused"
    taken = session_archive._entry_id(name, seeded[name], 0)
    home.store.put(ARCHIVE, taken, {"note": "an entry file from elsewhere"})
    entry, = archive(home.store, name, yes=True)["archived"]
    assert entry["round"] == 1 and home.store.get(ARCHIVE, taken) == {"note": "an entry file from elsewhere"}
    with pytest.raises(Blocked, match="already exists"):
        session_archive._write_new(home.store, {"archive_id": taken, "session": name})


# Proposals of an archived chat in a fresh chat under the same name


PROPOSAL = "p-fe18b4e65a2645a399d1df1d97ebf967"  # proposed by the stored uncertain chat before it died


@pytest.fixture
def successor(home, seeded, monkeypatch):
    """The uncertain generic chat that dispatched a proposal before interruption is archived, and a fresh chat is opened under its name.

    The clock is pinned to an hour after the stored proposal was made, so it is not expired
    (proposal expiration is covered in tests/r39/test_r39_proposal_expiry.py)."""
    pin_clock(monkeypatch, home.store, PROPOSAL)
    name = "r37-generic-uncertain"
    entry, = archive(home.store, name, yes=True)["archived"]
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        pass
    return name, entry, key


def test_an_archived_chats_proposal_is_tagged_in_the_fresh_chat(home, successor):
    from amazonia.actions import Actions
    from amazonia.chat_banner import approvals
    name, entry, _ = successor
    saved = home.store.get(ARCHIVE, entry["archive_id"])
    assert saved["proposals"] == [PROPOSAL] and home.store.get("proposals", PROPOSAL)["status"] == "pending"
    actions = Actions(home)
    row, = actions.pending(name)
    assert row["archived_chat"] == entry["archive_id"]
    assert actions.recent(name)[0] == {"id": PROPOSAL, "action": "remember", "status": "pending",
                                       "archived_chat": entry["archive_id"]}
    assert "1 from an archived chat" in approvals(home.store, name)[0]
    # The fresh chat's own proposal is its own.
    own = actions.propose("remember", home.store.get("proposals", PROPOSAL)["parameters"], name)
    assert {r["id"]: r.get("archived_chat") for r in actions.pending(name)} == {
        PROPOSAL: entry["archive_id"], own["id"]: None}


def test_a_proposal_made_before_the_fresh_chat_or_without_a_time_counts_as_archived(home, successor):
    from amazonia.session_registry import predecessor_proposals
    name, entry, _ = successor
    created = home.store.get("interactive_sessions", name)["created_at"]
    base = {"action": "remember", "parameters": {}, "session": name, "fingerprint": "f" * 64, "status": "pending"}
    home.store.put("proposals", "p-straggler", {"id": "p-straggler", **base, "created_at": created - 1})
    home.store.put("proposals", "p-untimed", {"id": "p-untimed", **base})
    home.store.put("proposals", "p-same", {"id": "p-same", **base, "created_at": created})
    home.store.put("proposals", "p-later", {"id": "p-later", **base, "created_at": created + 1})
    found = predecessor_proposals(home.store, name)
    assert set(found) == {PROPOSAL, "p-straggler", "p-untimed", "p-same"}
    assert set(found.values()) == {entry["archive_id"]}


def test_a_bare_yes_never_takes_an_archived_chats_proposal(home, successor, monkeypatch):
    from amazonia import chat_approvals
    from amazonia.actions import Actions
    name, entry, _ = successor
    lines = []

    class Terminal:
        def line(self, text="", style=None):
            lines.append(text)

    monkeypatch.setattr(chat_approvals, "_approve", lambda *a: pytest.fail("a bare yes approved it"))
    assert chat_approvals._review_input("yes", home, name, None, Actions(home), Terminal())
    assert entry["archive_id"] in lines[-1] and "approve <id>" in lines[-1]
    lines.clear()
    assert chat_approvals._review_input("pending", home, name, None, Actions(home), Terminal())
    assert any("from archived chat " + entry["archive_id"] in text for text in lines)


def test_an_approved_archived_proposal_gets_no_model_follow_up(home, successor, monkeypatch):
    from amazonia import chat_approvals
    from amazonia.actions import Actions
    name, entry, _ = successor
    lines, ran = [], []

    class Terminal:
        def line(self, text="", style=None):
            lines.append(text)

    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setattr(chat_approvals, "_execute", lambda rec, *a: ran.append(rec["id"]) or "follow up")
    monkeypatch.setattr(chat_approvals, "_follow_up_turn", lambda *a: pytest.fail("a model follow-up ran"))
    assert chat_approvals._review_input("approve " + PROPOSAL, home, name, None, Actions(home), Terminal())
    assert ran == [PROPOSAL]
    assert any("not proposed in this chat" in text for text in lines)
    assert "No model follow-up" in lines[-1] and "/work " + PROPOSAL in lines[-1]


def test_the_fresh_chat_shows_its_uncertain_predecessor_and_its_proposals(home, successor):
    from amazonia.chat_banner import turn
    name, entry, key = successor
    assert entry["warning"].startswith("The last step may have had an effect. Restore it and reconcile it with "
                                       "the previous release") and "cannot be resumed here" in entry["warning"]
    assert any(entry["archive_id"] in text for text in turn(home.store, session=name, egin_session=key))
    found, attention = chat_resume.survey(home.store, name, key)
    texts = [row["state"] for row in attention]
    assert any(entry["archive_id"] in text and "To reconcile it" in text for text in texts)
    assert all(row["id"] != PROPOSAL for row in found)


def test_a_restored_chat_owns_its_proposals_again(home, successor):
    from amazonia.session_registry import predecessor_proposals
    name, entry, key = successor
    assert PROPOSAL in predecessor_proposals(home.store, name)
    fresh, = archive(home.store, name, yes=True, force=True)["archived"]  # frees the name
    restore(home.store, entry["archive_id"], yes=True)
    assert PROPOSAL not in predecessor_proposals(home.store, name)
    assert home.store.get(ARCHIVE, fresh["archive_id"])["proposals"] == []


# --force frees a name for a restore; code tasks; unavailable definitions


def test_an_archived_chat_is_never_stranded_by_a_reused_name(home, successor):
    """The refusal names the exact commands, and they work."""
    name, entry, key = successor
    hint = f"amazonia sessions --archive {name} --force --yes"
    _, attention = chat_resume.survey(home.store, name, key)
    assert any(hint in row["state"] and entry["archive_id"] in row["state"] for row in attention)
    from amazonia.chat_banner import turn
    assert any(hint in text for text in turn(home.store, session=name, egin_session=key))
    assert statuses(home.store)[name] == "not_started"
    with pytest.raises(Blocked) as refused:
        restore(home.store, entry["archive_id"], yes=True)
    assert hint in str(refused.value) and f"--restore {entry['archive_id']} --yes" in str(refused.value)
    with pytest.raises(Blocked, match="--force"):
        archive(home.store, name, yes=True)
    assert archive(home.store, name, force=True)["would_archive"]  # a dry run first, as always
    fresh, = archive(home.store, name, yes=True, force=True)["archived"]
    assert fresh["egin_checkpoint"] == key and fresh["state"] == "complete"
    restore(home.store, entry["archive_id"], yes=True)
    assert home.store.get("interactive_sessions", name)["egin_id"] == entry["egin_checkpoint"]
    assert statuses(home.store)[name] == "in_flight_uncertain"


def test_a_restore_crash_then_a_new_chat_recovers_with_force(home, seeded, monkeypatch):
    """The restoring entry finishes once the name is freed."""
    name = "pr33-generic-paused"
    home.store.put("session_focus", name, {"project": "old"})
    before = {c: home.store.get(c, name) for c in session_archive.NAME_KEYED}
    entry, = archive(home.store, name, yes=True)["archived"]
    seen, undo = every_write(monkeypatch, home.store, 2)  # after the restoring marks
    with pytest.raises(Crash):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    assert home.store.get(ARCHIVE, entry["archive_id"])["state"] == "restoring"
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        assert key != seeded[name] and home.store.get("session_focus", name) is None
    with pytest.raises(Blocked, match="--force --yes"):
        restore(home.store, entry["archive_id"], yes=True)
    fresh, = archive(home.store, name, yes=True, force=True)["archived"]
    assert fresh["egin_checkpoint"] == key
    restore(home.store, entry["archive_id"], yes=True)
    assert {c: home.store.get(c, name) for c in session_archive.NAME_KEYED} == before
    assert home.store.get(ARCHIVE, entry["archive_id"])["state"] == "restored"
    assert home.store.get(ARCHIVE_MARKERS, seeded[name])["state"] == "restored"


def test_force_takes_only_an_idle_named_chat(home, seeded):
    name = "r37-generic-paused"  # migratable, its turn is open (running)
    with pytest.raises(Blocked, match="open or interrupted turn"):
        archive(home.store, name, yes=True, force=True)
    with pytest.raises(ValueError, match="never --all-unmigratable"):
        archive(home.store, "", all_unmigratable=True, force=True)
    with open_interactive(home.store, "r37-generic-settled", "ollama-local:fixture"):
        with pytest.raises(Blocked, match="already running"):
            archive(home.store, "r37-generic-settled", yes=True, force=True)
    settled, = archive(home.store, "r37-generic-settled", yes=True, force=True)["archived"]
    assert settled["migration"] == "migratable" and settled["forced"] and "warning" not in settled
    restore(home.store, settled["archive_id"], yes=True)  # reversible
    assert statuses(home.store)["r37-generic-settled"] == "migratable"
    bulk = archive(home.store, "", all_unmigratable=True)["would_archive"]  # bulk is unchanged
    assert {row["session"] for row in bulk} == CERTAIN
    # A chat whose own restore did not finish is not archived with --force either.
    home.store.put(ARCHIVE_MARKERS, seeded["r37-generic-settled"],
                   {"archive_id": settled["archive_id"], "session": "r37-generic-settled", "state": "restoring"})
    with pytest.raises(Blocked, match="restore did not finish"):
        archive(home.store, "r37-generic-settled", yes=True, force=True)


def test_cli_force_goes_with_a_named_archive(home, seeded, monkeypatch, capsys):
    for argv in (["--force"], ["--archive", "--all-unmigratable", "--force"], ["--restore", "a-1", "--force"]):
        monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root), *argv])
        assert cli.main() == 1
        assert "AMAZONIA:" in capsys.readouterr().err
    monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(home.store.root),
                                      "--archive", "r37-generic-settled", "--force", "--yes"])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out)["archived"][0]["forced"] is True


def test_a_fresh_chats_code_task_never_meets_the_archived_chats(home, successor):
    """Worktrees and worker runs are keyed by the derived task ID."""
    from amazonia.session_registry import code_task_scope, scoped_code_task_id
    name, entry, key = successor
    assert code_task_scope(home.store, name) == key
    legacy = scoped_code_task_id(name, "same-label")
    assert legacy == "chat-same-label-" + digest(["chat-code", name, "same-label"])[:24]
    assert scoped_code_task_id(name, "same-label", key) != legacy
    assert code_task_scope(home.store, "r37-generic-settled") == ""  # never archived: byte-identical
    archive(home.store, name, yes=True, force=True)
    restore(home.store, entry["archive_id"], yes=True)
    assert code_task_scope(home.store, name) == ""  # the original chat keeps its own task IDs


def test_a_missing_previous_definition_is_reported_not_raised(home, seeded, slices, monkeypatch):
    """Status and the queue name the unavailable definition and keep the remaining budget."""
    from amazonia import home_migration

    def missing(entry):
        raise Blocked("Packaged previous Home specs missing: " + entry[0])
    monkeypatch.setattr(home_migration, "frozen_specs", missing)
    found = statuses(home.store)
    assert found["r37-generic-settled"] == "definition_unavailable"
    assert found["r37-generic-inflight"] == "in_flight"
    name = "r37-generic-paused"
    turn_queue.operate(home, name, "enqueue", steps=2, seconds=60, hours=1)
    row = turn_queue.operate(home, name, "tick")
    assert (row["status"], row["reason"]) == ("blocked", "checkpoint_cannot_migrate")
    assert row["steps_left"] == 2 and row["seconds_left"] == 60 and "reinstall AMAZONIA" in row["next"]
    assert slices == []


def test_the_hub_shows_an_archived_chats_pending_approval(home, successor):
    """The approval row names the archived chat that proposed it."""
    name, entry, _ = successor
    row, = [row for row in hub.snapshot(home.store)["approvals"] if row["id"] == PROPOSAL]
    assert row["archived_chat"] == entry["archive_id"] and row["session"] == name


# An in-flight chat under the current binding; re-judging an interrupted forced archive


def make_current_uncertain(home, key):
    """A current-binding chat whose last step died after an effect intent."""
    agent(home, key, "ollama-local:fixture", []).turn("Hello", max_steps=2)
    state = home.store.get("egin_sessions", key)
    state.update(inflight=True, status="running", local_inflight_step="a" * 32)
    home.store.put("egin_sessions", key, state)
    home.store.put("egin_effect_intents", key, {"step": "a" * 32})


def test_a_current_binding_chat_in_flight_is_archivable_so_nothing_is_stranded(home, successor):
    """It is refused while open, archived by name with a warning, and restored later."""
    name, entry, key = successor
    make_current_uncertain(home, key)
    assert statuses(home.store)[name] == "in_flight_uncertain_current"
    # /resume still treats it as a turn this release runs (Egin recovers it), as before.
    assert chat_resume._cannot_run(home.store, name, key) is None
    with open_interactive(home.store, name, "ollama-local:fixture"):
        with pytest.raises(Blocked, match="already running"):
            archive(home.store, name, yes=True)
    fresh, = archive(home.store, name, yes=True)["archived"]
    assert fresh["migration"] == "in_flight_uncertain_current" and fresh["current"] and not fresh.get("forced")
    assert "this release" in fresh["warning"] and "previous release refuses" in fresh["warning"]
    restore(home.store, entry["archive_id"], yes=True)
    assert home.store.get("interactive_sessions", name)["egin_id"] == entry["egin_checkpoint"]


def test_a_rerun_of_an_interrupted_forced_archive_judges_the_chat_again(home, seeded, monkeypatch):
    """The chat ran (and died in flight) between the two runs."""
    from amazonia.session_registry import uncertain_predecessors
    name, key = "r37-generic-settled", seeded["r37-generic-settled"]
    agent(home, key, "ollama-local:fixture", []).turn("Next?", max_steps=2)
    assert statuses(home.store)[name] == "migrated"
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS)
    with pytest.raises(OSError):
        archive(home.store, name, yes=True, force=True)
    undo()
    pending, = archived(home.store)
    assert pending["forced"] and uncertain_predecessors(home.store, name) == []  # its own entry
    make_current_uncertain(home, key)
    done, = archive(home.store, name, yes=True)["archived"]
    assert done["archive_id"] == pending["archive_id"] and done["migration"] == "in_flight_uncertain_current"
    assert not done["forced"] and "warning" in done and done["in_flight"]["effect_intent_step"] == "a" * 32
    with open_interactive(home.store, name, "ollama-local:fixture") as fresh:
        assert uncertain_predecessors(home.store, name) == [done["archive_id"]]
    _, attention = chat_resume.survey(home.store, name, fresh)
    hint, = [row["state"] for row in attention if row["id"] == done["archive_id"]]
    assert "/work and /resume in this release" in hint and "previous release" not in hint


def test_a_rerun_of_a_forced_archive_refuses_a_chat_that_became_busy(home, seeded, monkeypatch):
    name, key = "r37-generic-settled", seeded["r37-generic-settled"]
    agent(home, key, "ollama-local:fixture", []).turn("Next?", max_steps=2)
    undo = crash_on_put(monkeypatch, home.store, lambda category, value: category == ARCHIVE_MARKERS)
    with pytest.raises(OSError):
        archive(home.store, name, yes=True, force=True)
    undo()
    state = home.store.get("egin_sessions", key)
    home.store.put("egin_sessions", key, {**state, "status": "running"})  # an open turn now
    with pytest.raises(Blocked, match="open or interrupted turn"):
        archive(home.store, name, yes=True, force=True)
    assert home.store.get("interactive_sessions", name) is not None


def test_unreadable_packaged_specs_are_blocked(monkeypatch, tmp_path):
    """A frozen specs file that is not valid JSON text raises Blocked, not a decode error."""
    from amazonia import home_migration
    bad = tmp_path / "previous"
    bad.mkdir()
    (bad / "x.json").write_bytes(b"\xff\xfe not json")
    monkeypatch.setattr(home_migration, "AGENT", tmp_path)
    with pytest.raises(Blocked, match="unreadable"):
        home_migration.frozen_specs(("x.json", "0" * 64))


def test_no_code_task_under_an_archived_name_without_a_chat(home, seeded):
    """The archived chat's task IDs must not be reused before a fresh chat is opened."""
    from amazonia.session_registry import code_task_scope
    archive(home.store, "r37-generic-inflight", yes=True)
    with pytest.raises(Blocked, match="no current chat"):
        code_task_scope(home.store, "r37-generic-inflight")


# A current chat in flight is archived only by name; restore_pending gives the command


def test_a_current_chat_in_flight_is_never_bulk_archived(home, seeded):
    """Only an explicit name archives it, because /resume can still finish the turn."""
    from amazonia.session_status import next_step
    name, key = "r37-generic-settled", seeded["r37-generic-settled"]
    agent(home, key, "ollama-local:fixture", []).turn("Next?", max_steps=2)
    state = home.store.get("egin_sessions", key)
    home.store.put("egin_sessions", key, {**state, "inflight": True, "status": "running",
                                          "local_inflight_step": "b" * 32})
    assert statuses(home.store)[name] == "in_flight_current"
    assert "/resume" in next_step("in_flight_current", name)
    assert "/work" in next_step("in_flight_uncertain_current", name)
    bulk = archive(home.store, "", all_unmigratable=True, include_uncertain=True)
    assert name not in {row["session"] for row in bulk["would_archive"] + bulk["skipped"]}
    entry, = archive(home.store, name, yes=True)["archived"]
    assert entry["migration"] == "in_flight_current" and entry["current"] and "/resume" in entry["warning"]


def test_a_chat_with_an_unfinished_restore_is_given_the_restore_command(home, seeded, monkeypatch):
    """Archiving again is refused, with or without force, naming the restore to finish."""
    name = "pr33-generic-paused"
    entry, = archive(home.store, name, yes=True)["archived"]
    seen, undo = every_write(monkeypatch, home.store, 3)
    with pytest.raises(Crash):
        restore(home.store, entry["archive_id"], yes=True)
    undo()
    for force in (False, True):
        with pytest.raises(Blocked, match=f"--restore {entry['archive_id']} --yes"):
            archive(home.store, name, yes=True, force=force)
