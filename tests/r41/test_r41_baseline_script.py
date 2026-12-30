"""Offline tests of scripts/r41_baseline.py: task schema, expectation checks, commands and key hygiene."""
import importlib.util
import json
import os
import shlex
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKS = ROOT / "tests" / "r41" / "baseline_tasks.json"
FIXTURE = ROOT / "tests" / "r41" / "fixtures" / "baseline_events.jsonl"
SENTINEL = "sk-sentinel-never-printed-0123456789"


def _load_script():
    spec = importlib.util.spec_from_file_location("r41_baseline", ROOT / "scripts" / "r41_baseline.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["r41_baseline"] = module
    spec.loader.exec_module(module)
    return module


script = _load_script()


def good_task(**changes):
    task = {"id": "t-one", "kind": "qa", "session": "bl-t-one", "prompt": "Hi", "approve": [],
            "expect": {"exit_code": 0}}
    task.update(changes)
    return task


def key_file(tmp_path):
    path = tmp_path / "env"
    path.write_text(f"export AMAZONIA_BYOK_ABC123_API_KEY={SENTINEL}\nNOT_A_CREDENTIAL=x\n")
    path.chmod(0o600)
    return path


def test_task_file_is_valid_and_covers_every_required_kind():
    tasks = script.load_tasks(TASKS)
    assert 20 <= len(tasks) <= 40
    assert {t["kind"] for t in tasks} == set(script.KINDS)
    actions = {a["action"] for t in tasks for a in t.get("approve", [])}
    assert {"register_project", "code_task"} <= actions
    expected = {a for t in tasks for a in ([t["expect"].get("proposal_action")] if isinstance(
        t["expect"].get("proposal_action"), str) else t["expect"].get("proposal_action", []))}
    assert "literature_search_plan" in expected
    assert any(t.get("setup", {}).get("autonomy_continue") and t["setup"].get("covered_route") for t in tasks)
    assert any(t.get("docker") for t in tasks)
    assert not any(a["action"] in ("literature_search_plan", "research_dossier", "search_literature")
                   for t in tasks for a in t.get("approve", [])), "literature proposals stay pending"


@pytest.mark.parametrize("change", [
    {"id": "Bad Id"}, {"kind": "nope"}, {"prompt": " "}, {"session": "UPPER"}, {"extra": 1},
    {"approve": [{"action": "x", "answer": "maybe"}]}, {"approve": [{"action": "x"}]},
    {"expect": {}}, {"expect": {"unknown_check": 1}}, {"continue": {"slices": 0, "hours": 1}},
    {"continue": {"slices": 2}}, {"setup": {"covered_route": False}}, {"setup": {"other": 1}},
])
def test_invalid_tasks_are_rejected_with_the_field_named(change):
    with pytest.raises(script.TaskError, match="t-one|task"):
        script.validate_task(good_task(**change))


def test_a_valid_task_passes_and_task_count_and_duplicates_are_enforced(tmp_path):
    assert script.validate_task(good_task())
    path = tmp_path / "tasks.json"
    path.write_text(json.dumps({"tasks": [good_task()] * 25}))
    with pytest.raises(script.TaskError, match="duplicate"):
        script.load_tasks(path)
    path.write_text(json.dumps({"tasks": [good_task()]}))
    with pytest.raises(script.TaskError, match="20 to 40"):
        script.load_tasks(path)


def test_expectations_are_checked_against_recorded_events():
    events, stray = script.parse_events(FIXTURE.read_text())
    assert events and stray == 0
    expect = {"exit_code": 4, "event": ["proposal", "turn_finished"], "proposal_action": "register_project",
              "tool": "propose", "stop": "waiting_approval", "approved": "register_project",
              "no_proposal_action": "do_magic_thing", "text_contains": ["register"]}
    assert all(script.check_expectations(expect, events, [4], ["register_project"]).values())
    failing = script.check_expectations(
        {"exit_code": 0, "proposal_action": "code_task", "no_proposal_action": "register_project",
         "approved": "register_project", "tool": "nothing", "stop": "end_turn", "min_slices": 2,
         "text_contains": ["absent fragment"]}, events, [4], [])
    assert not any(failing.values()) and len(failing) == 8


def test_slices_count_slice_ended_events_and_the_final_turn():
    events = [{"type": "slice_ended"}, {"type": "slice_ended"}, {"type": "turn_finished"}]
    assert script.slice_count(events) == 3
    assert script.slice_count([]) == 0


def test_parse_events_counts_lines_that_are_not_events():
    events, stray = script.parse_events('{"type": "x"}\nnot json\n[1]\n\n{"no": "type"}\n')
    assert [e["type"] for e in events] == ["x"] and stray == 3


def test_the_approval_command_runs_amazonia_approve_under_a_pseudo_terminal(tmp_path):
    cmd = script.approval_command(tmp_path / "state", "p-123")
    assert cmd[:2] == ["script", "-qec"] and cmd[3] == "/dev/null"
    inner = shlex.split(cmd[2])
    assert inner[-4:] == ["approve", "p-123", "--state", str(tmp_path / "state")]
    assert "sudo" not in inner


def test_the_docker_wrapper_passes_key_names_but_never_values(tmp_path):
    env = script.child_env(key_file=key_file(tmp_path))
    assert env["AMAZONIA_BYOK_ABC123_API_KEY"] == SENTINEL and "NOT_A_CREDENTIAL" not in env
    commands = [script.approval_command(tmp_path, "p-1", docker=True, env=env),
                script.run_command(tmp_path, "s", "hello", docker=True, env=env, slices=2, hours=1)]
    for cmd in commands:
        text = " ".join(cmd)
        assert SENTINEL not in text and "AMAZONIA_BYOK_ABC123_API_KEY" in text
        assert "-g docker" in text and "--preserve-env=" in text


def test_run_command_passes_continuation_flags_only_when_asked(tmp_path):
    plain = script.run_command(tmp_path, "s", "go")
    assert "--continue" not in plain and plain[-1] == "go"
    flagged = script.run_command(tmp_path, "s", "go", slices=3, hours=1.5)
    assert flagged[flagged.index("--continue") + 1] == "3" and flagged[flagged.index("--hours") + 1] == "1.5"


def test_the_script_never_reads_or_prints_key_values():
    source = (ROOT / "scripts" / "r41_baseline.py").read_text(encoding="utf-8")
    assert "env_file.load" in source and "read_text(KEY_FILE" not in source
    assert "open(KEY_FILE" not in source and ".config" in source
    for line in source.splitlines():
        if "print(" in line or "self.log(" in line:
            assert "env[" not in line and "environ" not in line, line


def test_a_run_prints_no_key_and_hands_it_only_to_children(tmp_path, capsys):
    env = script.child_env(key_file=key_file(tmp_path))
    code, out, err, _ = script.execute(
        [sys.executable, "-c", "import os; print(bool(os.environ.get('AMAZONIA_BYOK_ABC123_API_KEY')))"],
        env, 30)
    assert (code, out.strip()) == (0, "True")
    shown = capsys.readouterr()
    assert SENTINEL not in shown.out + shown.err + out + err


def test_an_unsafe_key_file_is_refused(tmp_path):
    path = key_file(tmp_path)
    path.chmod(0o644)
    with pytest.raises(Exception, match="chmod 600"):
        script.child_env(key_file=path)


def test_the_state_directory_is_never_the_real_home_state(tmp_path):
    real = Path.home() / ".amazonia"
    for bad in (real, real / "x", real.parent, Path.home() / ".amazonia" / "sub" / "deep"):
        with pytest.raises(script.TaskError, match="never touches"):
            script.assert_state_dir(bad)
    assert script.assert_state_dir(tmp_path / "state") == (tmp_path / "state").resolve()
    with pytest.raises(script.TaskError):
        script.Baseline(real / "baseline", [], {})
    assert script.DEFAULT_WORK.resolve() not in (real, *real.parents)


def test_repairs_are_counted_from_the_session_checkpoint(tmp_path):
    (tmp_path / "interactive_sessions").mkdir()
    (tmp_path / "egin_sessions").mkdir()
    (tmp_path / "interactive_sessions" / "s1.json").write_text(json.dumps({"egin_id": "chat-1"}))
    events = [{"type": "tool_result", "output": '{"ok": 1, "arguments_repaired": ["int_string", "json_string"]}'},
              {"type": "tool_result", "output": '{"arguments_repaired": ["int_string"]}'},
              {"type": "tool_result", "output": "no repair"}, {"type": "assistant", "output": "arguments_repaired"}]
    (tmp_path / "egin_sessions" / "chat-1.json").write_text(json.dumps({"events": events}))
    assert script.repair_codes(tmp_path, "s1") == {"int_string": 2, "json_string": 1}
    assert script.repair_codes(tmp_path, "missing") == {}


def record(**changes):
    base = {"id": "a", "kind": "qa", "passed": True, "checks": {}, "exit_codes": [0], "seconds": 2.5,
            "slices": 1, "turns": 1, "proposals": [], "approved": ["x"], "declined": [], "skipped": ["y"],
            "pending": [], "repairs": {"int_string": 1}, "events": {"turn_finished": 1}}
    base.update(changes)
    return base


def test_extra_keys_total_the_task_records(tmp_path):
    result = script.extras([record(), record(id="b", passed=False, events={"proposal": 2, "turn_finished": 1},
                                             harness_error="x")], tmp_path, 12.34)
    assert result["totals"] == {"wall_seconds": 12.3, "task_seconds": 5.0, "passed": 1, "failed": 1,
                                "skipped_proposals": 2, "approvals": 2, "slices": 2}
    assert result["repairs"] == {"count": 2, "by_code": {"int_string": 2}}
    assert result["events_by_type"] == {"turn_finished": 2, "proposal": 2}
    assert [t["id"] for t in result["tasks"]] == ["a", "b"] and "harness_error" in result["tasks"][1]


def test_the_report_keeps_the_r38_keys_and_adds_the_extra_ones(tmp_path):
    state = tmp_path / "state"
    (state / "egin_sessions").mkdir(parents=True)
    checkpoint = {"events": [{"type": "tool_result", "tool": "propose", "output": "error INVALID_ARGUMENTS: x"}],
                  "stats": {"model_calls": 1}, "messages": [], "context_usage": {}}
    (state / "egin_sessions" / "chat-1.json").write_text(json.dumps(checkpoint))
    out = tmp_path / "metrics.json"
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    report = script.metrics(state, env, out, [record()], 3.0)
    assert {"files", "overall", "by_model", "tasks", "repairs", "events_by_type", "totals"} <= set(report)
    assert report["overall"]["tool_errors"] == 1 and json.loads(out.read_text()) == report
    assert not list(tmp_path.glob("*.tmp"))


def test_a_dead_model_route_stops_the_run_instead_of_recording_failures(tmp_path):
    dead = record(exit_codes=[1], events={"turn_started": 1, "error": 1})
    assert script.no_model_answer(dead)
    assert not script.no_model_answer(record())
    assert not script.no_model_answer(record(exit_codes=[1], events={"step_committed": 2}))

    class Silent(script.Baseline):
        def run_task(self, task):
            return dead

    tasks = [good_task(id=f"t-{n}", session=f"bl-{n}x") for n in range(5)]
    with pytest.raises(script.TaskError, match="no model answer"):
        Silent(tmp_path, tasks, {}, log=lambda text: None).run_all()
