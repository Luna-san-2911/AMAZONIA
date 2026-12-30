"""Generate tests/fixtures/r38-p31-previous-release-navigator-home.json with the release before the per-route context pin was added.

    mkdir <dir>/head575 && git archive 575dd04 src | tar -x -C <dir>/head575
    PYTHONPATH=<dir>/head575/src python tests/fixtures/r38_p31_generate.py <out.json>

No network, model call or Egin process: a fake step runner returns one reply, the binary is a
placeholder with the same bytes as the tests' `binary` fixture, and the key is a dummy value.
The output is checked for the temporary directory, the home directory and the key.
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import amazonia
assert not (Path(amazonia.__file__).parent / "route_context.py").exists(), "run with the pre-P3.1 source"
from amazonia import providers  # noqa: E402
from amazonia.storage import checksum  # noqa: E402

NAV = "byok:chat-completions:" + providers.NAVIGATOR_URL + "|nemotron-3-super-120b-a12b"
tmp = Path(tempfile.mkdtemp(prefix="p31-fixture-"))
binary = tmp / "egin"
binary.write_text("test-only binary placeholder")
os.environ["AMAZONIA_EGIN_BIN"] = str(binary)
os.environ["AMAZONIA_EGIN_SHA256"] = checksum(binary)
os.environ[providers.credential_name(NAV)] = "fixture-key"

from amazonia.actions import Actions  # noqa: E402
from amazonia.core_tools import create_tools  # noqa: E402
from amazonia.egin_runtime import EginSession  # noqa: E402
from amazonia.home import Home  # noqa: E402
from amazonia.process import Result  # noqa: E402


def no_remote(host):
    raise AssertionError("no Remote")


def runner(argv, **kwargs):
    payload = json.loads(kwargs["data"])
    instructions = (kwargs["cwd"] / "instructions.md").read_text(encoding="utf-8")
    messages = payload["messages"] or [{"role": "system", "content": instructions
                                        + "\n\n# Environment\nWorkspace: /workspace\n"}]
    messages = messages + [{"role": "user", "content": payload["message"]},
                           {"role": "assistant", "content": "Fixture reply: nothing to inspect."}]
    result = {"messages": messages, "events": [{"type": "done", "text": "Fixture reply: nothing to inspect."}],
              "stats": {"model_calls": 1, "input_tokens": 1200, "output_tokens": 8}, "status": "done"}
    return Result(0, json.dumps({"result": result}) + "\n", "")


home = Home(tmp / "state", tmp / "vault", remote_factory=no_remote)
try:
    agent = EginSession(home.store, "navigator-home", NAV, "", create_tools(home, Actions(home), "s-fixture"),
                        local_session=True, runner=runner)
    assert agent.turn("Fixture request: summarize my projects", max_steps=2)["text"]
    state = home.store.get("egin_sessions", "navigator-home")
finally:
    home.ssh_sessions.close()
    shutil.rmtree(tmp, ignore_errors=True)
text = json.dumps(state, ensure_ascii=False)
for private in {str(tmp), str(tmp).replace("\\", "\\\\"), str(tmp).replace("\\", "/"), "fixture-key", str(Path.home())}:
    assert private not in text, private
out = {"generated_by": "EginSession.turn at 575dd04 (before R38 P3.1): git archive 575dd04 src, then "
                       "tests/fixtures/r38_p31_generate.py with PYTHONPATH=<archive>/src; fake step runner, "
                       "placeholder binary 'test-only binary placeholder', offline Home chat on the "
                       "NaviGator Nemotron selection, no context record",
       "selection": NAV, "session": "navigator-home", "state": state}
Path(sys.argv[1]).write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print("binding", state["binding"], "keys", sorted(state))
