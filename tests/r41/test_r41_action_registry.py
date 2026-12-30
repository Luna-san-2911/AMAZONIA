"""One folder per action: the registry derives every per-action fact from it.

Each failure test replays a real past mistake: adding an action meant editing names,
effects, contracts, preflight and dispatch by hand, and a missed list was found only later.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from amazonia import action_contracts, action_dispatch, action_effects, action_preflight
from amazonia.action_defs.definition import CLASSES, FLOOR, ActionDefinitionError, folder_names
from amazonia.action_names import ACTION_NAMES
from amazonia.action_registry import build, main, registry, render
from amazonia.storage import digest

SRC = Path(__file__).resolve().parents[2] / "src"

# The released action set: adding an action changes the Home specs, so this tuple changes
# in the same commit as the frozen specs.
RELEASED_NAMES = (
    "accept_campaign", "answer_project", "authorize_entire_capture", "authorize_entire_review",
    "authorize_project", "browser_check", "code_task", "control_learning_update",
    "evaluate_learning_update", "import_engine_evidence", "import_entire_evidence", "inspect_local",
    "install_software", "investigate_code", "investigate_dossier", "learn_instinct",
    "literature_search_plan", "pause_campaign", "pause_project", "prepare_learning_update",
    "preview_worktree", "publish_worktree", "record_method", "register_host", "register_input",
    "register_project", "register_remote_project", "remember", "research_dossier", "resume_campaign",
    "resume_project", "save_evolution_policy", "schedule_evolution", "search_literature",
    "search_repositories", "set_evolution_enabled", "set_visualization", "start_evolution",
    "submit_campaign", "submit_scientific_qc", "sync_memory", "test_worktree", "visual_review",
)
# The effect table those names were released with, and the grant-table digest of it.
RELEASED_CLASSES = {
    "browser_check": "read", "inspect_local": "read", "preview_worktree": "read", "visual_review": "read",
    "code_task": "local-write", "investigate_code": "local-write", "remember": "local-write",
    "set_visualization": "local-write", "test_worktree": "local-write",
    "investigate_dossier": "egress-query", "literature_search_plan": "egress-query",
    "research_dossier": "egress-query", "search_literature": "egress-query",
    "search_repositories": "egress-query",
    "import_engine_evidence": "project-setup", "import_entire_evidence": "project-setup",
    "register_host": "project-setup", "register_input": "project-setup",
    "register_project": "project-setup", "register_remote_project": "project-setup",
    "sync_memory": "remote-maintenance", "pause_campaign": "pause", "pause_project": "pause",
    "accept_campaign": "cluster", "answer_project": "cluster", "authorize_project": "cluster",
    "resume_campaign": "cluster", "resume_project": "cluster", "submit_campaign": "cluster",
    "submit_scientific_qc": "cluster",
    "evaluate_learning_update": "cost", "save_evolution_policy": "cost", "schedule_evolution": "cost",
    "set_evolution_enabled": "cost", "start_evolution": "cost",
    "control_learning_update": "self-change", "learn_instinct": "self-change",
    "prepare_learning_update": "self-change", "record_method": "self-change",
    "authorize_entire_capture": "publish-credentials", "authorize_entire_review": "publish-credentials",
    "publish_worktree": "publish-credentials", "install_software": "local-exec",
}
RELEASED_NEVER_AUTO = {"remember", "register_host", "register_input", "import_engine_evidence",
                       "import_entire_evidence", "research_dossier", "literature_search_plan",
                       "investigate_dossier"}
RELEASED_TABLE_DIGEST = "206b44c78c4616d27be65e889b64c01b631a04828d69956e582b2458d21e2b54"


# --- the registry reproduces what the hand-kept lists said -------------------------------

def test_names_are_the_folder_names_and_the_released_tuple():
    assert ACTION_NAMES == folder_names() == tuple(registry().names)
    assert set(RELEASED_NAMES) <= set(ACTION_NAMES)
    assert list(ACTION_NAMES) == sorted(ACTION_NAMES)


def test_the_home_specs_enum_lists_the_folder_names(tmp_path):
    """action_schema.action is the enum the Home specs publish; it must be the folder names, in order."""
    from amazonia.actions import Actions
    from amazonia.core_tools import create_tools
    from amazonia.egin_bridge import Capabilities
    from amazonia.home import Home

    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=lambda host: None)
    try:
        specs = Capabilities(create_tools(home, Actions(home), "specs")).specs
    finally:
        home.ssh_sessions.close()
    schema = next(spec for spec in specs if spec["name"] == "action_schema")["inputSchema"]
    enum = schema["properties"]["action"]["enum"]
    assert enum == ["", *ACTION_NAMES]


def test_the_registry_reproduces_the_released_effect_table():
    reg = registry()
    assert {name: reg.effect_class[name] for name in RELEASED_CLASSES} == RELEASED_CLASSES
    assert set(RELEASED_CLASSES) == set(RELEASED_NAMES)
    assert RELEASED_NEVER_AUTO <= set(reg.never_auto)


def test_the_grant_table_digest_is_computed_as_before():
    """Existing grants stay valid: same inputs, same digest."""
    released = digest([sorted(RELEASED_CLASSES.items()), sorted(FLOOR), sorted(RELEASED_NEVER_AUTO)])
    assert released == RELEASED_TABLE_DIGEST
    live = digest([sorted(action_effects.EFFECT_CLASS.items()), sorted(FLOOR), sorted(action_effects.NEVER_AUTO)])
    assert action_effects.table_digest() == live
    if action_effects.EFFECT_CLASS == RELEASED_CLASSES and set(action_effects.NEVER_AUTO) == RELEASED_NEVER_AUTO:
        assert action_effects.table_digest() == RELEASED_TABLE_DIGEST


def test_the_old_module_names_are_views_of_the_registry():
    reg = registry()
    assert action_effects.EFFECT_CLASS == reg.effect_class and action_effects.NEVER_AUTO == reg.never_auto
    assert set(action_preflight._CHECKS) == set(reg.preflight)
    assert set(action_dispatch._HANDLERS) == set(reg.names) == set(action_dispatch.ACTIONS)
    assert set(CLASSES) >= set(action_effects.EFFECT_CLASS.values())


def test_every_contract_is_served_by_describe_action():
    assert action_contracts.describe_action()["available_actions"] == sorted(ACTION_NAMES)
    for name in ACTION_NAMES:
        served = action_contracts.describe_action(name)
        assert served == {"action": name, "parameters": registry().contract(name)}
        assert served["parameters"]


def test_unknown_action_still_gets_the_curated_error():
    with pytest.raises(Exception) as caught:
        action_contracts.describe_action("no_such_action")
    assert caught.value.details["field"] == "action"


def test_action_names_does_not_import_the_folders():
    script = ("import sys; import amazonia.action_names; "
              "print([m for m in sys.modules if m.startswith('amazonia.action_defs.') "
              "and m != 'amazonia.action_defs.definition' or m == 'amazonia.action_registry'])")
    out = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, check=True,
                         env={"PYTHONPATH": str(SRC), "PATH": ""})
    assert out.stdout.strip() == "[]"


def test_docs_are_current_and_the_check_names_the_fix(tmp_path, capsys):
    assert main(["--check"]) == 0
    stale = tmp_path / "ACTIONS.md"
    stale.write_text(render().replace("sync_memory", "sync_memory_old"), encoding="utf-8")
    assert main(["--check", "--docs", str(stale)]) == 1
    assert "run python -m amazonia.action_registry --write-docs" in capsys.readouterr().out
    assert main(["--write-docs", "--docs", str(stale)]) == 0 and main(["--check", "--docs", str(stale)]) == 0


# --- replay: adding an action is one folder ----------------------------------------------

PROBE = textwrap.dedent('''\
    """annotate_dossier: a probe action added by one folder and nothing else."""
    from ...action_defs.definition import ActionDef, Params

    CONTRACT = {"dossier": "approved dossier ID", "note": "text"}


    def preflight(home, store, p):
        if "note" not in p:
            raise KeyError("note")


    def dispatch(home, store, action, p):
        return {"annotated": p["note"]}


    ACTION = ActionDef(name="annotate_dossier", effect_class="local-write", never_auto="probe reason",
                       contract=CONTRACT, preflight=preflight, dispatch=dispatch,
                       params=Params(required=("dossier", "note")))
    ''')

REPLAY = textwrap.dedent('''\
    import json
    from amazonia import action_contracts, action_dispatch, action_effects, action_preflight
    from amazonia.action_names import ACTION_NAMES
    from amazonia.action_registry import registry
    name = "annotate_dossier"
    print(json.dumps({
        "name": name in ACTION_NAMES, "sorted": list(ACTION_NAMES) == sorted(ACTION_NAMES),
        "registry": name in registry().names,
        "class": action_effects.EFFECT_CLASS.get(name), "never": name in action_effects.NEVER_AUTO,
        "contract": action_contracts.describe_action(name)["parameters"],
        "preflight": name in action_preflight._CHECKS, "dispatch": name in action_dispatch._HANDLERS,
        "ran": action_dispatch.dispatch_action(None, None, name, {"note": "hi"}),
    }))
    ''')


def test_a_new_folder_appears_in_every_view_with_no_other_edit(tmp_path):
    package = tmp_path / "src"
    shutil.copytree(SRC / "amazonia", package / "amazonia", ignore=shutil.ignore_patterns("__pycache__"))
    folder = package / "amazonia" / "action_defs" / "annotate_dossier"
    folder.mkdir()
    (folder / "__init__.py").write_text(PROBE, encoding="utf-8")
    run = subprocess.run([sys.executable, "-c", REPLAY], capture_output=True, text=True,
                         env={"PYTHONPATH": str(package), "PATH": ""})
    assert run.returncode == 0, run.stderr
    seen = json.loads(run.stdout)
    assert seen == {"name": True, "sorted": True, "registry": True, "class": "local-write", "never": True,
                    "contract": {"dossier": "approved dossier ID", "note": "text"},
                    "preflight": True, "dispatch": True, "ran": {"annotated": "hi"}}
    # The one generated file that must follow is docs/ACTIONS.md, and its check says how.
    docs = tmp_path / "ACTIONS.md"
    docs.write_text((SRC.parent / "docs" / "ACTIONS.md").read_text(encoding="utf-8"), encoding="utf-8")
    check = subprocess.run([sys.executable, "-m", "amazonia.action_registry", "--check", "--docs", str(docs)],
                           capture_output=True, text=True, env={"PYTHONPATH": str(package), "PATH": ""})
    assert check.returncode == 1
    assert "run python -m amazonia.action_registry --write-docs" in check.stdout


# --- malformed folders fail at load, naming the folder and the fix ---------------------------

HEADER = "from amazonia.action_defs.definition import ActionDef, Params\n"


def make_package(tmp_path, monkeypatch, files):
    name = f"defs_{abs(hash(str(tmp_path)))}"
    root = tmp_path / name
    root.mkdir()
    (root / "__init__.py").write_text("")
    for folder, source in files.items():
        (root / folder).mkdir()
        (root / folder / "__init__.py").write_text(HEADER + source, encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    return name


GOOD = ('ACTION = ActionDef(name="{n}", effect_class="read", contract={{"a": "b"}}, '
        'dispatch=lambda home, store, action, p: None, params=Params(required=("a",)))\n')
BAD = {
    "name_mismatch": ('ACTION = ActionDef(name="other_name", effect_class="read", contract={"a": "b"}, '
                      'dispatch=lambda home, store, action, p: None)\n', "other_name"),
    "missing_dispatch": ('ACTION = ActionDef(name="missing_dispatch", effect_class="read", contract={"a": "b"})\n',
                         "no dispatch handler"),
    "floor_never_auto": ('ACTION = ActionDef(name="floor_never_auto", effect_class="cluster", never_auto="why", '
                         'contract={"a": "b"}, dispatch=lambda home, store, action, p: None)\n', "floor class"),
    "unknown_class": ('ACTION = ActionDef(name="unknown_class", effect_class="sideways", contract={"a": "b"}, '
                      'dispatch=lambda home, store, action, p: None)\n', "unknown effect class"),
    "no_contract": ('ACTION = ActionDef(name="no_contract", effect_class="read", '
                    'dispatch=lambda home, store, action, p: None)\n', "no contract"),
    "no_action": ("VALUE = 1\n", "does not define ACTION"),
    "broken_import": ("import definitely_not_a_module\n", "importing it failed"),
}


def test_a_well_formed_package_builds(tmp_path, monkeypatch):
    package = make_package(tmp_path, monkeypatch, {"fine": GOOD.format(n="fine")})
    assert build(package).names == ("fine",)


@pytest.mark.parametrize("folder", sorted(BAD))
def test_a_malformed_folder_fails_naming_the_folder_and_the_fix(tmp_path, monkeypatch, folder):
    source, problem = BAD[folder]
    package = make_package(tmp_path, monkeypatch, {"fine": GOOD.format(n="fine"), folder: source})
    with pytest.raises(ActionDefinitionError) as caught:
        build(package)
    message = str(caught.value)
    assert f"action_defs/{folder}/__init__.py" in message and "Fix:" in message and problem in message


def test_a_stray_directory_without_init_is_not_an_action(tmp_path, monkeypatch):
    package = make_package(tmp_path, monkeypatch, {"fine": GOOD.format(n="fine")})
    (tmp_path / package / "scratch").mkdir()
    assert folder_names(package) == ("fine",)
