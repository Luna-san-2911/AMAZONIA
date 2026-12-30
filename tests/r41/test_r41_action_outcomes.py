"""Each action folder owns how its outcome is verified; the harness keeps no action-specific copy.

The fixture was captured from the source before the move, so the byte comparison proves that
moving the rules into the folders changed no verification result.
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

from amazonia.action_defs.definition import ActionDef, ActionDefinitionError, Params
from amazonia.action_registry import _validate, registry
from amazonia.actions import Actions
from amazonia.home import Home
from amazonia.outcomes import assess, record
from amazonia.storage import digest
from r41.outcome_cases import FIXTURE, fixture_text, records

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.fixture
def home(tmp_path):
    value = Home(tmp_path / "home", tmp_path / "vault", remote_factory=lambda host: None)
    yield value
    value.ssh_sessions.close()


def test_every_outcome_matches_the_capture_before_the_move():
    assert fixture_text() == FIXTURE.read_text(encoding="utf-8")


def test_each_branch_has_verified_failed_or_unverified_and_malformed_cases():
    keys = set(records())
    for action in ("browser_check", "code_task", "test_worktree", "install_software", "accept_campaign",
                   "register_project", "register_remote_project", "publish_worktree",
                   "evaluate_learning_update"):
        assert {f"{action}/verified", f"{action}/malformed"} <= keys
    assert any(key.startswith("code_task/") and key.endswith(("bug_repair", "web", "file")) for key in keys)
    assert {"remember/default", "no_such_action/default"} <= keys


def test_capture_covers_every_result_shape_without_errors():
    for key, (proposal, result) in records().items():
        outcome = assess(proposal, result)
        assert outcome["status"] in {"verified", "failed", "unverified"}, key


# --- the rules live in the folders; the shared code names no action --------------------------

PROBE = textwrap.dedent('''\
    """annotate_probe: an action with no evidence rules, added by one folder."""
    from ...action_defs.definition import ActionDef, Params


    def dispatch(home, store, action, p):
        return {"annotated": p["note"]}


    ACTION = ActionDef(name="annotate_probe", effect_class="read", contract={"note": "text"},
                       dispatch=dispatch, params=Params(required=("note",)))
    ''')

PROBE_ASSESS = textwrap.dedent('''\
    import json, sys
    from pathlib import Path
    from amazonia.actions import Actions
    from amazonia.home import Home
    root = Path(sys.argv[1])
    home = Home(root / "home", root / "vault", remote_factory=lambda host: None)
    actions = Actions(home)
    proposal = actions.propose("annotate_probe", {"note": "hi"}, "s")
    actions.execute(proposal["id"], "s", proposal["fingerprint"])
    receipt = actions.receipt(proposal["id"], "s")
    home.ssh_sessions.close()
    print(json.dumps({"ran": receipt["result"], "receipt": receipt["status"],
                      "status": receipt["verification"]["status"]}))
    ''')


def test_an_action_without_evidence_rules_is_never_verified(tmp_path):
    package = tmp_path / "src"
    shutil.copytree(SRC / "amazonia", package / "amazonia", ignore=shutil.ignore_patterns("__pycache__"))
    folder = package / "amazonia" / "action_defs" / "annotate_probe"
    folder.mkdir()
    (folder / "__init__.py").write_text(PROBE, encoding="utf-8")
    run = subprocess.run([sys.executable, "-c", PROBE_ASSESS, str(tmp_path / "state")], capture_output=True, text=True,
                         env={"PYTHONPATH": str(package), "PATH": ""})
    assert run.returncode == 0, run.stderr
    assert json.loads(run.stdout) == {"ran": {"annotated": "hi"}, "receipt": "completed", "status": "unverified"}


def _probe(assess_rule=None, recheck_rule=None) -> ActionDef:
    return ActionDef(name="x", effect_class="read", contract={"a": "b"}, dispatch=lambda *args: {},
                     params=Params(required=("a",)), assess=assess_rule, recheck=recheck_rule)


def _use_registry(monkeypatch, action: ActionDef) -> None:
    monkeypatch.setattr("amazonia.action_registry.registry",
                        lambda: SimpleNamespace(actions={action.name: action}))


def test_a_folder_cannot_claim_verified_without_passing_checks(monkeypatch):
    forged = _probe(assess_rule=lambda params, result: {**record("x", []), "status": "verified"})
    _use_registry(monkeypatch, forged)
    outcome = assess({"id": "p", "fingerprint": "f" * 64, "action": "x", "parameters": {"a": 1}}, {})
    assert outcome["status"] == "unverified"


VERIFIED = record("x", [("ok", True, True)])
WITHDRAWN = record("x", [("stale", True, False)])


@pytest.mark.parametrize("updates, criterion", [
    ({"verification": VERIFIED}, "current evidence"),
    ({"verification": "verified"}, "current evidence"),
    ({"verification": None}, "current evidence"),
    ({"result": {}, "status": "completed"}, "current evidence"),
    ({"verification": WITHDRAWN}, "stale"),
])
def test_a_recheck_can_only_withdraw_the_verification_of_a_receipt(home, monkeypatch, updates, criterion):
    """Read through Actions.receipt, on a stored receipt that starts verified."""
    body = {"action": "x", "parameters": {"a": 1}, "session": "s"}
    home.store.put("proposals", "p-x", {**body, "id": "p-x", "fingerprint": digest(body), "status": "completed",
                                        "result": {"kept": 1}, "verification": VERIFIED})
    rules = {"now": _probe(recheck_rule=lambda store, rec, result: updates), "none": _probe()}
    monkeypatch.setattr("amazonia.actions.registry", lambda: SimpleNamespace(actions={"x": rules["none"]}))
    assert Actions(home).receipt("p-x", "s")["verification"]["status"] == "verified"
    monkeypatch.setattr("amazonia.actions.registry", lambda: SimpleNamespace(actions={"x": rules["now"]}))
    receipt = Actions(home).receipt("p-x", "s")
    assert receipt["verification"]["status"] == "unverified"
    assert receipt["verification"]["checks"][0]["criterion"] == criterion
    assert receipt["result"] == {"kept": 1} and receipt["status"] == "completed"


def test_a_passed_test_whose_worktree_is_gone_reads_as_stale(home):
    body = {"action": "test_worktree", "parameters": {"key": "w-gone", "argv": ["pytest"]}, "session": "s"}
    home.store.put("proposals", "p-w", {**body, "id": "p-w", "fingerprint": digest(body), "status": "completed",
                                        "result": {"passed": True}, "verification": VERIFIED})
    receipt = Actions(home).receipt("p-w", "s")
    assert receipt["verification"]["status"] == "unverified"
    assert receipt["result"] == {"passed": True, "verification_status": "stale_or_unresolved"}


def test_malformed_callables_are_refused_naming_the_folder():
    for field in ("assess", "recheck"):
        with pytest.raises(ActionDefinitionError) as caught:
            _validate("x", _probe(**{f"{field}_rule": "not a function"}))
        assert f"{field} is not callable" in str(caught.value)
        assert "action_defs/x/__init__.py" in str(caught.value)


def test_outcomes_and_actions_name_no_action():
    names = set(registry().names)
    for module in ("outcomes.py", "actions.py"):
        tree = ast.parse((SRC / "amazonia" / module).read_text(encoding="utf-8"))
        literals = {node.value for node in ast.walk(tree)
                    if isinstance(node, ast.Constant) and isinstance(node.value, str)}
        assert not literals & names, module
