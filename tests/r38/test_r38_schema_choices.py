"""The Home schemas list the valid choices instead of leaving them to errors.

Before the schema change, the model learned the approved action names and the fields each scope needs
only from failed calls (argument-validation errors). Now `action_schema.action` carries the action names
as an enum and every scope-based tool states its fields per scope in its description.

This is binding-breaking by design: the specs are part of the Egin binding.
`fixtures/home_specs_r37.json` holds the Home specs of the earlier release, generated from the
unchanged source (`git archive` of main and of r38/reliability before the schema change, both
fc5ab395...), so the checkpoint migration can recompute old bindings. Only enum and
description content may change: tool names, parameter names, types, required fields and
approval fingerprints stay as they were.
"""
import copy
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from amazonia.action_contracts import describe_action
from amazonia.action_dispatch import ACTIONS
from amazonia.action_names import ACTION_NAMES
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.storage import canonical, digest
from amazonia.tool_arguments import check_arguments

PREVIOUS = json.loads((Path(__file__).parent / "fixtures" / "home_specs_r37.json").read_text(encoding="utf-8"))
PREVIOUS_SPECS_SHA256 = "fc5ab395e2541a5ab1aa2e17e1d76a53a20a1094c8af7a56faf54737b020c1ab"
SECRET = "sk-schema-fixture-secret"


def specs():
    return Capabilities(create_tools(None, None, "schema")).specs


def by_name(rows):
    return {row["name"]: row for row in rows}


def scope_text(spec):
    """The per-scope part of a description; the summary line before it does not count."""
    _, marker, text = spec["description"].partition("By scope:")
    assert marker, spec["name"] + " must state its fields per scope after 'By scope:'"
    return text


def word(text, value):
    return re.search(r"(?<![A-Za-z0-9_])" + re.escape(value) + r"(?![A-Za-z0-9_])", text)


def test_the_fixture_is_the_previous_release():
    assert digest(PREVIOUS) == PREVIOUS_SPECS_SHA256


# --- action names --------------------------------------------------------------------

def test_the_leaf_action_names_are_sorted_and_match_the_handlers():
    assert ACTION_NAMES == tuple(sorted(set(ACTION_NAMES))) and set(ACTION_NAMES) == ACTIONS


def test_action_schema_lists_exactly_the_dispatchable_actions():
    action = by_name(specs())["action_schema"]["inputSchema"]["properties"]["action"]
    assert action == {"type": "string", "enum": ["", *sorted(ACTIONS)]}
    assert action["enum"][1:] == describe_action()["available_actions"]


def test_the_home_specs_do_not_import_the_action_handlers():
    script = ("import sys; from amazonia.egin_bridge import Capabilities; from amazonia.core_tools import "
              "create_tools; Capabilities(create_tools(None, None, 'light')); "
              "sys.stdout.write(str('amazonia.action_dispatch' in sys.modules))")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True)
    assert out.stdout == "False"


# (value, did_you_mean or None, whether the SSH hint applies)
UNKNOWN = [("ssh_connect", None, True), ("connect_ssh", None, True), ("registerhost", "register_host", False),
           ("Remember", "remember", False), (SECRET, None, False)]


@pytest.mark.parametrize("tool", ["action_schema", "propose"])
def test_an_unknown_action_gets_the_same_curated_error_from_both_tools(core_call, home, tool):
    for value, suggestion, ssh in UNKNOWN:
        if tool == "action_schema" and suggestion in ACTIONS and value not in ACTIONS and "ssh" not in value:
            continue  # An enum value differing only by separators is repaired before validation
        arguments = {"action": value} if tool == "action_schema" else {"action": value, "parameters": {}}
        failed, error = core_call(tool, arguments)
        assert failed and error["code"] == "INVALID_ARGUMENTS" and error["field"] == "action", error
        assert error["allowed"] == sorted(ACTIONS) and error.get("did_you_mean") == suggestion, (value, error)
        assert ("/ssh-connect" in error["message"]) is ssh, (value, error)
        if value not in ACTIONS and value != suggestion:
            assert value not in json.dumps(error), (value, error)
    assert home.store.items("proposals") == []


def test_a_non_string_action_keeps_the_generic_schema_error(core_call):
    failed, error = core_call("action_schema", {"action": 7})
    assert failed and error["field"] == "action" and error["message"].startswith("Parameter action of action_schema")


# --- conditional fields ------------------------------------------------------------------

# (tool, scope, field): the field the scope needs or reads, stated in the same clause.
CONDITIONAL = [
    ("inspect_status", "activity", "key"), ("inspect_status", "activity", "limit"),
    ("inspect_status", "host", "host"), ("inspect_status", "host", "key"),
    ("inspect_status", "input", "host"), ("inspect_status", "input", "key"),
    *[("inspect_status", scope, field) for scope in ("campaign", "scientific_qc", "autonomous_project")
      for field in ("host", "campaign")],
    *[("read_context", scope, "project") for scope in ("focus", "brief", "dossiers", "methods", "method",
                                                         "entire_trail", "entire_history", "notes",
                                                         "learning", "instincts")],
    *[("read_context", scope, "query") for scope in ("brief", "dossiers", "method", "entire_history",
                                                       "notes", "learning", "instincts")],
    ("read_context", "learning", "role"), ("read_context", "instincts", "role"),
    ("software_context", "inventory", "host"), ("software_context", "environments", "tool_requirements"),
    ("software_context", "environments", "python_candidates"), ("software_context", "recipe", "recipe"),
    ("software_context", "recipe", "host"),
    ("skill_library", "read", "name"), ("skill_library", "reference", "name"),
    ("skill_library", "reference", "reference"), ("skill_library", "asset", "name"),
    ("skill_library", "asset", "reference"),
    ("action_history", "result", "proposal_id"),
]


# The exact per-scope text: an extra field or a wrong "optional" fails here.
BY_SCOPE = {
    "inspect_status": (' overview: none; activity: limit, key raw = full records;\n'
                       'host: host, key verification = SSH checks; input: host, key = input ID;\n'
                       'campaign, scientific_qc, autonomous_project: host, campaign = campaign or project ID.'),
    "read_context": (' projects, autonomous_projects, active_project, preferences, memory_domains: none;\n'
                     'focus, methods, entire_trail: project; method: project, query = method ID;\n'
                     'brief, dossiers: project, query (optional); entire_history: project, query;\n'
                     'notes: project (blank = shared), query; learning, instincts: optional project, role, query.'),
    "software_context": (' inventory: host (optional, blank = Home); environments: tool_requirements (1-10 objects:\n'
                         'name, packages, python_requires, tests), python_candidates (optional); recipe: recipe '
                         '(pinned\nobject), host (optional).'),
    "skill_library": (' list: none; read: name; reference: name, reference = references/<file>.md;\n'
                      'asset: reference = skill or role, name.'),
    "action_history": " recent: none; result: proposal_id from recent.",
}


@pytest.mark.parametrize("tool", sorted(BY_SCOPE))
def test_each_scope_states_its_fields(tool):
    assert scope_text(by_name(specs())[tool]) == BY_SCOPE[tool]


def test_only_scoped_tools_have_a_scope_section():
    assert {s["name"] for s in specs() if "By scope:" in s["description"]} == set(BY_SCOPE)


@pytest.mark.parametrize("tool,scope,field", CONDITIONAL, ids=["-".join(c) for c in CONDITIONAL])
def test_each_scope_names_its_fields_in_its_clause(tool, scope, field):
    clauses = scope_text(by_name(specs())[tool]).replace("\n", " ").split(";")
    assert any(word(c.partition(":")[0], scope) and word(c.partition(":")[2], field) for c in clauses), \
        (tool, scope, field)


def test_every_scope_and_every_field_of_a_scoped_tool_is_described():
    for spec in specs():
        properties = spec["inputSchema"]["properties"]
        if "scope" not in properties:
            continue
        text = scope_text(spec)
        missing = [s for s in properties["scope"]["enum"] if not word(text, s)]
        missing += [f for f in properties if f != "scope" and not word(text, f)]
        assert not missing, (spec["name"], missing)


# --- stability: determinism, structure, validation, fingerprints -------------------------

def test_specs_are_deterministic_across_processes_and_hash_seeds():
    script = ("import sys; from amazonia.egin_bridge import Capabilities; from amazonia.core_tools import "
              "create_tools; from amazonia.storage import canonical; "
              "sys.stdout.write(canonical(Capabilities(create_tools(None, None, 'other')).specs).hex())")
    here = canonical(specs())
    assert here == canonical(specs())
    for seed in ("0", "1", "4242"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        out = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, check=True)
        assert bytes.fromhex(out.stdout) == here


def strip_choices(rows):
    """The specs without descriptions or removed evolution choices."""
    rows = copy.deepcopy(rows)
    for row in rows:
        row.pop("description")
        if row["name"] == "action_schema":
            row["inputSchema"]["properties"]["action"].pop("enum", None)
        if row["name"] == "inspect_status":
            scope = row["inputSchema"]["properties"]["scope"]
            scope["enum"] = [value for value in scope["enum"] if value != "evolution"]
    return rows


def test_only_descriptions_and_the_action_enum_change():
    assert strip_choices(specs()) == strip_choices(PREVIOUS)
    old, new = by_name(PREVIOUS), by_name(specs())
    for name in new:
        if name != "action_schema":
            if name == "inspect_status":
                old_schema = copy.deepcopy(old[name]["inputSchema"])
                scope = old_schema["properties"]["scope"]
                scope["enum"] = [value for value in scope["enum"] if value != "evolution"]
                assert new[name]["inputSchema"] == old_schema, name
            else:
                assert new[name]["inputSchema"] == old[name]["inputSchema"], name


def test_the_specs_growth_is_bounded():
    size, before = len(canonical(specs())), len(canonical(PREVIOUS))
    assert before == 3105
    # The schema size is 4,936 bytes (+1,831): the action_schema enum of 40 names adds 803 bytes, the
    # per-scope text and the blank-action note about 1,030. The bound leaves about 10% headroom.
    assert size <= 5430, size


VALID = {
    "action_schema": [{}, {"action": ""}, *({"action": a} for a in sorted(ACTIONS))],
    "propose": [{"action": a, "parameters": {}} for a in sorted(ACTIONS)],
    "inspect_status": [{"scope": "overview"}, {"scope": "activity", "key": "raw", "limit": 5},
                       {"scope": "campaign", "host": "host-1", "campaign": "c-1"}],
    "read_context": [{"scope": "brief", "project": "p", "query": "plan"},
                     {"scope": "learning", "role": "code"}],
    "software_context": [{"scope": "environments", "tool_requirements": [{"name": "x"}],
                          "python_candidates": ["3.12"]}, {"scope": "recipe", "recipe": {}, "host": "h"}],
    "skill_library": [{"scope": "reference", "name": "n", "reference": "references/a.md"}],
    "action_history": [{"scope": "result", "proposal_id": "p-1"}],
    "review_science": [{"project": "p", "dossier_id": "d", "question": "q", "limit": 3}],
}


def test_valid_arguments_bind_exactly_as_before(home):
    caps = Capabilities(create_tools(home, Actions(home), "schema"))
    old = {row["name"]: row["inputSchema"] for row in PREVIOUS}
    for name, calls in VALID.items():
        _, sig, schema = caps.functions[name]
        for args in calls:
            assert check_arguments(name, sig, schema, args).arguments == \
                check_arguments(name, sig, old[name], args).arguments


def test_approval_fingerprints_are_unchanged(core_call, home):
    from amazonia.user_turn import record_user_turn
    record_user_turn(home.store, "replay", "remember to use the reviewed pipeline")  # records a user request, which the remember gate requires
    failed, proposal = core_call("propose", {"action": "remember",
                                             "parameters": {"project": "project-1",
                                                            "text": "Use the reviewed pipeline."}})
    assert not failed, proposal
    assert proposal["fingerprint"] == "003f0a41f69f7ed355832d91c9ea41ca5182cae663c03074f2f692ca5f5bdd5b"


def test_the_frozen_specs_reproduce_a_previous_release_binding(home, monkeypatch, tmp_path):
    """A stored Home checkpoint from before the schema change verifies against frozen specs only.

    The Home prompt changed as well, so the old binding uses the archived fixture prompt.
    """
    from amazonia import providers
    from amazonia.egin_runtime import EGIN_REVISION, EginSession, model_settings
    from amazonia.route_context import with_ceiling
    from amazonia.storage import Store, checksum
    fixture = json.loads((Path(__file__).parents[1] / "fixtures" /
                          "r38-p31-previous-release-navigator-home.json").read_text(encoding="utf-8"))
    selection = fixture["selection"]
    monkeypatch.setenv(providers.credential_name(providers.credential_scope(selection)), "test-key")
    placeholder = tmp_path / "egin"
    placeholder.write_text("test-only binary placeholder")  # the bytes the fixture generator used
    settings = with_ceiling(model_settings(selection)[0], 32768)
    identity = [EGIN_REVISION, checksum(placeholder), selection, settings]
    previous_prompt = (Path(__file__).parent / "fixtures" / "home_prompt_r37.md").read_text(encoding="utf-8").strip()
    assert digest([*identity, previous_prompt, PREVIOUS]) == fixture["state"]["binding"]
    assert digest([*identity, previous_prompt, specs()]) != fixture["state"]["binding"]
    instructions = EginSession(Store(tmp_path / "s"), "binding", selection, "", []).instructions
    assert digest([*identity, instructions, PREVIOUS]) != fixture["state"]["binding"]


def test_an_invalid_argument_hook_only_replaces_the_error(rpc_call):
    from typing import Literal
    from amazonia.egin_bridge import invalid_argument
    from amazonia.tool_errors import ArgumentError
    seen = []

    def hook(field, value):
        seen.append(field)
        return ArgumentError(field, "Pick a or b.", allowed=("a", "b"), value=value) if value == "c" else None

    @invalid_argument(hook)
    def pick(choice: Literal["a", "b"]) -> str:
        """Pick a choice."""
        return choice

    caps = Capabilities([pick])
    assert rpc_call(caps, "pick", {"choice": "a"}) == (False, "a") and seen == []
    failed, error = rpc_call(caps, "pick", {"choice": "c"})
    assert failed and error["message"] == "Pick a or b." and seen == ["choice"]
    failed, error = rpc_call(caps, "pick", {"choice": "zzz"})
    assert failed and error["message"].startswith("Parameter choice of pick") and "zzz" not in json.dumps(error)


def test_a_capability_without_a_docstring_fails_loudly(monkeypatch):
    tools = create_tools(None, None, "schema")
    monkeypatch.setattr(tools[0], "__doc__", None)
    with pytest.raises(TypeError, match="inspect_status has no docstring"):
        Capabilities(tools)
