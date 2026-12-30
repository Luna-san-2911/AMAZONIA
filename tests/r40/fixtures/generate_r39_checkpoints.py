"""Generate tests/r40/fixtures/r39_checkpoints/<family>.json: Home checkpoints written by fixture generator (536bd42).

Run fixture generator's own code from a checkout of its commit, never the current tree (a second worktree of
commit 536bd42 works):

    PYTHONPATH=<r39 checkout>/src python tests/r40/fixtures/generate_r39_checkpoints.py \
        tests/r40/fixtures/r39_checkpoints

Derived from tests/fixtures/r38_p35_generate.py. For every model family in model_profiles.FAMILIES
plus generic (the Home prompt differs per family) it records a settled ("done") and a paused
("running", step budget spent) chat, opened through fixture generator's own `open_interactive`. No network,
model call or Egin process: a fake step runner plays Egin and writes the system message the way
Egin does (the instructions file it was given, then an Environment section). The binary is a
placeholder with the same bytes as the tests' `binary` fixture and the key is a dummy value. The
output is checked for the temporary directory, the home directory and the key. The fixture generator Home specs
are written to <out>/home_specs.json, to be frozen in agent/previous/.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import amazonia

OUT = Path(sys.argv[1])
COMMIT = "536bd42"
package = Path(amazonia.__file__).resolve().parent
assert (package / "model_profiles.py").exists() and not (package / "auto_continue.py").exists(), \
    "run with the R39 source (a checkout of 536bd42)"

from amazonia import providers  # noqa: E402
from amazonia.model_profiles import FAMILIES, family_of  # noqa: E402
from amazonia.route_context import NAVIGATOR_NEMOTRON  # noqa: E402
from amazonia.storage import checksum  # noqa: E402

# One selection per family: the generic route and a model name matching each listed pattern.
ROUTES = {"generic": "ollama-local:fixture"}
for pattern, family in FAMILIES:
    ROUTES[family] = NAVIGATOR_NEMOTRON if family == "nemotron" else "ollama-local:" + pattern + "-fixture"
for family, selection in ROUTES.items():
    assert family_of(selection) == family, (family, selection)
tmp = Path(tempfile.mkdtemp(prefix="r39-fixture-"))
binary = tmp / "egin"
binary.write_text("test-only binary placeholder")
os.environ["AMAZONIA_EGIN_BIN"] = str(binary)
os.environ["AMAZONIA_EGIN_SHA256"] = checksum(binary)
for selection in ROUTES.values():
    if selection.startswith("byok:"):
        os.environ[providers.credential_name(providers.credential_scope(selection))] = "fixture-key"

from amazonia.actions import Actions  # noqa: E402
from amazonia.core_tools import create_tools  # noqa: E402
from amazonia.egin_bridge import Capabilities  # noqa: E402
from amazonia.egin_runtime import EginSession  # noqa: E402
from amazonia.home import Home  # noqa: E402
from amazonia.process import Result  # noqa: E402
from amazonia.session_registry import open_interactive  # noqa: E402
from amazonia.storage import digest  # noqa: E402

ENVIRONMENT = "Working directory: /workspace. Commands and relative paths run there."


def no_remote(host):
    raise AssertionError("no Remote")


def runner(outcome):
    def step(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        instructions = (kwargs["cwd"] / "instructions.md").read_text(encoding="utf-8")
        messages = payload["messages"] or [{"role": "system", "content": instructions.strip()
                                            + "\n\n# Environment\n" + ENVIRONMENT}]
        messages = messages + [{"role": "user", "content": payload["message"]}]
        if outcome == "paused":
            messages.append({"role": "assistant", "content": "", "tool_calls": [{
                "id": "call-1", "type": "function", "function": {
                    "name": "amazonia__inspect_status", "arguments": "{\"scope\": \"overview\"}"}}]})
            messages.append({"role": "tool", "tool_call_id": "call-1", "content": "{\"projects\": []}"})
            events = [{"type": "tool_call", "name": "amazonia__inspect_status"}]
        else:
            messages.append({"role": "assistant", "content": "Fixture reply: nothing to inspect."})
            events = [{"type": "done", "text": "Fixture reply: nothing to inspect."}]
        result = {"messages": messages, "events": events,
                  "stats": {"model_calls": 1, "input_tokens": 1200, "output_tokens": 8},
                  "status": "running" if outcome == "paused" else "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return step


home = Home(tmp / "state", tmp / "vault", remote_factory=no_remote)
files = {}
try:
    specs = Capabilities(create_tools(home, Actions(home), "fixture")).specs
    for family, selection in ROUTES.items():
        sessions = {}
        for outcome in ("settled", "paused"):
            name = f"r39-{family}-{outcome}"
            with open_interactive(home.store, name, selection) as key:
                tools = create_tools(home, Actions(home), name)
                session = EginSession(home.store, key, selection, "", tools, local_session=True,
                                      runner=runner(outcome))
                try:
                    session.turn("Fixture request: summarize my projects", max_steps=1 if outcome == "paused" else 2)
                    assert outcome == "settled"
                except amazonia.storage.Blocked as exc:
                    assert outcome == "paused" and "budget exhausted" in str(exc), exc
            state = home.store.get("egin_sessions", key)
            expected = ("done", False) if outcome == "settled" else ("running", False)
            assert (state["status"], state["inflight"]) == expected, name
            prompt = session.instructions.replace("\r\n", "\n").rstrip("\n") + "\n"
            sessions[name] = {"selection": selection, "outcome": outcome, "egin_id": key,
                              "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
        keep = {s["egin_id"] for s in sessions.values()}
        records = {}
        for category in ("interactive_sessions", "egin_sessions", "egin_effect_intents", "egin_step_log",
                         "tool_receipts", "proposals"):
            folder = home.store.root / category
            if folder.is_dir():
                rows = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))}
                records[category] = {k: v for k, v in rows.items()
                                     if k in keep or v.get("egin_id") in keep
                                     or category in ("egin_effect_intents", "egin_step_log")}
        files[family] = {"family": family, "sessions": sessions, "records": records}
finally:
    home.ssh_sessions.close()
    shutil.rmtree(tmp, ignore_errors=True)
for data in files.values():
    for row in data["records"].get("interactive_sessions", {}).values():
        row["local_pid"] = None  # the generating process
    text = json.dumps(data, ensure_ascii=False)
    for private in {str(tmp), str(tmp).replace("\\", "\\\\"), str(tmp).replace("\\", "/"), "fixture-key",
                    str(Path.home())}:
        assert private not in text, private
OUT.mkdir(parents=True, exist_ok=True)
for family, data in files.items():
    data = {"generated_by": f"open_interactive + EginSession.turn at {COMMIT} (R39): a checkout of {COMMIT}, then "
                            "tests/r40/fixtures/generate_r39_checkpoints.py with PYTHONPATH=<checkout>/src; fake step "
                            "runner, placeholder binary 'test-only binary placeholder'",
            "release": "R39", "commit": COMMIT, **data}
    (OUT / f"{family}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
(OUT / "home_specs.json").write_text(json.dumps(specs, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
                                     encoding="utf-8")
print({f: [s["prompt_sha256"][:8] for s in d["sessions"].values()] for f, d in files.items()}, digest(specs)[:8])
