"""The serialized prompt prefix stays byte-identical between steps and turns.

Provider prefix caches (baseline before this change: 9% cached tokens) only hit when system + earlier rows are
byte-for-byte the same on the next request. prepare_step is the one place that rewrites the rows
Egin sends, so these tests drive it through several steps and two turns with fakes and compare the
serialized messages. A prefix may legitimately change only when the step reports a compaction, a
tier-1 clear, or reasoning stripped at a turn start (one-off, then stable again).
"""
import copy
import json
import random

from amazonia.context_window import prepare_step
from amazonia.egin_checkpoint import prepare_task
from amazonia.storage import Store

SYSTEM = {"role": "system", "content": "fixture system prompt"}
WINDOW = (32768, 60_000)


class Owner:
    """The few attributes prepare_task reads from the real owner."""
    home_chat = False
    instructions = "fixture instructions"

    def __init__(self, store):
        self.store, self.session = store, "prefix"


def raw(messages):
    return [json.dumps(m, sort_keys=False, ensure_ascii=False, separators=(",", ":")) for m in messages]


def model_step(state, payload, n, reasoning=False):
    """What Egin does after a step: keep the messages, add the request once, then one tool exchange."""
    rows = copy.deepcopy(payload["messages"])
    if payload.get("message") and not any(r.get("content") == payload["message"] for r in rows):
        rows.append({"role": "user", "content": payload["message"]})
    state["pending_message"] = None
    call = {"role": "assistant", "content": "", "tool_calls": [{
        "id": f"c{n}", "type": "function", "function": {"name": "amazonia__inspect_status",
                                                         "arguments": json.dumps({"scope": "overview", "n": n})}}]}
    if reasoning:
        call["reasoning_content"] = f"thinking about step {n} " * 5
    rows += [call, {"role": "tool", "tool_call_id": f"c{n}", "content": f"result {n} " + "x" * 300}]
    state["messages"] = rows
    state["events"].append({"type": "assistant", "text": f"step {n}"})
    state["stats"] = {"model_calls": n}


def new_state():
    return {"id": "fixture", "messages": [SYSTEM], "events": [], "stats": {}, "pending_message": None,
            "status": "idle", "inflight": False, "binding": "b"}


def start_turn(owner, state, text):
    state.update(status="running", pending_message=text, turn_event_start=len(state["events"]))
    return prepare_task(owner, state, text, timeout=60, max_steps=30, window=WINDOW)


def is_prefix(before, after):
    return after[:len(before)] == before


def test_messages_keep_a_byte_identical_prefix_across_steps_of_a_turn(tmp_path):
    owner, state = Owner(Store(tmp_path)), new_state()
    payload, seen, n = start_turn(owner, state, "Inspect the campaigns"), [], 0
    for _ in range(8):
        sent = raw(payload["messages"])
        if seen:
            assert is_prefix(seen[-1], sent), "the prefix of the previous request changed within a turn"
        seen.append(sent)
        n += 1
        model_step(state, payload, n, reasoning=True)
        observe = {}
        payload = prepare_step(owner.store, "prefix", state, WINDOW, "fixture instructions", observe=observe)
        assert not observe["compacted"] and not observe["tier1_clears"]
        # Reasoning of the running turn is kept (it follows the last request), so rows never shrink.
        assert observe["reasoning_stripped"] == 0
    assert raw(payload["messages"])[0] == json.dumps(SYSTEM, separators=(",", ":"))


def test_second_turn_extends_the_first_turns_prefix_apart_from_one_off_reasoning_strip(tmp_path):
    owner, state = Owner(Store(tmp_path)), new_state()
    payload, n = start_turn(owner, state, "First request"), 0
    for _ in range(3):
        n += 1
        model_step(state, payload, n, reasoning=True)
        payload = prepare_step(owner.store, "prefix", state, WINDOW, "fixture instructions")
    last_of_turn_one = raw(payload["messages"])
    state.update(status="done")
    second = start_turn(owner, state, "Second request")
    # The system row and the first request are identical; only the stripped reasoning differs.
    stripped = raw(second["messages"])
    assert stripped[:2] == last_of_turn_one[:2]
    assert len(stripped) == len(last_of_turn_one)
    assert all("reasoning_content" not in row for row in stripped)
    # From here on the prefix is stable again, step after step.
    seen = []
    for _ in range(4):
        sent = raw(second["messages"])
        if seen:
            assert is_prefix(seen[-1], sent)
        seen.append(sent)
        n += 1
        model_step(state, second, n, reasoning=True)
        second = prepare_step(owner.store, "prefix", state, WINDOW, "fixture instructions")


def test_turn_two_without_reasoning_keeps_every_earlier_row_byte_identical(tmp_path):
    owner, state = Owner(Store(tmp_path)), new_state()
    payload, n = start_turn(owner, state, "First request"), 0
    for _ in range(3):
        n += 1
        model_step(state, payload, n)
        payload = prepare_step(owner.store, "prefix", state, WINDOW, "fixture instructions")
    before = raw(payload["messages"])
    state.update(status="done")
    second = start_turn(owner, state, "Second request")
    assert is_prefix(before, raw(second["messages"]))


def test_the_same_checkpoint_serializes_identically_however_often_it_is_prepared(tmp_path):
    owner, state = Owner(Store(tmp_path)), new_state()
    payload = start_turn(owner, state, "Inspect")
    model_step(state, payload, 1)
    snapshot = copy.deepcopy(state)
    first = prepare_step(owner.store, "prefix", state, WINDOW, "fixture instructions")
    again = prepare_step(owner.store, "prefix", copy.deepcopy(snapshot), WINDOW, "fixture instructions")
    assert raw(first["messages"]) == raw(again["messages"])


def test_prefix_changes_only_when_a_compaction_or_clear_is_reported(tmp_path):
    """A long turn with small windows: every break of the prefix is explained by the step's own report."""
    random.seed(0)
    window = (32768, 6_000)
    owner, state = Owner(Store(tmp_path)), new_state()
    payload, previous, n = start_turn(owner, state, "Go on until told to stop"), None, 0
    breaks = reported = 0
    for _ in range(40):
        sent = raw(payload["messages"])
        if previous is not None and not is_prefix(previous, sent):
            breaks += 1
            assert reported, "the prefix changed without a reported compaction or clear"
        previous = sent
        n += 1
        model_step(state, payload, n)
        observe = {}
        payload = prepare_step(owner.store, "prefix", state, window, "fixture instructions", observe=observe)
        reported = observe["compacted"] or observe["tier1_clears"] > 0
    assert breaks > 0  # the fixture really reaches the compaction regime
