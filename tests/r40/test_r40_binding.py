"""The Home definition is frozen, and checkpoints written under it migrate.

`literature_search_plan` joins the `action_schema.action` enum, so the Home specs (an Egin binding
input) differ from the stored definition. The records under test were written by the code at commit 536bd42 (
tests/r40/fixtures/generate_r39_checkpoints.py): a settled and a paused Home chat for every model
family in model_profiles.FAMILIES plus generic, because the Home prompt differs per family. Only a
fake step runner and a placeholder binary are used.
"""
import json
import sys
from copy import deepcopy
from pathlib import Path

import pytest

from amazonia import home_migration, model_profiles
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EGIN_REVISION, DefinitionChanged, EginSession, definition_settings
from amazonia.process import Result
from amazonia.route_context import session_settings
from amazonia.storage import checksum, digest

from r38.conftest import binary, home, remote  # noqa: F401 - fixtures: placeholder Egin binary, Home

ROOT = Path(__file__).parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "r39_checkpoints"
FAMILIES = ["generic", *(family for _, family in model_profiles.FAMILIES)]
LOADED = {f: json.loads((FIXTURES / f"{f}.json").read_text(encoding="utf-8")) for f in FAMILIES}
SPECS_R39 = "49b2fc4ce6217fcbe939ec267e7cc6bbb9033f8d414c1fca336533668d0981c9"
ENVIRONMENT = "Working directory: /workspace. Commands and relative paths run there."
CASES = [(family, outcome) for family in FAMILIES for outcome in ("settled", "paused")]


@pytest.fixture(autouse=True)
def route_keys(monkeypatch):
    from amazonia import providers
    for data in LOADED.values():
        for session in data["sessions"].values():
            if session["selection"].startswith("byok:"):
                monkeypatch.setenv(providers.credential_name(providers.credential_scope(session["selection"])),
                                   "test-key")


def seed(store, family, outcome):
    data = LOADED[family]
    label = f"r39-{family}-{outcome}"
    for category, rows in data["records"].items():
        for key, value in rows.items():
            store.put(category, key, deepcopy(value))
    return label, data["sessions"][label]["egin_id"], data["sessions"][label]["selection"]


def runner(seen, reply="ready"):
    def step(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        seen.append({"payload": payload, "instructions": (kwargs["cwd"] / "instructions.md").read_text("utf-8")})
        messages = payload["messages"] + ([{"role": "user", "content": payload["message"]}]
                                          if payload.get("message") else [])
        result = {"messages": messages + [{"role": "assistant", "content": reply}],
                  "events": [{"type": "done", "text": reply}], "stats": {"model_calls": 1}, "status": "done"}
        return Result(0, json.dumps({"result": result}) + "\n", "")
    return step


def agent(home, key, selection, seen):
    return EginSession(home.store, key, selection, "", create_tools(home, Actions(home), "fixture"),
                       local_session=True, runner=runner(seen))


def identity(home, selection, binary, key):
    """The binding identity of a stored checkpoint: the ceiling and output cap are pinned per chat."""
    settings, _ = session_settings(home.store, selection, home.store.get("egin_sessions", key),
                                   definition_settings(selection))
    return [EGIN_REVISION, checksum(binary), selection, settings]


# The table and its packaged data


def row_for(release):
    """The one DEFINITIONS row of a release."""
    row, = [d for d in home_migration.DEFINITIONS if d.release == release]
    return row


def test_the_table_has_an_r39_row_with_one_prompt_per_family_and_the_frozen_specs():
    row = row_for("R39")
    assert row.statuses == {"done", "running"}
    assert len(row.prompt_sha256) == len(FAMILIES) == len(set(row.prompt_sha256))
    assert {s["prompt_sha256"] for data in LOADED.values() for s in data["sessions"].values()} \
        == set(row.prompt_sha256)
    frozen = home_migration.frozen_specs(row.specs)
    assert digest(frozen) == SPECS_R39 == row.specs[1]
    assert frozen == json.loads((FIXTURES / "home_specs.json").read_text(encoding="utf-8"))


def test_r39_specs_are_frozen_and_the_r41_ones_add_only_the_new_action():
    current = Capabilities(create_tools(*_tools())).specs
    frozen = home_migration.frozen_specs(row_for("R39").specs)
    r41 = home_migration.frozen_specs(row_for("R41").specs)
    assert SPECS_R39 not in {digest(current), digest(r41)}
    old, new = json.dumps(frozen, sort_keys=True), json.dumps(r41, sort_keys=True)
    assert "literature_search_plan" not in old and "literature_search_plan" in new
    assert new.replace('"literature_search_plan", ', "") == old
    assert [t["name"] for t in current] == [t["name"] for t in r41] == [t["name"] for t in frozen]


def _tools():
    import tempfile
    from amazonia.home import Home
    root = Path(tempfile.mkdtemp(prefix="r40-specs-"))
    home = Home(root / "state", root / "vault", remote_factory=lambda host: None)
    return home, Actions(home), "fixture"


def test_the_frozen_file_is_packaged():
    assert "agent/previous/*.json" in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    from importlib.resources import files
    names = {entry.name for entry in files("amazonia").joinpath("agent", "previous").iterdir()}
    assert names == {row.specs[0] for row in home_migration.DEFINITIONS}


def test_every_family_has_a_fixture():
    """A new entry in model_profiles.FAMILIES fails here until matching fixtures exist for it."""
    assert sorted(LOADED) == sorted(FAMILIES) and len(FAMILIES) >= 2


@pytest.mark.parametrize("family, outcome", CASES)
def test_each_r39_binding_is_reproduced_by_the_r39_row(home, binary, family, outcome):
    label, key, selection = seed(home.store, family, outcome)
    state = home.store.get("egin_sessions", key)
    assert model_profiles.family_of(selection) == family
    row = home_migration.previous_definition(state, identity(home, selection, binary, key))
    assert row is not None and row.release == "R39"
    assert home_migration.status(state, identity(home, selection, binary, key), "x" * 64) == "migratable"


# The stored checkpoints migrate and run a further turn


@pytest.mark.parametrize("family, outcome", CASES)
def test_r39_checkpoints_migrate_and_run_a_further_turn(home, binary, family, outcome):
    label, key, selection = seed(home.store, family, outcome)
    before = home.store.get("egin_sessions", key)
    assert before["status"] == ("done" if outcome == "settled" else "running")
    seen = []
    session = agent(home, key, selection, seen)
    reply = (session.turn("Fixture follow-up: anything new?", max_steps=2) if outcome == "settled"
             else session.turn(None, max_steps=2, renew_exhausted=True))
    assert reply["text"] == "ready"
    after = home.store.get("egin_sessions", key)
    assert seen[0]["payload"]["messages"][0]["content"] == session.instructions + "\n\n# Environment\n" + ENVIRONMENT
    assert after["previous_definition"]["release"] == "R39"
    assert after["previous_definition"]["binding"] == before["binding"] != after["binding"]
    assert after["previous_definition"]["system_message"] == before["messages"][0]
    assert after["messages"][1:len(before["messages"])] == before["messages"][1:]
    specs = Capabilities(create_tools(home, Actions(home), "fixture")).specs
    assert digest(specs) != SPECS_R39
    assert after["binding"] == digest([*identity(home, selection, binary, key), session.instructions, specs])
    # A second turn: nothing migrates again.
    assert agent(home, key, selection, seen).turn("And again?", max_steps=2)["text"] == "ready"
    again = home.store.get("egin_sessions", key)
    assert again["binding"] == after["binding"] and again["previous_definition"] == after["previous_definition"]


@pytest.mark.parametrize("family", FAMILIES)
def test_the_family_prompt_is_kept_by_the_migration(home, binary, family):
    label, key, selection = seed(home.store, family, "settled")
    seen = []
    session = agent(home, key, selection, seen)
    session.turn("Next?", max_steps=2)
    assert seen[0]["instructions"] == session.instructions
    assert (model_profiles.home_guidance(selection) in session.instructions)


# Anything else is still refused


@pytest.mark.parametrize("change", ["prompt", "binding", "binary", "status"])
def test_an_unknown_definition_is_still_refused(home, binary, monkeypatch, change):
    label, key, selection = seed(home.store, "generic", "settled")
    state = home.store.get("egin_sessions", key)
    if change == "prompt":
        state["messages"][0]["content"] = "Edited." + state["messages"][0]["content"]
    elif change == "binding":
        state["binding"] = "0" * 64
    elif change == "status":
        state["status"] = "stopped"
    else:
        binary.write_text("another binary")
        monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(binary))
    home.store.put("egin_sessions", key, state)
    seen = []
    with pytest.raises(DefinitionChanged):
        agent(home, key, selection, seen).turn("Next?", max_steps=2)
    assert seen == [] and home.store.get("egin_sessions", key) == state


def test_an_in_flight_r39_checkpoint_never_migrates(home, binary):
    label, key, selection = seed(home.store, "generic", "paused")
    state = home.store.get("egin_sessions", key)
    state["inflight"] = {"step": 1}
    home.store.put("egin_sessions", key, state)
    seen = []
    with pytest.raises(DefinitionChanged, match="binding changed"):
        agent(home, key, selection, seen).turn(None, max_steps=2, renew_exhausted=True)
    assert seen == [] and home.store.get("egin_sessions", key) == state


def test_a_changed_frozen_file_is_refused(monkeypatch):
    row = row_for("R39")
    monkeypatch.setattr(home_migration, "DEFINITIONS", (home_migration.Definition(
        "R39", row.prompt_sha256, (row.specs[0], "0" * 64), row.statuses),))
    with pytest.raises(Exception, match="changed"):
        home_migration.frozen_specs(home_migration.DEFINITIONS[0].specs)


def test_the_older_rows_still_stand():
    assert [d.release for d in home_migration.DEFINITIONS] == ["R41", "R39", "R37", "R36", "PR33"]
