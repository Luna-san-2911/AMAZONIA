"""investigate_code: Run a batch of read-mostly code investigations."""

from __future__ import annotations

from ...action_defs.definition import ActionDef
from ...action_defs.shared_dispatch import investigate
from ...action_defs.shared_preflight import batch_unchanged


CONTRACT = {
    "project": "registered Git project",
    "batch_id": "session-local label",
    "objective": "instead of tasks, give one objective and components for automatic decomposition",
    "components": ["relative scope, up to four independent groups"],
    "max_worker_seconds": "optional shared total, including automatic review, at most 900",
    "acceptance": "only with implementers, requires preflight_tests argv arrays, optional "
    "verification_paths, preflight_timeout, reproduction_test",
    "tasks": [
        {
            "id": "task id",
            "objective": "isolated investigation goal",
            "role": "explorer (default), researcher, performance, infrastructure, tester, "
            "reviewer, or implementer (writable isolated patch with automatic review)",
            "depends_on": ["prerequisite IDs"],
            "seconds": "10-180",
        }
    ],
    "parallel": "1-5",
    "model": "optional pinned model",
}


ACTION = ActionDef(
    name="investigate_code",
    effect_class="local-write",
    never_auto=None,
    contract=CONTRACT,
    preflight=batch_unchanged,
    dispatch=investigate,
)
