import os
from threading import Thread

import pytest

from amazonia.hub import create_server, snapshot
from amazonia.project_plan import save_plan

from test_r17 import project


def fixture(tmp_path):
    home, actions, proposal = project(tmp_path)
    home.store.put("project_memory", "cedar", {"project": "cedar"})
    save_plan(actions, "cedar", {"tasks": [
        {"id": "register", "objective": "Register the repository", "proposal": proposal["id"]},
        {"id": "review", "objective": "<strong>Review</strong> the source", "depends_on": ["register"]},
    ]}, expected=0)
    return home, actions, proposal


def test_projection_limits_plan_evidence_to_status_and_references(tmp_path):
    home, actions, proposal = fixture(tmp_path)
    rows = snapshot(home.store)["project_plans"]
    assert rows[0]["tasks"][1]["blocked_by"] == ["register"]
    actions.execute(proposal["id"], "owner", proposal["fingerprint"])
    tasks = snapshot(home.store)["project_plans"][0]["tasks"]
    assert tasks[0]["status"] == "complete"
    assert tasks[0]["proposal"] == proposal["id"] and tasks[1]["status"] == "ready"
    assert "directory" not in str(tasks) and str(tmp_path) not in str(tasks)


@pytest.mark.parametrize("width", [390, 1280])
def test_project_plan_workspace(tmp_path, width):
    executable = os.getenv("AMAZONIA_BROWSER_TEST_EXE")
    if not executable:
        pytest.skip("Requires browser")
    playwright = pytest.importorskip("playwright.sync_api")
    home, actions, proposal = fixture(tmp_path)
    server, url = create_server(home.store)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=executable, chromium_sandbox=True)
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(8000)
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(url)
            page.get_by_role("button", name="Project plans").click()
            page.locator("#project-plan-tasks .task").last.click()
            detail = page.locator("#project-plan-detail")
            assert "<strong>Review</strong> the source" in detail.inner_text()
            assert "Blocked by register" in detail.inner_text()
            detail.get_by_role("button", name="Inspect prerequisite register").click()
            assert "/work " + proposal["id"] in detail.inner_text()
            page.locator("#project-plan-tasks .task").last.click()
            actions.execute(proposal["id"], "owner", proposal["fingerprint"])
            page.get_by_text("1 of 2 complete", exact=False).wait_for()
            assert detail.locator("h3").inner_text() == "review"
            assert "Blocked by" not in detail.inner_text()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
