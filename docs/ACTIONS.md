# Approved actions

Generated from the folders of `src/amazonia/action_defs/` by `python -m amazonia.action_registry --write-docs`; do not edit by hand. CI fails when this file is stale.

| Class | Floor (always asks) | Actions |
|---|---|---|
| read | no | browser_check, inspect_local, preview_worktree, visual_review |
| local-write | no | code_task, investigate_code, remember, set_visualization, test_worktree |
| egress-query | no | investigate_dossier, literature_search_plan, research_dossier, search_literature, search_repositories |
| project-setup | no | import_engine_evidence, import_entire_evidence, register_host, register_input, register_project, register_remote_project |
| remote-maintenance | no | sync_memory |
| pause | no | pause_campaign, pause_project |
| cluster | yes | accept_campaign, answer_project, authorize_project, resume_campaign, resume_project, submit_campaign, submit_scientific_qc |
| cost | yes | evaluate_learning_update, save_evolution_policy, schedule_evolution, set_evolution_enabled, start_evolution |
| self-change | yes | control_learning_update, learn_instinct, prepare_learning_update, record_method |
| publish-credentials | yes | authorize_entire_capture, authorize_entire_review, publish_worktree |
| local-exec | yes | install_software |

## Never auto-run

A grant never auto-runs these actions, whatever its class; they wait for a terminal y/N.

- `import_engine_evidence` (project-setup): imports external evidence into project records
- `import_entire_evidence` (project-setup): imports external evidence into project records
- `investigate_dossier` (egress-query): starts a model worker on the dossier (route may be paid or cloud) and records its findings
- `literature_search_plan` (egress-query): runs up to N external queries (queries x sources x snowball rounds) and writes a dossier later turns read
- `register_host` (project-setup): adds a Remote that later actions can reach; nothing checks the request before it runs
- `register_input` (project-setup): registers research input data on a Remote
- `remember` (local-write): its notes feed later prompts, so an unreviewed note could steer future turns
- `research_dossier` (egress-query): writes a vault note and project record from fetched abstracts, which later turns read; its scope and question are stored unchecked
