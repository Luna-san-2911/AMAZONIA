"""R38 P3.5: Home checkpoints saved by a previous release migrate, or are listed and archived.

P3.2 changed the Home specs and P3.3 the Home instructions, both Egin binding inputs. The
records under test were written by the previous releases' own code
(tests/fixtures/r38_p35_generate.py, run on `git archive` of 61a2ebf (R37), 746ccda (R36) and
def6b7b (PR #33)): a settled, a paused and an in-flight chat on the generic route, and for R37
also on the NaviGator Nemotron route. Only fake step runners and a placeholder binary are used.
"""
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from amazonia import egin_runtime, home_migration, model_profiles, providers, route_context
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EGIN_REVISION, DefinitionChanged, EginSession, definition_settings
from amazonia.process import Result
from amazonia.storage import Blocked, checksum, digest

FIXTURES = Path(__file__).parents[1] / "fixtures"
ROOT = Path(__file__).parents[2]
NAVIGATOR = "byok:chat-completions:" + providers.NAVIGATOR_URL + "|nemotron-3-super-120b-a12b"
LOADED = {r: json.loads((FIXTURES / f"r38-p35-{r.lower()}-home.json").read_text(encoding="utf-8"))
          for r in ("R37", "R36", "PR33")}
MIGRATE = [("R37", "generic", "settled"), ("R37", "generic", "paused"), ("R37", "navigator", "settled"),
           ("R37", "navigator", "paused"), ("R36", "generic", "settled"), ("R36", "generic", "paused"),
           ("PR33", "generic", "settled")]
INFLIGHT = [("R37", "generic", "inflight"), ("R37", "generic", "uncertain"), ("R37", "navigator", "inflight"),
            ("R36", "generic", "inflight"), ("PR33", "generic", "inflight")]
# Egin's Environment section, as the generator writes it with a neutral path.
ENVIRONMENT = "Working directory: /workspace. Commands and relative paths run there."


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setenv(providers.credential_name(providers.credential_scope(NAVIGATOR)), "test-key")


def name(release, route, outcome):
    return f"{release.lower()}-{route}-{outcome}"


def seed(store, release, only=None):
    """Write a fixture's records into the store; return {session: egin checkpoint ID}."""
    data = LOADED[release]
    keep = {s["egin_id"] for n, s in data["sessions"].items() if only in (None, n)}
    for category, rows in data["records"].items():
        for key, value in rows.items():
            if (key in keep or (category == "interactive_sessions" and value["egin_id"] in keep)
                    or (category == "tool_receipts" and value["session_sha256"] in {digest(k) for k in keep})
                    or (category == "proposals" and value["session"] in data["sessions"]
                        and data["sessions"][value["session"]]["egin_id"] in keep)):
                store.put(category, key, deepcopy(value))
    return {n: s["egin_id"] for n, s in data["sessions"].items() if s["egin_id"] in keep}


def runner(seen, reply="ready"):
    def step(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        seen.append({"payload": payload, "toml": (kwargs["cwd"] / "agent.toml").read_text(encoding="utf-8"),
                     "instructions": (kwargs["cwd"] / "instructions.md").read_text(encoding="utf-8")})
        messages = payload["messages"] + ([{"role": "user", "content": payload["message"]}]
                                          if payload.get("message") else [])
        result = {"messages": messages + [{"role": "assistant", "content": reply}],
                  "events": [{"type": "done", "text": reply}], "stats": {"model_calls": 1}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return step


def agent(home, key, selection, seen):
    return EginSession(home.store, key, selection, "", create_tools(home, Actions(home), "fixture"),
                       local_session=True, runner=runner(seen))


def go(agent_, outcome):
    """A new message on a settled chat; an explicit /resume renewal on a paused one."""
    if outcome == "paused":
        return agent_.turn(None, max_steps=2, renew_exhausted=True)
    return agent_.turn("Fixture follow-up: anything new?", max_steps=2)


def identity(selection, binary):
    return [EGIN_REVISION, checksum(binary), selection, definition_settings(selection)]


# The table and its packaged data


def test_the_table_lists_r37_r36_and_pr33_with_their_real_specs():
    # R40 added an R39 row (tests/r40/test_r40_binding.py); the three older rows share one copy.
    assert [(d.release, sorted(d.statuses)) for d in home_migration.DEFINITIONS] == [
        ("R39", ["done", "running"]), ("R37", ["done", "running"]), ("R36", ["done", "running"]),
        ("PR33", ["done"])]
    frozen = json.loads((Path(__file__).parent / "fixtures" / "home_specs_r37.json").read_text(encoding="utf-8"))
    for row in home_migration.DEFINITIONS[1:]:
        assert home_migration.frozen_specs(row.specs) == frozen
        assert digest(frozen).startswith("fc5ab395")
    assert egin_runtime.R37_HOME_PROMPT_SHA256 == home_migration.R37_HOME_PROMPT_SHA256


def test_the_previous_specs_are_packaged():
    assert "agent/previous/*.json" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "agent/previous/home_specs_fc5ab395.json" in (ROOT / "scripts/check_distribution.py").read_text(encoding="utf-8")
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        from check_distribution import payload
    finally:
        sys.path.pop(0)
    assert "amazonia/agent/previous/home_specs_fc5ab395.json" in payload(ROOT / "src")


def test_the_previous_specs_load_as_package_resources():
    """Through importlib.resources, as an installed wheel serves them, not through the checkout path."""
    from importlib.resources import files
    resource = files("amazonia").joinpath("agent", "previous", home_migration.SPECS_FC5AB395[0])
    assert resource.is_file()
    assert digest(json.loads(resource.read_text(encoding="utf-8"))) == home_migration.SPECS_FC5AB395[1]
    names = {entry.name for entry in files("amazonia").joinpath("agent", "previous").iterdir()}
    assert names == {row.specs[0] for row in home_migration.DEFINITIONS} == {
        "home_specs_fc5ab395.json", "home_specs_49b2fc4c.json"}


def test_a_changed_packaged_file_is_refused(monkeypatch):
    monkeypatch.setattr(home_migration, "DEFINITIONS", (home_migration.Definition(
        "R37", home_migration.R37_HOME_PROMPT_SHA256, ("home_specs_fc5ab395.json", "0" * 64), frozenset({"done"})),))
    with pytest.raises(Blocked, match="changed"):
        home_migration.frozen_specs(home_migration.DEFINITIONS[0].specs)


@pytest.mark.parametrize("release", ["R37", "R36", "PR33"])
def test_each_fixture_binding_is_reproduced_by_its_own_row(release, binary, keys):
    for session in LOADED[release]["sessions"].values():
        state = LOADED[release]["records"]["egin_sessions"][session["egin_id"]]
        row = home_migration.previous_definition(state, identity(session["selection"], binary))
        assert row is not None and row.release == release


# Settled and paused checkpoints migrate; the next turn runs with the new prompt


@pytest.mark.parametrize("release, route, outcome", MIGRATE)
def test_settled_and_paused_checkpoints_migrate(home, binary, keys, release, route, outcome):
    key = seed(home.store, release, name(release, route, outcome))[name(release, route, outcome)]
    selection = LOADED[release]["sessions"][name(release, route, outcome)]["selection"]
    before = home.store.get("egin_sessions", key)
    seen = []
    session = agent(home, key, selection, seen)
    assert go(session, outcome)["text"] == "ready"
    after = home.store.get("egin_sessions", key)
    system = seen[0]["payload"]["messages"][0]
    assert system["content"] == session.instructions + "\n\n# Environment\n" + ENVIRONMENT
    assert seen[0]["instructions"] == session.instructions
    assert after["previous_definition"]["binding"] == before["binding"] != after["binding"]
    assert after["previous_definition"]["system_message"] == before["messages"][0]
    assert after["previous_definition"]["release"] == release
    # The history is kept as it was, old per-message guidance included.
    assert after["messages"][1:len(before["messages"])] == before["messages"][1:]
    if release != "PR33":
        assert "<home-verification-guidance>" in json.dumps(before["messages"][1])
    # The new binding is the one a new chat on this route gets.
    caps = Capabilities(create_tools(home, Actions(home), "fixture"))
    # The current specs, inspect_local (P4.6) and answer_project (P5.3) included, not the unreleased P3.2 specs.
    assert digest(caps.specs) == "0403add18ed35e0d07e0ffd3b5f760eb6937af24f94a84ea5d30c858ec2f8014"
    assert "inspect_local" in json.dumps(caps.specs)
    settings = definition_settings(selection)
    assert after["binding"] == digest([*identity(selection, binary)[:3], settings, session.instructions, caps.specs])
    # A second turn: the binding holds and nothing migrates again.
    assert agent(home, key, selection, seen).turn("And again?", max_steps=2)["text"] == "ready"
    again = home.store.get("egin_sessions", key)
    assert again["binding"] == after["binding"] and again["previous_definition"] == after["previous_definition"]
    assert seen[-1]["payload"]["messages"][0]["content"] == system["content"]


def test_pr33_paused_chat_does_not_migrate(home, binary):
    key = seed(home.store, "PR33", "pr33-generic-paused")["pr33-generic-paused"]
    before = home.store.get("egin_sessions", key)
    seen = []
    with pytest.raises(DefinitionChanged, match="sessions --archive"):
        agent(home, key, "ollama-local:fixture", seen).turn(None, max_steps=2, renew_exhausted=True)
    assert seen == [] and home.store.get("egin_sessions", key) == before


@pytest.mark.parametrize("record", [None, 262144])
@pytest.mark.parametrize("outcome", ["settled", "paused"])
def test_old_navigator_chats_stay_at_32k_without_an_output_cap(home, binary, keys, outcome, record):
    if record:
        home.store.put("model_contexts", digest(NAVIGATOR), {"selection": NAVIGATOR, "reported_context": record,
                                                             "reported_field": "max_input_tokens", "observed_at": 1.0})
    key = seed(home.store, "R37", "r37-navigator-" + outcome)["r37-navigator-" + outcome]
    seen = []
    go(agent(home, key, NAVIGATOR, seen), outcome)
    after = home.store.get("egin_sessions", key)
    assert route_context.PIN not in after and route_context.OUTPUT_PIN not in after
    assert "context_limit = 32768" in seen[0]["toml"] and "max_tokens" not in seen[0]["toml"]
    assert after["context_usage"]["limit_tokens"] == 32768
    # The migrated chat gets the Nemotron family prompt, as a new NaviGator chat does.
    assert model_profiles.family_of(NAVIGATOR) == "nemotron"
    assert seen[0]["instructions"] == agent(home, key, NAVIGATOR, []).instructions
    assert seen[0]["instructions"] != agent(home, key, "ollama-local:fixture", []).instructions


def test_crlf_system_messages_migrate(home, binary):
    key = seed(home.store, "R37", "r37-generic-settled")["r37-generic-settled"]
    state = home.store.get("egin_sessions", key)
    prompt, marker, environment = state["messages"][0]["content"].partition("\n\n# Environment\n")
    state["messages"][0]["content"] = prompt.replace("\n", "\r\n") + marker + environment
    home.store.put("egin_sessions", key, state)
    assert agent(home, key, "ollama-local:fixture", []).turn("Next?", max_steps=2)["text"] == "ready"


def test_an_earlier_previous_definition_is_kept(binary):
    state = deepcopy(LOADED["R37"]["records"]["egin_sessions"][LOADED["R37"]["sessions"]["r37-generic-settled"]["egin_id"]])
    state["previous_definition"] = {"binding": "r36-binding", "system_message": {"role": "system", "content": "R36"}}
    old = identity("ollama-local:fixture", binary)
    assert home_migration.upgrade(state, old, "New prompt", "new-binding")
    assert state["previous_definition"]["previous"]["binding"] == "r36-binding"
    assert state["messages"][0]["content"] == "New prompt\n\n# Environment\n" + ENVIRONMENT
    assert not home_migration.upgrade(state, old, "New prompt", "newer-binding")


# In-flight checkpoints and mismatches are refused, unchanged


@pytest.mark.parametrize("release, route, outcome", INFLIGHT)
@pytest.mark.parametrize("message", ["Retry?", None])
def test_in_flight_checkpoints_never_migrate(home, binary, keys, release, route, outcome, message):
    label = name(release, route, outcome)
    key = seed(home.store, release, label)[label]
    before = home.store.get("egin_sessions", key)
    seen = []
    with pytest.raises(DefinitionChanged, match="binding changed"):
        agent(home, key, LOADED[release]["sessions"][label]["selection"], seen).turn(message, max_steps=2)
    assert seen == [] and home.store.get("egin_sessions", key) == before


@pytest.mark.parametrize("change", ["binding", "binary", "prompt", "status"])
def test_a_mismatch_is_refused(home, binary, monkeypatch, change):
    key = seed(home.store, "R37", "r37-generic-settled")["r37-generic-settled"]
    state = home.store.get("egin_sessions", key)
    if change == "binding":
        state["binding"] = "0" * 64
    elif change == "prompt":
        state["messages"][0]["content"] = "Edited." + state["messages"][0]["content"]
    elif change == "status":
        state["status"] = "stopped"
    else:
        binary.write_text("another binary")
        monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(binary))
    home.store.put("egin_sessions", key, state)
    seen = []
    with pytest.raises(DefinitionChanged):
        agent(home, key, "ollama-local:fixture", seen).turn("Next?", max_steps=2)
    assert seen == [] and home.store.get("egin_sessions", key) == state


def test_worker_sessions_are_never_migrated(home, binary):
    key = seed(home.store, "R37", "r37-generic-settled")["r37-generic-settled"]
    def ping(value: str) -> str:
        """Fixture capability."""
        return value

    worker = EginSession(home.store, key, "ollama-local:fixture", "Worker scope", [ping], runner=runner([]))
    with pytest.raises(DefinitionChanged):
        worker.turn("Next?", max_steps=2)
