"""A5: a worker that reads the same unchanged text again and again is nudged, not fed it again.

Live run: a coding worker called read_code_range on lines 134-150 of one file 41 times in a
row (limits 19, 17, 15, 15, ...) and spent its 60-step budget; NO_PROGRESS only caught a
call that failed twice. The guard counts consecutive successful reads of a range already
returned from an unchanged file; the third one returns a NO_PROGRESS nudge instead.
"""
import json

import pytest

from amazonia.egin_bridge import Capabilities, rpc
from amazonia.storage import Blocked, Store
from amazonia.task_runtime import task_state
from amazonia.tool_errors import ToolError
from amazonia.workspace_tools import worker_tools

SOURCE = "".join(f"line {number}\n" for number in range(1, 301))
LIVE_LIMITS = [19, 17, 15, 15, 15, 17, 19, 15, 15, 15, 15, 15] * 4


def bridge(tmp_path, *, writable=True):
    (tmp_path / "sim.py").write_text(SOURCE, encoding="utf-8")
    caps = Capabilities(worker_tools(tmp_path, writable))
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    return caps


def read(caps, start=134, limit=19, path="sim.py"):
    return caps.invoke("read_code_range", {"path": path, "start_line": start, "limit": limit})


def outcome(caps, start=134, limit=19):
    try:
        return read(caps, start, limit)
    except ToolError as exc:
        return exc


def test_the_live_41_read_loop_is_cut_after_the_third_read(tmp_path):
    caps = bridge(tmp_path)
    results = [outcome(caps, 134, limit) for limit in LIVE_LIMITS[:41]]
    assert [isinstance(r, dict) for r in results[:2]] == [True, True]
    assert all(isinstance(r, ToolError) for r in results[2:])
    nudge = results[2]
    assert nudge.details["code"] == "NO_PROGRESS" and not nudge.details["retryable"]
    text = str(nudge)
    assert "edit_code" in text and "summary" in text and "already" in text
    assert "sim.py" not in text and "line 134" not in text  # fixed text: no model-supplied value
    assert {"edit_code", "search_code"} >= set(nudge.details["suggested_tools"]) \
        and "edit_code" in nudge.details["suggested_tools"]


def test_the_nudge_reaches_the_model_as_a_tool_error(tmp_path):
    caps = bridge(tmp_path)
    for _ in range(2):
        read(caps)
    reply = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "read_code_range", "arguments": {"path": "sim.py", "start_line": 140, "limit": 5}}})["result"]
    assert reply["isError"]
    assert json.loads(reply["content"][0]["text"])["error"]["code"] == "NO_PROGRESS"


def test_a_range_inside_the_text_just_read_counts_as_a_repeat(tmp_path):
    caps = bridge(tmp_path)
    read(caps, 134, 19)
    read(caps, 140, 5)
    assert isinstance(outcome(caps, 134, 15), ToolError)


def test_reads_of_other_ranges_are_never_blocked(tmp_path):
    caps = bridge(tmp_path)
    for start in range(1, 200, 20):
        assert read(caps, start, 20)["start_line"] == start
    # Growing a range past what was returned is new text, not a repeat.
    for limit in (10, 20, 40, 80):
        assert read(caps, 134, limit)["start_line"] == 134
    assert isinstance(read(caps, 250, 10), dict)


def test_another_file_or_a_changed_file_is_new_text(tmp_path):
    caps = bridge(tmp_path)
    (tmp_path / "other.py").write_text(SOURCE, encoding="utf-8")
    read(caps)
    read(caps)
    assert read(caps, path="other.py")["path"] == "other.py"
    read(caps, path="other.py")
    (tmp_path / "other.py").write_text(SOURCE.replace("line 140", "line 140 changed"), encoding="utf-8")
    assert isinstance(read(caps, path="other.py"), dict)


def test_an_edit_resets_the_counter_and_the_read_after_it_is_allowed(tmp_path):
    caps = bridge(tmp_path)
    read(caps)
    read(caps)
    caps.invoke("edit_code", {"path": "sim.py", "old": "line 140\n", "new": "line 140 edited\n"})
    for _ in range(2):
        assert "line 140 edited" in read(caps)["text"]
    assert isinstance(outcome(caps), ToolError)


def test_a_failed_edit_still_resets_so_one_re_read_after_an_edit_miss_is_legitimate(tmp_path):
    caps = bridge(tmp_path)
    read(caps)
    read(caps)
    with pytest.raises(ToolError) as miss:
        caps.invoke("edit_code", {"path": "sim.py", "old": "no such text", "new": "x"})
    assert miss.value.details["code"] == "EDIT_TARGET_MISSING"
    assert isinstance(read(caps), dict) and isinstance(read(caps), dict)


def test_any_different_call_resets_the_counter(tmp_path):
    caps = bridge(tmp_path)
    for _ in range(2):
        read(caps)
    caps.invoke("search_code", {"query": "line 150"})
    assert isinstance(read(caps), dict)


def test_the_nudge_does_not_end_the_turn_blocked_and_a_changed_read_clears_it(tmp_path):
    caps = bridge(tmp_path)
    for _ in range(5):
        outcome(caps)
    assert "last_failure" not in caps.task and caps.task["phase"] != "blocked"
    assert isinstance(read(caps, 200, 10), dict)
    assert isinstance(read(caps, 200, 10), dict)


def test_the_counter_survives_a_checkpoint_round_trip(tmp_path):
    caps = bridge(tmp_path)
    read(caps)
    read(caps)
    caps.task = json.loads(json.dumps(caps.task))  # saved and loaded with the checkpoint
    assert isinstance(outcome(caps), ToolError)
    assert "sim.py" not in json.dumps(caps.task) and "line 134" not in json.dumps(caps.task)


def test_an_old_task_record_without_the_field_still_works(tmp_path):
    caps = bridge(tmp_path)
    assert "last_read" not in caps.task
    caps.task = {key: value for key, value in caps.task.items() if key != "last_read"}
    assert isinstance(read(caps), dict) and isinstance(read(caps), dict)
    assert isinstance(outcome(caps), ToolError)


def test_a_failed_read_resets_and_failure_no_progress_still_works(tmp_path):
    caps = bridge(tmp_path)
    read(caps)
    read(caps)
    for _ in range(2):
        with pytest.raises((ToolError, Blocked, ValueError)):
            read(caps, path="missing.py")
    with pytest.raises(ToolError) as caught:
        read(caps, path="missing.py")
    assert caught.value.details["code"] == "NO_PROGRESS" and "failed twice" in str(caught.value)
    assert caps.task["last_failure"]["count"] == 2
    assert isinstance(read(caps), dict)  # the failed reads reset the counter of the good ones


def test_a_stopped_step_forgets_its_reads(tmp_path):
    from types import SimpleNamespace
    from amazonia.egin_step import _stopped

    caps = bridge(tmp_path)
    read(caps)
    read(caps)
    owner = SimpleNamespace(store=Store(tmp_path / "state"), session="s")
    log = SimpleNamespace(finish=lambda *args, **kw: None)
    _stopped(owner, {"remaining": 5}, caps, "timeout", 2, log)
    assert "last_read" not in caps.task
    assert isinstance(read(caps), dict) and isinstance(read(caps), dict)


def test_whole_file_reads_of_unchanged_text_are_cut_too(tmp_path):
    caps = bridge(tmp_path)
    first = caps.invoke("read_code", {"path": "sim.py"})
    assert caps.invoke("read_code", {"path": "sim.py"}) == first
    with pytest.raises(ToolError) as caught:
        caps.invoke("read_code", {"path": "sim.py"})
    assert caught.value.details["code"] == "NO_PROGRESS"
    (tmp_path / "sim.py").write_text(SOURCE + "# changed\n", encoding="utf-8")
    assert "# changed" in caps.invoke("read_code", {"path": "sim.py"})  # new text is read again
