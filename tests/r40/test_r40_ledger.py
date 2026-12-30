"""R40 P2: the deterministic task ledger is bounded, tolerant of old state and content-derived."""
import json

import pytest

from amazonia.storage import canonical
from amazonia.task_ledger import MAX_BYTES, ledger


def state(**extra):
    base = {"anchors": ["Request one: review the campaign", "Request two: summarise failures"],
            "task": {"pending": ["criterion-a"], "evidence": ["receipt-1", "receipt-2"]},
            "messages": [{"role": "assistant", "content": "Plan: run the QC step, then report."}],
            "events": [{"type": "tool_call", "call_id": "1", "tool": "amazonia__inspect_status"},
                       {"type": "tool_result", "call_id": "1",
                        "output": 'error: {"error": {"code": "PERMISSION_DENIED"}}'}],
            "context_usage": {"utilization_pct": 41.5, "compactions": 2, "pressure": False},
            "slices": 3}
    base.update(extra)
    return base


def test_ledger_collects_objective_done_pending_failures_plan_slices_context():
    found = ledger(state())
    assert found["objective"] == ["Request one: review the campaign", "Request two: summarise failures"]
    assert found["done"] == ["receipt-1", "receipt-2"] and found["pending"] == ["criterion-a"]
    assert found["failures"] == ["inspect_status:PERMISSION_DENIED"]
    assert found["last_plan"].startswith("Plan: run the QC step")
    assert found["slices"] == 3 and found["context"]["compactions"] == 2


def test_ledger_is_deterministic():
    assert canonical(ledger(state())) == canonical(ledger(state()))


def test_ledger_stays_bounded_with_huge_inputs():
    huge = state(anchors=[f"request {n} " + "x" * 5000 for n in range(60)],
                 task={"pending": ["p" * 900] * 50, "evidence": ["e" * 900] * 50},
                 messages=[{"role": "assistant", "content": "plan " * 10_000}],
                 events=[{"type": "tool_result", "call_id": n, "output": "error: " + "{" * 100} for n in range(500)])
    found = ledger(huge)
    assert len(canonical(found)) <= MAX_BYTES
    assert found["objective"][0].startswith("request 0 ")  # the first request survives
    assert all(len(item) <= 300 for item in found["objective"])


@pytest.mark.parametrize("bad", [None, {}, {"anchors": "x", "task": [], "events": 5, "messages": {"a": 1}},
                                 {"task": {"pending": "p", "evidence": [1, None]}, "context_usage": "z",
                                  "events": [None, "s", {"type": "tool_result", "output": 4}], "slices": -1}])
def test_ledger_never_raises_on_malformed_state(bad):
    found = ledger(bad)
    assert isinstance(found, dict) and len(canonical(found)) <= MAX_BYTES
    json.dumps(found)


def test_old_state_without_anchors_uses_the_last_request_and_pending_message():
    old = {"messages": [{"role": "user", "content": "Old request"},
                        {"role": "user", "content": "Note", "egin_empty_nudge": True}],
           "pending_message": "New request"}
    assert ledger(old)["objective"] == ["Old request", "New request"]


def test_explicit_requests_override_the_state():
    assert ledger(state(), requests=["only this"])["objective"] == ["only this"]
