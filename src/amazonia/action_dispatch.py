"""Execute a previously fingerprint-approved operation.

This module has NO model-facing tools. The Actions control plane alone checks
trusted terminal approval and persists outcomes before calling this dispatcher.
Keep operational adapters here instead of growing the approval state machine.
"""
from __future__ import annotations

from pathlib import Path
from .models import Campaign, Resources
from .remote import Host
from .storage import Blocked, canonical, ident


def dispatch_action(home, store, action, p):
    from .code import register_project, preview_worktree, publish_worktree
    from .project_worker import run_worker
    from .scout import search_literature, search_repositories
    from .skills import set_preferences
    from .evolution import EvolutionPolicy, save_policy, engine_evidence
    from .remote import Remote
    if action == "authorize_project":
        from .project_authorization import ProjectGrant
        return home.authorize_project(ProjectGrant.load(p["grant"]), p["fingerprint"])
    if action in {"pause_project", "resume_project"}:
        return home.remote_factory(home.host(p["host"])).request(
            "project_directive", project=p["project"],
            directive="pause" if action == "pause_project" else "resume")
    if action == "authorize_entire_capture":
        project = ident(p["project"])
        store.put("entire_capture_permissions", project,
                  {"enabled": p["enabled"], "scope": "local Git coding sessions only"})
        return {"project": project, "enabled": p["enabled"],
                "note": "Entire agent hooks and manual checkpoint policy must be enabled separately"}
    if action == "register_host":
        return home.register_host(Host(**p["host"]), roots=p["roots"],
                                       resources=Resources(**p["resources"]),
                                       policy=p["policy"])
    if action == "register_project":
        return register_project(store, p["project"], p["directory"])
    if action == "register_remote_project":
        remote = home.remote_factory(home.host(p["host"]))
        return remote.request("register_project", project=p["project"],
                              directory=p["directory"])
    if action == "register_input":
        remote = home.remote_factory(home.host(p["host"]))
        return remote.request("register_input", key=p["key"], path=p["path"],
                              resources=p["resources"],
                              expected_sha256=p.get("expected_sha256"))
    if action == "submit_campaign":
        return home.submit(Campaign.load(p["contract"]),
                                approved_fingerprint=p["fingerprint"],
                                qc_plan=p.get("qc_plan"))
    if action == "authorize_entire_review":
        key = ident(p["project"])
        with store.transaction("entire-review"):
            store.put("entire_review_permissions", key,
                           {"enabled": p["enabled"],
                            "scope": "single_project_trail_and_findings"})
        return {"project": key, "enabled": p["enabled"]}
    if action == "submit_scientific_qc":
        remote = home.remote_factory(home.host(p["host"]))
        return remote.request("submit_qc", plan=p["plan"])
    if action in {"resume_campaign", "pause_campaign", "accept_campaign"}:
        remote = home.remote_factory(home.host(p["host"]))
        if action == "accept_campaign":
            return remote.request("accept", id=p["id"], fingerprint=p["fingerprint"],
                                  evidence=p["evidence"])
        return remote.request("resume" if action == "resume_campaign" else "pause", id=p["id"])
    if action == "sync_memory":
        return home.sync(p["host"], allowed_projects=set(p["projects"]))
    if action == "remember":
        return home.remember(p["project"], p["text"])
    if action == "set_visualization":
        return set_preferences(store, p["values"])
    if action == "install_software":
        from .software import install
        return install(store, p["recipe"])
    if action == "record_method":
        from .method_memory import record_method
        return record_method(store, home.vault.root, **p)
    if action == "learn_instinct":
        from .learning import apply_instinct
        return apply_instinct(home.vault, p)
    if action == "prepare_learning_update":
        from .learning_assets import create_update
        return create_update(store, p)
    if action == "evaluate_learning_update":
        from .learning_assets import evaluate_update
        return evaluate_update(store, p)
    if action == "control_learning_update":
        from .learning_assets import control_update
        return control_update(store, p)
    if action == "code_task":
        from .skills import skill, preferences
        task = dict(p)
        if task.pop('capture_entire', False):
            raise Blocked('Native Entire capture is not supported by this harness; review a local Trail instead')
        method_name = task.pop("method", "")
        if method_name:
            from .method_memory import reusable_method, scope_applies
            method_scope = task.pop("method_scope")
            method_revision = task.pop("method_revision")
            selected_method = reusable_method(store, task["project"], method_name,
                                              method_revision)
            if not scope_applies(selected_method["scope"], method_scope):
                raise Blocked("Method scope changed after approval")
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
        if not isinstance(selected, list) or len(selected) > 5:
            raise ValueError("Select at most five relevant skills")
        # New approvals freeze the exact content. Old pending proposals
        # retain their original packaged-skill semantics, not a new overlay.
        context = task.pop("guidance_snapshot", None)
        if context is None:
            context = "\n\n".join(skill(name) for name in selected)
            if "visualization" in selected:
                context += "\nVisualization preferences:\n" + canonical(preferences(store)).decode()
        task["objective"] += "\n\nSelected guidance (advisory, not authorization):\n" + context
        return run_worker(store, **task)
    if action == "test_worktree":
        from .code import test_worktree
        return test_worktree(store, **p)
    if action == "preview_worktree":
        return preview_worktree(store, p["key"])
    if action == "publish_worktree":
        return publish_worktree(store, **p)
    if action == "research_dossier":
        from .research import dossier
        return dossier(store, home.vault.root, **p)
    if action == "search_literature":
        return search_literature(**p)
    if action == "search_repositories":
        return search_repositories(**p)
    if action == "save_evolution_policy":
        return save_policy(store, EvolutionPolicy(**p["policy"]))
    if action == "set_evolution_enabled":
        from .evolution import set_policy_enabled
        return set_policy_enabled(store, p["policy_id"], p["enabled"])
    if action == "schedule_evolution":
        from .evolution import schedule_experiment
        return schedule_experiment(store, **p)
    if action == "start_evolution":
        from .evolution import launch_experiment
        return launch_experiment(store, **p)
    if action in {"import_engine_evidence", "import_entire_evidence"}:
        from .provenance import import_evidence
        return import_evidence(store, Path(p["path"]),
                               source="entire" if action.startswith("import_entire") else "langsmith-engine")
    raise Blocked("Action not implemented")
