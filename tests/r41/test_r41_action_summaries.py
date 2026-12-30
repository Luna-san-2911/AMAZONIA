"""The approval text the owner reads before an action runs, pinned byte for byte, and the rule
that a new action shows its own text with no edit to presentation.py.

Replay: adding answer_project needed a new branch in presentation.describe (a82b7eb); now the
folder's summary is the only place that text lives.
"""
from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from amazonia.action_defs.definition import ActionDefinitionError
from amazonia.action_names import ACTION_NAMES
from amazonia.action_registry import build
from r41.summary_cases import records, render
from r41.test_r41_action_registry import HEADER, make_package

SRC = Path(__file__).resolve().parents[2] / "src"
PRESENTATION = SRC / "amazonia" / "presentation.py"
FIXTURE = json.loads((Path(__file__).with_name("fixtures") / "action_summaries.json").read_text(encoding="utf-8"))


def test_every_approval_text_is_byte_identical_to_the_captured_text():
    current = {key: render(record) for key, record in records().items()}
    assert sorted(current) == sorted(FIXTURE), "the set of captured cases changed"
    for key in FIXTURE:
        assert current[key] == FIXTURE[key], f"approval text changed for {key}"


# --- a new action shows its own text, with no edit to presentation.py -----------------------

PROBE_PLAIN = textwrap.dedent('''\
    """annotate_dossier: a probe action that declares no summary."""
    from ...action_defs.definition import ActionDef, Params


    def dispatch(home, store, action, p):
        return {"annotated": p["note"]}


    ACTION = ActionDef(name="annotate_dossier", effect_class="local-write", never_auto="probe reason",
                       contract={"dossier": "approved dossier ID", "note": "text"}, dispatch=dispatch,
                       params=Params(required=("dossier", "note")))
    ''')

PROBE_SUMMARY = textwrap.dedent('''\
    """annotate_dossier: a probe action with its own approval text."""
    from ...action_defs.definition import ActionDef, Params


    def summary(p, record):
        return ["Annotate: " + p["note"]]


    def dispatch(home, store, action, p):
        return {"annotated": p["note"]}


    ACTION = ActionDef(name="annotate_dossier", effect_class="local-write", never_auto="probe reason",
                       contract={"dossier": "approved dossier ID", "note": "text"}, dispatch=dispatch,
                       summary=summary, params=Params(required=("dossier", "note")))
    ''')

DESCRIBE = textwrap.dedent('''\
    import json
    from amazonia.presentation import describe
    record = {"id": "p-probe", "fingerprint": "f" * 64, "action": "annotate_dossier",
              "parameters": {"dossier": "d-1", "note": "hello"}}
    print(json.dumps(describe(record)))
    ''')


def _describe_probe(tmp_path, source: str) -> str:
    package = tmp_path / "src"
    shutil.copytree(SRC / "amazonia", package / "amazonia", ignore=shutil.ignore_patterns("__pycache__"))
    folder = package / "amazonia" / "action_defs" / "annotate_dossier"
    folder.mkdir()
    (folder / "__init__.py").write_text(source, encoding="utf-8")
    run = subprocess.run([sys.executable, "-c", DESCRIBE], capture_output=True, text=True,
                         env={"PYTHONPATH": str(package), "PATH": ""})
    assert run.returncode == 0, run.stderr
    return json.loads(run.stdout)


def test_a_new_action_without_a_summary_shows_every_parameter(tmp_path):
    text = _describe_probe(tmp_path, PROBE_PLAIN)
    assert text.startswith("Proposal p-probe · annotate dossier\nReceipt: ")
    assert 'dossier: "d-1"' in text and 'note: "hello"' in text
    assert text.endswith("Use 'details p-probe' to inspect the exact immutable parameters.")


def test_a_new_action_with_a_summary_needs_no_other_edit(tmp_path):
    text = _describe_probe(tmp_path, PROBE_SUMMARY)
    assert "Annotate: hello" in text
    assert text.startswith("Proposal p-probe · annotate dossier\nReceipt: ")
    assert text.endswith("Use 'details p-probe' to inspect the exact immutable parameters.")
    assert 'dossier: "d-1"' not in text  # the folder's text replaces the generic list


# --- presentation.py names no action except the acceptance check -----------------------------

def test_presentation_names_only_the_acceptance_action():
    tree = ast.parse(PRESENTATION.read_text(encoding="utf-8"))
    names = set(ACTION_NAMES)
    inside = {id(node) for fn in ast.walk(tree) if isinstance(fn, ast.FunctionDef) and fn.name == "trusted_qc_review"
              for node in ast.walk(fn)}
    stray = [(node.lineno, node.value) for node in ast.walk(tree)
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names
             and id(node) not in inside]
    assert stray == [], "declare it in the action's folder: " + ", ".join(f"line {n}: {v}" for n, v in stray)
    used = {node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in names}
    assert used == {"accept_campaign"}


# --- a malformed summary is refused at load --------------------------------------------------

BAD_SUMMARY = ('ACTION = ActionDef(name="bad_summary", effect_class="read", contract={"a": "b"}, '
               'dispatch=lambda home, store, action, p: None, summary="shown later")\n')


def test_a_malformed_summary_is_refused_naming_the_folder_and_the_fix(tmp_path, monkeypatch):
    package = make_package(tmp_path, monkeypatch, {"bad_summary": BAD_SUMMARY})
    with pytest.raises(ActionDefinitionError) as caught:
        build(package)
    message = str(caught.value)
    assert "action_defs/bad_summary/__init__.py" in message
    assert "summary is not callable" in message and "Fix:" in message
    assert "set summary to a function (p, record) -> list of lines, or None" in message
