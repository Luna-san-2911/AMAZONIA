"""The approved action names: a leaf module, so the Home specs need no handler imports.

Sorted, because `action_schema.action` lists them as an enum and the specs are an Egin
binding input that must be identical in every process. action_dispatch checks at import
that its handlers are exactly these names.

Adding, removing or renaming an action changes the Home specs, so it is binding-breaking:
freeze the previous specs in agent/previous/ and add a row to home_migration.DEFINITIONS,
or every saved Home chat is refused.
"""

ACTION_NAMES = (
    "accept_campaign",
    "answer_project",
    "authorize_entire_capture",
    "authorize_entire_review",
    "authorize_project",
    "browser_check",
    "code_task",
    "control_learning_update",
    "evaluate_learning_update",
    "import_engine_evidence",
    "import_entire_evidence",
    "inspect_local",
    "install_software",
    "investigate_code",
    "investigate_dossier",
    "learn_instinct",
    "literature_search_plan",
    "pause_campaign",
    "pause_project",
    "prepare_learning_update",
    "preview_worktree",
    "publish_worktree",
    "record_method",
    "register_host",
    "register_input",
    "register_project",
    "register_remote_project",
    "remember",
    "research_dossier",
    "resume_campaign",
    "resume_project",
    "save_evolution_policy",
    "schedule_evolution",
    "search_literature",
    "search_repositories",
    "set_evolution_enabled",
    "set_visualization",
    "start_evolution",
    "submit_campaign",
    "submit_scientific_qc",
    "sync_memory",
    "test_worktree",
    "visual_review",
)
