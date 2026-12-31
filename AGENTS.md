# Working on AMAZONIA

## How to work

- Install and test with `python -m pip install -e ".[agents,test]" build`, then `python -m pytest -q` and the checks in `docs/DEPLOYMENT.md`. Set `AMAZONIA_EGIN_TEST_STATE` to run native tests with an installed binary. Use CI for fresh Windows and Linux native builds.
- Run every CI gate, in CI's order, with `python scripts/ci_gates.py`. CI and this command read the same list.
- Add an action by creating one folder, `src/amazonia/action_defs/<name>/__init__.py`, with `ACTION = ActionDef(...)` and exactly one effect class. Run `python -m amazonia.action_registry --write-docs` to regenerate `docs/ACTIONS.md`. Adding an action name changes the Home specs, so it also needs a new `DEFINITIONS` row (see `docs/ARCHITECTURE.md`).
- Add a skill as `src/amazonia/agent/skills/<name>/SKILL.md`, with a matching directory name, a matching front-matter name and a single-line description. Use the read-only skill adapter for references. Describe how to verify the procedure and how to recover from expected failures.
- Use the existing SSH and SLURM test fixtures and the loopback mock provider. Keep research data and credentials outside the repository.
- Install grants only in the trusted terminal with `amazonia autonomy grant --class ...`. The model never grants itself anything, and `/auto` in chat only explains the command.

## Rules

Each rule names the gate or source file that enforces it and the test that proves it. `tests/r41/test_r41_rule_table.py` checks that every name here exists.

| Rule | Enforced by | Proof |
|---|---|---|
| One folder per action, with exactly one effect class. The registry refuses a folder with no valid class. | `src/amazonia/action_registry.py` | `tests/r41/test_r41_action_registry.py::test_a_malformed_folder_fails_naming_the_folder_and_the_fix` |
| Omitted policy means the strictest behaviour: no grant run, no proposal before a yes, cap counted, no plan evidence, unverified outcome | `src/amazonia/action_registry.py`, `src/amazonia/grant_conditions.py` | `tests/r41/test_r41_action_policy.py::test_an_action_that_declares_nothing_gets_the_strictest_policy` |
| Approval text comes from the action folder and always keeps the proposal ID and receipt | `src/amazonia/presentation.py` | `tests/r41/test_r41_action_summaries.py::test_every_approval_text_is_byte_identical_to_the_captured_text`, `tests/r41/test_r41_action_summaries.py::test_a_new_action_with_a_summary_needs_no_other_edit` |
| No outcome is verified without passing checks, and a recheck can only withdraw a verification | `src/amazonia/outcomes.py`, `src/amazonia/actions.py` | `tests/r41/test_r41_action_outcomes.py::test_a_folder_cannot_claim_verified_without_passing_checks`, `tests/r41/test_r41_action_outcomes.py::test_a_recheck_can_only_withdraw_the_verification_of_a_receipt` |
| An action that names `project` or `projects` says how project memory records it, or why it does not. Only a proof with evidence is recorded as verified. | `src/amazonia/action_registry.py`, `src/amazonia/project_memory.py` | `tests/r41/test_r41_action_memory.py::test_a_project_action_without_a_memory_rule_is_refused`, `tests/r41/test_r41_action_memory.py::test_a_proof_verifies_only_with_a_proven_outcome_and_a_reference` |
| Action docs are generated and CI fails when `docs/ACTIONS.md` is stale | gate `actions-docs` | `tests/r41/test_r41_action_registry.py::test_docs_are_current_and_the_check_names_the_fix` |
| Exactly eight Home capabilities | gate `specs-digest` | `tests/test_architecture_cleanup.py::test_action_help_extraction_preserves_eight_tools` |
| Tool schemas stay stable. Their digest is written once, in `tests/fixtures/home_specs_digest.json` | gates `specs-digest`, `digest-literals` | `tests/r41/test_r41_repo_checks.py::test_specs_digest_check_fails_when_a_capability_docstring_changes`, `tests/r41/test_r41_repo_checks.py::test_digest_literal_check_fails_on_a_pinned_copy` |
| A change to the binding needs a frozen definition and a migration row | gate `freeze-definition` | `tests/r41/test_r41_boundaries.py::test_freeze_check_requires_old_specs_and_reproducing_row_after_fixture_update` |
| Approval fingerprints stay stable | `src/amazonia/actions.py` | `tests/r41/test_r41_action_params.py::test_signed_payloads_match_base` |
| An Egin session continues only under the exact binding it was saved with; an unknown or changed binding is refused and the checkpoint is kept | `src/amazonia/home_migration.py`, `src/amazonia/egin_runtime.py` | `tests/r40/test_r40_binding.py::test_an_unknown_definition_is_still_refused`, `tests/r40/test_r40_binding.py::test_an_in_flight_r39_checkpoint_never_migrates` |
| Home accepts a Remote reply only from the pinned Git revision, state schema, protocol and headquarters | `src/amazonia/remote_transport.py` | `tests/test_revision_compatibility.py::test_remote_requires_matching_git_revision_and_schema`, `tests/test_home_deployment.py::test_headquarters_response_must_match_home_identity` |
| A saved Home chat migrates only from a row that reproduces its binding exactly | `src/amazonia/home_migration.py` | `tests/r40/test_r40_binding.py::test_each_r39_binding_is_reproduced_by_the_r39_row`, `tests/r40/test_r40_binding.py::test_r39_checkpoints_migrate_and_run_a_further_turn`, `tests/r42/test_r42_r41_checkpoint_migration.py::test_each_real_r41_checkpoint_migrates_and_runs_on_native_egin` |
| A removed learning action cannot run and its saved proposal can still be rejected | `src/amazonia/proposal_expiry.py` | `tests/r42/test_r42_learning_removed.py::test_removed_actions_refuse_signed_proposals_and_allow_rejection` |
| A worktree tagged by the retired learning updater cannot be published | `src/amazonia/code.py` | `tests/r42/test_r42_learning_removed.py::test_retired_learning_worktree_cannot_be_published` |
| An uncertain effect is reconciled before any retry is permitted | `src/amazonia/effects.py`, `src/amazonia/actions.py` | `tests/r38/test_r38_preconditions.py::test_precondition_failed_in_the_effect_phase_reconciles`, `tests/test_chat.py::test_chat_follows_up_on_uncertain_action_without_replaying` |
| Preflight checks are read-only | `src/amazonia/action_preflight.py` | `tests/r38/test_r38_preflight_readonly.py::test_preflight_check_is_read_only` |
| Grants are written only from the terminal CLI | `src/amazonia/class_grants.py` | `tests/r39/test_r39_class_grants.py::test_only_the_cli_reaches_the_grant_writer`, `tests/r39/test_r39_class_grants.py::test_auto_in_chat_installs_nothing` |
| A grant names classes, one session or all sessions, and expires | `src/amazonia/class_grants.py` | `tests/r39/test_r39_class_grants.py::test_expired_grant_does_not_apply`, `tests/r39/test_r39_class_grants.py::test_grant_for_one_session_does_not_apply_to_another` |
| The floor classes (cluster, cost, self-change, publish-credentials, local-exec) and the actions in `NEVER_AUTO` never auto-run, even under a grant. They always wait for a terminal y/N. | `src/amazonia/class_grants.py`, `src/amazonia/chat_engine.py` | `tests/r39/test_r39_class_grants.py::test_never_auto_actions_never_run_under_a_grant`, `tests/r39/test_r39_class_grants.py::test_hand_edited_floor_or_egress_grant_never_auto_runs`, `tests/r40/test_r40_engine_approve.py::test_approve_refuses_floor_and_never_auto_even_called_directly` |
| A change to the effect table makes older grants stale | `src/amazonia/action_effects.py` | `tests/r39/test_r39_class_grants.py::test_grant_under_another_effect_table_is_stale` |
| An egress query auto-runs only when the leak check passes | `src/amazonia/grant_conditions.py` | `tests/r39/test_r39_egress.py::test_clean_query_auto_runs_under_a_grant`, `tests/r39/test_r39_egress.py::test_leaky_or_long_query_stays_pending` |
| After an egress query runs, by grant or by terminal approval, nothing else auto-runs in that session until the next user message | `src/amazonia/user_turn.py` | `tests/r39/test_r39_egress.py::test_after_a_search_a_local_write_waits_and_the_next_turn_clears`, `tests/r39/test_r39_egress.py::test_a_terminal_approved_search_taints_too` |
| Each user turn allows at most `AUTO_RUNS_PER_TURN` auto-runs | `src/amazonia/user_turn.py` | `tests/r39/test_r39_class_grants.py::test_at_most_three_auto_runs_per_user_turn` |
| The mode and the grants appear in the `inspect_status` overview | `src/amazonia/grant_status.py` | `tests/r39/test_r39_status.py::test_grants_for_this_session_and_all_sessions_are_listed` |
| No history in comments or docstrings | gate `history` | `tests/r41/test_r41_repo_checks.py::test_history_check_fails_on_the_replayed_phase_comment` |
| No re-export shims, module size limits and no import cycles | gates `shims`, `architecture` | `tests/r41/test_r41_boundaries.py::test_reexport_gate_replays_usage_deltas_patch_point`, `tests/r41/test_r41_gate_rejections.py::test_architecture_gate_rejects_an_oversized_module`, `tests/r41/test_r41_gate_rejections.py::test_architecture_gate_rejects_an_oversized_function`, `tests/r41/test_r41_gate_rejections.py::test_architecture_gate_rejects_an_import_cycle` |
| Capability code raises typed errors, not bare `ValueError` or `Blocked` | `tests/r39/test_r39_bare_raises.py` | `tests/r41/test_r41_boundaries.py::test_bare_raise_ratchet_names_typed_errors` |
| The event stream follows the closed grammar in `events.py` | `src/amazonia/events.py` | `tests/r41/test_r41_events_grammar.py::test_a_field_the_grammar_does_not_list_is_a_violation` |
| Code compiles and has no undefined names | gates `compileall`, `ruff` | `tests/r40/test_r40_ci_parity.py::test_ci_gates_pass_as_in_ci`, `tests/r41/test_r41_gate_rejections.py::test_compileall_gate_rejects_a_syntax_error`, `tests/r41/test_r41_gate_rejections.py::test_ruff_gate_rejects_an_undefined_name` |
| CI and local runs use one gate list | `scripts/ci_gates.py` | `tests/r40/test_r40_ci_parity.py::test_ci_workflow_calls_the_gate_script` |
| Each packaged skill's folder, front-matter name and one-line description match | `src/amazonia/skills.py` | `tests/test_agent_runtime.py::test_packaged_skill_metadata_and_progressive_reads` |
| At most ten packaged skills, with matching names, single-line descriptions, a word cap and existing references | gate `skills` | `tests/r42/test_r42_skills.py::test_skills_gate_rejects_an_eleventh_skill`, `tests/r42/test_r42_skills.py::test_skills_gate_rejects_a_oversized_skill`, `tests/r42/test_r42_skills.py::test_skills_gate_rejects_a_missing_reference`, `tests/r42/test_r42_skills.py::test_skills_gate_rejects_a_wrong_name`, `tests/r42/test_r42_skills.py::test_skills_gate_rejects_physical_description_continuations`, `tests/r42/test_r42_skills.py::test_skills_gate_rejects_duplicate_descriptions_even_if_last_is_valid` |

## Judgment calls

No automated check fully decides these rules. They bind all the same.

- Keep one Egin identity and the canonical definition in `src/amazonia/agent/`.
- Verify migrations with records generated by the previous release. Keep tool schemas, approval fingerprints, Egin bindings and Home/Remote revision checks stable: the table shows what the checks catch, not when a change is justified.
- Real cluster jobs, research data access and paid model calls require explicit authorization.
- Reuse the eight Home MCP capabilities instead of adding new ones. Report the mode and grants inside `inspect_status`, never in a new capability.
- Put domain procedures in skills.
