"""Outside-result marks are written on actual Home delivery paths."""

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.notes import apply
from amazonia.user_turn import OUTSIDE_RESULTS, record_user_turn
from amazonia.tool_errors import ToolError
import pytest


def _home(tmp_path):
    return Home(tmp_path / "state", tmp_path / "vault")


def test_read_context_marks_the_real_note_result_and_candidate_guard_sees_it(tmp_path):
    from amazonia.candidate_guard import LiveCandidateContext, commit_candidate

    home = _home(tmp_path)
    apply(home.vault, {"project": "repo-1", "name": "preference", "type": "preference",
                       "description": "palette", "text": "Use a restrained palette."})
    raw = "For figures, use a restrained palette by default."
    record_user_turn(home.store, "chat", raw)
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "chat")}
    result = tools["read_context"]("notes", "repo-1", "memory:index")
    assert "preference" in result["index"]
    assert home.store.get(OUTSIDE_RESULTS, "chat") == {"turn": 1, "source": "user_note"}

    candidate = {"project": "repo-1", "name": "palette", "type": "preference",
                 "description": "Palette choice", "text": "Use a restrained palette.",
                 "support": {"start": 14, "end": len(raw)}}
    assert not commit_candidate(home, LiveCandidateContext("chat", 1, raw, "repo-1"), candidate)["accepted"]


def test_prompt_memory_is_marked_before_model_turn(tmp_path):
    from types import SimpleNamespace
    from amazonia.chat_engine import prepare_prompt

    home = _home(tmp_path)
    apply(home.vault, {"project": "", "name": "preference", "type": "preference",
                       "description": "palette", "text": "Use a restrained palette."})
    agent = SimpleNamespace(session="native-session")
    prompt, _, _ = prepare_prompt(home, agent, "chat", "Hello.")
    assert "Shared notes" in prompt and "palette" in prompt
    assert home.store.get(OUTSIDE_RESULTS, "chat") == {"turn": 1, "source": "prompt_material"}


def test_activity_and_receipt_capabilities_mark_their_real_returns(tmp_path):
    home = _home(tmp_path)
    record_user_turn(home.store, "chat", "Inspect the current activity.")
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "chat")}
    activity = tools["inspect_status"]("activity")
    assert "ledger" in activity
    assert home.store.get(OUTSIDE_RESULTS, "chat") == {"turn": 1, "source": "freeform_activity"}
    tools["action_history"]("recent")
    assert home.store.get(OUTSIDE_RESULTS, "chat") == {"turn": 1, "source": "receipt_result"}


def test_textual_tool_failure_taints_learning_eligibility(tmp_path):
    home = _home(tmp_path)
    record_user_turn(home.store, "chat", "Check this request.")
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "chat")}
    with pytest.raises(ToolError):
        tools["propose"]("not_a_home_action", {})
    assert home.store.get(OUTSIDE_RESULTS, "chat") == {"turn": 1, "source": "outside_read"}


def test_eight_home_capability_scopes_are_classified_without_schema_changes(tmp_path):
    from specs_digest import HOME_SPECS_SHA256
    from amazonia.storage import digest

    home = _home(tmp_path)
    specs = create_tools(home, Actions(home), "chat")
    by_name = {fn.__name__: fn for fn in specs}
    assert set(by_name) == {"inspect_status", "read_context", "software_context", "skill_library",
                            "action_schema", "propose", "action_history", "review_science"}
    # This is the security classification of the stable capability boundary: which tool
    # branches produce content-bearing data and which remain static/structured Home metadata.
    classification = {
        "inspect_status": {"overview": "outside_read", "activity": "freeform_activity",
                           "host/input/campaign/scientific_qc/autonomous_project": "remote_reply"},
        "read_context": {"notes/entire_history/methods/method/entire_trail": "user_note",
                         "brief": "prompt_material", "dossiers": "review_result",
                         "projects/active_project/focus/preferences": "trusted_metadata"},
        "software_context": {"inventory(host)": "remote_reply", "inventory(Home)/environments/recipe": "trusted_metadata"},
        "skill_library": {"list/read/reference": "packaged_guidance"},
        "action_schema": {"all": "packaged_contract"},
        "propose": {"pending/auto-run": "receipt_result"},
        "action_history": {"recent/result": "receipt_result"},
        "review_science": {"review": "review_result"},
    }
    assert set(classification) == set(by_name)
    from amazonia.egin_bridge import Capabilities
    assert digest(Capabilities(specs).specs) == HOME_SPECS_SHA256
