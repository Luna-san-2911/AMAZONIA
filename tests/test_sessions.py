"""Independent Egin conversations, explicit ownership and worktree isolation.

The number of local conversations is deliberately unrelated to the five
autonomous Remote project-worker slots. These tests never call a model.
"""
from contextlib import ExitStack

import pytest

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.session_registry import (
    is_active, list_sessions, new_session_id, open_interactive,
    scoped_code_task_id,
)
from amazonia.storage import Blocked, Store


def test_many_interactive_sessions_are_independent_and_do_not_use_hpc_slots(tmp_path):
    store = Store(tmp_path / "home")
    checkpoints = set()
    with ExitStack() as stack:
        for index in range(12):
            session = f"research-{index}"
            internal = stack.enter_context(
                open_interactive(store, session, "ollama-local:local-test")
            )
            assert internal.startswith("chat-")
            checkpoints.add(internal)
        assert len(checkpoints) == 12
        rows = list_sessions(store)
        assert len(rows) == 12
        assert all(row["active"] for row in rows)
        assert all(row["checkpoint_status"] == "not_started" for row in rows)
        assert not store.items("autonomous_home_projects")
    assert len(list_sessions(store)) == 12
    assert not any(row["active"] for row in list_sessions(store))
    # No hard limit or global process lock; only the real host's capacity
    # and its separate authorization registry determine other constraints.


def test_same_id_is_exclusive_while_another_id_can_run(tmp_path):
    store = Store(tmp_path / "state")
    with open_interactive(store, "blueberry", "ollama-local:example") as one:
        assert is_active(store, "blueberry")
        with pytest.raises(Blocked, match="already running"):
            with open_interactive(store, "blueberry", "ollama-local:example"):
                pytest.fail("A second process must never own the same Egin session")
        with open_interactive(store, "coffee", "ollama-local:example") as two:
            assert one != two
            assert is_active(store, "coffee")
            assert list_sessions(store, "coffee")[0]["active"]
    with open_interactive(store, "blueberry", "ollama-local:example") as reopened:
        assert reopened == one
    assert list_sessions(store, "blueberry")[0]["opens"] == 2


def test_legacy_egin_sessions_remain_reusable_and_model_binding_is_pinned(tmp_path):
    store = Store(tmp_path)
    store.put("egin_sessions", "legacy", {"binding": "recorded", "status": "done"})
    with open_interactive(store, "legacy", "ollama-local:first") as internal:
        assert internal == "legacy"
    with pytest.raises(Blocked, match="another model"):
        with open_interactive(store, "legacy", "ollama-local:second"):
            pytest.fail("Do not change the binding of an existing conversation")
    assert store.get("egin_sessions", "legacy")["status"] == "done"


def test_distinct_code_task_ids_are_scoped_to_session_not_worker_limit(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    payload = {
        "project": "coffee", "task_id": "same-label", "objective": "Inspect and improve code",
        "model": "ollama-local:test", "skills": [],
    }
    left = actions.propose("code_task", payload, "zed-left")
    right = actions.propose("code_task", payload, "zed-right")
    left_task = left["parameters"]["task_id"]
    right_task = right["parameters"]["task_id"]
    assert left_task != right_task
    assert left_task == scoped_code_task_id("zed-left", "same-label")
    assert right_task == scoped_code_task_id("zed-right", "same-label")
    assert left_task.startswith("chat-same-label-")
    assert left["fingerprint"] != right["fingerprint"]
    assert left["parameters"]["guidance_snapshot"] == right["parameters"]["guidance_snapshot"]
    with pytest.raises(Blocked):
        actions.execute(left["id"], "zed-right", left["fingerprint"])
    assert not actions.pending("zed-third")


def test_session_generator_and_cli_registry_have_no_model_or_remote_side_effects(tmp_path, monkeypatch, capsys):
    import sys
    from amazonia.cli import parse, main
    from amazonia.session_registry import new_session_id
    assert new_session_id() != new_session_id()
    monkeypatch.setattr(sys, "argv", ["amazonia", "chat", "--new-session"])
    parsed = parse()
    assert parsed.command == "chat" and parsed.new_session
    monkeypatch.setattr(sys, "argv", ["amazonia", "chat", "--session", "plotting"])
    assert parse().session == "plotting"
    monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(tmp_path)])
    assert main() == 0
    assert capsys.readouterr().out.strip() == "[]"
    with open_interactive(Store(tmp_path), "plotting", "ollama-local:test"):
        monkeypatch.setattr(sys, "argv", ["amazonia", "sessions", "--state", str(tmp_path),
                                         "--session", "plotting"])
        assert main() == 0
        assert '"active": true' in capsys.readouterr().out.lower()


def test_legacy_checkpoint_alias_isolated_without_reusing_another_session(tmp_path):
    store = Store(tmp_path)
    store.put("egin_sessions", "legacy", {"binding": "old", "status": "done"})
    store.put("interactive_sessions", "another", {
        "session": "another", "egin_id": "legacy", "model": "ollama-local:first",
        "opens": 1, "created_at": 1.0,
    })
    with open_interactive(store, "legacy", "ollama-local:first") as independent:
        assert independent != "legacy"
        assert independent.startswith("chat-")
    assert store.get("egin_sessions", "legacy")["binding"] == "old"
    store.put("interactive_sessions", "legacy", {
        "session": "legacy", "egin_id": "legacy", "model": "ollama-local:first",
        "opens": 1, "created_at": 1.0,
    })
    with pytest.raises(Blocked, match="cannot share"):
        with open_interactive(store, "legacy", "ollama-local:first"):
            pytest.fail("Previously saved alias must not be silently reused")
