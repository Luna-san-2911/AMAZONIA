"""Install the archived 61a2ebf wheel, write Home chats with native Egin, upgrade, and run migrated steps.

The archived 61a2ebf code writes a settled and a paused Home chat through its own code, the pinned Egin
executable and the loopback mock provider. After the current wheel is installed over it,
`amazonia sessions` lists both as migratable, a new chat message continues the settled one
and `amazonia resume-turn` finishes the paused one, each with one migrated native step.

CI builds the wheels (`AMAZONIA_UPGRADE_WHEELS/r37` and `/new`). Without a wheel build, set
`AMAZONIA_R37_SOURCE` to the `src` folder of `git archive 61a2ebf src` instead: the archived code then
runs from that folder and the current release from this checkout.
"""
import json
import os
import subprocess
import sys
import venv
from pathlib import Path

import pytest

from amazonia.egin_runtime import EginSession, verified_binary
from amazonia.storage import Store

R37 = """
import sys
from pathlib import Path
from amazonia import egin_runtime
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted
from amazonia.home import Home
from amazonia.session_registry import open_interactive
egin_runtime.LOCAL_URL = sys.argv[3]
home = Home(Path(sys.argv[1]), Path(sys.argv[2]))
assert not (Path(egin_runtime.__file__).parent / "home_migration.py").exists()
for name, steps in (("settled", 2), ("paused", 1)):
    with open_interactive(home.store, name, "ollama-local:fixture") as key:
        agent = EginSession(home.store, key, "ollama-local:fixture", "", create_tools(home, Actions(home), name),
                            local_session=True)
        try:
            print(agent.turn("R37 request for " + name, max_steps=steps, timeout=60)["text"])
        except TurnBudgetExhausted:
            print("paused")
home.ssh_sessions.close()
"""
CURRENT = ("import sys; from amazonia import egin_runtime; from amazonia.cli import main; "
           "egin_runtime.LOCAL_URL = sys.argv.pop(1); raise SystemExit(main())")


def interpreters(tmp_path):
    """(archived-release python and environment, current python and environment, install the current release)."""
    wheels, source = os.environ.get("AMAZONIA_UPGRADE_WHEELS"), os.environ.get("AMAZONIA_R37_SOURCE")
    if wheels and list((Path(wheels) / "r37").glob("amazonia_research-*.whl")):
        old, = (Path(wheels) / "r37").glob("amazonia_research-*.whl")
        new, = (Path(wheels) / "new").glob("amazonia_research-*.whl")
        env = tmp_path / "venv"
        venv.EnvBuilder(with_pip=True).create(env)
        python = str(env / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
        run([python, "-Im", "pip", "install", str(old) + "[agents]"])
        clean = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        return ([python, "-I"], clean), ([python, "-I"], clean), lambda: run(
            [python, "-Im", "pip", "install", "--no-deps", "--force-reinstall", str(new)])
    if source:
        old_env = {**os.environ, "PYTHONPATH": source}
        current = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
        return ([sys.executable], old_env), ([sys.executable], current), lambda: None
    pytest.skip("Set AMAZONIA_UPGRADE_WHEELS (with r37/ and new/) or AMAZONIA_R37_SOURCE")


def run(argv, env=None, data=None):
    result = subprocess.run([str(a) for a in argv], input=data, capture_output=True, text=True,
                            timeout=180, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_r37_home_chats_migrate_after_upgrade(tmp_path, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    (old, old_env), (new, new_env), upgrade = interpreters(tmp_path)
    runtime = Store(Path(source))
    verified_binary(runtime)
    state = Store(tmp_path / "home")
    state.put("runtime", "egin", runtime.get("runtime", "egin"))
    mock_provider.replies.extend(["First reply from R37", ("amazonia__skill_library", {"scope": "list"})])
    script = tmp_path / "r37_chats.py"
    script.write_text(R37, encoding="utf-8")
    out = run([*old, script, state.root, tmp_path / "vault", mock_provider.url], old_env)
    assert out.split() == ["First", "reply", "from", "R37", "paused"]
    before = {name: state.get("egin_sessions", state.get("interactive_sessions", name)["egin_id"])
              for name in ("settled", "paused")}
    assert [before[n]["status"] for n in ("settled", "paused")] == ["done", "running"]
    assert not any(s["inflight"] for s in before.values())

    upgrade()

    def cli(*args, data=None):
        return run([*new, "-c", CURRENT, mock_provider.url, *args, "--state", state.root], new_env, data)

    listed = {row["id"]: row["migration"] for row in json.loads(cli("sessions"))}
    assert listed == {"settled": "migratable", "paused": "migratable"}
    old_system = before["settled"]["messages"][0]["content"].replace("\r\n", "\n")
    mock_provider.replies.extend(["Settled chat continues", "Paused turn finished"])
    assert "Settled chat continues" in cli("chat", "--session", "settled", "--model", "ollama-local:fixture",
                                         "--vault", str(tmp_path / "vault"), data="Continue\nexit\n")
    result = json.loads(cli("resume-turn", "paused", "--steps", "2", "--seconds", "60"))
    assert result["status"] == "completed" and result["text"] == "Paused turn finished"
    for name in ("settled", "paused"):
        after = state.get("egin_sessions", state.get("interactive_sessions", name)["egin_id"])
        assert after["previous_definition"]["binding"] == before[name]["binding"] != after["binding"]
        assert after["previous_definition"]["release"] == "R37"
    systems = [request["messages"][0]["content"].replace("\r\n", "\n") for request in mock_provider.requests[-2:]]
    expected = EginSession(Store(tmp_path / "prompt-proof"), "prompt-proof",
                           "ollama-local:fixture", "", []).instructions
    for system in systems:
        assert system != old_system
        assert system.partition("\n\n# Environment\n")[0] == expected
    assert "First reply from R37" in str(mock_provider.requests[-2]["messages"])
    assert {row["id"]: row["migration"] for row in json.loads(cli("sessions"))} == {
        "settled": "migrated", "paused": "migrated"}
