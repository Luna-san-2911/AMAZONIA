"""Test permission, freshness and handoff across an actual Hub session."""
from hashlib import sha256
import os
from threading import Thread

import pytest

from amazonia.actions import Actions
from amazonia.artifact_review import artifact_review
from amazonia.coding_checks import snapshot
from amazonia.git_worktrees import git
from amazonia.home import Home
from amazonia.hub import create_server
from amazonia.project_handoff import handoff
from amazonia.project_plan import save_plan
from amazonia.storage import Blocked, digest


def fixture(home, repo):
    """Rehearse a stale artifact handoff with a synthetic coding receipt."""
    repo.mkdir()
    git(repo, "init")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "--allow-empty", "-m", "Fixture")
    raw = b'{"samples": 4, "result": "<synthetic>"}'
    artifact = repo / "summary.json"
    artifact.write_bytes(raw)
    spec = {"path": "summary.json", "format": "json", "contains": "samples"}
    check = {**snapshot(repo, git), "passed": True, "artifacts": [
        {"path": spec["path"], "format": spec["format"], "passed": True,
         "sha256": sha256(raw).hexdigest()},
    ]}
    store = home.store
    store.put("projects", "cedar", {"id": "cedar"})
    store.put("worktrees", "candidate", {"project": "cedar", "path": str(repo)})
    store.put("worktree_checks", "candidate", check)
    result = {"worktree": {"id": "candidate", "path": str(repo)}, "preflight": check}
    body = {"action": "code_task", "parameters": {"project": "cedar", "output_checks": [spec]},
            "session": "owner"}
    store.put("proposals", "p-r33-fixture-source", {**body, "id": "p-r33-fixture-source", "fingerprint": digest(body),
                                     "status": "completed", "created_at": 1, "result": result,
                                     "verification": {"status": "verified", "approval": digest(body),
                                                      "result_sha256": digest(result)}})
    save_plan(Actions(home), "cedar", {"tasks": [
        {"id": "inspect", "objective": "Inspect the summary", "proposal": "p-r33-fixture-source"},
    ]}, expected=0)
    return artifact


@pytest.fixture
def reviewed_project(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    artifact = fixture(home, tmp_path / "repo")
    try:
        yield home, artifact
    finally:
        home.ssh_sessions.close()


def test_review_binding_and_stale_handoff(reviewed_project):
    home, artifact = reviewed_project
    store = home.store
    view = artifact_review(store, "cedar", "inspect", 1, 0)
    finding = {"binding": "wrong", "finding": "needs_followup", "note": "private fixture note"}
    with pytest.raises(Blocked):
        artifact_review(store, "cedar", "inspect", 1, 0, finding=finding)
    for project, revision, index in (("other", 1, 0), ("cedar", 2, 0), ("cedar", 1, 1)):
        with pytest.raises(Blocked):
            artifact_review(store, project, "inspect", revision, index)
    finding["binding"] = view["binding"]
    saved = artifact_review(store, "cedar", "inspect", 1, 0, finding=finding)
    assert saved["review"]["status"] == "current"
    exported = handoff(Actions(home), "cedar")
    assert view["sha256"] in exported
    assert "private fixture note" not in exported and view["text"] not in exported
    assert "private fixture note" in handoff(Actions(home), "cedar", include_notes=True)
    artifact.write_text('{"samples": 8}', encoding="utf-8")
    assert "Artifact review stale" in handoff(Actions(home), "cedar")
    with pytest.raises(Blocked):
        artifact_review(store, "cedar", "inspect", 1, 0, finding=finding)


@pytest.mark.parametrize("width", [1280, 430])
def test_hub_artifact_review_in_browser(reviewed_project, width):
    executable = os.environ.get("AMAZONIA_BROWSER_TEST_EXE")
    if not executable:
        pytest.skip("Installed Chromium required")
    playwright = pytest.importorskip("playwright.sync_api")
    home, artifact = reviewed_project
    server, url = create_server(home.store)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=executable)
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.goto(url)
            page.get_by_role("button", name="Project plans").click()
            page.get_by_role("button", name="Inspect artifact 1").click()
            playwright.expect(page.locator("#project-plan-detail pre")).to_contain_text("<synthetic>")
            page.get_by_label("Review note").fill("fresh browser finding")
            page.get_by_role("button", name="Flag for follow-up").click()
            playwright.expect(page.get_by_role("status").filter(has_text="Finding saved")).to_be_visible()
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            target = url.split("/#")[0] + "/api/task-artifact/cedar/inspect/1/0"
            assert page.request.get(target).status == 401
            browser.close()
        assert "Artifact review current (needs_followup)" in handoff(Actions(home), "cedar")
        artifact.write_text('{"samples": 8}', encoding="utf-8")
        assert "Artifact review stale" in handoff(Actions(home), "cedar")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
