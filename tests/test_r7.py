from types import SimpleNamespace

import pytest

from amazonia.core_tools import _context_tools
from amazonia.project_context import BRIEF_CHARS, brief, stage_brief
from amazonia.storage import Blocked, Store


def memory(store):
    events = [dict(kind="test", outcome="verified", scope="worktree:one",
                   independently_verified=True, evidence="proof-" + "x" * 110,
                   source=f"receipt-{i:02}") for i in range(11)]
    events.append(dict(events[0], scope="worktree:two", source="other"))
    store.put("project_memory", "cedar", dict(
        project="cedar", recent=events, incidents={"worktree:one": {"resolved": False, "count": 2}}))
    store.put("project_memory", "maple", dict(project="maple", recent=[dict(events[0], source="private")]))


def test_stage_pages_and_legacy_brief(tmp_path):
    store = Store(tmp_path)
    memory(store)
    read = _context_tools(SimpleNamespace(store=store), "demo")[0]
    original = read("brief", "cedar")
    assert original == brief(store, "cedar") and "receipt-00" not in original
    query = "stage:verification/worktree:one"
    assert read("brief", "cedar", query.replace("/", " ")) == read("brief", "cedar", query)
    pages = []
    for _ in range(12):
        page = read("brief", "cedar", query)
        assert len(page) <= BRIEF_CHARS
        assert "private" not in page and "other" not in page
        assert "Unresolved incidents: 1" in page and "evidence=proof-" in page
        pages.append(page)
        if "Next: " not in page:
            break
        query = page.split("Next: ")[1]
    assert 1 < len(pages) < 12
    sources = [line.split("source=")[1].split()[0] for page in pages
               for line in page.splitlines() if "source=" in line]
    assert sources == [f"receipt-{i:02}" for i in reversed(range(11))]
    assert "No records" in read("brief", "cedar", "stage:planning")
    assert read("brief", "cedar") == original


@pytest.mark.parametrize("query", ["stage:bad", "stage:coding@-1", "stage:coding/../maple",
                                   "stage:verification@10000", "stage:coding/"])
def test_invalid_queries(tmp_path, query):
    with pytest.raises(ValueError):
        stage_brief(Store(tmp_path), "cedar", query)


def test_scope_mismatch(tmp_path):
    store = Store(tmp_path)
    assert not stage_brief(store, "cedar", "stage:research")
    store.put("project_memory", "cedar", {"project": "maple"})
    with pytest.raises(Blocked):
        stage_brief(store, "cedar", "stage:research")
