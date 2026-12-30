"""Generate Home checkpoint fixtures with the matching archived release's code.

Run each release's own code from a `git archive` of its commit, never the current checkout:

    git archive 61a2ebf src | tar -x -C <dir>/r37    # source used to create the checked-in records
    git archive 746ccda src | tar -x -C <dir>/r36    # source with the prompt stored in the matching records
    git archive def6b7b src | tar -x -C <dir>/pr33   # PR #33 merge
    The first argument is a key of PROMPTS and must match the archived source: the script refuses
    to write records when the running prompt hash differs. For the archive of 61a2ebf the key is
    the uppercased name of its archive directory:

    SOURCE_RELEASE=$(basename <dir>/r37 | tr a-z A-Z)
    PYTHONPATH=<dir>/r37/src python tests/fixtures/r38_p35_generate.py "$SOURCE_RELEASE" tests/fixtures/r38-p35-r37-home.json

No network, model call or Egin process. A fake step runner plays Egin: it writes the system
message the way Egin does (the trimmed instructions file it was given, then an Environment
section; Egin on Windows also keeps the file's CRLF line ends, which the migration accepts),
and settles (`done`), pauses (`running` with the step budget spent) or dies mid-step (an
in-flight checkpoint). The binary is a placeholder with the same bytes as the tests' `binary`
fixture and the key is a dummy value. Sessions are opened through the release's own
`open_interactive`, so the interactive records are real too. The output is checked for the
temporary directory, the home directory and the key.
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

import amazonia

RELEASE, OUT = sys.argv[1], Path(sys.argv[2])
# sha256(prompt + "\n") of each release's Home prompt; identifies the source that is running.
PROMPTS = {"R37": "6de103879ed659fd8a8d03642cbb9499f50fbd19f5b898b523ce6fb2b06dfba6",
           "R36": "f4ab6c42e1cd66c7567eb3118c2743c7b367397af2ce21208d3bb2dfd3b174b0",
           "PR33": "c2c040cb68d111452745d749eaf40cc906edb4f85bcfb345072240bf83c60202"}
COMMITS = {"R37": "61a2ebf", "R36": "746ccda", "PR33": "def6b7b"}
package = Path(amazonia.__file__).resolve().parent
assert not (package / "home_migration.py").exists(), "run with the previous release's source"

from amazonia import providers  # noqa: E402
from amazonia.storage import checksum  # noqa: E402

GENERIC = "ollama-local:fixture"
ROUTES = {"generic": GENERIC}
if RELEASE == "R37":
    # The 61a2ebf source's own NaviGator Nemotron route (chat._NAVIGATOR_NEMOTRON_ROUTE), which had its own guidance.
    from amazonia.chat import _NAVIGATOR_NEMOTRON_ROUTE
    ROUTES["navigator"] = _NAVIGATOR_NEMOTRON_ROUTE
tmp = Path(tempfile.mkdtemp(prefix="p35-fixture-"))
binary = tmp / "egin"
binary.write_text("test-only binary placeholder")
os.environ["AMAZONIA_EGIN_BIN"] = str(binary)
os.environ["AMAZONIA_EGIN_SHA256"] = checksum(binary)
for selection in ROUTES.values():
    if selection != GENERIC:
        os.environ[providers.credential_name(providers.credential_scope(selection))] = "fixture-key"

from amazonia.actions import Actions  # noqa: E402
from amazonia.core_tools import create_tools  # noqa: E402
from amazonia.egin_runtime import EginSession  # noqa: E402
from amazonia.home import Home  # noqa: E402
from amazonia.process import Result  # noqa: E402
from amazonia.session_registry import open_interactive  # noqa: E402


def no_remote(host):
    raise AssertionError("no Remote")


# Egin's own Environment format, with a neutral path in place of the temporary directory.
ENVIRONMENT = "Working directory: /workspace. Commands and relative paths run there."


def effect(env):
    """Call `propose` through the turn's real MCP bridge, as Egin would: the release records an
    effect intent (egin_effect_intents) and a tool receipt before the step dies."""
    import urllib.request
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "name": "propose", "arguments": {"action": "remember", "parameters": {
            "project": "fixture", "text": "Fixture note from an interrupted step"}}}}).encode()
    request = urllib.request.Request(env["AMAZONIA_EGIN_BRIDGE_URL"], data=body, method="POST", headers={
        "Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"], "Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=10) as reply:
        assert reply.status == 200


def runner(outcome):
    def step(argv, **kwargs):
        if outcome == "uncertain":
            effect(kwargs["env"])
        if outcome in ("inflight", "uncertain"):
            raise OSError("synthetic interrupted step")
        payload = json.loads(kwargs["data"])
        instructions = (kwargs["cwd"] / "instructions.md").read_text(encoding="utf-8")
        # Egin trims the instructions file (checked natively); a PR #33 prompt ends in a newline.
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


def request(selection):
    """The user message as the release's chat sent it, with its per-message guidance if it had one."""
    text = "Fixture request: summarize my projects"
    try:
        from amazonia.chat import _home_guidance
    except ImportError:
        return text
    return text + "\n\n<home-verification-guidance>\n" + _home_guidance(selection) + "\n</home-verification-guidance>"


def agent(home, key, selection, outcome, session):
    tools = create_tools(home, Actions(home), session)
    if RELEASE == "PR33":
        from amazonia.chat import SYSTEM
        return EginSession(home.store, key, selection, SYSTEM, tools, runner=runner(outcome))
    return EginSession(home.store, key, selection, "", tools, local_session=True, runner=runner(outcome))


home = Home(tmp / "state", tmp / "vault", remote_factory=no_remote)
sessions = {}
try:
    for route, selection in ROUTES.items():
        # The 61a2ebf generic uncertain case dispatches a proposal, then the step is interrupted.
        # The 746ccda format records effect intents; its in-flight case dies before any intent is
        # written, so the migration can show that no effect began. PR #33 records no intent at all,
        # so its interrupted step is uncertain even when it dies before dispatch.
        for outcome in ("settled", "paused", "inflight", *(("uncertain",) if RELEASE == "R37" and route == "generic"
                                                         else ())):
            name = f"{RELEASE.lower()}-{route}-{outcome}"
            with open_interactive(home.store, name, selection) as key:
                if outcome in ("inflight", "uncertain"):  # one settled turn, then a step that dies
                    agent(home, key, selection, "settled", name).turn(request(selection), max_steps=2)
                session = agent(home, key, selection, outcome, name)
                prompt = session.instructions.replace("\r\n", "\n").rstrip("\n") + "\n"
                assert hashlib.sha256(prompt.encode()).hexdigest() == PROMPTS[RELEASE], "wrong release source"
                try:
                    session.turn(request(selection), max_steps=1 if outcome == "paused" else 2)
                    assert outcome == "settled"
                except OSError:
                    assert outcome in ("inflight", "uncertain")
                except amazonia.storage.Blocked as exc:
                    assert outcome == "paused" and "budget exhausted" in str(exc), exc
            state = home.store.get("egin_sessions", key)
            expected = {"settled": ("done", False), "paused": ("running", False), "inflight": ("running", True),
                        "uncertain": ("running", True)}
            assert (state["status"], state["inflight"]) == expected[outcome], (name, state["status"])
            sessions[name] = {"selection": selection, "outcome": outcome, "egin_id": key}
    records = {category: {path.stem: json.loads(path.read_text(encoding="utf-8"))
                          for path in sorted((home.store.root / category).glob("*.json"))}
               # egin_step_log exists only in releases that record step telemetry; the 61a2ebf format has none.
               for category in ("interactive_sessions", "egin_sessions", "egin_effect_intents", "egin_step_log",
                                "tool_receipts", "proposals")
               if (home.store.root / category).is_dir()}
finally:
    home.ssh_sessions.close()
    shutil.rmtree(tmp, ignore_errors=True)
for row in records["interactive_sessions"].values():
    row["local_pid"] = None  # the generating process; closed sessions already record None
text = json.dumps(records, ensure_ascii=False)
for private in {str(tmp), str(tmp).replace("\\", "\\\\"), str(tmp).replace("\\", "/"), "fixture-key", str(Path.home())}:
    assert private not in text, private
out = {"generated_by": f"open_interactive + EginSession.turn at {COMMITS[RELEASE]} ({RELEASE}): git archive "
                       f"{COMMITS[RELEASE]} src, then tests/fixtures/r38_p35_generate.py {RELEASE} with "
                       "PYTHONPATH=<archive>/src; fake step runner, placeholder binary 'test-only binary "
                       "placeholder', offline Home chats, no context record",
       "release": RELEASE, "commit": COMMITS[RELEASE], "sessions": sessions, "records": records}
OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
print(RELEASE, {name: records["egin_sessions"][s["egin_id"]]["binding"][:8] for name, s in sessions.items()})
