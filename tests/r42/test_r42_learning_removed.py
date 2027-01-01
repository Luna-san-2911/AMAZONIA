"""Removed learning capabilities are refused while legacy records remain inert."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from amazonia.action_registry import registry
from amazonia.actions import Actions
from amazonia.code import publish_worktree
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.home import Home
from amazonia.proposal_expiry import require_known
from amazonia.skills import skill
from amazonia.storage import digest
from amazonia.tool_errors import ToolError
from r38.conftest import home, remote  # noqa: F401 - fixtures

REMOVED = ("learn_instinct", "prepare_learning_update", "evaluate_learning_update",
           "control_learning_update")
SIGNED = Path(__file__).parents[1] / "r41" / "fixtures" / "signed_proposals.json"


def test_removed_actions_refuse_signed_proposals_and_allow_rejection(home):
    actions = Actions(home)
    rows = json.loads(SIGNED.read_text(encoding="utf-8"))
    for name in REMOVED:
        assert name not in registry().actions
        body = next(row for row in rows.values() if row["action"] == name)
        rec = {"id": "p-" + name, **body, "fingerprint": digest(body),
               "status": "pending", "created_at": time.time()}
        home.store.put("proposals", rec["id"], rec)
        path = home.store.path("proposals", rec["id"])
        before = path.read_bytes()
        with pytest.raises(ToolError, match=name):
            require_known(rec)
        with pytest.raises(ToolError, match=name):
            actions.execute(rec["id"], rec["session"], rec["fingerprint"])
        assert path.read_bytes() == before
        assert actions.reject(rec["id"], rec["session"]) == {"rejected": rec["id"]}


def test_existing_code_task_proposal_keeps_its_signed_fingerprint():
    rows = json.loads(SIGNED.read_text(encoding="utf-8"))
    body = rows["code_task/standard"]
    require_known({"id": "legacy-code-task", **body, "fingerprint": digest(body), "status": "pending"})


def test_old_learning_rows_do_not_enter_chat_or_skill_text(home):
    store = home.store
    name = "github-development"
    baseline = skill(name)
    candidate = {
        "repository": "amazonia", "kind": "skill", "name": name, "candidate": "PRIVATE-OVERLAY",
        "expected_baseline": digest(baseline), "instincts": ["old"],
        "path": f"src/amazonia/agent/skills/{name}/SKILL.md", "packaged_sha256": digest(baseline),
        "instinct_revisions": {"old": "a" * 64},
    }
    update = "u-" + digest(candidate)[:40]
    asset = "asset-" + digest(["skill", name])[:32]
    old = {
        "instincts": {"old": {"id": "old", "project": "", "role": "core", "active": True,
                               "trigger": "PRIVATE-LEGACY-TRIGGER", "action": "PRIVATE-LEGACY-ACTION"}},
        "learning_updates": {update: {**candidate, "id": update, "status": "active",
                                      "baseline": baseline, "candidate_sha256": digest(candidate["candidate"])}},
        "learning_active_assets": {asset: {"update": update}},
        "learning_evaluations": {update: {"passed": True}},
    }
    before = {}
    for category, rows in old.items():
        before[category] = {}
        for key, row in rows.items():
            store.put(category, key, row)
            before[category][key] = store.path(category, key).read_bytes()

    class Agent:
        session = "legacy-chat"

    from amazonia.chat_engine import prepare_prompt
    prompt, _, _ = prepare_prompt(home, Agent(), "legacy-chat", "hello")
    assert "PRIVATE-LEGACY-ACTION" not in prompt
    assert "PRIVATE-OVERLAY" not in prompt
    tools = {fn.__name__: fn for fn in create_tools(home, Actions(home), "legacy-chat")}
    assert len(tools) == 8
    assert tools["skill_library"]("read", name) == baseline != candidate["candidate"]
    from amazonia.notes import folder, read_all
    try:
        imported = read_all(home.vault, "")
    except ToolError as exc:
        assert exc.details.get("availability") == "unavailable"
        assert not (home.vault.root / folder("")).exists()
    else:
        assert any("PRIVATE-LEGACY-ACTION" in row["text"] for row in imported)
    assert all(store.path(category, key).read_bytes() == raw
               for category, rows in before.items() for key, raw in rows.items())


def test_retired_learning_worktree_cannot_be_published(home, tmp_path):
    home.store.put("worktrees", "old", {"id": "old", "project": "p",
                    "learning_update": "legacy-update", "path": str(tmp_path / "missing")})
    with pytest.raises(ToolError, match="feature that no longer exists"):
        publish_worktree(home.store, "old", "title", "body", "digest")


def test_learning_scopes_and_overlay_reads_are_absent(home):
    tools = create_tools(home, Actions(home), "scope-check")
    specs = Capabilities(tools).specs
    read = next(tool for tool in specs if tool["name"] == "read_context")
    library = next(tool for tool in specs if tool["name"] == "skill_library")
    assert not {"learning", "instincts", "memory_domains"} & set(
        read["inputSchema"]["properties"]["scope"]["enum"])
    assert "role" not in read["inputSchema"]["properties"]
    assert "asset" not in library["inputSchema"]["properties"]["scope"]["enum"]
