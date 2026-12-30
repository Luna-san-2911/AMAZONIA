"""Every action has exactly one effect class, and docs/ACTIONS.md equals the registry."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from amazonia.action_effects import CLASSES, EFFECT_CLASS, FLOOR, effect_class, is_floor, render
from amazonia.action_names import ACTION_NAMES

DOCS = Path(__file__).resolve().parents[2] / "docs" / "ACTIONS.md"
DOC_CLASSES = {"read", "local-write", "egress-query", "project-setup", "remote-maintenance",
                "pause", "cluster", "cost", "self-change", "publish-credentials", "local-exec"}


def _docs_table():
    """{class: (floor?, [actions])} from the markdown table of docs/ACTIONS.md."""
    rows = {}
    for line in DOCS.read_text(encoding="utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.startswith("|") or len(cells) != 3 or cells[0] == "Class" or set(cells[0]) <= {"-"}:
            continue
        cls, floor, actions = cells
        assert cls not in rows, cls
        rows[cls] = (floor.startswith("yes"), [a.strip() for a in actions.split(",") if a.strip()])
    return rows


def test_every_action_tagged_exactly_once_and_no_extras():
    assert set(EFFECT_CLASS) == set(ACTION_NAMES)
    assert len(EFFECT_CLASS) == len(ACTION_NAMES)


def test_classes_are_known():
    assert set(CLASSES) == DOC_CLASSES
    assert set(EFFECT_CLASS.values()) <= DOC_CLASSES


def test_floor_classes():
    assert FLOOR == {"cluster", "cost", "self-change", "publish-credentials", "local-exec"}


def test_docs_table_matches_code():
    table = _docs_table()
    assert set(table) == DOC_CLASSES
    from_docs = {}
    for cls, (floor, actions) in table.items():
        assert floor == (cls in FLOOR), cls
        for action in actions:
            assert action not in from_docs, action
            from_docs[action] = cls
    assert from_docs == EFFECT_CLASS


def test_docs_file_is_current():
    from amazonia.action_registry import render as render_docs
    assert DOCS.read_text(encoding="utf-8") == render_docs(), "run python -m amazonia.action_registry --write-docs"


def test_helpers():
    assert effect_class("inspect_local") == "read"
    assert effect_class("no_such_action") is None
    assert is_floor("publish_worktree") and not is_floor("pause_project")
    assert is_floor("no_such_action")


def test_cli_prints_grouped_table():
    out = subprocess.run([sys.executable, "-m", "amazonia.cli", "actions", "--effects"],
                         capture_output=True, text=True, check=True).stdout
    assert out.strip() == render()
    assert "cluster  [floor: always asks]" in out and "untagged" not in out
