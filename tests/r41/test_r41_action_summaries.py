"""The approval text the owner reads before an action runs, pinned byte for byte."""
from __future__ import annotations

import json
from pathlib import Path

from r41.summary_cases import records, render

FIXTURE = json.loads((Path(__file__).with_name("fixtures") / "action_summaries.json").read_text(encoding="utf-8"))


def test_every_approval_text_is_byte_identical_to_the_captured_text():
    current = {key: render(record) for key, record in records().items()}
    assert sorted(current) == sorted(FIXTURE), "the set of captured cases changed"
    for key in FIXTURE:
        assert current[key] == FIXTURE[key], f"approval text changed for {key}"
