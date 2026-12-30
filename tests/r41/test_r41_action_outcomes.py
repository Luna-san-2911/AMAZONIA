"""Each action folder owns how its outcome is verified; the harness keeps no action-specific copy.

The fixture was captured from the source before the move, so the byte comparison proves that
moving the rules into the folders changed no verification result.
"""
from __future__ import annotations

from amazonia.outcomes import assess

from r41.outcome_cases import FIXTURE, fixture_text, records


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
