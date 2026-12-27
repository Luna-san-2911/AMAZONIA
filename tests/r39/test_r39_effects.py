"""R39 F2.1: every action has exactly one effect class, and the plan's table equals the code."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from amazonia.action_effects import CLASSES, EFFECT_CLASS, FLOOR, effect_class, is_floor, render
from amazonia.action_names import ACTION_NAMES

PLAN = Path(__file__).resolve().parents[2] / "docs" / "R39_PLAN.md"
PLAN_CLASSES = {"read", "local-write", "egress-query", "project-setup", "remote-maintenance",
                "pause", "cluster", "cost", "self-change", "publish-credentials", "local-exec"}


def _plan_table():
    """{class: (floor?, [actions])} from the first markdown table after the F2.1 line."""
    rows = {}
    lines = PLAN.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if "F2.1" in line)
    in_table = False
    for line in lines[start + 1:]:
        if not line.strip().startswith("|"):
            if in_table:
                break
            continue
        in_table = True
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or cells[0] in {"Class", ""} or set(cells[0]) <= {"-"}:
            continue
        cls, floor, actions = cells
        assert cls not in rows, cls
        rows[cls] = (floor.startswith("yes"), [a.strip() for a in actions.split(",") if a.strip()])
    return rows


def test_every_action_tagged_exactly_once_and_no_extras():
    assert set(EFFECT_CLASS) == set(ACTION_NAMES)
    assert len(EFFECT_CLASS) == len(ACTION_NAMES)


def test_classes_are_known():
    assert set(CLASSES) == PLAN_CLASSES
    assert set(EFFECT_CLASS.values()) <= PLAN_CLASSES


def test_floor_is_the_plans():
    assert FLOOR == {"cluster", "cost", "self-change", "publish-credentials", "local-exec"}


def test_plan_table_matches_code():
    table = _plan_table()
    assert set(table) == PLAN_CLASSES
    from_plan = {}
    for cls, (floor, actions) in table.items():
        assert floor == (cls in FLOOR), cls
        for action in actions:
            assert action not in from_plan, action
            from_plan[action] = cls
    assert from_plan == EFFECT_CLASS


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
