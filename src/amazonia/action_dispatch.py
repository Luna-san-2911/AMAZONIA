"""Execute a previously fingerprint-approved operation.

This module has NO model-facing tools. The Actions control plane alone checks
trusted terminal approval and persists outcomes before calling this dispatcher.
Keep operational adapters here instead of growing the approval state machine.
"""
from __future__ import annotations

from pathlib import Path
from .models import Campaign, Resources
from .remote import Host
from .action_names import ACTION_NAMES
from .action_preflight import ENTIRE_CAPTURE_UNSUPPORTED, check_preconditions
from .effects import checks_region
from .storage import Blocked, canonical, ident


def _authorize_project(home, store, action, p):
    from .project_authorization import ProjectGrant
    return home.authorize_project(ProjectGrant.load(p["grant"]), p["fingerprint"])


def _project_directive(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    if action == "answer_project":
        from .remote_transport import RemoteCheckFailed
        try:
            return remote.request("project_directive", project=p["project"], directive="answer",
                                  question=p["question"], answer=p["answer"])
        except RemoteCheckFailed as exc:
            # A pre-P5.3 Remote refuses the directive before any effect.
            if exc.reason == "rpc_rejected" and "Unsupported project directive" in str(exc):
                raise Blocked("The Remote is too old for answers; upgrade it") from exc
            raise
    return remote.request("project_directive", project=p["project"],
                          directive="pause" if action == "pause_project" else "resume")


def _authorize_entire_capture(home, store, action, p):
    project = ident(p["project"])
    store.put("entire_capture_permissions", project,
              {"enabled": p["enabled"], "scope": "local Git coding sessions only"})
    return {"project": project, "enabled": p["enabled"],
            "note": "Entire agent hooks and manual checkpoint policy must be enabled separately"}


def _register_host(home, store, action, p):
    return home.register_host(Host(**p["host"]), roots=p["roots"],
                                   resources=Resources(**p["resources"]),
                                   policy=p["policy"])


def _register_project(home, store, action, p):
    from .code import register_project
    return register_project(store, p["project"], p["directory"])


def _register_remote_project(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("register_project", project=p["project"],
                          directory=p["directory"])


def _register_input(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("register_input", key=p["key"], path=p["path"],
                          resources=p["resources"],
                          expected_sha256=p.get("expected_sha256"))


def _submit_campaign(home, store, action, p):
    return home.submit(Campaign.load(p["contract"]),
                            approved_fingerprint=p["fingerprint"],
                            qc_plan=p.get("qc_plan"))


def _authorize_entire_review(home, store, action, p):
    key = ident(p["project"])
    with store.transaction("entire-review"):
        store.put("entire_review_permissions", key,
                       {"enabled": p["enabled"],
                        "scope": "single_project_trail_and_findings"})
    return {"project": key, "enabled": p["enabled"]}


def _submit_scientific_qc(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("submit_qc", plan=p["plan"])


def _campaign_directive(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    if action == "accept_campaign":
        return remote.request("accept", id=p["id"], fingerprint=p["fingerprint"],
                              evidence=p["evidence"])
    return remote.request("resume" if action == "resume_campaign" else "pause", id=p["id"])


def _sync_memory(home, store, action, p):
    return home.sync(p["host"], allowed_projects=set(p["projects"]))


def _remember(home, store, action, p):
    return home.remember(p["project"], p["text"])


def _set_visualization(home, store, action, p):
    from .skills import set_preferences
    return set_preferences(store, p["values"])


def _inspect_local(home, store, action, p):
    from .local_inspection import inspect
    return inspect(store, p)


def _install_software(home, store, action, p):
    from .software import install
    return install(store, p["recipe"])


def _record_method(home, store, action, p):
    from .method_memory import record_method
    return record_method(store, home.vault.root, **p)


def _learn_instinct(home, store, action, p):
    from .learning import apply_instinct
    return apply_instinct(home.vault, p)


def _prepare_learning_update(home, store, action, p):
    from .learning_assets import create_update
    return create_update(store, p)


def _evaluate_learning_update(home, store, action, p):
    from .learning_assets import evaluate_update
    return evaluate_update(store, p)


def _control_learning_update(home, store, action, p):
    from .learning_assets import control_update
    return control_update(store, p)


def _investigate(home, store, action, p):
    from .investigations import run_investigation
    return run_investigation(store, p)


def _browser_check(home, store, action, p):
    from .browser_check import run_browser
    return run_browser(store, p)


def _visual_review(home, store, action, p):
    from .visual_review import visual_review
    return visual_review(store, p)


def _code_task(home, store, action, p):
    from .project_worker import run_worker
    from .skills import check_selection, skill, preferences
    task = dict(p)
    if task.pop('capture_entire', False):
        raise Blocked(ENTIRE_CAPTURE_UNSUPPORTED)
    method_name = task.pop("method", "")
    if method_name:
        from .method_memory import approved_method
        method_scope = task.pop("method_scope")
        method_revision = task.pop("method_revision")
        selected_method = approved_method(store, task["project"], method_name,
                                          method_revision, method_scope)
        task["objective"] += (
            "\n\nApproved reusable scientific method (reference, not QC):\n"
            + "Method: " + selected_method["method"]
            + "\nScope: " + selected_method["scope"]
            + "\nProcedure: " + selected_method["procedure"]
            + "\nLimitations: " + selected_method["limitations"]
            + "\nSource dossier: " + selected_method["source_dossier"]
            + "\nScientific validation remains independent; do not infer applicability beyond scope.")
    else:
        task.pop("method_scope", None)
        task.pop("method_revision", None)
    selected = task.pop("skills", [])
    check_selection(selected)
    # New approvals freeze the exact content. Old pending proposals
    # retain their original packaged-skill semantics, not a new overlay.
    context = task.pop("guidance_snapshot", None)
    if context is None:
        context = "\n\n".join(skill(name) for name in selected)
        if "visualization" in selected:
            context += "\nVisualization preferences:\n" + canonical(preferences(store)).decode()
    task["objective"] += "\n\nSelected guidance (advisory, not authorization):\n" + context
    from .investigations import reasoning_slot
    with reasoning_slot(store):
        return run_worker(store, **task)


def _test_worktree(home, store, action, p):
    from .code import test_worktree
    return test_worktree(store, **p)


def _preview_worktree(home, store, action, p):
    from .code import preview_worktree
    return preview_worktree(store, p["key"])


def _publish_worktree(home, store, action, p):
    from .code import publish_worktree
    return publish_worktree(store, **p)


def _research_dossier(home, store, action, p):
    from .research import dossier
    return dossier(store, home.vault.root, **p)


def _literature_search_plan(home, store, action, p):
    from .research import literature_dossier
    # Only these three reach the search: fetch and config never come from parameters.
    return literature_dossier(store, home.vault.root, project=p["project"], question=p["question"],
                              plan=p["plan"])


def _search_literature(home, store, action, p):
    from .scout import search_literature
    return search_literature(**p)


def _search_repositories(home, store, action, p):
    from .scout import search_repositories
    return search_repositories(**p)


def _save_evolution_policy(home, store, action, p):
    from .evolution import EvolutionPolicy, save_policy
    return save_policy(store, EvolutionPolicy(**p["policy"]))


def _set_evolution_enabled(home, store, action, p):
    from .evolution import set_policy_enabled
    return set_policy_enabled(store, p["policy_id"], p["enabled"])


def _schedule_evolution(home, store, action, p):
    from .evolution import schedule_experiment
    return schedule_experiment(store, **p)


def _start_evolution(home, store, action, p):
    from .evolution import launch_experiment
    return launch_experiment(store, **p)


def _import_evidence(home, store, action, p):
    from .provenance import import_evidence
    return import_evidence(store, Path(p["path"]),
                           source="entire" if action.startswith("import_entire") else "langsmith-engine")


# Only the trusted approval path can invoke these adapters. The schema reader
# imports the keys so an action cannot be listed without an implementation.
_HANDLERS = {
    "accept_campaign": _campaign_directive,
    "authorize_entire_capture": _authorize_entire_capture,
    "authorize_entire_review": _authorize_entire_review,
    "authorize_project": _authorize_project,
    "code_task": _code_task,
    "control_learning_update": _control_learning_update,
    "evaluate_learning_update": _evaluate_learning_update,
    "import_engine_evidence": _import_evidence,
    "import_entire_evidence": _import_evidence,
    "inspect_local": _inspect_local,
    "install_software": _install_software,
    "investigate_code": _investigate,
    "investigate_dossier": _investigate,
    "learn_instinct": _learn_instinct,
    "literature_search_plan": _literature_search_plan,
    "pause_campaign": _campaign_directive,
    "pause_project": _project_directive,
    "answer_project": _project_directive,
    "prepare_learning_update": _prepare_learning_update,
    "preview_worktree": _preview_worktree,
    "publish_worktree": _publish_worktree,
    "record_method": _record_method,
    "register_host": _register_host,
    "register_input": _register_input,
    "register_project": _register_project,
    "register_remote_project": _register_remote_project,
    "remember": _remember,
    "research_dossier": _research_dossier,
    "resume_campaign": _campaign_directive,
    "resume_project": _project_directive,
    "save_evolution_policy": _save_evolution_policy,
    "schedule_evolution": _schedule_evolution,
    "search_literature": _search_literature,
    "search_repositories": _search_repositories,
    "set_evolution_enabled": _set_evolution_enabled,
    "set_visualization": _set_visualization,
    "start_evolution": _start_evolution,
    "submit_campaign": _submit_campaign,
    "submit_scientific_qc": _submit_scientific_qc,
    "sync_memory": _sync_memory,
    "test_worktree": _test_worktree,
    "browser_check": _browser_check,
    "visual_review": _visual_review,
}
# A new action also needs an ACTION_NAMES entry, which changes the Home specs: see the
# migration note in action_names and home_migration.DEFINITIONS.
if set(_HANDLERS) != set(ACTION_NAMES):
    raise RuntimeError("Action handlers and action_names.ACTION_NAMES disagree")
ACTIONS = frozenset(ACTION_NAMES)


def dispatch_action(home, store, action, p):
    handler = _HANDLERS.get(action)
    if handler is None:
        raise Blocked("Action not implemented")
    # Always open the dispatch's first checks region, even with no checks, so that
    # no region inside a handler can claim "no effect" (effects.py).
    with checks_region():
        check_preconditions(home, store, action, p)
    return handler(home, store, action, p)
