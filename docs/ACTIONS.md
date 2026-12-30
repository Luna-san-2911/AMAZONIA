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

## Automatic runs and requests

| Action | Under a grant | Counts against the cap | May be proposed |
|---|---|---|---|
| `accept_campaign` | asks: floor class | yes | any turn |
| `answer_project` | asks: floor class | yes | any turn |
| `authorize_entire_capture` | asks: floor class | yes | any turn |
| `authorize_entire_review` | asks: floor class | yes | any turn |
| `authorize_project` | asks: floor class | yes | any turn |
| `browser_check` | yes: the browser context is offline and serves only the approved files | yes | any turn |
| `code_task` | condition: code_task_route_and_sandbox | yes | any turn |
| `control_learning_update` | asks: floor class | yes | any turn |
| `evaluate_learning_update` | asks: floor class | yes | any turn |
| `import_engine_evidence` | asks: never auto-run | yes | any turn |
| `import_entire_evidence` | asks: never auto-run | yes | any turn |
| `inspect_local` | yes: a bounded read under registered roots; credentials are refused | no: local, bounded file reads only | any turn |
| `install_software` | asks: floor class | yes | any turn |
| `investigate_code` | condition: free_model_route | yes | any turn |
| `investigate_dossier` | asks: never auto-run | yes | any turn |
| `learn_instinct` | asks: floor class | yes | when the message passes asks_to_learn |
| `literature_search_plan` | asks: never auto-run | yes | any turn |
| `pause_campaign` | yes: stops new work and starts nothing | yes | any turn |
| `pause_project` | yes: stops new work and starts nothing | yes | any turn |
| `prepare_learning_update` | asks: floor class | yes | when the message passes asks_to_learn |
| `preview_worktree` | yes: reads the diff of a recorded worktree | yes | any turn |
| `publish_worktree` | asks: floor class | yes | any turn |
| `record_method` | asks: floor class | yes | any turn |
| `register_host` | asks: never auto-run | yes | any turn |
| `register_input` | asks: never auto-run | yes | when the message passes asks_to_register |
| `register_project` | yes: the user's own message must ask for the registration | yes | when the message passes asks_to_register |
| `register_remote_project` | yes: the user's own message must ask for the registration | yes | when the message passes asks_to_register |
| `remember` | asks: never auto-run | yes | when the message passes asks_to_keep |
| `research_dossier` | asks: never auto-run | yes | any turn |
| `resume_campaign` | asks: floor class | yes | any turn |
| `resume_project` | asks: floor class | yes | any turn |
| `save_evolution_policy` | asks: floor class | yes | any turn |
| `schedule_evolution` | asks: floor class | yes | any turn |
| `search_literature` | condition: public_egress | yes | any turn |
| `search_repositories` | condition: public_egress | yes | any turn |
| `set_evolution_enabled` | asks: floor class | yes | any turn |
| `set_visualization` | yes: changes only the known plot preferences on Home | yes | any turn |
| `start_evolution` | asks: floor class | yes | any turn |
| `submit_campaign` | asks: floor class | yes | any turn |
| `submit_scientific_qc` | asks: floor class | yes | any turn |
| `sync_memory` | yes: imports only the named projects from a registered Remote | yes | any turn |
| `test_worktree` | condition: offline_test_sandbox | yes | any turn |
| `visual_review` | condition: loopback_model_route | yes | any turn |
