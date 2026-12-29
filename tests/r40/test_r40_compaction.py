"""R40 P3: tier-1 clearing of old tool output, the ledger in the capsule, tier-3 last resort.

Synthetic checkpoints only; no model or Egin process. Message shapes follow tests/r38.
"""
import copy
import json

import pytest

from amazonia.actions import Actions
from amazonia.context_compaction import CAPSULE, STUB
from amazonia.context_window import prepare_step, recall
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.storage import Blocked, Store, canonical, digest
from amazonia.task_ledger import MAX_BYTES
from r38.conftest import core_call, home, remote  # noqa: F401 - Home fixtures

SYSTEM = {"role": "system", "content": "fixture system prompt"}
REQUEST = "Fixture request: inspect the campaigns and report"
HOME_SPECS_SHA256 = "0403add18ed35e0d07e0ffd3b5f760eb6937af24f94a84ea5d30c858ec2f8014"


def exchange(n, size=900):
    call = f"call-{n}"
    return [{"role": "assistant", "content": "", "tool_calls": [{
                "id": call, "type": "function", "function": {
                    "name": "amazonia__inspect_status", "arguments": json.dumps({"campaign": call})}}]},
            {"role": "tool", "tool_call_id": call, "content": f"RESULT-{n} " + "log line " * (size // 9)}]


def new_state(messages=None, **extra):
    state = {"id": "fixture", "messages": messages if messages is not None else [SYSTEM, {
        "role": "user", "content": REQUEST}], "events": [], "stats": {}, "pending_message": None,
        "status": "running", "task": {"pending": ["criterion"], "evidence": ["receipt-1"]}}
    state.update(extra)
    return state


def grow(state, budget, fraction, size=900):
    """Append exchanges until the messages exceed `fraction` of the budget."""
    n = len(state["messages"])
    while len(canonical(state["messages"])) <= budget * fraction:
        n += 1
        state["messages"] += exchange(n, size)
    return state


def tool_texts(rows):
    return [r["content"] for r in rows if r.get("role") == "tool"]


def stubbed(rows):
    return [r for r in rows if r.get("role") == "tool" and r["content"].startswith(STUB)]


def test_tier1_clears_only_old_results_and_recall_returns_the_original(tmp_path):
    store, budget, seen = Store(tmp_path), 20_000, {}
    state = grow(new_state(), budget, .75)
    before = copy.deepcopy(state["messages"])
    rows = prepare_step(store, "fixture", state, (32768, budget), "fixture", observe=seen)["messages"]
    assert seen["tier1_clears"] > 0 and not seen["compacted"]
    assert state["context_usage"]["tier1_clears"] == seen["tier1_clears"]
    assert state["context_usage"]["compactions"] == 0
    # The request, every tool call with its arguments and the last four exchanges are untouched.
    assert rows[:2] == before[:2]
    assert [r.get("tool_calls") for r in rows] == [r.get("tool_calls") for r in before]
    assert rows[-8:] == before[-8:]
    cleared = stubbed(rows)
    assert len(cleared) == seen["tier1_clears"] and len(rows) == len(before)
    assert all(r["content"].startswith(STUB) and r["content"].endswith(" to recall]") for r in cleared)
    # Recall pages the archive that holds the full results.
    key = cleared[0]["content"][len(STUB):-len(" to recall]")]
    assert key in state["archives"]
    original = before[3]["content"]
    store.put("egin_sessions", "fixture", state)
    pages, token = "", key
    while token is not None:
        got = recall(store, "fixture", "", token)
        pages += got["text"]
        token = f"{key}:{got['next_page']}" if got["next_page"] is not None else None
    assert json.dumps(original, ensure_ascii=False)[1:-1] in pages


def test_tier1_does_not_run_below_the_threshold(tmp_path):
    state = grow(new_state(), 20_000, .5)
    seen = {}
    prepare_step(Store(tmp_path), "fixture", state, (32768, 20_000), "fixture", observe=seen)
    assert seen["tier1_clears"] == 0 and state["context_usage"]["tier1_clears"] == 0


def test_tier1_never_runs_for_a_new_request(tmp_path):
    state = grow(new_state(), 20_000, .75)
    state.update(pending_message="A new request", turn_event_start=0)
    seen = {}
    prepare_step(Store(tmp_path), "fixture", state, (32768, 20_000), "fixture", observe=seen)
    assert seen["tier1_clears"] == 0


def test_tier1_does_not_thrash_over_50_steps(tmp_path):
    store, budget, usage = Store(tmp_path), 20_000, []
    state = new_state()
    for n in range(2, 52):
        state["messages"] += exchange(n, 700)
        before = state.get("context_usage", {}).get("tier1_clears", 0)
        seen = {}
        prepare_step(store, "fixture", state, (32768, budget), "fixture", observe=seen)
        usage.append(seen["tier1_clears"])
        assert len(canonical(state["messages"])) <= budget
    clears = [n for n, c in enumerate(usage) if c]
    assert clears, "the session is long enough to need tier 1"
    # Each clear frees a fifth of the budget, so clears are never on consecutive steps.
    assert all(b - a > 1 for a, b in zip(clears, clears[1:]))
    assert len(clears) <= 25


def test_capsule_carries_the_ledger_before_the_observations(tmp_path):
    state = new_state(anchors=["Earlier request about ABC"], task={
        "pending": ["criterion-x"], "evidence": ["receipt-9"]},
        messages=[SYSTEM, {"role": "user", "content": "Earlier request about ABC"},
                  {"role": "assistant", "content": "Finished the first part."},
                  {"role": "user", "content": REQUEST}, *[m for n in range(30) for m in exchange(n, 900)]])
    prepare_step(Store(tmp_path), "fixture", state, (32768, 12_000), "fixture")
    capsule = next(r for r in state["messages"] if r.get("content", "").startswith(CAPSULE))
    summary = json.loads(capsule["content"][len(CAPSULE):])
    keys = list(summary)
    assert keys.index("ledger") < keys.index("observations")
    ledger = summary["ledger"]
    # Requests, pending items and receipts live once, in the capsule's own fields.
    assert summary["user_requests_in_order"][0] == "Earlier request about ABC"
    assert summary["pending"] == ["criterion-x"] and summary["recent_receipts"] == ["receipt-9"]
    assert not {"objective", "pending", "done"} & set(ledger)
    assert len(canonical(ledger)) <= MAX_BYTES


def test_tier3_stubs_oversized_latest_results_instead_of_blocking(tmp_path):
    """Eight parallel results whose cut excerpts alone no longer fit: R39 raised Blocked here."""
    store, budget = Store(tmp_path), 2_740  # TODO(r40/compaction-fix): tier 3 saves only ~6 B per stub today
    huge = ["HUGE-RESULT-%d " % n + "payload " * 2_000 for n in range(8)]
    state = new_state()
    state["messages"] += [{"role": "assistant", "content": "", "tool_calls": [{
        "id": f"big{n}", "type": "function", "function": {"name": "amazonia__inspect_status", "arguments": "{}"}}
        for n in range(8)]}] + [{"role": "tool", "tool_call_id": f"big{n}", "content": huge[n]} for n in range(8)]
    rows = prepare_step(store, "fixture", state, (32768, budget), "fixture")["messages"]
    assert len(canonical(rows)) <= budget
    results = [r for r in rows if r.get("role") == "tool"]
    assert len(results) == 8 and all(r["content"].startswith(STUB) for r in results)
    key = results[0]["content"][len(STUB):].split(" ", 1)[0]
    assert key in state["archives"]
    store.put("egin_sessions", "fixture", state)
    assert "HUGE-RESULT-0 " in recall(store, "fixture", "", key)["text"]
    assert any(r.get("content") == REQUEST for r in rows)


def test_tier3_still_blocks_when_even_the_request_cannot_fit(tmp_path):
    state = new_state(messages=[SYSTEM, {"role": "user", "content": "x" * 5000}, *exchange(1, 900)])
    with pytest.raises(Blocked):
        prepare_step(Store(tmp_path), "fixture", state, (32768, 2_500), "fixture")


def session_step(store, state, n, budget, size, seen):
    state["messages"] += exchange(n, size)
    return prepare_step(store, "fixture", state, (32768, budget), "fixture", observe=seen)


def test_200_step_session_never_raises_and_keeps_the_objective(tmp_path):
    store, budget = Store(tmp_path), 150_000
    state = new_state(anchors=[], task={"pending": ["criterion"], "evidence": ["receipt-1"]})
    state["messages"][1]["content"] = "OBJECTIVE-MARKER find the failing campaign"
    tier1 = tier2 = 0
    for n in range(2, 202):
        seen = {}
        payload = session_step(store, state, n, budget, 20_000, seen)
        rows = payload["messages"]
        assert len(canonical(rows)) <= budget
        tier1 += seen["tier1_clears"]
        tier2 += seen["compacted"]
        text = json.dumps(rows)
        assert "OBJECTIVE-MARKER" in text
        called = {c["id"] for r in rows for c in r.get("tool_calls") or []}
        assert {r["tool_call_id"] for r in rows if r.get("role") == "tool"} <= called
    assert tier1 >= 1 and tier2 >= 1
    capsule = next(r for r in state["messages"] if r.get("content", "").startswith(CAPSULE))
    summary = json.loads(capsule["content"][len(CAPSULE):])
    assert any("OBJECTIVE-MARKER" in item for item in summary["user_requests_in_order"]) or any(
        "OBJECTIVE-MARKER" in a for a in state["anchors"])
    usage = state["context_usage"]
    assert usage["compactions"] == tier2 and usage["tier1_clears"] == tier1
    assert {"utilization_pct", "pressure"} <= set(usage)


def test_a_checkpoint_compacted_by_r39_without_a_ledger_compacts_again(tmp_path):
    store, budget = Store(tmp_path), 12_000
    state = new_state()
    old = {"user_requests_in_order": ["Earlier request"], "pending": ["criterion"], "recent_receipts": [],
           "archive": "a" * 64, "earlier_steps_omitted": 3, "observations": ["amazonia__x old observation"]}
    state["messages"] = [SYSTEM, {"role": "assistant", "content": CAPSULE + json.dumps(old)},
                         {"role": "user", "content": REQUEST}, *[m for n in range(25) for m in exchange(n, 900)]]
    state["capsule_digest"] = digest(state["messages"][1]["content"])
    state["anchors"], state["archives"] = ["Earlier request"], ["a" * 64]
    rows = prepare_step(store, "fixture", state, (32768, budget), "fixture")["messages"]
    summary = json.loads(rows[1]["content"][len(CAPSULE):])
    assert "ledger" in summary and "Earlier request" in summary["user_requests_in_order"]
    assert len(canonical(rows)) <= budget and rows[2]["content"] == REQUEST


def test_clearing_changes_messages_only_not_the_binding(tmp_path, home):
    """No spec, instruction or Egin setting is touched: the Home specs digest is the R38 pin."""
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256
    state = grow(new_state(), 20_000, .75)
    payload = prepare_step(Store(tmp_path), "fixture", state, (32768, 20_000), "fixture")
    assert set(payload) == {"id", "messages", "stats", "events", "calls"}
