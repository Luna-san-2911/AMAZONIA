"""Test permission, freshness and handoff across an actual Hub session."""
import os
from pathlib import Path
import runpy
from threading import Thread

import pytest

from amazonia.actions import Actions
from amazonia.artifact_review import artifact_review
from amazonia.home import Home
from amazonia.hub import create_server
from amazonia.project_handoff import handoff
from amazonia.storage import Blocked


@pytest.fixture
def reviewed_project(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    script = Path(__file__).resolve().parents[1] / "scripts/verify_r33_nemotron.py"
    artifact = runpy.run_path(str(script))["fixture"](home, tmp_path / "repo")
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
