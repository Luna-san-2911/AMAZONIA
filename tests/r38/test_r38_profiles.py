"""R38 P3.3: model-family profiles in the Home system prompt, and the failed-last-execution flag.

Guidance is chosen by model family (never by route URL) and appears once, in the Home
system prompt, instead of being appended to every user message. A final reply that follows
a failed last execution in the same turn is flagged by the harness, never rewritten.
No network, SSH or model calls: Egin steps use a fake runner and a placeholder binary,
except the native test, which uses the installed binary and the loopback mock provider.
"""
import hashlib
import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia import chat, egin_runtime as runtime
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.process import Result
from amazonia.providers import NAVIGATOR_URL, byok_selection
from amazonia.skill_assets import AGENT
from amazonia.storage import Blocked, Store, digest
from amazonia.task_runtime import REPORTING_GUIDANCE, finish_turn, observe_tool, task_state

NAVIGATOR = "byok:chat-completions:" + NAVIGATOR_URL + "|nemotron-3-super-120b-a12b"
OTHER_ROUTE = byok_selection("chat-completions", "https://gw.example.org/v1", "nemotron-3-super-120b-a12b")
NEMOTRON_IN_URL = byok_selection("chat-completions", "https://nemotron.example.org/v1", "model-x")
GENERIC = "ollama-local:fixture"
# The current Home specs: P3.2's, plus inspect_local (P4.6) and answer_project (P5.3) in the action enum.
HOME_SPECS_SHA256 = "49b2fc4ce6217fcbe939ec267e7cc6bbb9033f8d414c1fca336533668d0981c9"
# The previous release's (R37) Home prompt: instructions.md alone, as bound (stripped) and as
# _upgrade_home_prompt hashes a system message (prompt + "\n"). Frozen for P3.5.
R37_PROMPT = (Path(__file__).parent / "fixtures" / "home_prompt_r37.md").read_text(encoding="utf-8").strip()
R37_INSTRUCTIONS_DIGEST = "e0a6212c017a39d68e86a31e7453d16942a9db26a7438772679405226a21ae77"
# The new Home prompts, pinned per family so any further change is deliberate.
HOME_PROMPT_DIGESTS = {
    "generic": "4631eacfefc77329c7e206aea16e34e87d438b43d2cc80639cab10afe3335816",
    "nemotron": "a9e20a117c64d469c3a50b13e314415214c4905ac42fd647133b4ff6afdeff45",
}
NOTICE = "Note: the last execution in this turn failed; the reply may overstate success."


def home_instructions(tmp_path, selection):
    return runtime.EginSession(Store(tmp_path / "s"), "profile", selection, "", []).instructions


# Family resolution -------------------------------------------------------------------------

@pytest.mark.parametrize("selection, family", [
    (NAVIGATOR, "nemotron"), (OTHER_ROUTE, "nemotron"), ("ollama-cloud:nemotron-3-super", "nemotron"),
    # Only families with their own profile file are listed; everything else is generic.
    ("ollama-local:gpt-oss:20b", "generic"), ("openai:gpt-5.1", "generic"),
    ("anthropic:claude-sonnet-5-6", "generic"), ("ollama-cloud:qwen3-coder:480b", "generic"),
    (GENERIC, "generic"), ("ollama-cloud:glm-5.3-flash", "generic"), (NEMOTRON_IN_URL, "generic"),
])
def test_the_family_comes_from_the_model_name_only(selection, family):
    from amazonia.model_profiles import family_of
    assert family_of(selection) == family


def test_every_listed_family_has_a_profile_and_a_missing_one_is_an_error(tmp_path, monkeypatch):
    from amazonia import model_profiles
    for _, family in model_profiles.FAMILIES:
        assert (AGENT / "profiles" / (family + ".md")).is_file()
    copy = tmp_path / "agent"
    (copy / "profiles").mkdir(parents=True)
    (copy / "profiles" / "generic.md").write_bytes((AGENT / "profiles" / "generic.md").read_bytes())
    monkeypatch.setattr(model_profiles, "AGENT", copy)
    assert model_profiles.home_guidance(GENERIC).endswith((AGENT / "profiles" / "generic.md")
                                                         .read_text(encoding="utf-8").strip())
    with pytest.raises(Blocked, match="model profile missing: nemotron"):
        model_profiles.home_guidance(NAVIGATOR)


def test_crlf_profile_files_give_the_same_prompt(tmp_path, monkeypatch):
    from amazonia import model_profiles
    expected = {sel: home_instructions(tmp_path, sel) for sel in (NAVIGATOR, GENERIC)}
    copy = tmp_path / "crlf"
    for source in [AGENT / "instructions.md", AGENT / "bounded_turn.md",
                   *(AGENT / "profiles").iterdir()]:
        target = copy / Path(str(source)).relative_to(Path(str(AGENT)))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert b"\r\n" in (copy / "profiles" / "nemotron.md").read_bytes()
    monkeypatch.setattr(model_profiles, "AGENT", copy)
    monkeypatch.setattr(runtime, "AGENT", copy)
    for selection, prompt in expected.items():
        assert home_instructions(tmp_path / "c", selection) == prompt
    assert runtime._turn_guidance(NAVIGATOR, 2) == (AGENT / "bounded_turn.md").read_text(encoding="utf-8").strip()


def test_the_same_model_on_two_routes_gets_the_same_home_prompt(tmp_path):
    assert home_instructions(tmp_path, NAVIGATOR) == home_instructions(tmp_path, OTHER_ROUTE)
    assert home_instructions(tmp_path, NEMOTRON_IN_URL) == home_instructions(tmp_path, GENERIC)


# Guidance in the system prompt, once --------------------------------------------------------

def test_the_home_system_prompt_carries_the_guidance_once(tmp_path):
    base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
    nemotron, generic = home_instructions(tmp_path, NAVIGATOR), home_instructions(tmp_path, GENERIC)
    for text in (nemotron, generic):
        assert text.startswith(base + "\n\n") and text.count(REPORTING_GUIDANCE) == 1
    for phrase in ("Use exact enum values", "Answer hypothetical decisions", "with {}"):
        assert nemotron.count(phrase) == 1 and phrase not in generic
    assert generic.count("inspect the browser_check action schema") == 1
    assert "You have a short turn" not in nemotron + generic


def test_other_sessions_keep_their_instructions(tmp_path):
    """Workers, investigations, probes and benchmarks pass their own instructions: no profile."""
    base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
    for selection in (NAVIGATOR, GENERIC):
        session = runtime.EginSession(Store(tmp_path / "w"), "worker", selection, "Be helpful", [])
        assert session.instructions == base + "\n\nBe helpful"


def test_a_user_message_no_longer_repeats_the_static_guidance(home, monkeypatch):
    agent = SimpleNamespace(selection=NAVIGATOR)
    plain, *_ = chat._prepare_prompt(home, agent, "profile-chat", "What is the status?")
    monkeypatch.setattr(chat, "verification_status", lambda home, session: {"alias": "host-1"})
    saved, *_ = chat._prepare_prompt(home, agent, "profile-chat", "What is the status?")
    for prompt in (plain, saved):
        assert prompt.startswith("What is the status?")
        assert REPORTING_GUIDANCE[:40] not in prompt and "home-verification-guidance" not in prompt
        for profile in ("generic", "nemotron"):
            text = (AGENT / "profiles" / (profile + ".md")).read_text(encoding="utf-8")
            assert not any(line and line in prompt for line in text.splitlines())
    # Session state that changes between turns is the only Home addition left on a message.
    assert "home-session-state" not in plain
    assert saved == plain + ("\n\n<home-session-state>\nThe current session has a saved SSH check. "
                             "Read inspect_status activity for its evidence.\n</home-session-state>")


@pytest.mark.parametrize("selection, steps, expected", [
    (NAVIGATOR, 2, True), (OTHER_ROUTE, 3, True), (NAVIGATOR, 30, False), (OTHER_ROUTE, 4, False),
    (GENERIC, 2, False), (NEMOTRON_IN_URL, 2, False),
])
def test_only_the_short_turn_note_stays_per_turn(selection, steps, expected):
    text = runtime._turn_guidance(selection, steps)
    assert text == ((AGENT / "bounded_turn.md").read_text(encoding="utf-8").strip() if expected else "")
    assert "Answer hypothetical decisions" not in text


TASK = "Solve this one competition using only public inputs. Report what you did concisely."
SHORT = (AGENT / "bounded_turn.md").read_text(encoding="utf-8").strip()


def _sent(tmp_path, selection, instructions, steps):
    """What one turn sends: the system instructions file and the step's message."""
    seen = {}

    def run_solution() -> dict:
        """Run the saved solution once."""
        return {}

    def runner(argv, **kwargs):
        seen["system"] = (kwargs["cwd"] / "instructions.md").read_text(encoding="utf-8")
        seen["message"] = json.loads(kwargs["data"]).get("message")
        result = {"messages": [], "events": [{"type": "done", "text": "ok"}], "stats": {}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    store = Store(tmp_path / f"sent-{steps}-{bool(instructions)}")
    runtime.EginSession(store, "pilot", selection, instructions, [run_solution], runner=runner).turn(
        "Solve comp and produce submission.csv.", max_steps=steps)
    return seen


@pytest.mark.parametrize("steps", [1, 3, 4, 60])
def test_non_home_nemotron_sessions_send_what_they_sent_before(tmp_path, binary, monkeypatch, steps):
    """B5, workers and investigations: start_turn never added per-turn text to a non-Home
    session (nor at HEAD before P3.3), and they receive no profile, so both B5 arms are unchanged."""
    from amazonia import providers
    monkeypatch.setenv(providers.credential_name(providers.credential_scope(NAVIGATOR)), "test-key")
    base = AGENT.joinpath("instructions.md").read_text(encoding="utf-8").strip()
    seen = _sent(tmp_path, NAVIGATOR, TASK, steps)
    assert seen == {"system": base + "\n\n" + TASK, "message": "Solve comp and produce submission.csv."}


@pytest.mark.parametrize("steps", [1, 3, 4, 60])
def test_home_nemotron_gets_the_bounded_line_once(tmp_path, binary, monkeypatch, steps):
    from amazonia import providers
    monkeypatch.setenv(providers.credential_name(providers.credential_scope(NAVIGATOR)), "test-key")
    seen = _sent(tmp_path, NAVIGATOR, "", steps)
    assert seen["system"] == home_instructions(tmp_path, NAVIGATOR)
    assert (seen["system"] + seen["message"]).count("Answer hypothetical decisions") == 1
    suffix = "\n\n" + SHORT if steps <= 3 else ""
    assert seen["message"] == "Solve comp and produce submission.csv." + suffix


def test_the_home_prompt_is_deterministic_across_processes(tmp_path):
    code = ("import sys; from pathlib import Path; from amazonia.egin_runtime import EginSession; from amazonia.storage import Store, digest; "
            "print(digest(EginSession(Store(Path(sys.argv[1])), 'p', sys.argv[2], '', []).instructions))")
    seen = set()
    for seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run([sys.executable, "-c", code, str(tmp_path / seed), NAVIGATOR], env=env,
                             capture_output=True, text=True, check=True).stdout.strip()
        seen.add(out)
    assert seen == {digest(home_instructions(tmp_path, NAVIGATOR))}
    assert home_instructions(tmp_path, NAVIGATOR) == home_instructions(tmp_path, NAVIGATOR)


# Reporting guidance -------------------------------------------------------------------------

def test_reporting_guidance_names_failed_and_the_last_execution():
    assert "failed means" in REPORTING_GUIDANCE
    assert "outcome of the last execution" in REPORTING_GUIDANCE
    assert "untested" in REPORTING_GUIDANCE


# Binding inputs -----------------------------------------------------------------------------

def test_the_previous_home_prompt_is_recorded_for_the_migration():
    assert digest(R37_PROMPT) == R37_INSTRUCTIONS_DIGEST
    assert hashlib.sha256((R37_PROMPT + "\n").encode()).hexdigest() == runtime.R37_HOME_PROMPT_SHA256
    # A checkpoint the previous release wrote carries exactly that prompt as its system message.
    fixture = json.loads((Path(__file__).parents[1] / "fixtures" /
                          "r38-p31-previous-release-navigator-home.json").read_text(encoding="utf-8"))
    system = fixture["state"]["messages"][0]["content"].partition("\n\n# Environment\n")[0]
    assert hashlib.sha256((system.replace("\r\n", "\n") + "\n").encode()).hexdigest() == runtime.R37_HOME_PROMPT_SHA256


def test_the_new_home_prompts_are_pinned(tmp_path):
    assert digest(home_instructions(tmp_path, GENERIC)) == HOME_PROMPT_DIGESTS["generic"]
    assert digest(home_instructions(tmp_path, NAVIGATOR)) == HOME_PROMPT_DIGESTS["nemotron"]


def test_tool_specs_and_fingerprints_are_unchanged(home, core_call):
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256
    from amazonia.user_turn import record_user_turn
    record_user_turn(home.store, "replay", "remember to use the reviewed pipeline")  # R39 F2.2 gate
    failed, proposal = core_call("propose", {"action": "remember", "parameters": {
        "project": "project-1", "text": "Use the reviewed pipeline."}})
    assert not failed
    assert proposal["fingerprint"] == "003f0a41f69f7ed355832d91c9ea41ca5182cae663c03074f2f692ca5f5bdd5b"


# The failed-last-execution flag --------------------------------------------------------------

DONE = {"status": "done", "events": [{"type": "done", "text": "Success: all checks pass."}]}


@pytest.mark.parametrize("results, flagged", [
    ([{"exit_code": 0}, {"exit_code": 1}], True),
    ([{"exit_code": 0}, {"returncode": 2, "stdout": ""}], True),
    ([{"exit_code": None, "stderr": "Worker deadline exceeded"}], True),
    ([{"exit_code": 1}, {"exit_code": 0}], False),
    ([{"exit_code": 1}, {"exit_code": 0}, "read text", {"rows": 3}], False),
    ([{"exit_code": 0}, {"job_id": "1", "state": "FAILED", "exit_code": "1:0"}], False),
    (["no execution"], False),
    # diagnostic_process.read: a null code while starting or running is not an outcome yet.
    ([{"exit_code": 0}, {"status": "running", "exit_code": None, "output": "", "diagnostic_only": True}], False),
    ([{"exit_code": 1}, {"status": "starting", "exit_code": None, "output": ""}], True),
    ([{"status": "timeout", "exit_code": None, "output": "", "diagnostic_only": True}], True),
    ([{"status": "exited", "exit_code": 3, "output": "", "diagnostic_only": True}], True),
    # action_history result receipts
    ([{"id": "p1", "action": "test_worktree", "status": "completed", "result": {"passed": False}}], True),
    ([{"id": "p1", "action": "test_worktree", "status": "completed", "result": {"passed": True}}], False),
    ([{"id": "p1", "action": "code_task", "status": "completed", "result": {"exit_code": 2}}], True),
    ([{"id": "p1", "action": "submit", "status": "needs_reconciliation"}], True),
    ([{"id": "p1", "action": "remember", "status": "failed", "error": "x"}], True),
    ([{"exit_code": 1}, {"id": "p1", "action": "remember", "status": "completed", "result": {}}], True),
    ([{"exit_code": 1}, {"id": "p1", "action": "remember", "status": "pending"}], True),
])
def test_a_reply_after_a_failed_last_execution_is_flagged(results, flagged):
    task = task_state("fixture", constraints={}, criteria=["reply"])
    for result in results:
        observe_tool(task, "run_check", {}, result=result)
    assert finish_turn({"task": task}, DONE) == "Success: all checks pass."
    assert task.get("reply_after_failed_execution", False) is flagged


def test_an_error_from_another_tool_or_a_rejected_call_is_not_an_execution_outcome():
    task = task_state("fixture", constraints={}, criteria=["reply"])
    observe_tool(task, "run_check", {}, result={"exit_code": 0})
    observe_tool(task, "read_file", {}, error="INTERNAL", ran=True)
    observe_tool(task, "run_check", {"x": 1}, error="INVALID_ARGUMENT")  # rejected before it ran
    finish_turn({"task": task}, DONE)
    assert "reply_after_failed_execution" not in task and task["phase"] == "blocked"


def test_an_execution_tool_that_raises_is_a_failed_execution():
    task = task_state("fixture", constraints={}, criteria=["reply"])
    observe_tool(task, "run_check", {}, result={"exit_code": 0})
    observe_tool(task, "run_check", {}, error="INTERNAL", ran=True)
    observe_tool(task, "read_file", {"path": "log"}, result="the log text")
    finish_turn({"task": task}, DONE)
    assert task["reply_after_failed_execution"] is True and task["phase"] == "completed"


def _bridge_call(env, name):
    request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"],
                                     headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
                                     data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                                      "params": {"name": name, "arguments": {}}}).encode())
    with urllib.request.urlopen(request, timeout=5) as reply:
        assert not json.load(reply)["result"]["isError"]


@pytest.mark.parametrize("codes, flagged", [([0, 1], True), ([1, 0], False)])
def test_a_scripted_turn_flags_success_after_a_failed_last_run(tmp_path, binary, codes, flagged):
    from amazonia import trace
    outcomes = iter(codes)

    def run_check() -> dict:
        """Run the saved check once."""
        return {"exit_code": next(outcomes), "stdout": "fixture"}

    def runner(argv, **kwargs):
        for _ in codes:
            _bridge_call(kwargs["env"], "run_check")
        result = {"messages": [], "events": [{"type": "done", "text": "Success: the solution works."}],
                  "stats": {"model_calls": 1}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    store = Store(tmp_path / "state")
    session = runtime.EginSession(store, "flag", GENERIC, "", [run_check], runner=runner)
    reply = session.turn("Fix it", max_steps=3)
    assert reply["text"] == "Success: the solution works."
    assert reply["task"].get("reply_after_failed_execution", False) is flagged
    step = store.get("egin_step_log", "flag")["steps"][-1]
    assert step["reply_after_failed_execution"] is flagged
    report = trace.build(store, "flag")
    assert report["steps"][-1]["reply_after_failed_execution"] is flagged
    assert report["totals"]["replies_after_failed_execution"] == int(flagged)
    assert ("Replies after a failed last execution: " + str(int(flagged))) in trace.render(report)


class _Terminal:
    def __init__(self):
        self.lines, self.replies = [], []

    def line(self, value="", *, style=None):
        self.lines.append(value)

    def reply(self, message):
        self.replies.append(message)


@pytest.mark.parametrize("flagged", [True, False])
def test_home_chat_shows_a_one_line_notice_and_keeps_the_reply(home, flagged):
    from amazonia.chat_display import _display_turn
    terminal = _Terminal()
    task = {"phase": "completed", **({"reply_after_failed_execution": True} if flagged else {})}
    _display_turn(home, "notice", {"text": "All good.", "task": task, "turn_events": []}, None,
                  Actions(home), terminal)
    assert terminal.replies == ["All good."]
    assert (NOTICE in terminal.lines) is flagged


def test_native_turn_flags_success_after_a_failed_last_run(tmp_path, mock_provider, monkeypatch):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, sha = runtime.verified_binary(Store(Path(source)))
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(binary))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", sha)
    settings, env = runtime.model_settings(GENERIC)
    settings["base_url"] = mock_provider.url + "/v1"
    monkeypatch.setattr(runtime, "model_settings", lambda selection: (settings, env))
    outcomes = iter([0, 1])

    def run_check() -> dict:
        """Run the saved check once."""
        return {"exit_code": next(outcomes)}

    mock_provider.replies.extend([("amazonia__run_check", {}), ("amazonia__run_check", {}), "It works."])
    store = Store(tmp_path / "state")
    session = runtime.EginSession(store, "native-flag", GENERIC, "Use the tool.", [run_check])
    reply = session.turn("Run the check", timeout=60, max_steps=5)
    assert reply["text"] == "It works." and reply["task"]["reply_after_failed_execution"] is True


def test_the_flag_survives_a_continuation_slice(tmp_path, binary):
    from amazonia import trace

    def run_check() -> dict:
        """Run the saved check once."""
        return {"exit_code": 1}

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        if "message" in payload:
            _bridge_call(kwargs["env"], "run_check")
            result = {"messages": [{"role": "user", "content": "Fix it"}], "events": [], "stats": {},
                      "status": "running"}
        else:
            result = {"messages": payload["messages"], "stats": {}, "status": "done",
                      "events": [{"type": "done", "text": "Fixed and verified."}]}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    store = Store(tmp_path / "state")
    session = runtime.EginSession(store, "home", GENERIC, "", [run_check], runner=runner, local_session=True)
    with pytest.raises(Blocked, match="budget exhausted"):
        session.turn("Fix it", max_steps=1)
    reply = session.turn(None, max_steps=1, timeout=30, resume_slice=True)
    assert reply["text"] == "Fixed and verified." and reply["task"]["reply_after_failed_execution"] is True
    steps = store.get("egin_step_log", "home")["steps"]
    assert [s["reply_after_failed_execution"] for s in steps] == [None, True]
    assert trace.build(store, "home")["totals"]["replies_after_failed_execution"] == 1


def test_an_older_step_record_without_the_flag_reads_as_none(tmp_path):
    from amazonia import trace
    store = Store(tmp_path / "state")
    store.put("egin_step_log", "old", {"version": 1, "session": "old", "next": 2, "capabilities": [],
                                       "steps": [{"step": 1, "status": "done", "tools": [], "error_codes": []}]})
    report = trace.build(store, "old")
    assert report["steps"][0]["reply_after_failed_execution"] is None
    assert report["totals"]["replies_after_failed_execution"] == 0


class _ApprovalTerminal(_Terminal):
    def activity(self, label):
        from contextlib import contextmanager

        @contextmanager
        def scope():
            yield lambda *args: None
        return scope()

    def json(self, value):
        self.lines.append(value)


def ping() -> str:
    """Return a constant."""
    return "pong"


@pytest.mark.parametrize("dispatch_fails", [True, False])
def test_an_approval_follow_up_after_a_failed_action_is_flagged(tmp_path, binary, monkeypatch, dispatch_fails):
    from amazonia.chat_approvals import _approve
    from amazonia.home import Home
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    rec = actions.propose("remember", {"project": "coffee", "text": "fixture"}, "approval")
    if dispatch_fails:
        def fail(self, action, parameters):
            raise Blocked("fixture outcome unconfirmed")
        monkeypatch.setattr(Actions, "_dispatch", fail)

    def runner(argv, **kwargs):
        result = {"messages": [], "events": [{"type": "done", "text": "Done; tests pass."}], "stats": {},
                  "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")

    agent = runtime.EginSession(home.store, "approval-turn", GENERIC, "", [ping], runner=runner)
    monkeypatch.setattr("builtins.input", lambda prompt: "y")
    terminal = _ApprovalTerminal()
    try:
        _approve(rec["id"], home, "approval", agent, actions, terminal)
    finally:
        home.ssh_sessions.close()
    assert actions.receipt(rec["id"], "approval")["status"] == (
        "needs_reconciliation" if dispatch_fails else "completed")
    assert terminal.replies == ["Done; tests pass."]
    assert (NOTICE in terminal.lines) is dispatch_fails
    task = home.store.get("egin_sessions", "approval-turn")["task"]
    assert task.get("reply_after_failed_execution", False) is dispatch_fails
    assert agent.prior_execution is None
