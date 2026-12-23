"""The local HTTP Hub exposes bounded snapshots and queues terminal-reviewed input."""
import http.client
import json
import os
import subprocess
from threading import Thread

import pytest

from amazonia import egin_runtime
from amazonia.actions import Actions
from amazonia.chat import chat
from amazonia.home import Home
from amazonia.hub import create_server, queue_steering
from amazonia.session_registry import open_interactive


def test_hub_authentication_projection_and_steering_boundary(tmp_path):
    home = Home(tmp_path / "state", tmp_path / "vault")
    with open_interactive(home.store, "fixture", "ollama-local:test"):
        pass
    proposal = Actions(home).propose("remember", {"project": "berry", "text": "private fixture"}, "fixture")
    server, url = create_server(home.store, token="fixture-key")
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        origin = url.split("/#")[0]
        headers = {"Authorization": "Bearer fixture-key", "Origin": origin,
                   "Content-Type": "application/json"}

        def request(method, path, headers=None, payload=None):
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            conn.request(method, path, body=json.dumps(payload) if payload else None, headers=headers or {})
            response = conn.getresponse()
            data = response.read().decode()
            conn.close()
            return response.status, data

        assert request("GET", "/api/state")[0] == 401
        assert "Home activity" in request("GET", "/")[1]
        assert request("GET", "/hub.js")[0] == 200
        assert request("GET", "/api/state", {**headers, "Host": "attacker.invalid"})[0] == 403
        result = json.loads(request("GET", "/api/state", headers)[1])
        assert result["approvals"] == [{"id": proposal["id"], "action": "remember", "session": "fixture"}]
        assert "private fixture" not in str(result)
        message = {"session": "fixture", "text": "approve " + proposal["id"]}
        assert request("POST", "/api/steer", {**headers, "Origin": "http://example.invalid"}, message)[0] == 403
        assert request("POST", "/api/steer", headers, message)[0] == 202
        assert request("POST", "/api/steer", headers, message)[0] == 409
        assert Actions(home).get(proposal["id"], "fixture")["status"] == "pending"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_reviewed_hub_text_cannot_become_a_terminal_approval(tmp_path, monkeypatch):
    home = Home(tmp_path / "state", tmp_path / "vault")
    with open_interactive(home.store, "fixture", "ollama-local:test"):
        pass
    actions = Actions(home)
    proposal = actions.propose("remember", {"project": "berry", "text": "test only"}, "fixture")
    text = "approve " + proposal["id"]
    queue_steering(home.store, "fixture", text)
    inbox_id = home.store.get("hub_steering", "fixture")["id"]
    inputs = iter(["/hub-inbox", "y", "exit"])
    monkeypatch.setattr("builtins.input", lambda _: next(inputs))
    monkeypatch.setattr(egin_runtime, "verified_binary", lambda store: None)

    def turn(self, prompt, *, progress, steering_id):
        assert steering_id == inbox_id and prompt.startswith(text)
        assert actions.get(proposal["id"], "fixture")["status"] == "pending"
        return {"text": "Message received", "turn_events": []}

    monkeypatch.setattr(egin_runtime.EginSession, "turn", turn)
    assert chat(home, model="ollama-local:test", session="fixture", plain=True) == 0
    assert home.store.get("hub_steering", "fixture")["pending"] is False
    assert actions.get(proposal["id"], "fixture")["status"] == "pending"


@pytest.mark.parametrize(("width", "height"), [(1280, 900), (430, 900)])
def test_local_hub_loads_real_state_in_headless_browser(tmp_path, width, height):
    browser = os.environ.get("AMAZONIA_BROWSER_TEST_EXE")
    if not browser:
        pytest.skip("Set AMAZONIA_BROWSER_TEST_EXE to an installed Chromium browser")
    home = Home(tmp_path / "state", tmp_path / "vault")
    with open_interactive(home.store, "browser-fixture", "ollama-local:test"):
        pass
    Actions(home).propose("remember", {"project": "sample", "text": "private-synthetic"}, "browser-fixture")
    server, url = create_server(home.store, token="headless-fixture-key")
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        page, log = tmp_path / "page.html", tmp_path / "chrome.log"
        with page.open("wb") as dom, log.open("wb") as errors:
            result = subprocess.run([browser, "--headless", "--disable-gpu", "--disable-background-networking",
                                     "--no-proxy-server", "--no-first-run", "--disable-component-update",
                                     "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                                     f"--user-data-dir={tmp_path / 'browser'}", f"--window-size={width},{height}",
                                     "--virtual-time-budget=4000", "--dump-dom", url],
                                    stdout=dom, stderr=errors, timeout=20)
        assert result.returncode == 0, log.read_text(encoding="utf-8", errors="replace")[-2500:]
        text = page.read_text(encoding="utf-8")
        assert '<strong>browser-fixture</strong>' in text
        assert 'data-online="true"' in text
        assert "private-synthetic" not in text and "headless-fixture-key" not in text
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("width", [1280, 430])
def test_project_task_candidate_diff_in_browser(tmp_path, width):
    from amazonia.git_worktrees import git
    from amazonia.project_plan import save_plan
    from amazonia.storage import digest

    browser_exe = os.environ.get("AMAZONIA_BROWSER_TEST_EXE")
    if not browser_exe:
        pytest.skip("Set AMAZONIA_BROWSER_TEST_EXE to an installed Chromium browser")
    playwright = pytest.importorskip("playwright.sync_api")
    home = Home(tmp_path / "state", tmp_path / "vault")
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    source = repo / "compute.py"
    source.write_text("value = 1\n", encoding="utf-8")
    git(repo, "add", "compute.py")
    git(repo, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
        "commit", "-m", "Fixture")
    source.write_text("value = 2\n", encoding="utf-8")
    home.store.put("projects", "sample", {"id": "sample"})
    home.store.put("worktrees", "candidate", {"project": "sample", "path": str(repo)})
    body = {"session": "fixture", "action": "code_task", "parameters": {"project": "sample"}}
    home.store.put("proposals", "coding", {**body, "id": "coding", "fingerprint": digest(body),
                                           "status": "completed", "created_at": 1,
                                           "result": {"worktree": {"id": "candidate"}}})
    save_plan(Actions(home), "sample", {"tasks": [
        {"id": "review", "objective": "Review the change", "proposal": "coding"},
    ]}, expected=0)
    server, url = create_server(home.store)
    worker = Thread(target=server.serve_forever)
    worker.start()
    try:
        with playwright.sync_playwright() as runtime:
            browser = runtime.chromium.launch(executable_path=browser_exe)
            page = browser.new_page(viewport={"width": width, "height": 900})
            page.goto(url)
            page.get_by_role("button", name="Project plans").click()
            page.get_by_role("button", name="Inspect candidate diff").click()
            preview = page.locator("#project-plan-detail pre")
            playwright.expect(preview).to_contain_text("+value = 2")
            assert page.evaluate("document.documentElement.scrollWidth") <= width
            assert page.request.get(url.split("/#")[0] + "/api/task-diff/sample/review/1").status == 401
            browser.close()
        assert not git(repo, "diff", "--cached")
    finally:
        server.shutdown()
        server.server_close()
        worker.join(timeout=5)
        home.ssh_sessions.close()
