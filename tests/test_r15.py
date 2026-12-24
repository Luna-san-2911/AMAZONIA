import json
from pathlib import Path

import pytest

from amazonia.home import Home
from amazonia.project_context import brief, stage_brief
from amazonia.project_memory import HISTORY_LIMIT, observe
from amazonia.storage import Blocked


def test_r14_record_expands_on_next_write_and_history_stays_bounded(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    fixture = Path(__file__).parent / "fixtures" / "r15-r14-project-memory.json"
    previous = json.loads(fixture.read_text())
    home.store.put("project_memory", "cedar", previous)
    query = "stage:verification/task:old"
    assert stage_brief(home.store, "cedar", query).count("source=") == 12
    for index in range(20):
        observe(home.vault, "cedar", f"new-{index}", "test", "task:new", "observed")
    row = home.store.get("project_memory", "cedar")
    assert row["history"][:12] == previous["recent"]
    assert "source=r14-2" in stage_brief(home.store, "cedar", query)
    assert "r14-1" not in {event["source"] for event in row["history"]}
    assert "r14-" not in brief(home.store, "cedar")
    for index in range(HISTORY_LIMIT):
        observe(home.vault, "cedar", f"fill-{index}", "test", "task:new", "observed")
    row = home.store.get("project_memory", "cedar")
    assert len(row["history"]) == HISTORY_LIMIT
    assert row["history"][0]["source"] == "fill-0"
    assert row["recent"] == row["history"][-12:]
    assert "No records" in stage_brief(home.store, "cedar", query)


def test_stage_cursor_blocks_mixed_snapshots_and_projects(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    query = "stage:verification/task:one"
    for project in ("cedar", "maple"):
        for index in range(12):
            observe(home.vault, project, f"{project}-{index}", "test", "task:one",
                    "verified", independently_verified=True, evidence="x" * 120)
    page = stage_brief(home.store, "cedar", query)
    cursor = page.split("Next: ")[1]
    assert "source=cedar-" in stage_brief(home.store, "cedar", cursor)
    with pytest.raises(Blocked, match="Restart from page one"):
        stage_brief(home.store, "maple", cursor)
    observe(home.vault, "cedar", "latest", "test", "task:one", "observed")
    with pytest.raises(Blocked, match="Restart from page one"):
        stage_brief(home.store, "cedar", cursor)
    assert "source=latest" in stage_brief(home.store, "cedar", query)
