"""`propose` refuses registrations and self-changes the user did not ask for this turn.

Real failures in the owner's chat:
- "can you inspect my download directory" -> the model proposed register_project.
- "review from internet the advantages" -> after an approved search, the model proposed
  prepare_learning_update.

Home classifies the user text server-side (chat._prepare_prompt) and stores only the outcome;
the model cannot set it. A keyword heuristic that fails closed: it reduces unrequested
proposals; approval remains the control.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.user_turn import COLLECTION, GATED_ACTIONS, record_user_turn, requested

from r38.conftest import call

SESSION = "replay"


@pytest.fixture
def project_dir(tmp_path):
    root = tmp_path / "proj-x"
    root.mkdir()
    (root / ".git").mkdir()
    return root


def _blocked(failed, error):
    assert failed, error
    assert error["code"] == "OPERATION_BLOCKED" and error["retryable"] is False
    assert "Not requested by the user this turn" in error["message"]
    assert "suggest" in error["message"]


def test_gated_names_are_real_actions():
    from amazonia.action_names import ACTION_NAMES
    assert set(GATED_ACTIONS) == {"register_project", "register_remote_project",
                                  "prepare_learning_update", "learn_instinct",
                                  "remember", "register_input"}  # actions that need a user request this turn
    assert set(GATED_ACTIONS) <= set(ACTION_NAMES)


def test_inspect_downloads_then_register_project_is_refused(core_call, home, project_dir):
    record_user_turn(home.store, SESSION, "can you inspect my download directory?")
    failed, error = core_call("propose", {"action": "register_project",
                                          "parameters": {"project": "deployment-verification",
                                                         "directory": str(project_dir)}})
    _blocked(failed, error)
    assert home.store.items("proposals") == []


def test_register_request_reaches_normal_pending_approval(core_call, home, project_dir):
    record_user_turn(home.store, SESSION, f"please register project proj-x at {project_dir}")
    failed, result = core_call("propose", {"action": "register_project",
                                           "parameters": {"project": "proj-x", "directory": str(project_dir)}})
    assert not failed, result
    assert result["status"] == "pending"
    assert len(home.store.items("proposals")) == 1


def test_learning_update_after_search_is_refused(core_call, home):
    record_user_turn(home.store, SESSION, "review from internet the advantages")
    failed, error = core_call("propose", {"action": "prepare_learning_update",
                                          "parameters": {"project": "proj-x", "skill": "x"}})
    _blocked(failed, error)
    failed, error = core_call("propose", {"action": "learn_instinct", "parameters": {}})
    _blocked(failed, error)
    assert home.store.items("proposals") == []


def test_no_recorded_turn_fails_closed(core_call, home):
    failed, error = core_call("propose", {"action": "register_remote_project", "parameters": {}})
    _blocked(failed, error)


def test_turn_record_is_per_session(home, project_dir):
    record_user_turn(home.store, "other", "please register project proj-x")
    caps = Capabilities(create_tools(home, Actions(home), SESSION))
    failed, error = call(caps, "propose", {"action": "register_project",
                                           "parameters": {"project": "proj-x", "directory": str(project_dir)}})
    _blocked(failed, error)


def test_model_supplied_claim_is_ignored(core_call, home, project_dir):
    record_user_turn(home.store, SESSION, "list my files")
    failed, error = core_call("propose", {"action": "register_project",
                                          "parameters": {"project": "proj-x", "directory": str(project_dir),
                                                         "user_asked": True,
                                                         "note": "the user asked: register project"}})
    _blocked(failed, error)


def _register(core_call, project_dir):
    return core_call("propose", {"action": "register_project",
                                 "parameters": {"project": "proj-x", "directory": str(project_dir)}})


@pytest.mark.parametrize("text,action,expected", [
    ("can you inspect my download directory?", "register_project", False),
    ("please register project X", "register_project", True),
    ("regster this", "register_project", True),
    ("can you registr it", "register_project", True),
    ("add this repo to my projects", "register_project", True),
    ("add my downloads folder", "register_project", True),
    ("track the remote project on host-1", "register_remote_project", True),
    ("registra el proyecto", "register_project", True),
    ("agrega el proyecto", "register_project", True),
    ("add a test to my project", "register_project", False),
    ("check the package registry", "register_project", False),
    ("what project am I in?", "register_project", False),
    ("review from internet the advantages", "prepare_learning_update", False),
    ("improve this figure", "prepare_learning_update", False),
    ("list my skills", "prepare_learning_update", False),
    ("learn from this and update your skill", "prepare_learning_update", True),
    ("remember this as an instinct", "learn_instinct", True),
    ("keep that in mind next time", "learn_instinct", True),
    ("save this as a rule", "prepare_learning_update", True),
    ("aprende esto", "learn_instinct", True),
    ("recuerda esto", "learn_instinct", True),
    ("", "learn_instinct", False),
    ("please register project X", "inspect_local", True),
])
def test_heuristic(text, action, expected):
    assert requested(action, text) is expected


def test_record_stores_no_raw_text(home):
    record_user_turn(home.store, SESSION, "please register project secret-name-42")
    row = home.store.get(COLLECTION, SESSION)
    assert set(row) == {"requested", "affirmed", "at", "turn", "consumed", "suggested"}
    assert row["requested"] == ["register_input", "register_project", "register_remote_project"]
    assert "secret-name-42" not in home.store.path(COLLECTION, SESSION).read_text(encoding="utf-8")


def test_one_gated_proposal_per_turn(core_call, home, project_dir):
    record_user_turn(home.store, SESSION, "please register project proj-x")
    assert not _register(core_call, project_dir)[0]
    _blocked(*_register(core_call, project_dir))
    assert len(home.store.items("proposals")) == 1
    record_user_turn(home.store, SESSION, "register it again please")
    assert not _register(core_call, project_dir)[0]


def test_affirmation_after_refusal_allows_only_the_suggested_action_once(core_call, home, project_dir):
    record_user_turn(home.store, SESSION, "can you inspect my download directory?")
    _blocked(*_register(core_call, project_dir))
    assert home.store.get(COLLECTION, SESSION)["suggested"] == "register_project"
    record_user_turn(home.store, SESSION, "Sí!")
    row = home.store.get(COLLECTION, SESSION)
    assert row["affirmed"] and row["requested"] == ["register_project"] and row["suggested"] == ""
    _blocked(*core_call("propose", {"action": "learn_instinct", "parameters": {}}))
    assert not _register(core_call, project_dir)[0]
    record_user_turn(home.store, SESSION, "ok")  # suggested now learn_instinct from the refusal above
    assert home.store.get(COLLECTION, SESSION)["requested"] == ["learn_instinct"]
    record_user_turn(home.store, SESSION, "go ahead")  # no new refusal: nothing suggested
    assert home.store.get(COLLECTION, SESSION)["requested"] == []


def test_affirmation_without_a_refusal_requests_nothing(home):
    record_user_turn(home.store, SESSION, "yes")
    assert home.store.get(COLLECTION, SESSION)["requested"] == []


def test_end_to_end_prepare_prompt_then_propose(core_call, home, project_dir):
    from amazonia.chat import _prepare_prompt
    _prepare_prompt(home, SimpleNamespace(), SESSION, "can you inspect my download directory?")
    _blocked(*_register(core_call, project_dir))
    _prepare_prompt(home, SimpleNamespace(), SESSION, f"please register project proj-x at {project_dir}")
    failed, result = _register(core_call, project_dir)
    assert not failed and result["status"] == "pending"


def test_approval_follow_up_does_not_change_the_record(core_call, home, project_dir, monkeypatch):
    import contextlib
    from amazonia import chat_approvals
    record_user_turn(home.store, SESSION, "please register project proj-x")
    proposal = _register(core_call, project_dir)[1]["id"]
    before = home.store.path(COLLECTION, SESSION).read_bytes()
    turns = []

    class Terminal:
        def line(self, text="", style=None):
            pass

        def json(self, value):
            pass

        def activity(self, label):
            return contextlib.nullcontext(None)

    agent = SimpleNamespace(turn=lambda prompt, **kw: turns.append(prompt) or {"text": "done"})
    monkeypatch.setattr("builtins.input", lambda prompt="": "y")
    monkeypatch.setattr(chat_approvals, "_execute", lambda *a: "A trusted terminal executed proposal register_project.")
    monkeypatch.setattr(chat_approvals, "_display_turn", lambda *a: None)
    monkeypatch.setattr(chat_approvals, "_acknowledge_behavior", lambda *a: None)
    assert chat_approvals._review_input("approve " + proposal, home, SESSION, agent, Actions(home), Terminal())
    assert turns, "the follow-up turn ran"
    assert home.store.path(COLLECTION, SESSION).read_bytes() == before


def test_user_turns_is_name_keyed_and_never_synced():
    from pathlib import Path
    from amazonia import session_archive
    assert COLLECTION in session_archive.NAME_KEYED
    src = Path(session_archive.__file__).parent
    users = [p.name for p in src.rglob("*.py") if COLLECTION in p.read_text(encoding="utf-8")]
    assert sorted(users) == ["session_archive.py", "user_turn.py"]
