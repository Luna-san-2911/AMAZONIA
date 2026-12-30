"""Security declarations live in each action's folder; a folder that omits one gets the strictest policy.

The literal values below are the reviewed policy of the released actions. A change to a security
declaration must show up in this file's diff, so it cannot pass as a side effect of moving code.
"""
from __future__ import annotations

import ast
import dataclasses
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from amazonia import action_registry, class_grants, grant_conditions, user_turn
from amazonia.action_defs.definition import Always, ANY_TURN, ActionDefinitionError
from amazonia.action_names import ACTION_NAMES
from amazonia.action_registry import Registry, registry
from amazonia.home import Home

from r41.test_r41_action_registry import RELEASED_NAMES, make_package

SRC = Path(__file__).resolve().parents[2] / "src"

RELEASED_CONDITIONS = {
    "search_literature": "public_egress", "search_repositories": "public_egress",
    "code_task": "code_task_route_and_sandbox", "investigate_code": "free_model_route",
    "test_worktree": "offline_test_sandbox", "visual_review": "loopback_model_route",
    "browser_check": "always", "inspect_local": "always", "preview_worktree": "always",
    "set_visualization": "always", "register_project": "always", "register_remote_project": "always",
    "sync_memory": "always", "pause_campaign": "always", "pause_project": "always",
}
RELEASED_GATES = {
    "register_project": "asks_to_register", "register_remote_project": "asks_to_register",
    "register_input": "asks_to_register", "prepare_learning_update": "asks_to_learn",
    "learn_instinct": "asks_to_learn", "remember": "asks_to_keep",
}
RELEASED_CAP_EXEMPT = {"inspect_local"}
RELEASED_PLAN_EVIDENCE = {"register_project", "code_task", "investigate_code"}


@pytest.fixture
def home(tmp_path):
    value = Home(tmp_path / "home", tmp_path / "vault", remote_factory=lambda host: None)
    yield value
    value.ssh_sessions.close()


def _condition_name(rule) -> str:
    return "always" if isinstance(rule, Always) else rule.__name__


def test_released_policy_is_unchanged():
    reg = registry()
    conditions = {name: _condition_name(a.grant_condition) for name, a in reg.actions.items()
                  if a.grant_condition is not None and name in RELEASED_NAMES}
    assert conditions == RELEASED_CONDITIONS
    gates = {name: gate.__name__ for name, gate in reg.request_gates.items() if name in RELEASED_NAMES}
    assert gates == RELEASED_GATES
    released = set(RELEASED_NAMES)
    assert user_turn.GATED_ACTIONS == reg.request_gates and user_turn.CAP_EXEMPT == set(reg.cap_exempt)
    assert set(reg.cap_exempt) & released == RELEASED_CAP_EXEMPT
    assert reg.plan_evidence & released == RELEASED_PLAN_EVIDENCE
    # Every other released action may be proposed on any turn: its request rule is ANY_TURN.
    assert all(reg.actions[name].requested_by is ANY_TURN for name in released - set(RELEASED_GATES))


# --- an action that declares nothing gets the strictest policy ------------------------------

def _probe(fields: str = "") -> str:
    """A local write that declares only its contract and handlers, plus `fields` when given."""
    return ('"""annotate_dossier: a local write that declares only what the test names."""\n'
            "from ...action_defs.definition import ActionDef, Params, Always, ANY_TURN\n\n\n"
            "def preflight(home, store, p):\n"
            '    if "note" not in p:\n'
            '        raise KeyError("note")\n\n\n'
            "def dispatch(home, store, action, p):\n"
            '    return {"annotated": p["note"]}\n\n\n'
            'ACTION = ActionDef(name="annotate_dossier", effect_class="local-write",\n'
            '                   contract={"dossier": "approved dossier ID", "note": "text"},\n'
            "                   preflight=preflight, dispatch=dispatch,\n"
            f'                   params=Params(required=("dossier", "note")){fields})\n')


def _copy_with_probe(tmp_path: Path, source: str) -> Path:
    package = tmp_path / "src"
    shutil.copytree(SRC / "amazonia", package / "amazonia", ignore=shutil.ignore_patterns("__pycache__"))
    folder = package / "amazonia" / "action_defs" / "annotate_dossier"
    folder.mkdir()
    (folder / "__init__.py").write_text(source, encoding="utf-8")
    return package


PROBE_CHECKS = textwrap.dedent('''\
    import json, sys
    from pathlib import Path
    from amazonia import class_grants, grant_conditions, user_turn
    from amazonia.action_registry import registry
    from amazonia.storage import Store
    store = Store(Path(sys.argv[1]))
    class_grants.grant(store, ["local-write"], all_sessions=True)
    params = {"dossier": "d", "note": "n"}
    print(json.dumps({
        "holds": grant_conditions.holds(None, store, "annotate_dossier", params),
        "find": class_grants.find(store, "annotate_dossier", "s1", params, None) is not None,
        "gated": "annotate_dossier" in user_turn.GATED_ACTIONS,
        "requested": user_turn.requested("annotate_dossier", "please annotate the dossier"),
        "cap_exempt": "annotate_dossier" in user_turn.CAP_EXEMPT,
        "plan_evidence": "annotate_dossier" in registry().plan_evidence,
    }))
    ''')


def _run_probe(package: Path, store_root: Path) -> dict:
    run = subprocess.run([sys.executable, "-c", PROBE_CHECKS, str(store_root)], capture_output=True,
                         text=True, env={"PYTHONPATH": str(package), "PATH": ""})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_an_action_that_declares_nothing_gets_the_strictest_policy(tmp_path):
    seen = _run_probe(_copy_with_probe(tmp_path, _probe()), tmp_path / "store")
    assert seen == {"holds": False, "find": False, "gated": True, "requested": False,
                    "cap_exempt": False, "plan_evidence": False}


def test_the_same_action_with_its_declarations_runs_under_a_grant(tmp_path):
    fields = ', grant_condition=Always("probe"), requested_by=ANY_TURN'
    seen = _run_probe(_copy_with_probe(tmp_path, _probe(fields)), tmp_path / "store")
    assert seen == {"holds": True, "find": True, "gated": False, "requested": True,
                    "cap_exempt": False, "plan_evidence": False}


# --- replay: the mistake fixed in ebca043 ---------------------------------------------------

# The condition table and lookup of fb63f7d, with the checks reduced to a refusal.
OPEN_DEFAULT = """
CONDITIONS = {name: (lambda home, store, p: False) for name in ("code_task", "investigate_code", "test_worktree")}

def holds(home, store, action, parameters):
    check = CONDITIONS.get(action)
    return True if check is None else bool(check(home, store, parameters))
"""


def test_the_open_default_replay_would_auto_run_an_undeclared_image_action(home, monkeypatch):
    """In fb63f7d the read class became grantable while visual_review had no condition, and
    `True if check is None` let a grant send an image to a remote model. A missing condition
    must now ask the owner."""
    reg = registry()
    undeclared = dataclasses.replace(reg.actions["visual_review"], grant_condition=None)
    patched = Registry({**reg.actions, "visual_review": undeclared})
    monkeypatch.setattr(action_registry, "registry", lambda: patched)
    params = {"model": "openai:gpt-4o"}
    class_grants.grant(home.store, ["read"], all_sessions=True)
    assert class_grants.find(home.store, "visual_review", "s1", params, home) is None
    open_default = {}
    exec(OPEN_DEFAULT, open_default)
    monkeypatch.setattr(grant_conditions, "holds", open_default["holds"])
    assert class_grants.find(home.store, "visual_review", "s1", params, home)  # what the open default allowed


# --- malformed declarations fail at load, naming the folder and the fix -------------------

def _folder(name: str, cls: str = "read", **fields) -> str:
    args = "".join(f", {key}={value}" for key, value in fields.items())
    return ("from amazonia.action_defs.definition import Always, ANY_TURN\n"
            f'ACTION = ActionDef(name="{name}", effect_class="{cls}", contract={{"a": "b"}}, '
            f'dispatch=lambda home, store, action, p: None, params=Params(required=("a",)){args})\n')


POLICY_BAD = {
    "grant_not_callable": (_folder("grant_not_callable", grant_condition='"yes"'),
                           "grant_condition is not a function"),
    "grant_always_empty": (_folder("grant_always_empty", grant_condition='Always("")'),
                           "grant_condition is Always with an empty reason"),
    "grant_on_floor": (_folder("grant_on_floor", cls="cluster", grant_condition='Always("x")'),
                       "floor class"),
    "grant_with_never_auto": (_folder("grant_with_never_auto", never_auto='"why"', grant_condition='Always("x")'),
                              "together with never_auto"),
    "cap_exempt_not_text": (_folder("cap_exempt_not_text", cap_exempt="True"),
                            "cap_exempt is not a non-empty reason"),
    "cap_exempt_on_write": (_folder("cap_exempt_on_write", cls="local-write", cap_exempt='"x"'),
                            "not read"),
    "requested_not_callable": (_folder("requested_not_callable", requested_by='"yes"'),
                               "requested_by is not a function"),
    "requested_always_empty": (_folder("requested_always_empty", requested_by='Always(" ")'),
                               "requested_by is Always with an empty reason"),
    "plan_not_bool": (_folder("plan_not_bool", plan_evidence='"yes"'), "plan_evidence is not a bool"),
    "plan_without_project": (_folder("plan_without_project", plan_evidence="True"),
                             "does not declare project"),
}


@pytest.mark.parametrize("folder", sorted(POLICY_BAD))
def test_a_malformed_policy_declaration_fails_naming_the_folder_and_the_fix(tmp_path, monkeypatch, folder):
    source, problem = POLICY_BAD[folder]
    package = make_package(tmp_path, monkeypatch, {"fine": _folder("fine"), folder: source})
    with pytest.raises(ActionDefinitionError) as caught:
        action_registry.build(package)
    message = str(caught.value)
    assert f"action_defs/{folder}/__init__.py" in message and "Fix:" in message and problem in message


# --- no consumer keeps a hand-written list of action names ----------------------------------

CONSUMERS = ("user_turn.py", "grant_conditions.py", "project_plan.py", "hub.py", "investigation_plan.py")


def _docstring_nodes(tree) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _engineering_comparison(tree, path: str) -> set[int]:
    """The one allowed name: engineering criteria apply only to coding proposals."""
    if path != "project_plan.py":
        return set()
    allowed = set()
    for node in ast.walk(tree):
        if (isinstance(node, ast.Compare) and isinstance(node.left, ast.Subscript)
                and isinstance(node.left.value, ast.Name) and node.left.value.id == "linked"):
            allowed |= {id(c) for c in node.comparators}
    return allowed


def test_no_consumer_lists_action_names():
    names = set(ACTION_NAMES)
    offences = []
    for path in CONSUMERS:
        source = (SRC / "amazonia" / path).read_text(encoding="utf-8")
        tree = ast.parse(source)
        skip = _docstring_nodes(tree) | _engineering_comparison(tree, path)
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names \
                    and id(node) not in skip:
                offences.append(f"{path}:{node.lineno}: {node.value!r}")
    assert not offences, "declare it in the action's folder instead: " + "; ".join(offences)
