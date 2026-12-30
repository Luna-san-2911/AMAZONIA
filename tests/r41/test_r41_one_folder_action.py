"""An action is one folder: a complete one runs the whole path, a minimal one stays strict.

The full folder declares every field the harness reads; the minimal one declares only what
the registry requires. Both run in a subprocess on a copy of the package, with a real Home.
"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
import textwrap
from pathlib import Path

from amazonia.action_names import ACTION_NAMES

from r41.test_r41_action_policy import _copy_with_probe

SRC = Path(__file__).resolve().parents[2] / "src"
NAMES = frozenset(ACTION_NAMES)
SESSION = "s1"

FULL = textwrap.dedent('''\
    """annotate_dossier: a local write that declares every field the harness reads."""
    from ...action_defs.definition import ActionDef, Memory, Params


    def note_is_text(home, store, p):
        return isinstance(p.get("note"), str) and bool(p["note"].strip())


    def annotate_request(folded):
        return "annotate" in folded


    def preflight(home, store, p):
        if "note" not in p:
            raise KeyError("note")


    def dispatch(home, store, action, p):
        return {"annotated": p["note"], "checked": bool(p.get("evidence")), "evidence": p.get("evidence", "")}


    def summary(p, record):
        return [f"Annotate dossier {p['dossier']}: {p['note']}"]


    def assess(p, result):
        from ...outcomes import record
        return record("annotate_dossier", [("note stored", True, result.get("annotated") == p.get("note"))])


    def recheck(store, rec, result):
        return {}


    def scope_of(store, p):
        return p["project"], "dossier:" + p["dossier"]


    def proof_of(p, result):
        if result.get("checked") and result.get("evidence"):
            return "verified", "note:" + result["evidence"]
        return "completed", ""


    ACTION = ActionDef(
        name="annotate_dossier", effect_class="local-write", grant_condition=note_is_text,
        requested_by=annotate_request, plan_evidence=True,
        contract={"project": "approved project ID", "dossier": "approved dossier ID", "note": "text",
                  "evidence": "optional reference of an independent check"},
        preflight=preflight, dispatch=dispatch, summary=summary,
        params=Params(required=("project", "dossier", "note"), optional=("evidence",)),
        assess=assess, recheck=recheck,
        memory=Memory(scope=scope_of, event=("project", "verified"), proof=proof_of),
    )
    ''')

MINIMAL = textwrap.dedent('''\
    """annotate_dossier: the smallest folder the registry accepts."""
    from ...action_defs.definition import ActionDef, Params, Untracked


    def dispatch(home, store, action, p):
        return {"annotated": p["note"]}


    ACTION = ActionDef(
        name="annotate_dossier", effect_class="local-write",
        contract={"project": "approved project ID", "dossier": "approved dossier ID", "note": "text"},
        dispatch=dispatch, params=Params(required=("project", "dossier", "note")),
        memory=Untracked("this probe keeps no project memory"),
    )
    ''')

RUN_FULL = textwrap.dedent('''\
    import json, sys
    from pathlib import Path
    from amazonia import class_grants, presentation, project_plan
    from amazonia.action_contracts import describe_action
    from amazonia.action_registry import render
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.home import Home
    from amazonia.user_turn import record_user_turn

    session = "s1"
    root = Path(sys.argv[1])
    home = Home(root / "home", root / "vault", remote_factory=lambda host: None)
    try:
        actions = Actions(home)
        store = home.store
        tools = {fn.__name__: fn for fn in create_tools(home, actions, session)}
        class_grants.grant(store, ["local-write"], all_sessions=True)
        record_user_turn(store, session, "please annotate dossier d1")
        ran = tools["propose"]("annotate_dossier", {"project": "coffee", "dossier": "d1", "note": "n",
                                                    "evidence": "ev-1"})
        described = presentation.describe(actions.get(ran["id"], session))
        event = store.get("project_memory", "coffee")["recent"][-1]
        plan = project_plan.save_plan(actions, "coffee",
                                      {"tasks": [{"id": "t1", "objective": "annotate", "proposal": ran["id"]}]},
                                      expected=0)
        linked = project_plan.linked_receipt(actions, "coffee", {"proposal": ran["id"]})
        record_user_turn(store, session, "please annotate dossier d2")
        again = tools["propose"]("annotate_dossier", {"project": "coffee", "dossier": "d1", "note": "n2"})
        later = store.get("project_memory", "coffee")["recent"][-1]
        rendered = render().splitlines()
        print(json.dumps({
            "ran": {"status": ran["status"], "grant": ran["approved_under"]["grant"],
                    "via": ran["approved_via"], "verification": ran["verification"]["status"],
                    "result": ran["result"]},
            "described": described,
            "event": {key: event[key] for key in ("kind", "outcome", "independently_verified", "evidence", "scope")},
            "plan": {"revision": plan["revision"], "linked": linked["id"] == ran["id"]},
            "again": {"status": again["status"], "verification": again["verification"]["status"],
                      "grant": again["approved_under"]["grant"]},
            "later": {key: later[key] for key in ("outcome", "independently_verified", "evidence")},
            "contract": describe_action("annotate_dossier")["parameters"],
            "listed": "annotate_dossier" in describe_action()["available_actions"],
            "local_row": [line for line in rendered if line.startswith("| local-write |")][0],
            "auto_row": [line for line in rendered if line.startswith("| `annotate_dossier` |")][0],
        }))
    finally:
        home.ssh_sessions.close()
    ''')

RUN_MINIMAL = textwrap.dedent('''\
    import json, sys
    from pathlib import Path
    from amazonia import class_grants, presentation, project_plan
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.home import Home
    from amazonia.storage import Blocked
    from amazonia.tool_errors import ToolError
    from amazonia.user_turn import record_user_turn

    session = "s1"
    root = Path(sys.argv[1])
    home = Home(root / "home", root / "vault", remote_factory=lambda host: None)
    try:
        actions = Actions(home)
        store = home.store
        store.put("projects", "coffee", {"id": "coffee"})
        tools = {fn.__name__: fn for fn in create_tools(home, actions, session)}
        class_grants.grant(store, ["local-write"], all_sessions=True)
        args = {"project": "coffee", "dossier": "d1", "note": "n"}
        record_user_turn(store, session, "please annotate dossier d1")
        try:
            tools["propose"]("annotate_dossier", args)
            refused = None
        except ToolError as exc:
            refused = exc.details["code"]
        record_user_turn(store, session, "yes")
        pending = tools["propose"]("annotate_dossier", args)
        record = actions.get(pending["id"], session)
        try:
            project_plan.save_plan(actions, "coffee",
                                   {"tasks": [{"id": "t1", "objective": "annotate", "proposal": pending["id"]}]},
                                   expected=0)
            plan_refusal = None
        except Blocked as exc:
            plan_refusal = str(exc)
        actions.execute(pending["id"], session, record["fingerprint"], approved_via="terminal")
        receipt = actions.receipt(pending["id"], session)
        print(json.dumps({
            "refused": refused,
            "pending": {"status": pending["status"], "message": pending["message"],
                        "approved_under_absent": "approved_under" not in record},
            "described": presentation.describe(record),
            "receipt": {"status": receipt["status"], "verification": receipt["verification"]["status"],
                        "via": receipt["approved_via"]},
            "plan_refusal": plan_refusal,
            "memory": store.get("project_memory", "coffee", {}).get("recent", []),
        }))
    finally:
        home.ssh_sessions.close()
    ''')


def _run(package: Path, script: str, store_root: Path) -> dict:
    run = subprocess.run([sys.executable, "-c", script, str(store_root)], capture_output=True, text=True,
                         env={"PYTHONPATH": str(package), "PATH": ""})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_one_folder_defines_a_complete_action(tmp_path):
    seen = _run(_copy_with_probe(tmp_path, FULL), RUN_FULL, tmp_path / "state")
    assert seen["ran"] == {"status": "completed", "grant": "class:local-write", "via": "grant",
                           "verification": "verified",
                           "result": {"annotated": "n", "checked": True, "evidence": "ev-1"}}
    assert "Annotate dossier d1: n" in seen["described"]
    assert seen["event"] == {"kind": "project", "outcome": "verified", "independently_verified": True,
                             "evidence": "note:ev-1", "scope": "dossier:d1"}
    assert seen["plan"] == {"revision": 1, "linked": True}
    assert seen["again"] == {"status": "completed", "verification": "verified", "grant": "class:local-write"}
    assert seen["later"] == {"outcome": "completed", "independently_verified": False, "evidence": ""}
    assert seen["contract"] == {"project": "approved project ID", "dossier": "approved dossier ID",
                                "note": "text", "evidence": "optional reference of an independent check"}
    assert seen["listed"] is True
    assert "| local-write |" in seen["local_row"] and "annotate_dossier" in seen["local_row"]
    assert "condition: note_is_text" in seen["auto_row"]
    assert "when the message passes annotate_request" in seen["auto_row"]


def test_the_minimal_folder_is_refused_until_yes_and_never_verified(tmp_path):
    seen = _run(_copy_with_probe(tmp_path, MINIMAL), RUN_MINIMAL, tmp_path / "state")
    assert seen["refused"] == "OPERATION_BLOCKED"
    assert seen["pending"]["status"] == "pending" and seen["pending"]["approved_under_absent"] is True
    assert seen["pending"]["message"].startswith("Proposed only.")
    assert 'note: "n"' in seen["described"] and 'dossier: "d1"' in seen["described"]
    assert seen["receipt"] == {"status": "completed", "verification": "unverified", "via": "terminal"}
    assert "Select a supported proposal" in seen["plan_refusal"]
    assert seen["memory"] == []


# --- no module keeps its own list of action names -------------------------------------------

# A module-level assignment whose literal names actions for a reason the registry cannot give.
ALLOWED = {
    "resume_rules.py:INVESTIGATIONS":
        "the closed resume protocol: only these two batch actions can be resumed by the investigation path",
}
OWN_FOLDERS = ("action_defs", "agent")


def _owners(tree: ast.Module) -> dict[int, str]:
    owner = {}
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and isinstance(statement.targets[0], ast.Name):
            for node in ast.walk(statement.value):
                owner[id(node)] = statement.targets[0].id
    return owner


def _named_elements(node) -> list[str]:
    if isinstance(node, ast.Dict):
        elements = [item for item in (*node.keys, *node.values) if item is not None]
    elif isinstance(node, (ast.Set, ast.Tuple, ast.List)):
        elements = node.elts
    else:
        return []
    return [item.value for item in elements
            if isinstance(item, ast.Constant) and isinstance(item.value, str) and item.value in NAMES]


def action_list_offences(package: Path) -> list[str]:
    """Each literal outside the action folders that names two or more actions, with file and line."""
    offences = []
    for path in sorted(package.rglob("*.py")):
        relative = path.relative_to(package)
        if relative.parts[0] in OWN_FOLDERS:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        owner = _owners(tree)
        for node in ast.walk(tree):
            names = _named_elements(node)
            if len(names) < 2:
                continue
            label = f"{path.name}:{owner.get(id(node), '')}"
            if label in ALLOWED:
                continue
            offences.append(f"{relative.as_posix()}:{node.lineno}: {', '.join(sorted(set(names)))} "
                            "is a list of action names; derive it from the registry (amazonia.action_registry)")
    return offences


def test_no_module_keeps_an_action_list():
    offences = action_list_offences(SRC / "amazonia")
    assert not offences, "\n".join(offences)


# The two hand-kept literals that the registry replaced, written out as data so the proof needs no git history.
OLD_CONDITIONS = textwrap.dedent('''\
    CONDITIONS = {
        "search_literature": public_egress,
        "search_repositories": public_egress,
        "code_task": code_task_route_and_sandbox,
        "investigate_code": free_model_route,
        "test_worktree": offline_test_sandbox,
        "visual_review": loopback_model_route,
    }
    ''')
OLD_PLAN_ACTIONS = '_PLAN_ACTIONS = {"register_project", "code_task", "investigate_code"}\n'


def test_the_old_hand_kept_lists_are_refused(tmp_path):
    package = tmp_path / "amazonia"
    package.mkdir()
    (package / "grant_conditions.py").write_text(OLD_CONDITIONS, encoding="utf-8")
    (package / "project_plan.py").write_text(OLD_PLAN_ACTIONS, encoding="utf-8")
    offences = action_list_offences(package)
    assert len(offences) == 2
    assert any(line.startswith("grant_conditions.py:1:") for line in offences)
    assert any(line.startswith("project_plan.py:1:") and "register_project" in line for line in offences)
    assert all("derive it from the registry" in line for line in offences)
