# Working on AMAZONIA

## How to work

- Install and test with `python -m pip install -e ".[agents,test]" build`, then `python -m pytest -q` and the checks in `docs/DEPLOYMENT.md`. Set `AMAZONIA_EGIN_TEST_STATE` to run native tests with an installed binary. Use CI for fresh Windows and Linux native builds.
- Run every CI gate, in CI's order, with `python scripts/ci_gates.py`. CI and this command read the same list.
- Add an action by creating one folder, `src/amazonia/action_defs/<name>/__init__.py`, with `ACTION = ActionDef(...)` and exactly one effect class. Run `python -m amazonia.action_registry --write-docs` to regenerate `docs/ACTIONS.md`. Adding an action name changes the Home specs, so it also needs a new `DEFINITIONS` row (see `docs/ARCHITECTURE.md`).
- Add a skill as `src/amazonia/agent/skills/<name>/SKILL.md`, with a matching directory name, a matching front-matter name and a single-line description. Use the read-only skill adapter for references. Describe how to verify the procedure and how to recover from expected failures.
- Use the existing SSH and SLURM test fixtures and the loopback mock provider. Keep research data and credentials outside the repository.
- Install grants only in the trusted terminal with `amazonia autonomy grant --class ...`.

## Rules

Each rule names the gate or source file that enforces it and the test that proves it. `tests/r41/test_r41_rule_table.py` checks that every name here exists.

| Rule | Enforced by | Proof |
|---|---|---|
| One folder per action, with exactly one effect class. The registry refuses a folder with no valid class. | `src/amazonia/action_registry.py` | `tests/r41/test_r41_action_registry.py::test_a_malformed_folder_fails_naming_the_folder_and_the_fix` |
| Omitted policy means the strictest behaviour: no grant run, no proposal before a yes, cap counted, no plan evidence, unverified outcome | `src/amazonia/action_registry.py`, `src/amazonia/grant_conditions.py` | `tests/r41/test_r41_action_policy.py::test_an_action_that_declares_nothing_gets_the_strictest_policy` |
| Approval text comes from the action folder and always keeps the proposal ID and receipt | `src/amazonia/presentation.py` | `tests/r41/test_r41_action_summaries.py::test_every_approval_text_is_byte_identical_to_the_captured_text` |
| No outcome is verified without passing checks, and a recheck can only withdraw a verification | `src/amazonia/outcomes.py`, `src/amazonia/actions.py` | `tests/r41/test_r41_action_outcomes.py::test_a_folder_cannot_claim_verified_without_passing_checks`, `tests/r41/test_r41_action_outcomes.py::test_a_recheck_can_only_withdraw_the_verification_of_a_receipt` |
| Action docs are generated and CI fails when `docs/ACTIONS.md` is stale | gate `actions-docs` | `tests/r41/test_r41_action_registry.py::test_docs_are_current_and_the_check_names_the_fix` |
| Exactly eight Home capabilities | gate `specs-digest` | `tests/test_architecture_cleanup.py::test_action_help_extraction_preserves_eight_tools` |
| The specs digest is written once, in `tests/specs_digest.py` | gate `digest-literals` | `tests/r41/test_r41_repo_checks.py::test_digest_literal_check_fails_on_a_pinned_copy` |
| A change to the binding needs a frozen definition and a migration row | gate `freeze-definition` | `tests/r41/test_r41_boundaries.py::test_freeze_check_requires_old_specs_and_reproducing_row_after_fixture_update` |
| Approval fingerprints stay stable | `src/amazonia/actions.py` | `tests/r41/test_r41_action_params.py::test_signed_payloads_match_base` |
| A saved Home chat migrates only from a row that reproduces its binding exactly | `src/amazonia/home_migration.py` | `tests/r40/test_r40_binding.py::test_each_r39_binding_is_reproduced_by_the_r39_row`, `tests/r40/test_r40_binding.py::test_r39_checkpoints_migrate_and_run_a_further_turn` |
| An uncertain effect is reconciled from its receipt before any retry | `src/amazonia/effects.py`, `src/amazonia/actions.py` | `tests/r38/test_r38_preconditions.py::test_precondition_failed_in_the_effect_phase_reconciles` |
| Preflight checks are read-only | `src/amazonia/action_preflight.py` | `tests/r38/test_r38_preflight_readonly.py::test_preflight_check_is_read_only` |
| Grants are written only from the terminal CLI | `src/amazonia/class_grants.py` | `tests/r39/test_r39_class_grants.py::test_only_the_cli_reaches_the_grant_writer`, `tests/r39/test_r39_class_grants.py::test_auto_in_chat_installs_nothing` |
| A grant names classes, one session or all sessions, and expires | `src/amazonia/class_grants.py` | `tests/r39/test_r39_class_grants.py::test_expired_grant_does_not_apply`, `tests/r39/test_r39_class_grants.py::test_grant_for_one_session_does_not_apply_to_another` |
| The floor classes and the `NEVER_AUTO` actions never auto-run, even under a grant | `src/amazonia/class_grants.py` | `tests/r39/test_r39_class_grants.py::test_never_auto_actions_never_run_under_a_grant`, `tests/r39/test_r39_class_grants.py::test_hand_edited_floor_or_egress_grant_never_auto_runs` |
| A change to the effect table makes older grants stale | `src/amazonia/action_effects.py` | `tests/r39/test_r39_class_grants.py::test_grant_under_another_effect_table_is_stale` |
| An egress query auto-runs only when the leak check passes | `src/amazonia/grant_conditions.py` | `tests/r39/test_r39_egress.py::test_clean_query_auto_runs_under_a_grant`, `tests/r39/test_r39_egress.py::test_leaky_or_long_query_stays_pending` |
| After an egress auto-run, nothing else auto-runs in that session until the next user message | `src/amazonia/user_turn.py` | `tests/r39/test_r39_egress.py::test_after_a_search_a_local_write_waits_and_the_next_turn_clears` |
| Each user turn allows at most `AUTO_RUNS_PER_TURN` auto-runs | `src/amazonia/user_turn.py` | `tests/r39/test_r39_class_grants.py::test_at_most_three_auto_runs_per_user_turn` |
| The mode and the grants appear in the `inspect_status` overview | `src/amazonia/grant_status.py` | `tests/r39/test_r39_status.py::test_grants_for_this_session_and_all_sessions_are_listed` |
| No history in comments or docstrings | gate `history` | `tests/r41/test_r41_repo_checks.py::test_history_check_fails_on_the_replayed_phase_comment` |
| No re-export shims, module size limits and no import cycles | gates `shims`, `architecture` | `tests/r41/test_r41_boundaries.py::test_reexport_gate_replays_usage_deltas_patch_point` |
| Capability code raises typed errors, not bare `ValueError` or `Blocked` | `tests/r39/test_r39_bare_raises.py` | `tests/r41/test_r41_boundaries.py::test_bare_raise_ratchet_names_typed_errors` |
| The event stream follows the closed grammar in `events.py` | `src/amazonia/events.py` | `tests/r41/test_r41_events_grammar.py::test_a_field_the_grammar_does_not_list_is_a_violation` |
| Code compiles and has no undefined names | gates `compileall`, `ruff` | `tests/r40/test_r40_ci_parity.py::test_ci_gates_pass_as_in_ci` |
| CI and local runs use one gate list | `scripts/ci_gates.py` | `tests/r40/test_r40_ci_parity.py::test_ci_workflow_calls_the_gate_script` |
| Each packaged skill's folder, front-matter name and one-line description match | `src/amazonia/skills.py` | `tests/test_agent_runtime.py::test_packaged_skill_metadata_and_progressive_reads` |

## Judgment calls

These rules have no automated check.

- Keep one Egin identity and the canonical definition in `src/amazonia/agent/`.
- Keep tool schemas, approval fingerprints, Egin bindings and Home/Remote revision checks stable. Verify migrations with records generated by the previous release. Reconcile uncertain effects before permitting retries.
- Real cluster jobs, research data access and paid model calls require explicit authorization.
- Reuse the eight Home MCP capabilities instead of adding new ones. Report the mode and grants inside `inspect_status`, never in a new capability.
- Put domain procedures in skills.
