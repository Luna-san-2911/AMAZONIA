"""Transcript capture and native history remain outside model-directed tools."""

import pytest

from amazonia.entire import read_trail
from amazonia.process import Result
from amazonia.storage import Blocked, Store


def test_native_transcript_export_is_not_an_agent_capability(tmp_path):
    from amazonia.actions import Actions
    from amazonia.home import Home
    home = Home(tmp_path / "state", tmp_path / "vault")
    task = {"project": "sample", "task_id": "one", "objective": "Fix code", "write": True}
    with pytest.raises(Blocked, match="Entire"):
        Actions(home).propose("code_task", {**task, "capture_entire": True}, "s")
    proposed = Actions(home).propose("code_task", task, "s")
    assert "capture_entire" not in proposed["parameters"]

def test_entire_trail_read_only_and_no_fabricated_checkpoints(tmp_path, monkeypatch):
    import amazonia.entire as integration
    store = Store(tmp_path / "state")
    repo = tmp_path / "repo"
    repo.mkdir()
    store.put("projects", "testrepo", {"id": "testrepo", "path": str(repo)})
    with pytest.raises(Blocked, match="explicitly authorize"):
        read_trail(store, "testrepo")
    store.put("entire_review_permissions", "testrepo",
              {"enabled": True, "scope": "single_project_trail_and_findings"})
    monkeypatch.setattr(integration, "client_command",
                        lambda state, name: ["/usr/bin/entire"] if name == "entire" else None)
    calls = []
    def runner(argv, **kw):
        calls.append(argv)
        return Result(0, "Trail: Review pending\n", "")
    result = read_trail(store, "testrepo", runner=runner)
    assert result["read_only"]
    assert len(calls) == 3
    assert all(c[1] in {"status", "trail"} for c in calls)
    assert all("merge" not in c and "approve" not in c for c in calls)
    assert "No native checkpoint is guaranteed" in result["note"]
    assert not any("activity" in c for c in calls)
    store.put("entire_review_permissions", "testrepo", {"enabled": False})
    with pytest.raises(Blocked, match="explicitly authorize"):
        read_trail(store, "testrepo")






