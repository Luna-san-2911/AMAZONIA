import json
import os
from threading import Thread

import pytest

from amazonia.hub import create_server, snapshot
from amazonia.storage import Store, digest


def fixture(tmp_path):
    store = Store(tmp_path)
    plan = {"project": "cedar", "parallel": 2, "max_worker_seconds": 60,
            "evidence_digest": "e" * 64, "tasks": [
                {"id": name, "depends_on": deps, "role": "researcher", "seconds": 20,
                 "objective": "hidden objective"}
                for name, deps in [("join", ["left", "right"]), ("left", []), ("right", [])]]}
    store.put("proposals", "demo", {"id": "demo", "created_at": 1, "started_at": 2, "session": "test",
                                   "action": "investigate_dossier", "parameters": plan, "status": "completed"})
    store.put("investigation_batches", "batch", {"project": "cedar", "binding": digest(plan),
              "observed_at": 10, "status": "paused", "tasks": {
                  "left": {"status": "completed", "findings": "hidden findings",
                           "sources": [{"line": 8, "path": "hidden path", "sha256": "a" * 64}]},
                  "right": {"status": "waiting_for_slot"},
                  "join": {"status": "waiting_for_dependencies", "blocked_by": ["right"]}}})
    for action, result in [
        ("visual_review", {"artifact": {"format": "PNG", "raster_width": 640, "raster_height": 480,
                                        "sha256": "b" * 64, "path": "hidden file"}}),
        ("browser_check", {"viewports": [{"width": 390, "passed": False, "sha256": "c" * 64,
                                          "screenshot": "hidden screenshot"}]})
    ]:
        store.put("proposals", action, {"id": action, "created_at": 5, "session": "test",
                                      "action": action, "result": result, "status": "completed"})
    return store


def test_projection(tmp_path):
    store = fixture(tmp_path)
    state = snapshot(store)
    assert "hidden" not in json.dumps(state)
    assert state["workspace"][0]["steps"][0]["blocked_by"] == ["right"]
    proposal = store.get("proposals", "demo")
    proposal["parameters"]["project"] = "maple"
    store.put("proposals", "demo", proposal)
    assert snapshot(store)["workspace"] == []


@pytest.mark.parametrize("width", [390, 1280])
def test_workspace(tmp_path, width):
    if not os.getenv("AMAZONIA_BROWSER_TEST_EXE"):
        pytest.skip("Requires browser")
    playwright = pytest.importorskip("playwright.sync_api")
    store = fixture(tmp_path)
    server, url = create_server(store)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with playwright.sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=os.environ["AMAZONIA_BROWSER_TEST_EXE"],
                                         chromium_sandbox=True)
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(7000)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(url)
            page.click("[data-view=plan]")
            page.locator(".task").last.wait_for()
            assert page.locator(".task strong").all_text_contents() == ["left", "right", "join"]
            assert "1 of 3" in page.inner_text("#plan-summary")
            assert "Blocked by right" in page.inner_text("#inspector")
            page.locator(".dependency").first.click()
            assert "Source line 8" in page.inner_text("#inspector")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            row = store.get("investigation_batches", "batch")
            row["tasks"]["right"]["status"] = "completed"
            store.put("investigation_batches", "batch", row)
            page.get_by_text("2 of 3", exact=False).first.wait_for()
            assert page.inner_text("#inspector h3") == "left"
            page.get_by_text("Inspect evidence", exact=False).click()
            assert "/work demo" in page.inner_text("#proof")
            assert "e" * 64 in page.inner_text("#proof")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.select_option("#receipt", "visual_review")
            assert "640" in page.inner_text("#proof") and "b" * 64 in page.inner_text("#proof")
            page.select_option("#receipt", "browser_check")
            assert "390 px" in page.inner_text("#proof") and "Failed" in page.inner_text("#proof")
            assert "c" * 64 in page.inner_text("#proof")
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
