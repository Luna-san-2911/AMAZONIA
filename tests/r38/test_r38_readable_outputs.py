"""R38 P1.6: readable tool outputs (ISO time plus age) with raw records on request.

Presentation only: stored records, fingerprints and the telemetry chain never change.
"""
import copy
import json
import math
import re

from types import SimpleNamespace

import pytest

from amazonia import readable_outputs as ro, telemetry
from amazonia.egin_step import turn_metrics
from amazonia.storage import digest
from amazonia.telemetry import recent_activity, report_event, verify_chain
from amazonia.verification import verification_status

T0 = 1798192800.0  # 2026-12-25T10:00:00Z
ISO0 = "2026-12-25T10:00:00Z"
EPOCH = re.compile(r"(?<![\w.])1\d{9}(?:\.\d+)?(?![\w.])")
ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")


@pytest.fixture
def clock(monkeypatch):
    monkeypatch.setattr(ro, "CLOCK", lambda: T0)
    return T0


# The helper -------------------------------------------------------------------------------

def test_when_formats_iso_utc_and_compact_age():
    assert ro.when(T0, now=T0) == (ISO0, "0s ago")
    assert ro.when(T0 + 0.9, now=T0 + 0.9) == (ISO0, "0s ago")
    assert ro.when(946684800, now=946684860) == ("2000-01-01T00:00:00Z", "1m ago")
    assert ro.when(int(T0), now=T0)[0] == ISO0


@pytest.mark.parametrize("delta, age", [
    (0, "0s ago"), (59.9, "59s ago"), (60, "1m ago"), (3599, "59m ago"), (3600, "1h ago"),
    (7199, "1h ago"), (86399, "23h ago"), (86400, "1d ago"), (5 * 86400 + 3, "5d ago"),
    (400 * 86400, "400d ago")])
def test_age_boundaries(delta, age):
    assert ro.when(T0 - delta, now=T0)[1] == age


@pytest.mark.parametrize("ahead, age", [
    (0.5, "0s ago"), (5, "0s ago"), (6, "in 6s"), (300, "in 5m"), (7200, "in 2h"), (3 * 86400, "in 3d")])
def test_future_times_and_small_clock_skew(ahead, age):
    # A few seconds ahead is clock skew between Home and Remote; later is a real future time.
    assert ro.when(T0 + ahead, now=T0)[1] == age


@pytest.mark.parametrize("value", [None, True, False, "1798192800", math.nan, math.inf, -math.inf,
                                   -1, 0, 20, 946684799.9, 1e20, [T0], {"t": T0}])
def test_invalid_values_are_not_times(value):
    assert ro.when(value, now=T0) is None


def test_clock_is_injectable(clock):
    assert ro.when(T0 - 120) == ("2026-12-25T09:58:00Z", "2m ago")


def test_readable_converts_time_fields_without_mutating_input(clock):
    source = {"observed_at": T0 - 3 * 3600, "size_bytes": 1798192800, "status": "ok",
              "rows": [{"created_at": T0 - 60, "next_review": T0 + 600}, ("x", {"failed_at": T0})],
              "bad_at": "never", "none_at": None, "flag_at": True, "observed_age": "kept"}
    before = copy.deepcopy(source)
    view = ro.readable(source)
    assert source == before
    assert view["observed_at"] == "2026-12-25T07:00:00Z" and view["observed_age"] == "kept"
    assert view["size_bytes"] == 1798192800  # not a time field: untouched
    assert view["rows"][0] == {"created_at": "2026-12-25T09:59:00Z", "created_age": "1m ago",
                               "next_review": "2026-12-25T10:10:00Z", "next_review_age": "in 10m"}
    assert view["rows"][1] == ["x", {"failed_at": ISO0, "failed_age": "0s ago"}]
    assert view["bad_at"] == "never" and view["none_at"] is None and view["flag_at"] is True
    raw = ro.Raw({"observed_at": T0})
    assert ro.readable(raw) is raw


def test_presented_dicts_with_ages_lead_with_as_of(clock):
    def timed(value):
        """Docstring kept."""
        return value
    shown = ro.presented(timed)
    assert shown.__name__ == "timed" and shown.__doc__ == "Docstring kept."
    view = shown({"id": "a", "rows": [{"created_at": T0 - 60}]})
    assert list(view)[0] == "as_of" and view["as_of"] == ISO0
    assert view["rows"] == [{"created_at": "2026-12-25T09:59:00Z", "created_age": "1m ago"}]
    assert shown({"id": "a", "count": 3}) == {"id": "a", "count": 3}  # no ages, no as_of
    assert shown([{"created_at": T0}]) == [{"created_at": ISO0, "created_age": "0s ago"}]
    raw = ro.Raw({"observed_at": T0})
    assert shown(raw) is raw


# Tool outputs ------------------------------------------------------------------------------

def populate(home, remote):
    for index in range(4):
        report_event(home.store, "egin_turn", f"chat-{index:04d}", status="completed",
                     metrics={"model_calls": 2, "context_utilization_pct": 10.5})
    report_event(home.store, "code_task", "repo-1", status="failed", metrics={"wall_seconds": 3.25})
    home.store.put("telemetry_warnings", "w-1", {"kind": "egin_turn", "subject": "chat-9", "event": "completed",
                                                 "status": "audit_unavailable", "error_type": "OSError",
                                                 "observed_at": T0 - 50})
    home.store.put("ssh_verification", "replay", {
        "alias": "host-1", "profile_binding": None, "status": "verified", "stage": "remote_readiness",
        "attempts": 2, "observed_at": T0 - 90, "history": [{"status": "blocked", "observed_at": T0 - 4000}],
        "hosts": [{"host": "host-1", "ready": True, "discovery_observed_at": T0 - 7200}]})
    home.store.put("projects", "repo-1", {"path": "repo", "created_at": T0 - 86400})
    stamp = {"observed_at": T0 - 30, "job": {"submitted_at": T0 - 600, "started_at": T0 - 500}}
    remote.replies.update(status={"profile_observed_at": T0 - 7200}, profile={"profile_observed_at": T0 - 7200},
                          campaign={"id": "c-1", **stamp}, qc_status=stamp, project_status=stamp,
                          input_status={"key": "in-1", "registered_at": T0 - 999})
    body = {"action": "remember", "parameters": {"project": "repo-1", "text": "x"}, "session": "replay"}
    home.store.put("proposals", "p-1", {"id": "p-1", **body, "fingerprint": digest(body), "status": "failed",
                                        "created_at": T0 - 300, "started_at": T0 - 200, "failed_at": T0 - 100,
                                        "error": "boom", "result": {"observed_at": T0 - 150}})


def default_outputs(core_call):
    calls = [("inspect_status", {"scope": scope}) for scope in ("overview", "activity", "evolution")]
    calls += [("inspect_status", {"scope": "host", "host": "host-1"}),
              ("inspect_status", {"scope": "host", "host": "host-1", "key": "verification"}),
              ("inspect_status", {"scope": "input", "host": "host-1", "key": "in-1"})]
    calls += [("inspect_status", {"scope": scope, "host": "host-1", "campaign": "c-1"})
              for scope in ("campaign", "scientific_qc", "autonomous_project")]
    calls += [("action_history", {"scope": "recent"}),
              ("action_history", {"scope": "result", "proposal_id": "p-1"}),
              ("read_context", {"scope": "projects"})]
    return [(name, arguments, *core_call(name, arguments)) for name, arguments in calls]


def test_no_default_output_contains_epoch_numbers(home, remote, core_call, clock):
    populate(home, remote)
    for name, arguments, failed, payload in default_outputs(core_call):
        text = json.dumps(payload, ensure_ascii=False)
        assert not failed, (name, arguments, payload)
        assert EPOCH.findall(text) == [], (name, arguments, text)
    # Every scope that carried a time now shows it as ISO plus age.
    for name, arguments, _, payload in default_outputs(core_call):
        if arguments.get("scope") not in {"evolution", "recent"}:
            text = json.dumps(payload)
            assert ISO.search(text) and " ago" in text, (name, arguments, text)


def test_proposal_receipt_shows_iso_times(home, remote, core_call, clock):
    populate(home, remote)
    failed, receipt = core_call("action_history", {"scope": "result", "proposal_id": "p-1"})
    assert not failed and receipt["result"] == {"observed_at": "2026-12-25T09:57:30Z", "observed_age": "2m ago"}


TURN_METRICS = {"model_calls", "tool_calls", "input_tokens", "output_tokens", "total_tokens", "prompt_tokens",
                "completion_tokens", "context_limit_tokens", "context_input_budget_bytes", "context_bytes",
                "context_utilization_pct", "context_compactions", "context_omitted_observations"}


def real_turn(index):
    """The metric set egin_runtime._reply records for one completed turn."""
    tokens = {"input_tokens": 12000 + index, "output_tokens": 400, "total_tokens": 12400 + index,
              "prompt_tokens": 12000 + index, "completion_tokens": 400}
    size = 50000 + index
    usage = {"limit_tokens": 128000, "input_budget_bytes": 400000, "bytes": size,
             "utilization_pct": round(size * 100 / 400000, 1), "compactions": index // 10,
             "omitted_observations": 2, "pressure": False}
    metrics = turn_metrics({"stats": tokens, "context_usage": usage}, [{"type": "tool_call"}] * 5,
                           dict.fromkeys(tokens, 0), 3)
    assert set(metrics) == TURN_METRICS
    return metrics


@pytest.fixture
def ticking(monkeypatch):
    """Event n is observed at T0 + n - 1; the presentation clock reads T0 + 1h."""
    ticks = iter(range(10000))
    monkeypatch.setattr(telemetry, "time", SimpleNamespace(time=lambda: T0 + next(ticks)))
    monkeypatch.setattr(ro, "CLOCK", lambda: T0 + 3600)


def fill(home, turns, tasks=0):
    for index in range(turns):
        report_event(home.store, "egin_turn", f"chat-{index:04d}",
                     status="failed" if index % 10 == 0 else "completed", metrics=real_turn(index))
    for _ in range(tasks):
        report_event(home.store, "code_task", "repo-1", status="completed",
                     metrics={"wall_seconds": 1.5, "elapsed_seconds": 2.0})


def test_activity_summary_groups_counts_totals_and_states_truncation(home, core_call, ticking):
    fill(home, 40, tasks=3)
    failed, view = core_call("inspect_status", {"scope": "activity"})
    assert not failed and list(view)[:3] == ["as_of", "shown", "summary"]
    assert view["as_of"] == "2026-12-25T11:00:00Z"
    summary = view["summary"]
    assert summary["by_kind"] == {"code_task": {"completed": 3}, "egin_turn": {"completed": 25, "failed": 2}}
    assert summary["subjects"] == {"distinct": 28, "repeated": {"repo-1": 3}, "repeated_omitted": 0}
    turns = summary["metrics"]["egin_turn"]
    # Counters add up over the 27 turns read (13-39); snapshots show max and the newest value.
    assert turns["model_calls"] == {"total": 81, "max": 3} and turns["tool_calls"] == {"total": 135, "max": 5}
    assert turns["prompt_tokens"] == {"total": 324702, "max": 12039}
    assert turns["context_limit_tokens"] == {"latest": 128000, "max": 128000}
    assert turns["context_compactions"] == {"latest": 3, "max": 3}
    assert turns["context_bytes"] == {"latest": 50039, "max": 50039}
    assert turns["context_utilization_pct"] == {"latest": 12.5, "max": 12.5}
    assert all("total" not in turns[name] for name in TURN_METRICS if name.startswith("context_"))
    assert summary["metrics"]["code_task"] == {"elapsed_seconds": {"latest": 2.0, "max": 2.0},
                                               "wall_seconds": {"total": 4.5, "max": 1.5}}
    assert summary["span"] == {"newest_at": "2026-12-25T10:00:42Z", "newest_age": "59m ago",
                               "oldest_at": "2026-12-25T10:00:13Z", "oldest_age": "59m ago"}
    assert view["latest"][0] == {"seq": 43, "kind": "code_task", "subject": "repo-1", "status": "completed",
                                 "observed_at": "2026-12-25T10:00:42Z", "observed_age": "59m ago"}
    assert [row["subject"] for row in view["latest"]][2:5] == ["repo-1", "chat-0039", "chat-0038"]
    assert len(view["latest"]) == 10
    assert "10 of 30" in view["shown"] and "43 in the ledger" in view["shown"] and "key='raw'" in view["shown"]
    assert view["ledger"]["verified"] is True and "events" not in view and "warnings" not in view
    failed, small = core_call("inspect_status", {"scope": "activity", "limit": 2})
    assert len(small["latest"]) == 2 and "summary" not in small and "all 2 events" in small["shown"]


def test_repeated_subjects_beyond_five_are_counted(home, core_call, ticking):
    for subject in range(7):
        for _ in range(2):
            report_event(home.store, "recovery", f"s-{subject}", status="retry")
    failed, view = core_call("inspect_status", {"scope": "activity"})
    assert len(view["summary"]["subjects"]["repeated"]) == 5
    assert view["summary"]["subjects"]["repeated_omitted"] == 2


@pytest.mark.parametrize("turns", [0, 3, 30])
def test_activity_default_is_bounded_and_not_larger_than_raw(home, core_call, ticking, turns):
    fill(home, turns)
    size = {key: len(json.dumps(core_call("inspect_status", {"scope": "activity", "key": key})[1]))
            for key in ("", "raw")}
    assert size[""] <= 6000 and size[""] <= size["raw"], size


def test_activity_rejects_an_unknown_key(core_call):
    failed, error = core_call("inspect_status", {"scope": "activity", "key": "verbose"})
    assert failed and error["code"] == "INVALID_ARGUMENTS" and error["field"] == "key"
    failed, raw = core_call("inspect_status", {"scope": "activity", "key": " RAW "})
    assert not failed and "events" in raw


def test_raw_view_is_the_full_records(home, remote, core_call, clock):
    populate(home, remote)
    failed, raw = core_call("inspect_status", {"scope": "activity", "key": "raw"})
    expected = {**recent_activity(home.store, limit=30), "ssh_verification": verification_status(home, "replay")}
    assert not failed and raw == json.loads(json.dumps(expected))
    assert all(isinstance(row["observed_at"], float) and len(row["hash"]) == 64 for row in raw["events"])
    failed, default = core_call("inspect_status", {"scope": "activity"})
    assert "key='raw'" in default["shown"] and "events" not in default and len(default["latest"]) == 5
    warning = default["warnings"]["latest"][0]
    assert default["warnings"]["read"] == 1 and warning["observed_at"] == "2026-12-25T09:59:10Z"


def test_readable_outputs_leave_stored_records_unchanged(home, remote, core_call, clock):
    populate(home, remote)
    tables = ("telemetry_events", "telemetry", "telemetry_warnings", "proposals", "ssh_verification", "projects")
    before = {table: copy.deepcopy(home.store.items(table)) for table in tables}
    proposal = copy.deepcopy(home.store.get("proposals", "p-1"))
    outputs = default_outputs(core_call)
    outputs.append(core_call("inspect_status", {"scope": "activity", "key": "raw"}))
    assert ISO0[:10] in json.dumps(outputs)
    assert {table: home.store.items(table) for table in tables} == before
    saved = home.store.get("proposals", "p-1")
    assert saved == proposal and saved["created_at"] == T0 - 300
    body = {key: saved[key] for key in ("action", "parameters", "session")}
    assert saved["fingerprint"] == digest(body)
    assert verify_chain(home.store)["events"] == 5
