"""R38 Stage A: context preparation (P1.4) on synthetic checkpoints.

Message shapes match recorded Home checkpoints: assistant messages carry
``reasoning_content`` and ``tool_calls``; Egin nudges are user-role messages with an
``egin_*`` marker key. No model or Egin process is involved. Plain tests are guards
that hold today; xfail tests are P1.4 targets.
"""
import importlib.util
import json
from pathlib import Path

import pytest

from amazonia.context_window import prepare_step
from amazonia.storage import Store, canonical

NUDGE = "Fixture harness note: the last reply had no message and no tool call."


def nudge(key="egin_empty_nudge", text=NUDGE):
    return {"role": "user", "content": text, key: True}


def exchange(index, size=40, reasoning="fixture reasoning", calls=1):
    """One assistant turn with `calls` tool calls and their results (dropped only as a unit)."""
    ids = [f"call-{index}-{n}" for n in range(calls)]
    request = {"role": "assistant", "content": "", "reasoning_content": reasoning, "tool_calls": [
        {"id": call_id, "type": "function", "function": {
            "name": "amazonia__inspect_status",
            "arguments": json.dumps({"scope": "campaign", "host": "host-1", "campaign": call_id})}}
        for call_id in ids]}
    return [request, *({"role": "tool", "tool_call_id": call_id,
                        "content": json.dumps({"campaign": call_id, "state": "RUNNING",
                                               "log": "step progress line " * size})} for call_id in ids)]


def state_with(messages, pending=None):
    return {"id": "fixture", "messages": messages, "events": [], "stats": {}, "pending_message": pending}


def prepare(tmp_path, state, budget=200_000):
    return prepare_step(Store(tmp_path / "state"), "fixture", state, (32768, budget), "fixture")["messages"]


def last_real_user(rows):
    return max(i for i, row in enumerate(rows) if row.get("role") == "user"
               and not any(isinstance(k, str) and k.startswith("egin_") for k in row))


def reasoning_state():
    old = [{"role": "system", "content": "fixture system prompt"},
           {"role": "user", "content": "Request one list the projects"},
           *exchange(1, reasoning="OLD-REASONING-ONE"),
           {"role": "assistant", "content": "", "reasoning_content": "OLD-REASONING-ONLY"},
           {"role": "assistant", "content": "No projects yet.", "reasoning_content": "OLD-REASONING-TWO"},
           {"role": "user", "content": "Request two check the campaign"}]
    chain = [*exchange(2, reasoning="CHAIN-REASONING-ONE"),
             {"role": "assistant", "content": "", "reasoning_content": "CHAIN-REASONING-ONLY"},
             nudge(), *exchange(3, reasoning="CHAIN-REASONING-TWO")]
    return state_with(old + chain)


def test_current_chain_keeps_its_reasoning_and_old_replies(tmp_path):
    text = json.dumps(prepare(tmp_path, reasoning_state()))
    assert "No projects yet." in text and "Request one list the projects" in text
    # A nudge is not a real user message: the whole chain after request two keeps its reasoning.
    for marker in ("CHAIN-REASONING-ONE", "CHAIN-REASONING-ONLY", "CHAIN-REASONING-TWO"):
        assert marker in text


@pytest.mark.xfail(strict=True, reason="R38 P1.4a: strip reasoning before the last real user message")
def test_reasoning_is_stripped_before_the_last_real_user_message(tmp_path):
    rows = prepare(tmp_path, reasoning_state())
    before = rows[:last_real_user(rows)]
    assert [row["reasoning_content"] for row in before if row.get("reasoning_content")] == []


@pytest.mark.xfail(strict=True, reason="R38 P1.4a: a new user request strips the finished turn's reasoning")
def test_new_request_strips_all_previous_reasoning(tmp_path):
    state = reasoning_state()
    state["pending_message"] = "Request three summarize"
    assert [row["reasoning_content"] for row in prepare(tmp_path, state) if row.get("reasoning_content")] == []


@pytest.mark.xfail(strict=True, reason="R38 P1.4a: stripping leaves no empty assistant rows")
def test_reasoning_only_reply_is_dropped_or_made_valid(tmp_path):
    rows = prepare(tmp_path, reasoning_state())
    empty = [row for row in rows[:last_real_user(rows)] if row.get("role") == "assistant"
             and not row.get("content") and not row.get("tool_calls")]
    assert empty == []


REQUESTS = ["Request one list the projects", "Request two check the campaign",
            "Request three watch campaign progress until it settles"]


def long_session(tmp_path, budget, size, nudges):
    """200 exchanges in ONE turn, with multi-call exchanges and nudges inside the chain."""
    store = Store(tmp_path / "state")
    messages = [{"role": "system", "content": "fixture system prompt"}]
    for request in REQUESTS[:2]:
        messages += [{"role": "user", "content": request}, {"role": "assistant", "content": "Done."}]
    state = state_with(messages + [{"role": "user", "content": REQUESTS[2]}])
    state["task"] = {"pending": ["fixture_pending_criterion"],
                     "evidence": [f"receipt-fixture-{n}" for n in range(3)]}
    for index in range(1, 201):
        new = exchange(index, size=size, calls=2 if index % 7 == 0 else 1)
        if index in nudges:
            new.append(nudge())
        # Egin returns the prepared messages plus the new exchange, as in EginSession.turn.
        state["messages"] = state["messages"] + new
        rows = prepare_step(store, "fixture", state, (32768, budget), "fixture")["messages"]
        yield index, new, rows, state


def orphans(rows):
    called, answered, problems = set(), set(), []
    for row in rows:
        for call in row.get("tool_calls") or []:
            called.add(call["id"])
        if row.get("role") == "tool":
            if row.get("tool_call_id") not in called:
                problems.append(("result-without-call", row.get("tool_call_id")))
            answered.add(row.get("tool_call_id"))
    return problems + [("call-without-result", c) for c in called - answered]


# Today a nudge resets the tail like a user message, so the excerpted session nudges late.
SESSIONS = pytest.mark.parametrize("budget,size,nudges", [
    (24_000, 30, {50, 100, 150, 200}), (380_000, 150, {195})], ids=["small-budget", "excerpted-results"])


@SESSIONS
def test_long_session_stays_within_budget_and_keeps_requests(tmp_path, budget, size, nudges):
    compacted = False
    for index, _, rows, state in long_session(tmp_path, budget, size, nudges):
        text = json.dumps(rows, ensure_ascii=False)
        assert len(canonical(rows)) <= budget, index
        assert orphans(rows) == [], index
        assert all(request in text for request in REQUESTS), index
        compacted = compacted or state["context_usage"]["compactions"] > 0
        if compacted:
            assert "fixture_pending_criterion" in text and "receipt-fixture-2" in text, index
    assert state["context_usage"]["compactions"] >= (3 if budget < 100_000 else 1)


@pytest.mark.xfail(strict=True, reason="R38 P1.4b: progressive compaction keeps the current tool chain")
@SESSIONS
def test_long_session_keeps_the_latest_exchange(tmp_path, budget, size, nudges):
    lost = []
    for index, new, rows, _ in long_session(tmp_path, budget, size, nudges):
        ids = {row.get("tool_call_id") for row in rows if row.get("role") == "tool"}
        if not {row["tool_call_id"] for row in new if row.get("role") == "tool"} <= ids:
            lost.append(index)
    assert lost == []


def nudge_keys():
    path = Path(__file__).resolve().parents[2] / "scripts" / "r38_metrics.py"
    spec = importlib.util.spec_from_file_location("r38_metrics_nudges", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return sorted(module.NUDGES)


@pytest.mark.xfail(strict=True, reason="R38 P1.4c: egin_* user-role messages are not user requests")
@pytest.mark.parametrize("key", nudge_keys())
def test_nudge_is_not_kept_as_a_user_request(tmp_path, key):
    text = f"Fixture harness note for {key}."
    state = state_with([{"role": "system", "content": "fixture system prompt"},
                        {"role": "user", "content": "Request one check the campaign"},
                        *exchange(1, size=600), nudge(key, text), *exchange(2, size=600),
                        {"role": "assistant", "content": "Campaign is running."},
                        {"role": "user", "content": "Request two summarize"}])
    rows = prepare(tmp_path, state, budget=24_000)
    assert state["context_usage"]["compactions"] >= 1
    assert "Request one check the campaign" in json.dumps(rows)
    # The nudge may survive only in its own marked row: never as a plain user request or in the
    # compaction capsule (an unmarked assistant row), where it would read as a user request.
    carriers = [row for row in rows if text in json.dumps(row, ensure_ascii=False)]
    assert all(key in row for row in carriers), carriers
