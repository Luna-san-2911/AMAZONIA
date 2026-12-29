"""Read-only preconditions of approved actions, checked before the first effect.

The dispatcher runs these inside its single checks region (effects.py), before any
handler code. Each check repeats a refusal the effect phase would also reach, mostly
through a predicate shared with that phase, so preflight only moves that refusal ahead
of any effect. A check must not write, lock, create directories,
start a process, open a socket or database, or contact a Remote; a remote precondition
stays in the effect phase. "Failed before any effect" relies on that, and
tests/r38/test_r38_preflight_readonly.py exercises every entry of _CHECKS on one passing and
one failing parameter set under an audit hook. The effect ledger is only a backstop. The effect phase keeps its own checks,
so a race or a check left out here still raises there, after the region, and reconciles.
"""
from __future__ import annotations

from pathlib import Path

from .effects import require
from .storage import PreconditionFailed, digest, ident


def _host(home, store, p):
    require(home.host, p["host"])


def _refuse(problem):
    if problem:
        raise PreconditionFailed(problem)


def _directory(value, message):
    try:
        path = Path(value).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise PreconditionFailed(message) from exc
    return path


ENTIRE_CAPTURE_UNSUPPORTED = ("Native Entire capture is not supported by this harness; "
                              "review a local Trail instead")


def _model(store, p):
    # worker_models.approved_default without load_home's credential reads.
    from .onboarding import configured_model
    from .providers import parse_model
    model = p.get("model") or None
    if model:
        require(parse_model, model)
    selected = require(configured_model, store.root, model)
    if not selected:
        raise PreconditionFailed("Select a model with amazonia setup")
    require(parse_model, selected)


def _code_task(home, store, p):
    # The order of action_dispatch._code_task, then run_worker up to prepare_worktree. The
    # Docker probe, coding budget, reasoning slot and run_worker's ValueError stay there.
    if p.get("capture_entire", False):
        raise PreconditionFailed(ENTIRE_CAPTURE_UNSUPPORTED)
    if p.get("method", ""):
        from .method_memory import approved_method
        require(approved_method, store, p["project"], p["method"], p["method_revision"],
                p["method_scope"])
    from .skills import check_selection
    require(check_selection, p.get("skills", []))
    _model(store, p)
    from . import project_worker  # the exact function run_worker calls
    require(project_worker.verified_binary, store)  # hashes the binary: a read
    registered = store.get("projects", require(ident, p["project"]))
    if not registered:
        raise PreconditionFailed("Register the repository first")
    _directory(registered["path"], "The registered repository directory is unavailable")
    if not p.get("_resume"):
        _no_open_code_task(store, p)
        _no_new_objective_after_failure(store, p)
        from .worker_continuation import preflight as continuation_checks
        require(continuation_checks, store, p)  # Blocked, ValueError and ToolError all fail cleanly


def _no_new_objective_after_failure(store, p):
    """In one user turn, after a code_task on this worktree failed, a different objective waits for the user:
    the model reports the failure instead of trying something else."""
    own = store.get("proposals", ident(p["_proposal"])) if p.get("_proposal") else None
    if not isinstance(own, dict):
        return
    from .user_turn import turn_started
    since = turn_started(store, own["session"]) if own.get("session") else None
    if since is None:
        return
    from .resume_rules import code_work_id
    work = code_work_id(p)
    for other in store.items("proposals"):
        if not (isinstance(other, dict) and other.get("action") == "code_task" and
                other.get("session") == own.get("session") and
                other.get("id") != own.get("id") and
                other.get("status") in {"failed", "needs_reconciliation"}):
            continue
        failed_at = other.get("failed_at")
        started_at = other.get("started_at")
        failed_val = failed_at if isinstance(failed_at, (int, float)) else 0
        started_val = started_at if isinstance(started_at, (int, float)) else 0
        latest = max(failed_val, started_val)
        if latest < since:
            continue
        parameters = other.get("parameters") or {}
        try:
            same = code_work_id(parameters) == work
        except (KeyError, TypeError):
            continue
        if same and parameters.get("objective") != p.get("objective"):
            raise PreconditionFailed(f"code_task {other.get('id')} on this task_id failed in this user turn. "
                                     "Report that failure and what its result shows to the user, and wait "
                                     "for their reply before trying a different objective.")


def _no_open_code_task(store, p):
    """A fresh code_task never starts while another one on the same worktree is executing or
    needs reconciliation with a resumable checkpoint. A stuck (crashed), non-resumable one does
    not lock the label: a run still open is refused anyway by the worktree lock and by the
    worker record's own status (worker_continuation.check_next)."""
    from .resume_rules import code_checkpoint, code_work_id
    work = code_work_id(p)
    for other in store.items("proposals"):
        if (not isinstance(other, dict) or other.get("action") != "code_task"
                or other.get("id") == p.get("_proposal") or other.get("status") not in {
                    "executing", "needs_reconciliation"}):
            continue
        if require(code_checkpoint, store, other) is None:
            continue
        try:
            same = code_work_id(other["parameters"]) == work
        except (KeyError, TypeError):
            continue
        if same:
            raise PreconditionFailed(f"code_task proposal {other.get('id')} on worktree {work} is "
                                     f"{other['status']}. Finish it in the terminal first: /resume {other.get('id')} "
                                     "in chat (`amazonia sessions` lists the chats and their proposals), settle it with "
                                     f"`amazonia code-task accept|abandon {other.get('id')}`, "
                                     "or use a new task_id")


WORKTREE_UNAVAILABLE = "The recorded worktree directory is unavailable; inspect the worktree record"


def _worktree(home, store, p):
    record = store.get("worktrees", require(ident, p["key"]))
    if not record:
        raise PreconditionFailed("Unknown worktree")
    return record


def _test_worktree(home, store, p):
    record = _worktree(home, store, p)
    from .code import check_test_request
    require(check_test_request, p["argv"], p.get("timeout", 300))
    _directory(record["path"], WORKTREE_UNAVAILABLE)


def _review_worktree(home, store, p):
    _directory(_worktree(home, store, p)["path"], WORKTREE_UNAVAILABLE)


def _register_project(home, store, p):
    require(ident, p["project"])
    path = _directory(p["directory"], "The project directory does not exist")
    if not path.is_dir():
        raise PreconditionFailed("Register the root of an existing Git repository")
    old = store.get("projects", p["project"])
    if old and old["path"] != str(path):
        raise PreconditionFailed("Project path already registered")


def _register_host(home, store, p):
    from .models import Resources
    from .remote import Host
    require(lambda: (Host(**p["host"]), Resources(**p["resources"])))


def _submit_campaign(home, store, p):
    from .models import Campaign
    campaign = require(Campaign.load, p["contract"])
    if campaign.fingerprint != p["fingerprint"]:
        raise PreconditionFailed("Approval does not match exact campaign")
    require(home.host, campaign.host)
    quality = p.get("qc_plan")
    if quality is not None:
        from .scientific_qc import QCPlan
        plan = require(QCPlan.load, quality)
        if plan.campaign != campaign.id or plan.fingerprint != campaign.fingerprint:
            raise PreconditionFailed("QC requirements differ from the approved campaign")
    from .home import campaign_conflict
    _refuse(campaign_conflict(store, campaign, quality))


def _authorize_project(home, store, p):
    from .project_authorization import ProjectGrant, authorization_conflict
    grant = require(ProjectGrant.load, p["grant"])
    if grant.fingerprint != p["fingerprint"]:
        raise PreconditionFailed("Project authorization fingerprint mismatch")
    require(home.host, grant.host)
    _refuse(authorization_conflict(store, grant, p["fingerprint"]))


def _investigate(home, store, p):
    prior = store.get("investigation_batches", require(ident, p["batch_id"]), {})
    if prior and prior["binding"] != digest(p):
        raise PreconditionFailed("Investigation batch contract changed; choose a new batch ID")


def _browser_check(home, store, p):
    from .browser_check import approved_files, browser_runtime
    require(browser_runtime)
    require(approved_files, store, p)


def _import_evidence(home, store, p):
    path = _directory(p["path"], "The approved evidence file does not exist")
    if not path.is_file() or path.stat().st_size > 500_000:
        raise PreconditionFailed("Expected a bounded exported JSON evidence file")


def _install_software(home, store, p):
    from .software import normalize
    require(normalize, p["recipe"])


def _record_method(home, store, p):
    from .method_memory import validate_method_request
    require(validate_method_request, store, p)


def _unchanged(prepare, prepared, dropped, message, store):
    if require(prepare, store, {k: v for k, v in prepared.items() if k not in dropped}) != prepared:
        raise PreconditionFailed(message)


def _learn_instinct(home, store, p):
    from .learning import prepare_instinct
    _unchanged(prepare_instinct, p, {"evidence_digest"}, "Learning evidence changed after approval", store)


def _prepare_learning_update(home, store, p):
    from .learning_assets import prepare_update
    _unchanged(prepare_update, p, {"path", "packaged_sha256", "instinct_revisions"},
               "Asset or instinct revision changed after approval", store)
    if store.get("learning_updates", "u-" + digest(p)[:40]):
        raise PreconditionFailed("Candidate already recorded; inspect the existing update")


def _evaluate_learning_update(home, store, p):
    from .learning_assets import prepare_evaluation
    _unchanged(prepare_evaluation, p, {"candidate_sha256", "case_digest"},
               "Evaluation changed after approval", store)


def _control_learning_update(home, store, p):
    from .skill_overlays import _record
    if set(p) != {"update", "operation"} or p["operation"] not in {"activate", "rollback"}:
        raise PreconditionFailed("Select activate or rollback for one update")
    require(_record, store, p["update"])


def _save_evolution_policy(home, store, p):
    from dataclasses import asdict
    from .evolution import EvolutionPolicy
    policy = require(lambda: EvolutionPolicy(**p["policy"]))
    old = store.get("evolution_policies", policy.id, {})
    if old and old["policy"] != asdict(policy):
        raise PreconditionFailed("Evolution policy ID is immutable; create a new approved policy")


def _set_evolution_enabled(home, store, p):
    record = store.get("evolution_policies", require(ident, p["policy_id"]))
    if type(p["enabled"]) is not bool:
        raise PreconditionFailed("Evolution enable/disable must be an explicit boolean")
    if not record:
        raise PreconditionFailed("Unknown evolution policy")
    if p["enabled"] and not record["policy"]["enabled"]:
        raise PreconditionFailed("An originally disabled policy requires a newly approved policy")


def _active_policy(paused):
    def check(home, store, p):
        from .evolution import EvolutionPolicy, policy_active
        record = store.get("evolution_policies", require(ident, p["policy_id"]))
        if not record:
            raise PreconditionFailed("Unknown evolution policy")
        if not policy_active(store, require(lambda: EvolutionPolicy(**record["policy"]))):
            raise PreconditionFailed(paused)
    return check


def _set_visualization(home, store, p):
    from .skills import VISUAL_PREFERENCES
    if not set(p["values"]) <= VISUAL_PREFERENCES:
        raise PreconditionFailed("Unknown visualization preference")


def _research_dossier(home, store, p):
    from .research import dossier_request
    require(lambda: dossier_request(**p))


def _literature_search_plan(home, store, p):
    # No network: bounds, then the registered project. The plan's own validation is shared with
    # research.literature_dossier_request, which the effect phase repeats.
    from .research import literature_dossier_request
    if set(p) != {"project", "question", "plan"}:
        raise PreconditionFailed("Parameters must be exactly project, question and plan")
    require(literature_dossier_request, **p)
    if not store.get("projects", p["project"]):
        raise PreconditionFailed("Unknown registered project")


def _search(kind):
    def check(home, store, p):
        from .scout import check_query
        require(check_query, kind, p["query"], p.get("limit", 8))
    return check


# Actions left out have no local check before their first effect, or only Remote checks.
def _inspect_local(home, store, p):
    from .local_inspection import locate
    require(locate, store, p)


_CHECKS = {
    "accept_campaign": _host,
    "authorize_project": _authorize_project,
    "browser_check": _browser_check,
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
    "pause_campaign": _host,
    "pause_project": _host,
    "answer_project": _host,
    "prepare_learning_update": _prepare_learning_update,
    "preview_worktree": _review_worktree,
    "publish_worktree": _review_worktree,
    "record_method": _record_method,
    "register_host": _register_host,
    "register_input": _host,
    "register_project": _register_project,
    "register_remote_project": _host,
    "research_dossier": _research_dossier,
    "resume_campaign": _host,
    "resume_project": _host,
    "save_evolution_policy": _save_evolution_policy,
    "schedule_evolution": _active_policy("Evolution policy disabled or paused"),
    "search_literature": _search("literature"),
    "search_repositories": _search("repositories"),
    "set_evolution_enabled": _set_evolution_enabled,
    "set_visualization": _set_visualization,
    "start_evolution": _active_policy("Evolution policy is disabled or paused"),
    "submit_campaign": _submit_campaign,
    "submit_scientific_qc": _host,
    "sync_memory": _host,
    "test_worktree": _test_worktree,
}


def check_preconditions(home, store, action, p):
    check = _CHECKS.get(action)
    if check is not None:
        check(home, store, p)
