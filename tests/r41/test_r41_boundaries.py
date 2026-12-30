"""Replays for the Home status, import and definition boundaries."""
import importlib.util
import json
import subprocess
import sys

import pytest

from amazonia import continuation_view
from amazonia.actions import Actions
from amazonia.auto_continue import route_status
from amazonia.autonomy import LIMITS, ContinuationLimits, set_default
from amazonia.core_tools import create_tools
from amazonia.home import Home
from amazonia.home_migration import Definition
from amazonia.task_ledger import USAGE
from specs_digest import HOME_SPECS_SHA256

from r41.test_r41_repo_checks import ROOT, load, updater


@pytest.fixture
def freeze(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return load("freeze_definition")


def test_status_reads_ledger_and_route_without_mutating_home(tmp_path, request):
    home = Home(tmp_path / "home", tmp_path / "vault", remote_factory=lambda host: None)
    request.addfinalizer(home.ssh_sessions.close)
    session = "status"
    local = route_status(home.store, "ollama-local:fixture")
    paid = route_status(home.store, "ollama-cloud:fixture")
    home.store.put(LIMITS, session, {"slices": "invalid"})
    home.store.put(USAGE, session, {"slices": True})
    assert continuation_view.status(home.store, session, local)["continuation"] is None
    set_default(home.store, ContinuationLimits(4, 1.5), session=session)
    assert continuation_view.status(home.store, session, local)["continuation"]["slices_used"] == 0
    home.store.put(USAGE, session, {"slices": 2})
    home.store.put("interactive_sessions", session, {"egin_id": "checkpoint"})
    home.store.put("egin_sessions", "checkpoint", {"task": {"evidence": ["receipt-1"]}})
    inspect = create_tools(home, Actions(home), session, route_status=local)[0]
    shown = inspect("overview")
    assert shown["ledger"]["slices"] == 2
    assert shown["ledger"]["done"] == ["receipt-1"]
    assert shown["continuation"] == {"slices": 4, "hours": 1.5, "steps_per_slice": 30, "slices_used": 2,
                                     "allowed": True, "reason": "free local route"}
    refused = continuation_view.status(home.store, session, paid)["continuation"]
    assert refused["allowed"] is False and "--max-steps 120" in refused["reason"]
    assert not hasattr(home, "continuation_status")
    assert updater.compute() == HOME_SPECS_SHA256


def test_reexport_gate_replays_usage_deltas_patch_point(tmp_path):
    module = tmp_path / "egin_runtime.py"
    module.write_text('from .egin_step import _usage_deltas  # noqa: F401\n'
                      'from .egin_step import DispatchMarker  # noqa: E501\n'
                      'example = "from .egin_step import _usage_deltas  # noqa: F401"\n'
                      'import json  # noqa\n', encoding="utf-8")
    result = subprocess.run([sys.executable, ROOT / "scripts/check_shims.py", tmp_path],
                            capture_output=True, text=True)
    assert result.returncode == 1
    assert "egin_runtime.py:1:" in result.stderr and "egin_runtime.py:4:" in result.stderr
    assert "egin_runtime.py:2:" not in result.stderr and "egin_runtime.py:3:" not in result.stderr
    assert "module that defines it" in result.stderr and "module that uses it" in result.stderr


@pytest.mark.parametrize("prompt_only", [False, True])
def test_freeze_check_requires_old_specs_and_reproducing_row_after_fixture_update(
        freeze, tmp_path, monkeypatch, capsys, prompt_only):
    from amazonia import home_migration

    new = freeze.snapshot(ROOT)
    if prompt_only:
        old = {**new, "prompts": {**new["prompts"], "": home_migration.R37_HOME_PROMPT_SHA256}}
    else:
        # The schema change opened at 43de8eb and the packaged migration landed at 620783f.
        name, sha = home_migration.SPECS_FC5AB395
        old = {"sha": sha, "specs": json.loads((freeze.PREVIOUS / name).read_text(encoding="utf-8")),
               "prompts": {"": home_migration.R37_HOME_PROMPT_SHA256}}
    monkeypatch.setattr(home_migration, "DEFINITIONS", ())
    fixture = tmp_path / "home_specs_digest.json"
    fixture.write_text(json.dumps({updater.KEY: new["sha"]}), encoding="utf-8")
    previous = tmp_path / "previous"
    monkeypatch.setattr(freeze, "FIXTURE", fixture)
    monkeypatch.setattr(freeze, "PREVIOUS", previous)
    monkeypatch.setattr(freeze, "snapshot", lambda root: new)
    monkeypatch.setattr(freeze, "at_revision", lambda revision: old)
    monkeypatch.setattr(sys, "argv", ["freeze_definition.py", "--check", "--base", "base-revision"])
    assert freeze.main() == 1
    failure = capsys.readouterr().err
    assert "Missing frozen Home specs" in failure
    assert "python scripts/freeze_definition.py --base base-revision" in failure
    freeze.freeze(old, previous, "BASE")
    assert freeze.main() == 1
    assert "DEFINITIONS needs a row" in capsys.readouterr().err
    name = f"home_specs_{old['sha'][:8]}.json"
    statuses = frozenset({"done", "running"})
    wrong = Definition("BASE", new["prompts"][""] if prompt_only else "wrong", (name, old["sha"]), statuses)
    monkeypatch.setattr(home_migration, "DEFINITIONS", (wrong,))
    assert freeze.main() == 1
    assert "DEFINITIONS needs a row" in capsys.readouterr().err
    correct = Definition("BASE", tuple(old["prompts"].values()), (name, old["sha"]), statuses)
    monkeypatch.setattr(home_migration, "DEFINITIONS", (correct,))
    path = previous / name
    body = path.read_text(encoding="utf-8")
    path.write_text("[]", encoding="utf-8")
    assert freeze.main() == 1
    assert "differ from the base revision" in capsys.readouterr().err
    path.write_text(body, encoding="utf-8")
    assert freeze.main() == 0


def test_bare_raise_ratchet_names_typed_errors(monkeypatch):
    path = ROOT / "tests/r39/test_r39_bare_raises.py"
    spec = importlib.util.spec_from_file_location("bare_raise_ratchet", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    ratchet = module.test_no_new_bare_raise_and_the_allow_list_only_shrinks
    monkeypatch.setitem(ratchet.__globals__, "bare_raises", lambda: {"new_module": 1})
    with pytest.raises(AssertionError) as error:
        ratchet()
    for part in ("Blocked or PreconditionFailed", "ToolError", "ArgumentError",
                 "python tests/r39/test_r39_bare_raises.py"):
        assert part in str(error.value)
