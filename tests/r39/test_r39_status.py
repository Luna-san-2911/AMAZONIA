"""F2.4: inspect_status overview tells the model its mode and the owner's grants.

Option (A): only the tool *result* changes, so the specs digest, prompts and bindings stay
as R38 pinned them and no migration is needed. Offline: scripted Remote, no model calls.
"""
from __future__ import annotations

import json

from amazonia import autonomy, class_grants, user_turn
from amazonia.grant_status import ACTIVE
from amazonia.action_effects import FLOOR, NEVER_AUTO
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.storage import digest

# Copied from tests/r38/test_r38_profiles.py: the R38-pinned Home specs digest.
HOME_SPECS_SHA256 = "49b2fc4ce6217fcbe939ec267e7cc6bbb9033f8d414c1fca336533668d0981c9"

SESSION = "replay"


def _overview(core_call):
    failed, out = core_call("inspect_status", {"scope": "overview"})
    assert not failed, out
    return out["autonomy"]


def test_supervised_by_default_with_the_grant_command(core_call):
    section = _overview(core_call)
    assert section["mode"] == "supervised"
    assert section["grants"] == []
    assert section["workspace_autonomy"] == "supervised"
    assert f"amazonia autonomy grant --class <class> --session {SESSION}" in section["grant_command"]
    for cls in FLOOR:
        assert cls in section["never_automatic"]
    for action in NEVER_AUTO:
        assert action in section["never_automatic"]
    assert "terminal" in section["how_to_grant"] and "chat" in section["how_to_grant"]


def test_grants_for_this_session_and_all_sessions_are_listed(home, core_call):
    class_grants.grant(home.store, ["read"], session=SESSION, days=7)
    class_grants.grant(home.store, ["project-setup"], all_sessions=True)
    class_grants.grant(home.store, ["read"], session="someone-else")
    section = _overview(core_call)
    assert section["mode"] == ACTIVE
    rows = {tuple(r["classes"]): r for r in section["grants"]}
    assert rows[("read",)]["scope"] == "this session"
    assert rows[("project-setup",)]["scope"] == "all sessions"
    assert len(section["grants"]) == 2  # another session's grant is not shown
    assert all(set(r) == {"classes", "scope", "expires"} for r in section["grants"])
    assert all("T" in r["expires"] and r["expires"].endswith("+00:00") for r in section["grants"])


def test_workspace_autonomy_and_stale_grants(home, core_call, monkeypatch):
    autonomy.set_workspace(home.store, True)
    class_grants.grant(home.store, ["read"], session=SESSION)
    monkeypatch.setattr(class_grants, "table_digest", lambda: "other-table")
    section = _overview(core_call)
    assert section["workspace_autonomy"] == "autonomous"
    assert section["grants"] == [] and section["stale_grants"] == 1
    home.store.put("autonomy", "workspace", {"mode": "workspace", "digest": "bad"})
    assert _overview(core_call)["workspace_autonomy"].startswith("invalid")


def test_no_secrets_digests_or_paths(home, core_call, tmp_path):
    class_grants.grant(home.store, ["read"], session=SESSION)
    text = json.dumps(_overview(core_call))
    record = home.store.items(class_grants.COLLECTION)[0]
    assert record["digest"] not in text and record["id"] not in text
    assert tmp_path.name not in text
    assert "\\" not in text and ":/" not in text


def test_specs_digest_is_unchanged(home):
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256


def test_taint_and_per_turn_budget(home, core_call):
    user_turn.record_user_turn(home.store, SESSION, "search the literature")
    section = _overview(core_call)
    assert section["paused_until_next_message"] is False
    assert section["auto_runs_left_this_turn"] == user_turn.AUTO_RUNS_PER_TURN
    with home.store.transaction("approvals", wait=5):
        assert user_turn.take_auto_run(home.store, SESSION)
    user_turn.taint_after_egress(home.store, SESSION, "search_literature")
    section = _overview(core_call)
    assert section["paused_until_next_message"] is True
    assert section["auto_runs_left_this_turn"] == user_turn.AUTO_RUNS_PER_TURN - 1
    user_turn.record_user_turn(home.store, SESSION, "thanks")
    section = _overview(core_call)
    assert section["paused_until_next_message"] is False
    assert section["auto_runs_left_this_turn"] == user_turn.AUTO_RUNS_PER_TURN


def test_honoured_legacy_inspect_grant_is_listed(home, core_call):
    autonomy.set_local_inspection(home.store, True, session=SESSION)
    section = _overview(core_call)
    assert section["mode"] == ACTIVE
    assert [r["classes"] for r in section["grants"]] == [["read"]]
    assert "legacy" in section["grants"][0]["scope"]
    autonomy.set_local_inspection(home.store, True, session="someone-else")
    assert _overview(core_call)["grants"] == []


def test_auto_explains_the_same_floor_line(core_call):
    assert class_grants.never_automatic() in class_grants.EXPLAIN
    assert _overview(core_call)["never_automatic"] == class_grants.never_automatic()
