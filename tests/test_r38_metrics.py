"""R38 checkpoint metrics stay aggregate, defensive and read-only."""
import json
from pathlib import Path

import pytest

NEMO = "nemotron-3-super-120b-a12b"
REASONING = 'REASONTEXT "é"'
GENERIC = ('error: {"status": "failed", "error": {"code": "INVALID_ARGUMENTS", "message": '
           '"Check required fields, types and bounds against the tool schema."}}')
DENIED = 'error: {"status": "failed", "error": {"code": "PERMISSION_DENIED", "message": "x"}}'


@pytest.fixture
def metrics(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts"))
    import r38_metrics
    return r38_metrics


def call(cid, tool, output):
    return [{"type": "tool_call", "call_id": cid, "tool": tool, "args": {"path": "/home/secret/data"}},
            {"type": "tool_started", "call_id": cid, "tool": tool},
            {"type": "tool_result", "call_id": cid, "tool": tool, "output": output}]


def assistant(model, prompt=None):
    return {"type": "assistant", "model": model, "ms": 5, **({"usage": {"prompt": prompt}} if prompt else {})}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


FIRST = {
    "events": [{"type": "user"}, assistant(NEMO, 100),
               *call("a", "run_task", "done"),
               *call("b", "run_task", "error: Capability failed: ValueError"),
               *call("c", "run_task", GENERIC),
               assistant(NEMO, 300), assistant("glm-5.3-flash"), {"type": "done"}],
    "messages": [{"role": "user", "content": "SECRET-TEXT hunter2", "egin_empty_nudge": True,
                  "egin_summary": True},
                 {"role": "assistant", "content": "ok", "reasoning_content": REASONING}],
    "stats": {"model_calls": 2, "prompt_tokens": 400, "cached_tokens": 100, "completion_tokens": 9,
              "reasoning_tokens": 4},
    "context_usage": {"compactions": 2, "utilization_pct": 40},
    "status": "done", "inflight": False}
SECOND = {
    "events": [assistant("glm-5.3-flash"),
               *call("d", "fetch", "error: Capability failed: OSError: /home/secret/host-01"),
               *call("e", "fetch", DENIED)],
    "messages": [{"role": "user", "content": "check", "egin_check_in": 1}],
    "stats": {"model_calls": 10, "prompt_tokens": 5000, "cached_tokens": 0, "completion_tokens": 11},
    "status": "running", "inflight": True}


@pytest.fixture
def root(tmp_path):
    base = tmp_path / "scan"
    write(base / "dirAlpha" / "egin_sessions" / "one.json", FIRST)
    write(base / "dirBravo" / "state" / "egin_sessions" / "two.json", SECOND)
    write(base / "dirBravo" / "state" / "egin_sessions" / "paused.json",
          {"stats": {"model_calls": "x"}, "status": "running", "inflight": False})
    write(base / "dirBravo" / "state" / "egin_sessions" / "failed.json", {"status": "error"})
    write(base / "dirAlpha" / "egin_sessions" / "broken.json", "{not json")
    write(base / "dirAlpha" / "egin_sessions" / "list.json", [1, 2])
    write(base / "other" / "ignored.json", FIRST)
    write(base / "pytest-x" / "test_foo0" / "state" / "egin_sessions" / "fixture.json", SECOND)
    return base


def test_overall_metrics(metrics, root):
    report = metrics.build_report([root])
    overall = report["overall"]
    assert report["files"] == {"scanned": 6, "invalid": 2, "excluded": 1}
    assert overall["sessions"] == 4
    assert (overall["tool_results"], overall["tool_errors"]) == (5, 4)
    assert overall["tool_error_rate"] == 0.8
    assert overall["generic_invalid_arguments"] == {"count": 1, "rate": 0.2}
    assert overall["opaque_errors"] == 1
    assert list(overall["errors_by_tool"].items()) == [("fetch", 2), ("run_task", 2)]
    assert list(overall["errors_by_code"].items()) == [
        ("INVALID_ARGUMENTS", 1), ("PERMISSION_DENIED", 1), ("opaque", 1), ("unparsed", 1)]
    assert overall["calls_per_session"] == {"max": 10, "median": 1.0, "p90": 10, "zero_call_sessions": 2}
    assert overall["largest_prompt"] == {"tokens": 300, "source": "single_call"}
    assert overall["cached"] == {"tokens": 100, "prompt_tokens": 5400, "ratio": round(100 / 5400, 4)}
    assert overall["compactions"] == {"total": 2, "sessions": 1}
    assert overall["session_state"] == {"inflight": 1, "running_paused": 1, "error": 1}
    assert "stuck" not in overall and "nudges" not in overall
    assert overall["reasoning_token_share"] == 0.2


def test_reasoning_share_counts_escaped_bytes(metrics, root):
    overall = metrics.build_report([root])["overall"]
    escaped = len(json.dumps(REASONING, ensure_ascii=False)[1:-1].encode("utf-8"))
    context = sum(len(json.dumps(s["messages"], ensure_ascii=False).encode("utf-8")) for s in (FIRST, SECOND))
    assert overall["reasoning_share_of_context_bytes"] == round(escaped / context, 4)


def test_egin_markers_count_only_known_nudges(metrics, root):
    markers = metrics.build_report([root])["overall"]["egin_markers_in_context"]
    assert markers["nudges_total"] == 2
    assert markers["by_key"] == {"egin_check_in": 1, "egin_empty_nudge": 1, "egin_summary": 1}


def test_fixture_paths_excluded_unless_requested(metrics, root):
    report = metrics.build_report([root], include_fixtures=True)
    assert report["files"] == {"scanned": 7, "invalid": 2, "excluded": 0}
    assert report["overall"]["session_state"]["inflight"] == 2


def test_grouped_by_model_with_majority(metrics, root):
    groups = metrics.build_report([root])["by_model"]
    assert set(groups) == {NEMO, "glm-5.3-flash", "unknown"}
    assert groups[NEMO]["model_calls"] == 2
    assert groups["glm-5.3-flash"]["largest_prompt"] == {"tokens": 5000, "source": "session_total"}
    assert groups["glm-5.3-flash"]["opaque_errors"] == 0
    assert groups["unknown"]["sessions"] == 2


def test_roots_are_deduplicated_and_may_be_egin_sessions(metrics, root):
    assert metrics.build_report([root, root / "dirAlpha", root])["files"]["scanned"] == 6
    direct = metrics.build_report([root / "dirAlpha" / "egin_sessions"])
    assert direct["files"] == {"scanned": 3, "invalid": 2, "excluded": 0}
    assert direct["overall"]["sessions"] == 1


def test_p90_uses_nearest_rank(metrics, tmp_path):
    for calls in range(10, 101, 10):
        write(tmp_path / "egin_sessions" / f"s{calls}.json", {"stats": {"model_calls": calls}})
    spread = metrics.build_report([tmp_path])["overall"]["calls_per_session"]
    assert spread == {"max": 100, "median": 55.0, "p90": 90, "zero_call_sessions": 0}


def test_hostlike_names_bucket_to_other(metrics, tmp_path):
    write(tmp_path / "egin_sessions" / "h.json", {
        "events": [assistant("gpu01.hpc.example"), *call("a", "node7.cluster.edu", "error: boom")]})
    report = json.dumps(metrics.build_report([tmp_path]))
    assert "example" not in report and "cluster" not in report
    assert metrics.build_report([tmp_path])["by_model"]["other"]["errors_by_tool"] == {"other": 1}


def test_cli_prints_aggregates_only(metrics, root, tmp_path, capsys):
    out = tmp_path / "report.json"
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    metrics.main(["--root", str(root), "--include-fixtures", "--json-out", str(out)])
    printed = capsys.readouterr().out
    assert json.loads(printed) == json.loads(out.read_text(encoding="utf-8"))
    assert json.loads(printed)["files"]["excluded"] == 0
    leaks = ("SECRET", "hunter2", "secret", "host-01", "REASONTEXT", "one.json", "dirAlpha", "dirBravo",
             "pytest-x", "test_foo0", str(tmp_path), tmp_path.as_posix(), json.dumps(str(tmp_path))[1:-1])
    for leak in leaks:
        assert leak not in printed
    assert all(p.read_bytes() == data for p, data in before.items())


def test_missing_root_is_empty(metrics, tmp_path):
    report = metrics.build_report([tmp_path / "absent"])
    assert report["files"] == {"scanned": 0, "invalid": 0, "excluded": 0}
    assert report["overall"]["sessions"] == 0
    assert report["by_model"] == {}
