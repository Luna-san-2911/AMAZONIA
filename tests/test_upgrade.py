"""Install real PR #33 and current wheels into one disposable environment."""

import os
from pathlib import Path
import subprocess
import sys
import venv

import pytest

from amazonia.egin_runtime import verified_binary
from amazonia.storage import Store


def test_installed_pr33_upgrade(tmp_path, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    wheels = os.environ.get("AMAZONIA_UPGRADE_WHEELS")
    if not source or not wheels:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE and AMAZONIA_UPGRADE_WHEELS")
    old, = (Path(wheels) / "old").glob("amazonia_research-*.whl")
    new, = (Path(wheels) / "new").glob("amazonia_research-*.whl")
    state = Store(tmp_path / "home")
    runtime = Store(Path(source))
    verified_binary(runtime)
    state.put("runtime", "egin", runtime.get("runtime", "egin"))
    env = tmp_path / "venv"
    venv.EnvBuilder(with_pip=True).create(env)
    python = env / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def run(*args, data=None, cwd=tmp_path):
        result = subprocess.run([str(python), *map(str, args)], cwd=cwd, input=data,
                                capture_output=True, text=True, timeout=90)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def chat(text, session="upgrade"):
        code = ("from amazonia import egin_runtime; from amazonia.cli import main; "
                f"egin_runtime.LOCAL_URL = {mock_provider.url!r}; raise SystemExit(main())")
        return run("-I", "-c", code, "chat", "--state", state.root, "--session", session, data=text)

    fixture = Path(__file__).parent / "fixtures/pr33_state.py"
    run("-Im", "pip", "install", str(old) + "[agents]")
    assert "AMAZONIA Home" in run("-Ic", "from amazonia.chat import SYSTEM; print(SYSTEM)")
    # The generator uses the legacy client installer from the old wheel.
    # Run it before replacing that wheel, with imports isolated from the checkout.
    run("-I", fixture, tmp_path, old)
    mock_provider.replies.extend([
        ("amazonia__read_context", {"scope": "focus", "project": "cedar"}),
        "First reply from PR 33",
    ])
    assert "First reply from PR 33" in chat("Set focus\nexit\n")
    internal = state.get("interactive_sessions", "upgrade")["egin_id"]
    before = state.get("egin_sessions", internal)
    assert before["status"] == "done"
    assert state.get("session_focus", "upgrade") == {"project": "cedar"}
    run("-Ic", """
from pathlib import Path
import sys
from amazonia.actions import Actions
from amazonia.chat import SYSTEM, create_tools
from amazonia.egin_runtime import EginSession
from amazonia.home import Home
from amazonia.session_registry import open_interactive
home = Home(Path(sys.argv[1]), Path(sys.argv[2]))
def interrupt(*args, **kwargs):
    raise OSError("synthetic interrupted step")
with open_interactive(home.store, "unresolved", "ollama-local:fixture") as key:
    agent = EginSession(home.store, key, "ollama-local:fixture", SYSTEM,
                        create_tools(home, Actions(home), "unresolved"), runner=interrupt)
    try:
        agent.turn("Leave an in-flight checkpoint")
    except OSError:
        assert home.store.get("egin_sessions", key)["inflight"]
""", state.root, tmp_path / "vault")
    blocked = state.get("interactive_sessions", "unresolved")["egin_id"]
    assert state.get("egin_sessions", blocked)["inflight"]
    categories = ("proposals", "hosts", "ssh_profiles", "autonomous_home_projects", "delegations",
                  "learning_updates", "learning_active_assets", "learning_evaluations",
                  "instincts", "memory_receipts", "entire_review_permissions", "session_focus")
    preserved = {name: state.items(name) for name in categories}
    assert all(preserved.values())
    obsidian_client = state.path("runtime", "client_ob")
    client_bytes = obsidian_client.read_bytes()
    assert state.get("runtime", "client_ob")["argv"]
    evolution_python = state.get("runtime", "installation")["evolution_python"]
    assert evolution_python == str(python)
    vault = tmp_path / "vault"
    notes = {p: p.read_bytes() for p in vault.rglob("*.md")}
    assert notes

    run("-Im", "pip", "install", "--no-deps", "--force-reinstall", new)
    assert "You are AMAZONIA, the researcher" in run(
        "-Ic", "from amazonia.skills import AGENT; print(AGENT.joinpath('instructions.md').read_text())")
    # Only sandbox provisioning is substituted. The real Home installer
    # verifies the same installed Egin, Python dependencies and vault twice.
    installer = """
import sys
from amazonia import managed_code
from amazonia.cli import main
managed_code.provision_tests = lambda store: False
raise SystemExit(main())
"""
    run("-Ic", installer, "install", "--state", state.root)
    install_receipt = state.get("runtime", "installation")
    run("-Ic", installer, "install", "--state", state.root)
    assert state.get("runtime", "installation") == install_receipt
    assert state.get("runtime", "installation_check")["status"] == "verified"
    assert install_receipt["evolution_python"] == evolution_python
    assert state.get("runtime", "egin") == runtime.get("runtime", "egin")
    assert obsidian_client.read_bytes() == client_bytes

    mock_provider.replies.append("Same checkpoint after wheel upgrade")
    assert "Same checkpoint after wheel upgrade" in chat("Continue\nexit\n")
    after = state.get("egin_sessions", internal)
    assert after["id"] == before["id"]
    assert after["previous_definition"]["binding"] == before["binding"]
    assert "First reply from PR 33" in str(mock_provider.requests[-1]["messages"])
    assert "Maple isolated observation" not in str(mock_provider.requests[-1]["messages"])
    # A PR 33 in-flight step has no local step marker, so /resume lists it as uncertain and never
    # calls the turn; /resume-turn reaches the binding check, which refuses before any step.
    listed = chat("/resume\nexit\n", "unresolved")
    assert "may have had an effect; do not retry" in listed and "Nothing to resume" in listed
    assert "use the pinned version or start a new chat with amazonia chat --new-session" in listed
    assert len(mock_provider.requests) == 3
    assert "reconcile with the pinned version" in chat("/resume-turn\nexit\n", "unresolved")
    assert state.get("egin_sessions", blocked)["inflight"]
    assert len(mock_provider.requests) == 3
    assert {name: state.items(name) for name in categories} == preserved
    after_notes = {p: p.read_bytes() for p in vault.rglob("*.md")}
    assert {path: after_notes[path] for path in notes} == notes
    memory = vault / "_AMAZONIA" / "Memory"
    assert after_notes.keys() - notes.keys() == {memory / "fixture.md", memory / "MEMORY.md"}
    imported = after_notes[memory / "fixture.md"].decode()
    assert "When Check a fixture: Use fixture checksums." in imported
    assert 'evidence: ""' in imported
    assert "- fixture (correction): Imported fixture" in after_notes[memory / "MEMORY.md"].decode()
    mock_provider.replies.append("Import stays settled")
    assert "Import stays settled" in chat("Continue again\nexit\n")
    assert {p: p.read_bytes() for p in vault.rglob("*.md")} == after_notes
    packaged = run("-Ic", """
from amazonia.skills import skill_reference
print(skill_reference("github-development", "references/coding.md"))
""")
    assert "Use one AMAZONIA identity" in packaged and "Reuse reviewed fixture checksums." not in packaged
