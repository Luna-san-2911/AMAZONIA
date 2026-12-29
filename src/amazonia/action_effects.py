"""The effect class of every approved action (R39 F2.1): internal data, not a binding input.

The table in docs/R39_PLAN.md (owner decision 2026-12-27) must equal EFFECT_CLASS;
tests/r39/test_r39_effects.py checks both, and fails on an action with no class.
Floor classes always ask the owner, whatever grants exist.
"""
from __future__ import annotations

from .action_names import ACTION_NAMES

CLASSES = (
    "read", "local-write", "egress-query", "project-setup", "remote-maintenance", "pause",
    "cluster", "cost", "self-change", "publish-credentials", "local-exec",
)
FLOOR = frozenset({"cluster", "cost", "self-change", "publish-credentials", "local-exec"})

_BY_CLASS = {
    "read": ("inspect_local", "visual_review", "preview_worktree", "browser_check"),
    "local-write": ("code_task", "investigate_code", "test_worktree", "set_visualization",
                    "remember"),
    "egress-query": ("search_literature", "search_repositories", "research_dossier",
                     "investigate_dossier", "literature_search_plan"),
    "project-setup": ("register_project", "register_remote_project", "register_host",
                      "register_input", "import_engine_evidence", "import_entire_evidence"),
    "remote-maintenance": ("sync_memory",),
    "local-exec": ("install_software",),
    "pause": ("pause_campaign", "pause_project"),
    "cluster": ("submit_campaign", "submit_scientific_qc", "resume_campaign", "resume_project",
                "accept_campaign", "answer_project", "authorize_project"),
    "cost": ("evaluate_learning_update", "start_evolution", "schedule_evolution",
             "save_evolution_policy", "set_evolution_enabled"),
    "self-change": ("prepare_learning_update", "control_learning_update", "learn_instinct",
                    "record_method"),
    "publish-credentials": ("publish_worktree", "authorize_entire_capture",
                            "authorize_entire_review"),
}
EFFECT_CLASS: dict[str, str] = {
    action: cls for cls, actions in _BY_CLASS.items() for action in actions
}
# F2.2 security review: actions in non-floor classes that a grant never auto-runs; they keep
# the terminal y/N. The reason for each entry is its value.
NEVER_AUTO = {
    "remember": "its notes feed later prompts, so an unreviewed note could steer future turns",
    "register_host": "adds a Remote that later actions can reach; no F1.4 request check exists",
    "register_input": "registers research input data on a Remote",
    "import_engine_evidence": "imports external evidence into project records",
    "import_entire_evidence": "imports external evidence into project records",
    # F2.3: of the egress-query class only the two plain searches auto-run.
    "research_dossier": "writes a vault note and project record from fetched abstracts, which "
                        "later turns read; its scope and question are stored unchecked",
    # R40 D2: a bounded plan runs as one batch only after a terminal y/N.
    "literature_search_plan": "runs up to N external queries (queries x sources x snowball rounds) "
                              "and writes a dossier later turns read",
    "investigate_dossier": "starts a model worker on the dossier (route may be paid or cloud) "
                           "and records its findings",
}


def effect_class(action: str) -> str | None:
    """The effect class of an action name, or None for an unknown name."""
    return EFFECT_CLASS.get(action)


def is_floor(action: str) -> bool:
    """True if the action always asks the owner; unknown names count as floor."""
    cls = EFFECT_CLASS.get(action)
    return cls is None or cls in FLOOR


def table_digest() -> str:
    """Digest of the effect table, floor and NEVER_AUTO; a grant made under another table is stale."""
    from .storage import digest
    return digest([sorted(EFFECT_CLASS.items()), sorted(FLOOR), sorted(NEVER_AUTO)])


def render() -> str:
    """The table grouped by class, floor classes marked."""
    lines = []
    for cls in CLASSES:
        names = sorted(a for a in ACTION_NAMES if EFFECT_CLASS.get(a) == cls)
        mark = "  [floor: always asks]" if cls in FLOOR else ""
        lines.append(f"{cls}{mark}")
        lines.extend(f"  {name}" for name in names)
    untagged = sorted(set(ACTION_NAMES) - set(EFFECT_CLASS))
    if untagged:
        lines.append("untagged")
        lines.extend(f"  {name}" for name in untagged)
    return "\n".join(lines)


def add_parsers(sub) -> None:
    actions = sub.add_parser("actions", help="Show approved actions; --effects groups them by effect class")
    actions.add_argument("--effects", action="store_true", help="Show the effect class of every action")


def cli(args) -> int:
    print(render() if args.effects else "\n".join(ACTION_NAMES))
    return 0
