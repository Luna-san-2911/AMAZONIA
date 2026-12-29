"""Help text for the existing terminal-approved action contracts.

This is an on-demand schema reader, NOT a second dispatcher or an agent tool.
Actual authorization and validation remain in Actions.
"""
from __future__ import annotations

import difflib
import json


def describe_action(action: str = "") -> dict:
    """Get the input schema for real-world action proposals."""
    from dataclasses import fields
    from .action_dispatch import ACTIONS
    from .models import Campaign, Step, Resources
    from .remote import Host
    from .evolution import EvolutionPolicy
    def fieldnames(cls):
        return [f.name for f in fields(cls)]
    schemas = {
        "inspect_local": {"project": "registered Git project; omit only for an absolute path",
                          "path": "relative path under the project, or absolute path inside a registered root",
                          "offset": "optional byte offset for the next text page",
                          "limits": "read-only; credentials and keys refused; contents are untrusted"},
        "install_software": {"recipe": "normalized software_plan recipe; Home only"},
        "register_host": {"host": fieldnames(Host), "resources": fieldnames(Resources),
                          "roots": ["absolute remote paths"], "policy": {
                              "partitions": {"partition-name": {"cpus": "int",
                                  "memory_mb": "int", "minutes": "int", "gpus": "int",
                                  "accounts": ["confirmed account, or empty string"],
                                  "qos": ["confirmed qos, or empty string"]}}}},
        "register_project": {"project": "id", "directory": "existing git root"},
        "register_remote_project": {"host": "registered host ID", "project": "id",
                                    "directory": "authorized remote Git root"},
        "register_input": {"host": "remote host ID", "key": "permanent source ID",
                           "path": "existing read-only source file under authorized root",
                           "expected_sha256": "optional known SHA256",
                           "resources": "approved CPU Resources fields"},
        "authorize_project": {"grant": "ProjectGrant fields: id, host, objective, workspace, "
                              "model, pinned biological method/scope/revision, controller/step "
                              "resource ceilings, executable + Git project allowlists, "
                              "registered input artifacts, project CPU/GPU and reasoning budgets, "
                              "max five workers, optional frozen independent QC evaluator/cases, "
                              "explicit automatic learning and Entire capture booleans; "
                              "one terminal y/N authorizes all campaigns within this immutable scope"},
        "pause_project": {"host": "registered Remote ID", "project": "authorized research project ID"},
        "resume_project": {"host": "registered Remote ID", "project": "same unchanged approved grant"},
        "answer_project": {"host": "registered Remote ID", "project": "authorized research project ID",
                           "question": "open question ID (q-...) from project status",
                           "answer": "the researcher's own answer, 1-4000 characters; "
                                     "unblocks that question, never widens the grant"},
        "authorize_entire_capture": {"project": "registered Git project ID",
                                     "enabled": "explicit boolean for local-only Egin session capture"},
        "submit_campaign": {"contract": fieldnames(Campaign),
                            "nested_step_fields": fieldnames(Step),
                            "nested_resource_fields": fieldnames(Resources)},
        "resume_campaign": {"host": "id", "id": "campaign"},
        "pause_campaign": {"host": "id", "id": "campaign"},
        "accept_campaign": {"host": "id", "id": "campaign", "fingerprint": "exact",
                            "evidence": "reviewer/user evidence and limitations"},
        "sync_memory": {"host": "id", "projects": ["authorized project IDs"]},
        "remember": {"project": "id", "text": "user-approved knowledge"},
        "set_visualization": {"values": "mapping of preference fields"},
        "code_task": {"project": "id", "task_id": "id", "objective": "text",
                      "method": "optional project-scoped approved method ID",
                      "method_scope": "exact applicability scope when method selected",
                      "method_revision": "automatically pinned to approved current revision",
                      "write": "bool", "model": "optional", "timeout": "seconds",
                      "skills": ["optional relevant skills"],
                      "exploration_seconds": "0-300 seconds of model-selected argv in a verified local offline sandbox",
                      "preflight_tests": [["reviewed sandbox test argv, up to 12 commands"]],
                      "reproduction_test": {"test": "optional 1-based approved test number",
                                            "exit_code": "expected baseline failure code, 1-124",
                                            "failure_contains": "expected assertion or failing test text"},
                      "regression_paths": ["optional new tests/test_*.py paths, existing tests stay protected"],
                      "output_checks": [{"path": "result.json", "format": "json or text",
                                         "equals": "expected value, or use sha256, contains or sum_from"}],
                      "verification_paths": ["optional relative paths to protect during approved tests"],
                      "preflight_timeout": "seconds reserved from total code task timeout",
                      "max_preflight_repairs": "0-3 automatic repair loops within budget"},
        "investigate_code": {"project": "registered Git project", "batch_id": "session-local label",
                             "objective": "instead of tasks, give one objective and components for automatic decomposition",
                             "components": ["relative scope, up to four independent groups"],
                             "max_worker_seconds": "optional shared total, including automatic review, at most 900",
                             "acceptance": "only with implementers, requires preflight_tests argv arrays, optional verification_paths, preflight_timeout, reproduction_test",
                             "tasks": [{"id": "task id", "objective": "isolated investigation goal",
                                        "role": "explorer (default), researcher, performance, infrastructure, tester, reviewer, or implementer (writable isolated patch with automatic review)",
                                        "depends_on": ["prerequisite IDs"], "seconds": "10-180"}],
                             "parallel": "1-5", "model": "optional pinned model"},
        "investigate_dossier": {"project": "owning project", "dossier_id": "approved dossier ID",
                                "batch_id": "session-local label", "parallel": "1-5", "model": "optional pinned model",
                                "include_abstracts": "bool, default false",
                                "tasks": [{"id": "task ID", "objective": "read-only evidence question",
                                           "role": "researcher, reviewer or scientific_reviewer",
                                           "depends_on": ["prerequisite IDs"], "seconds": "10-180"}]},
        "browser_check": {"project": "registered project", "worktree": "optional same-project worktree ID", "files": ["entry HTML first, then required static assets"],
                          "click": "button ID", "observe": "result element ID",
                          "expected": "exact new visible text after click, desktop and mobile"},
        "visual_review": {"project": "registered Git project", "path": "relative image or PDF path",
                          "page": "optional PDF page, 1-250", "question": "bounded question",
                          "model": "optional vision-capable model; its endpoint receives a reduced-resolution PNG"},
        "test_worktree": {"key": "worktree id", "argv": ["approved command and args"],
                          "timeout": "seconds"},
        "preview_worktree": {"key": "worktree id"},
        "publish_worktree": {"key": "worktree id", "title": "text", "body": "text",
                             "expected_diff": "reviewed digest"},
        "search_literature": {"query": "public query", "limit": "1-20"},
        "research_dossier": {"project": "project ID",
                             "question": "biological research question",
                             "queries": ["approved public literature queries"],
                             "scope": "organism/data/ploidy context",
                             "depth": "targeted or deep"},
        "literature_search_plan": {
            "project": "registered project ID", "question": "research question, at most 4000 characters",
            "plan": {"queries": "1-12 search phrases of at most 500 characters",
                     "sources": "optional, from openalex, semantic_scholar, pubmed, europepmc, arxiv, crossref",
                     "per_source_limit": "1-50, default 20", "snowball_rounds": "0-2, default 0",
                     "snowball_seeds": "1-20, default 10", "max_records": "1-400, default 200"},
            "example": {"project": "demo", "question": "Does X affect Y?", "plan": {
                "queries": ["X Y"], "sources": ["openalex", "pubmed"], "snowball_rounds": 1}}},
        "record_method": {"project": "id", "method": "id", "title": "concise name",
                          "scope": "exact organism/ploidy/data applicability description",
                          "procedure": "reviewed methodological procedure",
                          "limitations": "known biological and software limitations",
                          "source_dossier": "approved research dossier ID",
                          "review_interval_days": "7-180; 30 default",
                          "validation_proposal": "optional completed passing code/test proposal ID; "
                                                 "otherwise candidate method"},
        "search_repositories": {"query": "public query", "limit": "1-20"},
        "learn_instinct": {"operation": "record or retire", "project": "known project ID; empty only for explicitly generalized feedback",
                           "role": "all, core, code or scout", "name": "stable ID",
                           "expected_revision": "current revision, or empty for new instinct",
                           "trigger": "record only; bounded situation", "action": "record only; bounded advisory behavior",
                           "source": "record only; verified or feedback", "evidence": ["record only; exact same-project verified references, empty for feedback"]},
        "prepare_learning_update": {"repository": "registered local AMAZONIA Git project",
                                    "kind": "skill or role", "name": "existing asset",
                                    "candidate": "complete replacement Markdown",
                                    "expected_baseline": "current asset SHA256 from skill_library(asset)",
                                    "instincts": ["one to five active, explicitly generalized instinct IDs"]},
        "evaluate_learning_update": {"update": "immutable candidate ID", "model": "configured provider:model",
                                     "timeout": "30-600 seconds; at most 24 model steps",
                                     "cases": [{"prompt": "synthetic decision task", "expected": "independently reviewed short exact answer", "held_out": "bool; 3-6 cases, include both kinds"}]},
        "control_learning_update": {"update": "candidate ID", "operation": "activate or rollback"},
        "save_evolution_policy": {"policy": fieldnames(EvolutionPolicy)},
        "set_evolution_enabled": {"policy_id": "immutable approved policy ID",
                                  "enabled": "true to resume or false to pause future experiments"},
        "schedule_evolution": {"policy_id": "approved policy ID",
                               "task_root": "trusted benchmark root",
                               "model": "model", "expected_seed_hash": "SHA256",
                               "expected_evaluator_hash": "SHA256",
                               "timeout": "60–21600 seconds"},
        "start_evolution": {"policy_id": "approved policy ID",
                            "task_root": "trusted local benchmark directory",
                            "model": "model identifier",
                            "expected_seed_hash": "SHA256 of initial.py",
                            "expected_evaluator_hash": "SHA256 of evaluate.py",
                            "timeout": "60–21600 seconds"},
        "import_engine_evidence": {"path": "approved JSON export"},
        "import_entire_evidence": {"path": "approved JSON export"},
        "authorize_entire_review": {"project": "registered Git project",
                                    "enabled": "true for read-only Trail review; false to revoke"},
        "submit_scientific_qc": {"host": "registered host", "id": "campaign", "plan": "validated scientific QC plan"},
    }
    if schemas.keys() != ACTIONS:
        raise RuntimeError("Action schema and approved handler registry disagree")
    if action:
        if action not in ACTIONS:
            raise unknown_action(action)
        return {"action": action, "parameters": schemas[action]}
    return {"available_actions": sorted(ACTIONS)}


def unknown_action(action):
    """The curated error for an action name that is not approved; never echoes the name."""
    from .action_names import ACTION_NAMES
    from .tool_errors import ArgumentError
    ssh = isinstance(action, str) and any(word in action.casefold() for word in ("ssh", "connect"))
    return ArgumentError("action", "Unknown action; choose one of the allowed actions." + (
        " SSH sessions are opened by the operator with /ssh-connect; register_host registers a new Remote."
        if ssh else ""), allowed=ACTION_NAMES, value=action)


MAX_EXPECTED = 600
_MORE = " ... (truncated; action_schema gives the full contract)"


def expected(action):
    """The short contract of one approved action for an error, capped; None for unknown names."""
    from .action_names import ACTION_NAMES
    if action not in ACTION_NAMES:
        return None
    text = json.dumps(describe_action(action)["parameters"], separators=(",", ":"))
    if len(text) > MAX_EXPECTED:
        text = text[:MAX_EXPECTED - len(_MORE)] + _MORE
    return {"action": action, "parameters": text}


def similar_actions(action):
    """Up to three approved names close to `action`; never the raw value itself."""
    from .action_names import ACTION_NAMES
    if not isinstance(action, str) or not action or len(action) > 200:
        return []
    folded = {name.casefold(): name for name in ACTION_NAMES}
    return [folded[m] for m in difflib.get_close_matches(action.casefold(), list(folded), n=3, cutoff=0.6)]


def with_contract(exc, action):
    """Add the action's expected parameters (or similar names) to an argument error from propose."""
    from .tool_errors import ArgumentError, ToolError
    if isinstance(exc, ToolError):
        if exc.details.get("code") != "INVALID_ARGUMENTS":
            return exc
    elif isinstance(exc, (ValueError, KeyError, TypeError)):
        exc = ArgumentError("parameters", "These parameters do not match the action's contract; "
                            "compare them with expected.", suggested_tools=("action_schema",))
    else:
        return exc
    names = [] if exc.details.get("field") != "action" else similar_actions(action)
    if exc.details.get("field") == "action":
        exc.details["similar_actions"] = names
    contract = expected(names[0] if names else action)
    if contract:
        exc.details["expected"] = contract
    return exc
