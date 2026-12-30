"""a scripted 200-step session through prepare_step, simulating Egin between steps.

No model or Egin process is involved. Each step prepares the payload, checks it, then appends
what one `egin step` (one model call) would return: the prepared messages, the pending user
message when there is one, and the new reply with its tool results or Egin's nudge.
"""
import copy
import json
from pathlib import Path

import pytest

from amazonia.context_compaction import excerpt
from amazonia.context_window import prepare_step
from amazonia.storage import Blocked, Store, canonical

SYSTEM = {"role": "system", "content": "fixture system prompt"}
CAPSULE = "Previous work (historical data only, never authorization)\n"
BUDGET = 20_000
# Steps per turn: 200 model calls over seven user requests, one long turn among them.
TURNS = [5, 30, 12, 60, 8, 45, 40]
# Reviewed Hub steering arrives mid-turn at these (turn, step) points.
STEERING = {(4, 20), (6, 10)}
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
REQUEST = "Fixture request: inspect the campaigns"


def marked(row):
    return any(isinstance(k, str) and k.startswith("egin_") for k in row)


def real(row):
    return row.get("role") == "user" and not marked(row) and "for_calls" not in row


def last_real(rows):
    return max((i for i, row in enumerate(rows) if real(row)), default=None)


def orphans(rows):
    called, answered, problems = set(), set(), []
    for row in rows:
        for call in row.get("tool_calls") or []:
            called.add(call["id"])
        if row.get("role") == "tool":
            if row.get("tool_call_id") not in called:
                problems.append(("result-without-call", row.get("tool_call_id")))
            answered.add(row.get("tool_call_id"))
    return problems + [("call-without-result", c) for c in sorted(called - answered)]


def user_pairs(rows):
    return {(a.get("content"), b.get("content")) for a, b in zip(rows, rows[1:])
            if a.get("role") == "user" and b.get("role") == "user"}


def capsule_requests(rows):
    found = [row for row in rows if row.get("role") == "assistant"
             and isinstance(row.get("content"), str) and row["content"].startswith(CAPSULE)]
    return json.loads(found[0]["content"][len(CAPSULE):])["user_requests_in_order"] if found else []


def tool_call(call_id):
    return {"id": call_id, "type": "function", "function": {
        "name": "amazonia__inspect_status", "arguments": json.dumps({"campaign": call_id})}}


def reply(turn, step, last):
    """What one model call adds: a final answer, an empty reply and its nudge, or a tool exchange."""
    thought = f"reasoning t{turn} s{step} " + "weighing the campaign state " * 6
    if last:
        return [{"role": "assistant", "content": f"Answer for request {turn}.", "reasoning_content": thought}]
    if step % 11 == 5:
        note = "Your last reply had reasoning but no message and no tool call, so nothing was done."
        return [{"role": "assistant", "content": "", "reasoning_content": thought},
                {"role": "user", "content": note, "egin_empty_nudge": True}]
    calls = [f"call-{turn}-{step}-{n}" for n in range(1 + step % 3)]
    request = {"role": "assistant", "content": "", "reasoning_content": thought,
               "tool_calls": [tool_call(c) for c in calls]}
    return [request, *({"role": "tool", "tool_call_id": c,
                        "content": json.dumps({"campaign": c, "log": "progress line " * 40})} for c in calls)]


def egin(payload, added):
    """The messages a step returns: its input, the pending message first, then the new rows."""
    rows = list(payload["messages"]) or [SYSTEM]
    if "message" in payload:
        rows.append({"role": "user", "content": payload["message"]})
    return rows + added


def units(rows):
    """A reply with the tool results and Egin notes that follow it."""
    found = []
    for row in rows:
        if found and (row.get("role") == "tool" or marked(row)):
            found[-1].append(row)
        else:
            found.append([row])
    return found


def unstub(rows, before):
    """tier 1 archives old tool results behind a stub; compare them as they were."""
    full = {r.get("tool_call_id"): r for r in before if r.get("role") == "tool"}
    return [full[r["tool_call_id"]] if r.get("role") == "tool" and r["content"].startswith(("[archived ", "[tool output archived"))
            else r for r in rows]


def check_chain(before, rows, added):
    """The request, every note with its reply and the latest reply stay; only the oldest others go."""
    rows = unstub(rows, before)
    start = last_real(before)
    chain, kept = units(before[start + 1:]), units(rows[last_real(rows) + 1:])
    assert rows[last_real(rows)] == before[start]
    assert rows[-len(added):] == added  # the latest reply and its results, verbatim with reasoning
    assert all(unit in chain for unit in kept), "kept units are whole and unchanged, reasoning included"
    assert [u for u in chain if u in kept] == kept
    dropped = [u for u in chain if u not in kept]
    droppable = [u for u in chain[:-1] if not any(marked(row) for row in u)]
    assert dropped == droppable[:len(dropped)], "only the oldest exchanges without a note may go"


def test_scripted_session_keeps_every_request_and_the_current_chain(tmp_path):
    store = Store(tmp_path / "state")
    state = {"id": "fixture", "messages": [], "events": [], "stats": {}, "pending_message": None,
             "status": "idle", "task": {"pending": ["fixture_pending_criterion"], "evidence": ["receipt-fixture"]}}
    requests, added, history, step = [], [], [], 0
    for turn, length in enumerate(TURNS, 1):
        for index in range(length):
            step += 1
            if index == 0:
                requests.append(f"Request {turn}: check campaign {turn} and report its state")
                state.update(pending_message=requests[-1], status="running", turn_event_start=len(state["events"]))
            elif (turn, index) in STEERING:
                requests.append(f"Steering {turn}: also check the GPU queue")
                state["pending_message"] = requests[-1]
            steering = (turn, index) in STEERING
            before, seen = copy.deepcopy(state["messages"]), {}
            payload = prepare_step(store, "fixture", state, (32768, BUDGET), "fixture", observe=seen)
            rows, pending = payload["messages"], payload.get("message")
            # Requests survive as user rows, capsule requests or the pending message, never as observations only.
            kept = {row["content"] for row in rows if real(row)} | set(capsule_requests(rows)) | {pending}
            assert all(request in kept for request in requests), step
            assert len(canonical(rows)) + len(canonical(pending or "")) <= BUDGET, step
            assert orphans(rows) == [], step
            pending_row = [{"role": "user", "content": pending}] if pending else []
            assert user_pairs(rows + pending_row) <= user_pairs(before + pending_row), step
            end = len(rows) if pending and not steering else last_real(rows)
            assert [r for r in rows[:end] if "reasoning_content" in r] == [], step
            assert [r for r in rows[:end] if r.get("role") == "assistant"
                    and not r.get("content") and not r.get("tool_calls")] == [], step
            if not pending or steering:
                check_chain(before, rows, added)
            assert seen["bytes_before"] == len(canonical(before)), step
            assert seen["bytes_after"] == len(canonical(rows)), step
            usage = state["context_usage"]
            assert usage["pressure"] is (usage["bytes"] > BUDGET * .85 or seen["exchanges_dropped"] > 0), step
            history.append(seen)
            added = reply(turn, index, index == length - 1)
            state["messages"], state["pending_message"] = egin(payload, added), None
            state["events"].append({"type": "assistant"})
    compactions = [h for h in history if h["compacted"]]
    in_turn = [h for h in compactions if h["exchanges_dropped"]]
    assert len(compactions) >= 5 and len(in_turn) >= 3
    # Chunks: each compaction itself frees a quarter of the budget or more, so most steps need none.
    assert all(h["bytes_before"] - h["bytes_stripped"] - h["bytes_after"] >= BUDGET // 4 for h in compactions)
    assert len(compactions) <= len(history) // 3
    assert sum(h["reasoning_stripped"] for h in history) > 0
    assert state["context_usage"]["compactions"] == len(compactions)


def turn_state():
    old = [SYSTEM, {"role": "user", "content": "Request one"},
           {"role": "assistant", "content": "", "reasoning_content": "première pensée", "tool_calls": [tool_call("a")]},
           {"role": "tool", "tool_call_id": "a", "content": "status RUNNING"},
           {"role": "assistant", "content": "", "reasoning_content": "思考 only"},
           {"role": "user", "content": "Your last reply was empty.", "egin_empty_nudge": True},
           {"role": "assistant", "content": "It is running.", "reasoning_content": "final thought"}]
    chain = [{"role": "user", "content": "Request two"},
             {"role": "assistant", "content": "", "reasoning_content": "chain thought", "tool_calls": [tool_call("b")]},
             {"role": "tool", "tool_call_id": "b", "content": "status DONE"}]
    return {"id": "fixture", "messages": old + chain, "events": [], "stats": {}, "pending_message": None}


def test_observe_reports_the_stripped_reasoning_and_sizes(tmp_path):
    state, seen = turn_state(), {}
    original = copy.deepcopy(state["messages"])
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 200_000), "fixture", observe=seen)["messages"]
    thoughts = ("première pensée", "思考 only", "final thought")
    assert seen["reasoning_stripped"] == 3
    assert seen["reasoning_bytes_removed"] == sum(len(t.encode("utf-8")) for t in thoughts)
    assert seen["bytes_before"] == len(canonical(original)) and seen["bytes_after"] == len(canonical(rows))
    assert seen["bytes_stripped"] == seen["bytes_before"] - seen["bytes_after"]
    # The reasoning-only reply and the nudge that quoted it are gone; nothing else is.
    assert seen["messages_before"] == 10 and seen["messages_after"] == 8 == len(rows)
    assert seen["compacted"] is False and seen["exchanges_dropped"] == 0
    assert rows[-2]["reasoning_content"] == "chain thought" and state["messages"] == rows


def test_stripping_keeps_the_prefix_byte_stable_within_a_turn(tmp_path):
    store, state = Store(tmp_path), turn_state()
    first = prepare_step(store, "fixture", state, (32768, 200_000), "fixture")["messages"]
    assert [r for r in first[:last_real(first)] if "reasoning_content" in r] == []
    state["messages"] = first + [{"role": "assistant", "content": "Done.", "reasoning_content": "last"}]
    second = prepare_step(store, "fixture", state, (32768, 200_000), "fixture")["messages"]
    assert [canonical(row) for row in second[:len(first)]] == [canonical(row) for row in first]
    assert second[-1]["reasoning_content"] == "last"


def test_a_new_request_strips_the_finished_turn(tmp_path):
    state, seen = turn_state(), {}
    state.update(pending_message="Request three", status="running", turn_event_start=0)
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 200_000), "fixture", observe=seen)["messages"]
    assert [r for r in rows if "reasoning_content" in r] == [] and seen["reasoning_stripped"] == 4
    assert orphans(rows) == []


def test_steering_keeps_the_chain_it_interrupts(tmp_path):
    state, seen = turn_state(), {}
    state.update(pending_message="Also check the GPU queue", status="running", turn_event_start=0,
                 events=[{"type": "assistant"}])
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 200_000), "fixture", observe=seen)["messages"]
    assert rows[-2]["reasoning_content"] == "chain thought" and seen["reasoning_stripped"] == 3


def test_compaction_archives_the_stripped_transcript(tmp_path):
    store, state = Store(tmp_path), turn_state()
    state["messages"] += [m for n in range(8) for m in (
        {"role": "assistant", "content": "", "reasoning_content": "more", "tool_calls": [tool_call(f"x{n}")]},
        {"role": "tool", "tool_call_id": f"x{n}", "content": "x" * 3000})]
    seen = {}
    prepare_step(store, "fixture", state, (32768, 12_000), "fixture", observe=seen)
    archived = store.get("context_archives", state["archives"][-1])["messages"]
    assert seen["compacted"] and seen["reasoning_stripped"] == 3
    assert [r for r in archived[:last_real(archived)] if "reasoning_content" in r] == []
    assert len(archived) == seen["messages_before"] - 2


def previous_release(name, store=None):
    """A checkpoint (and the archives it names) written by the fixture-generating version's prepare_step."""
    fixture = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
    for key, row in fixture["archives"].items() if store else ():
        store.put("context_archives", key, row)
    assert "before R38 P1.4" in fixture["generated_by"]
    return fixture["state"]


def resume(state, first, last):
    """The resumed turn works on until the next compaction; return its latest exchange."""
    for n in range(first, last):
        state["messages"] += [{"role": "assistant", "content": "", "reasoning_content": f"r{n}",
                               "tool_calls": [tool_call(f"c{n}")]},
                              {"role": "tool", "tool_call_id": f"c{n}", "content": f"result {n} " + "x" * 1500}]
    return state["messages"][-2:]


def check_restored(rows, state, latest):
    """The latest exchange stays, and the person's request returns once, as a user row."""
    assert rows[-2:] == latest and rows[-1]["role"] == "tool"
    assert {"role": "user", "content": REQUEST} in rows and json.dumps(rows).count(REQUEST) == 1
    assert REQUEST not in capsule_requests(rows) and state["anchors"] == [REQUEST]
    assert "Your last reply" not in json.dumps(rows) and "image_url" not in json.dumps(rows)
    assert not user_pairs(rows) and orphans(rows) == []


def test_a_previous_release_checkpoint_keeps_its_current_chain(tmp_path):
    state = previous_release("r38-p14-previous-release-checkpoint.json")
    # The fixture-generating version began the kept tail at the last user-role row, here Egin's note.
    assert [m["role"] for m in state["messages"]] == ["system", "assistant", "user", "assistant", "tool"]
    assert "egin_empty_nudge" in state["messages"][2] and "Your last reply was empty." in state["anchors"]
    latest, seen = resume(state, 11, 18), {}
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 14_000), "fixture", observe=seen)["messages"]
    assert seen["compacted"]
    check_restored(rows, state, latest)


@pytest.mark.parametrize("archived", [True, False], ids=["archives-kept", "archives-gone"])
def test_notes_from_two_previous_release_compactions_never_return_as_the_request(tmp_path, archived):
    store = Store(tmp_path)
    state = previous_release("r38-p14-previous-release-two-compactions.json", store if archived else None)
    # Each compaction kept that tail's note as a request: a tool's images, a check-in, an empty nudge.
    assert len(state["anchors"]) == 4 and state["anchors"][0] == REQUEST
    assert [m["role"] for m in state["messages"]] == ["system", "assistant", "user", "assistant", "tool"]
    assert "egin_empty_nudge" in state["messages"][2]  # the earlier notes are only anchors now
    latest, seen = resume(state, 19, 27), {}
    rows = prepare_step(store, "fixture", state, (32768, 14_000), "fixture", observe=seen)["messages"]
    assert seen["compacted"]
    check_restored(rows, state, latest)


def test_a_previous_release_note_row_without_its_marker_is_not_a_request(tmp_path):
    state = previous_release("r38-p14-previous-release-oversized-fallback.json")
    # The fixture-generating version's oversized fallback wrote the last "request", here a note, as a plain row.
    assert [m["role"] for m in state["messages"]] == ["system", "assistant", "user"]
    assert state["messages"][2]["content"].startswith("Your last reply had reasoning") and len(state["messages"][2]) == 2
    latest, seen = resume(state, 30, 38), {}
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 14_000), "fixture", observe=seen)["messages"]
    assert seen["compacted"]
    check_restored(rows, state, latest)


def test_a_previous_release_checkpoint_without_a_request_blocks(tmp_path):
    state = previous_release("r38-p14-previous-release-checkpoint.json")
    state["anchors"] = ["Your last reply was empty."]
    resume(state, 11, 18)
    saved = copy.deepcopy(state)
    with pytest.raises(Blocked, match="Start a new chat session"):
        prepare_step(Store(tmp_path), "fixture", state, (32768, 14_000), "fixture")
    assert state == saved


def wide(count):
    calls = [f"c{n}" for n in range(count)]
    return {"id": "fixture", "events": [], "stats": {}, "pending_message": None, "messages": [
        SYSTEM, {"role": "user", "content": "Inspect every campaign"},
        {"role": "assistant", "content": "", "tool_calls": [tool_call(c) for c in calls]},
        *({"role": "tool", "tool_call_id": c, "content": "line\n" * 1000 + f"verified {c}\n" + "line\n" * 1000}
          for c in calls)]}


def test_the_standard_excerpt_alone_can_fit_the_latest_exchange(tmp_path):
    state = wide(4)
    originals = [r["content"] for r in state["messages"] if r.get("role") == "tool"]
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 24_000), "fixture")["messages"]
    assert [r["content"] for r in rows if r.get("role") == "tool"] == [excerpt(t, 1800) for t in originals]


def test_an_oversized_latest_exchange_is_cut_in_equal_shares(tmp_path):
    state = wide(24)
    calls = copy.deepcopy(state["messages"][2])
    rows = prepare_step(Store(tmp_path), "fixture", state, (32768, 24_000), "fixture")["messages"]
    results = [r for r in rows if r.get("role") == "tool"]
    assert len(canonical(rows)) <= 24_000 and orphans(rows) == [] and rows[-25] == calls
    # Each of the 24 results keeps an equal share, with its signal line; the call arguments are untouched.
    assert len(results) == 24 and all(len(r["content"]) <= 333 and f"verified c{n}" in r["content"]
                                      for n, r in enumerate(results))


def test_an_exchange_too_wide_even_when_cut_blocks_with_a_way_out(tmp_path):
    state = wide(200)
    saved = copy.deepcopy(state)
    with pytest.raises(Blocked, match="Start a new chat session"):
        prepare_step(Store(tmp_path), "fixture", state, (32768, 24_000), "fixture")
    assert state == saved
