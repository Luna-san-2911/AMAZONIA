"""Exercise the same Home projections, approvals and browser runtime as the operator."""
import os
from pathlib import Path
from threading import Thread

import pytest

from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.hub import create_server, snapshot
from amazonia.model_probe import probe
from amazonia.session_registry import open_interactive
from amazonia.storage import Blocked, checksum


@pytest.fixture
def home(tmp_path):
    h = Home(tmp_path / "state", tmp_path / "vault")
    with open_interactive(h.store, "test", "ollama-local:demo") as sid:
        h.store.put("egin_sessions", sid, {"stats": {"total_tokens": 42, "private": "secret"},
                    "context_usage": {"utilization_pct": 30}, "messages": [{"content": "secret"}]})
    return h


def test_dashboard_discloses_only_matching_observations(home):
    store = home.store
    store.put("delegations", "batch", {"contract": {"id": "batch", "project": "p", "host": "h"},
              "status": "dispatched", "fingerprint": "one", "response": {"job_id": 234}})
    store.put("campaign_watch", "batch", {"fingerprint": "old", "result": {"state": "secret"}})
    view = snapshot(store)
    assert "secret" not in str(view)
    assert view["campaigns"][0]["job"] == "234" and view["campaigns"][0]["state"] is None
    assert view["models"][0]["usage"] == {"total_tokens": 42}
    store.put("campaign_watch", "batch", {"fingerprint": "one", "observed_at": 12,
              "result": {"state": "RUNNING", "job_id": "235", "log": "secret"}})
    view = snapshot(store)
    assert view["campaigns"][0]["state"] == "RUNNING" and "secret" not in str(view)


def test_monitor_is_read_only_and_session_scoped(home, capsys):
    from amazonia.chat_commands import _command
    from amazonia.chat_terminal import ChatTerminal
    home.store.put("proposals", "other", {"session": "other", "status": "completed",
                   "action": "secret", "id": "other", "created_at": 10})
    assert _command("/monitor", home, "test", None, ChatTerminal(plain=True), None, None)
    text = capsys.readouterr().out
    assert "total tokens 42" in text and "30%" in text and "secret" not in text


def test_probe_requires_consent_and_exact_tool_result(home, monkeypatch):
    with pytest.raises(Blocked, match="external"):
        probe(home.store, "openai:fixture")
    def simulate(self, question, **kwargs):
        return {"text": "wrong"}
    monkeypatch.setattr("amazonia.model_probe.EginSession.turn", simulate)
    assert probe(home.store, "ollama-local:demo")["status"] == "tool_check_failed"
    assert snapshot(home.store)["models"][0]["probe"] == "tool_check_failed"
    def successful(self, question, **kwargs):
        assert self.store.root != home.store.root and not self.store.items("interactive_sessions")
        return {"text": self.functions[0]("connectivity")}
    monkeypatch.setattr("amazonia.model_probe.EginSession.turn", successful)
    assert probe(home.store, "ollama-local:demo")["status"] == "verified"
    assert snapshot(home.store)["models"][0]["probe"] == "verified"


def fixture(home, script):
    root = home.store.root.parent / "site"
    root.mkdir()
    home.store.put("projects", "site", {"id": "site", "path": str(root)})
    (root / "index.html").write_text('<button id="go">Run</button><p id="result">Ready</p>'
                                     '<script src="app.js"></script>')
    (root / "app.js").write_text(script)
    return {"project": "site", "files": ["index.html", "app.js"], "click": "go",
            "observe": "result", "expected": "Done"}


def test_browser_rejects_stale_and_unscoped_files(home):
    request = fixture(home, "")
    actions = Actions(home)
    with pytest.raises((Blocked, ValueError)):
        actions.propose("browser_check", {**request, "files": ["../index.html"]}, "test")
    home.store.put("worktrees", "other", {"project": "different", "path": str(home.store.root)})
    with pytest.raises(Blocked, match="worktree"):
        actions.propose("browser_check", {**request, "worktree": "other"}, "test")
    approved = actions.propose("browser_check", request, "test")
    (home.store.root.parent / "site" / "app.js").write_text("changed")
    from amazonia.browser_check import prepare_browser
    assert prepare_browser(home.store, request)["hashes"] != approved["parameters"]["hashes"]
    if os.getenv("AMAZONIA_BROWSER_TEST_EXE"):
        with pytest.raises(Blocked, match="changed"):
            actions.execute(approved["id"], "test", approved["fingerprint"])


browser = pytest.mark.skipif(not os.getenv("AMAZONIA_BROWSER_TEST_EXE"), reason="Requires Chrome and browser extra")


@browser
@pytest.mark.parametrize("problem", ["", "overflow", "external", "unchanged"])
def test_static_check_in_chromium(home, problem):
    pytest.importorskip("playwright.sync_api")
    script = "go.onclick = () => document.querySelector('#result').innerText = 'Done';"
    if problem == "overflow":
        script += "if(innerWidth<500) document.body.style.width='1200px';"
    elif problem == "external":
        script += "new Image().src='https://other.invalid/never.png';"
    elif problem == "unchanged":
        script += "document.querySelector('#result').innerText='Done';"
    actions = Actions(home)
    params = fixture(home, script)
    home.store.put("worktrees", "candidate", {"project": "site", "path": str(home.store.root.parent / "site")})
    row = actions.propose("browser_check", {**params, "worktree": "candidate"}, "test")
    result = actions.execute(row["id"], "test", row["fingerprint"])
    assert result["passed"] == (not problem), result
    assert [r["width"] for r in result["viewports"]] == [1280, 390]
    for item in result["viewports"]:
        assert checksum(Path(item["screenshot"])) == item["sha256"]
    verification = actions.receipt(row["id"], "test")["verification"]
    assert verification["status"] == ("failed" if problem else "verified")
    if not problem:
        Path(result["viewports"][0]["screenshot"]).write_bytes(b"changed")
        assert actions.receipt(row["id"], "test")["verification"]["status"] == "unverified"


@browser
@pytest.mark.parametrize("width", [390, 1280])
def test_hub_navigation_and_steering(home, width):
    playwright = pytest.importorskip("playwright.sync_api")
    server, url = create_server(home.store)
    thread = Thread(target=server.serve_forever)
    thread.start()
    try:
        with playwright.sync_playwright() as runtime:
            chrome = runtime.chromium.launch(executable_path=os.environ["AMAZONIA_BROWSER_TEST_EXE"],
                                             chromium_sandbox=True)
            page = chrome.new_page(viewport={"width": width, "height": 900})
            page.set_default_timeout(6000)
            errors = []
            page.on("pageerror", lambda _: errors.append(True))
            page.goto(url)
            page.locator("#connection[data-online=true]").wait_for()
            metrics = page.locator("#models").inner_text()
            assert "42" in metrics and " ? " not in metrics
            for view in ("runs", "evidence", "overview"):
                page.locator(f"[data-view={view}]").click()
                assert page.locator(f"[data-panel={view}]").first.is_visible()
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.fill("#message", "Inspect only")
            page.click("#queue")
            page.get_by_text("Queued.", exact=False).first.wait_for()
            assert home.store.get("hub_steering", "test")["pending"]
            assert page.locator("#queue").is_disabled() and not errors
            chrome.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)
