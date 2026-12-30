"""R40 W3-3: deterministic repair of tool-argument shapes before validation, and curated errors."""
import json
from typing import Literal, Optional

import pytest

from amazonia.actions import Actions
from amazonia.argument_repair import repair
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.storage import digest
from r38.conftest import call, home, remote  # noqa: F401 - Home fixture

HOME_SPECS_SHA256 = "0403add18ed35e0d07e0ffd3b5f760eb6937af24f94a84ea5d30c858ec2f8014"


def make(seen):
    def pick(scope: Literal["alpha_beta", "gamma", "Gamma2"], count: int, names: Optional[list[str]] = None,
             flags: Optional[list[int]] = None, extra: Optional[dict] = None, note: str = "",
             on: bool = False) -> dict:
        """Fixture."""
        seen.append(dict(scope=scope, count=count, names=names, flags=flags, extra=extra, note=note, on=on))
        return {"ok": True}
    return Capabilities([pick])


def run(arguments):
    seen = []
    failed, payload = call(make(seen), "pick", arguments)
    return failed, payload, seen


def schema():
    return make([]).functions["pick"][2]


@pytest.mark.parametrize("arguments,code,field,value", [
    ({"scope": "gamma", "count": 1, "extra": '{"a": 1}'}, "json_string", "extra", {"a": 1}),
    ({"scope": "gamma", "count": 1, "names": '["x", "y"]'}, "json_string", "names", ["x", "y"]),
    ({"scope": "Alpha-Beta", "count": 1}, "enum_match", "scope", "alpha_beta"),
    ({"scope": " alpha beta ", "count": 1}, "enum_match", "scope", "alpha_beta"),
    ({"scope": "gamma", "count": 1, "names": "solo"}, "scalar_to_list", "names", ["solo"]),
    ({"scope": "gamma", "count": 1, "flags": 3}, "scalar_to_list", "flags", [3]),
    ({"scope": "gamma", "count": "12"}, "int_string", "count", 12),
    ({"scope": "gamma", "count": "-3"}, "int_string", "count", -3),
    ({"scope": "gamma", "count": 1, "note": None}, "null_dropped", "note", ""),
    ({"scope": "gamma", "count": 1, "on": None}, "null_dropped", "on", False),
])
def test_each_repair_runs_the_call_and_is_reported(arguments, code, field, value):
    failed, payload, seen = run(arguments)
    assert not failed and payload == {"ok": True, "arguments_repaired": [code]}
    assert seen[0][field] == value


@pytest.mark.parametrize("arguments,field", [
    ({"scope": "gamma", "count": 1, "extra": "{broken"}, "extra"),          # not JSON
    ({"scope": "gamma", "count": 1, "extra": "[1, 2]"}, "extra"),           # JSON of the wrong type
    ({"scope": "gamma", "count": 1, "names": '{"a": 1}'}, "names"),         # object where a list is wanted
    ({"scope": "gamma", "count": 1, "names": "[broken"}, "names"),          # broken list JSON is not an element
    ({"scope": "gamma2x", "count": 1}, "scope"),                            # no member matches
    ({"scope": "gamma", "count": "1.5"}, "count"),                          # float string
    ({"scope": "gamma", "count": "+4"}, "count"),                           # plus sign
    ({"scope": "gamma", "count": "1e3"}, "count"),
    ({"scope": "gamma", "count": True}, "count"),
    ({"scope": "gamma", "count": None}, "count"),                           # required null stays an error
    ({"scope": "gamma", "count": 1, "flags": ["a"]}, "flags"),              # wrong item type
])
def test_unsafe_mistakes_stay_errors_with_the_same_code(arguments, field):
    failed, payload, seen = run(arguments)
    assert failed and payload["code"] == "INVALID_ARGUMENTS" and payload["field"] == field and not seen


def test_ambiguous_enum_is_not_repaired():
    enum = {"type": "object", "required": ["scope"], "additionalProperties": False,
            "properties": {"scope": {"type": "string", "enum": ["a_b", "a-b"]}}}
    assert repair(enum, {"scope": "A B"}) == ({"scope": "A B"}, [])
    assert repair(enum, {"scope": "a-b"}) == ({"scope": "a-b"}, [])


def test_required_keys_are_never_invented_and_unknown_keys_keep_their_handling():
    failed, payload, _ = run({"count": 1})
    assert failed and payload["field"] == "scope" and "requires" in payload["message"]
    failed, payload, _ = run({"scope": "gamma", "count": 1, "bogus": None})
    assert failed and payload["field"] == "bogus"


def test_bounds_of_a_schema_are_honoured():
    bounded = {"type": "object", "required": [], "additionalProperties": False,
               "properties": {"n": {"type": "integer", "minimum": 1, "maximum": 5}}}
    assert repair(bounded, {"n": "3"}) == ({"n": 3}, ["int_string"])
    assert repair(bounded, {"n": "9"}) == ({"n": "9"}, [])
    assert repair(bounded, {"n": "0"}) == ({"n": "0"}, [])


def test_valid_arguments_pass_through_unchanged_and_unrepaired():
    arguments = {"scope": "gamma", "count": 2, "names": ["a"]}
    fixed, codes = repair(schema(), arguments)
    assert fixed is arguments and codes == []
    assert call(make([]), "pick", arguments) == (False, {"ok": True})


def test_a_string_for_the_whole_arguments_is_still_rejected():
    failed, payload, _ = run(json.dumps({"scope": "gamma", "count": 1}))
    assert failed and payload["field"] == "arguments"


def test_propose_parameters_only_gain_json_string_to_object(home):  # noqa: F811
    caps = Capabilities(create_tools(home, Actions(home), "repair"))
    sch = caps.functions["propose"][2]
    body = {"host": "h", "Mixed-Case": ["x"], "n": "7", "gone": None}
    fixed, codes = repair(sch, {"action": "register_host", "parameters": json.dumps(body)})
    assert codes == ["json_string"] and fixed["parameters"] == body       # content untouched
    fixed, codes = repair(sch, {"action": "Register-Host", "parameters": body})
    assert codes == [] and fixed["parameters"] is body                      # action is a free string
    assert repair(sch, {"action": "x", "parameters": "[1]"})[1] == []
    assert repair(sch, {"action": "x", "parameters": "nonsense"})[1] == []


def test_home_capability_call_with_repairable_arguments_reports_it(home):  # noqa: F811
    caps = Capabilities(create_tools(home, Actions(home), "repair"))
    failed, payload = call(caps, "inspect_status", {"scope": "Overview", "limit": "3"})
    assert not failed and payload["arguments_repaired"] == ["enum_match", "int_string"]


def test_repeated_repaired_and_plain_calls_are_the_same_call(home):  # noqa: F811
    from amazonia.task_runtime import task_state
    caps = Capabilities(create_tools(home, Actions(home), "repair"))
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    assert not call(caps, "inspect_status", {"scope": "OVERVIEW"})[0]
    assert not call(caps, "inspect_status", {"scope": "overview"})[0]


def test_error_names_field_expected_and_one_valid_example():
    failed, payload, _ = run({"scope": "nope", "count": 1})
    assert failed and payload["field"] == "scope"
    assert 'Example: {"scope": "alpha_beta"}' in payload["message"] and len(payload["message"]) <= 400
    assert payload["allowed"] == ["alpha_beta", "gamma", "Gamma2"]
    failed, payload, _ = run({"scope": "gamma", "count": "many"})
    assert "must be an integer" in payload["message"] and 'Example: {"count": 1}' in payload["message"]
    failed, payload, _ = run({"scope": "gamma", "count": 1, "names": [1]})
    assert 'Example: {"names": ["text"]}' in payload["message"]
    failed, payload, _ = run({"scope": "gamma"})
    assert payload["message"].startswith("pick requires the parameter count (an integer).")
    assert 'Example: {"count": 1}' in payload["message"] and payload["code"] == "INVALID_ARGUMENTS"


def test_specs_digest_is_unchanged(home):  # noqa: F811
    assert digest(Capabilities(create_tools(home, Actions(home), "binding")).specs) == HOME_SPECS_SHA256
