"""register_project: Register the root of a local Git repository as a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, Memory
from ...action_defs.shared_memory import project_scope
from ...request_words import asks_to_register
from ...action_defs.shared_preflight import directory
from ...action_defs.shared_outcome import repository
from ...effects import require
from ...storage import PreconditionFailed, ident


CONTRACT = {"project": "id", "directory": "existing git root"}


def preflight(home, store, p):
    require(ident, p["project"])
    path = directory(p["directory"], "The project directory does not exist")
    if not path.is_dir():
        raise PreconditionFailed("Register the root of an existing Git repository")
    old = store.get("projects", p["project"])
    if old and old["path"] != str(path):
        raise PreconditionFailed("Project path already registered")


def dispatch(home, store, action, p):
    from ...code import register_project

    return register_project(store, p["project"], p["directory"])


ACTION = ActionDef(
    name="register_project",
    effect_class="project-setup",
    never_auto=None,
    grant_condition=Always("the user's own message must ask for the registration"),
    requested_by=asks_to_register,
    plan_evidence=True,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    params=Params(required=("project", "directory")),
    assess=repository,
    memory=Memory(scope=project_scope("project"), event=("project", "registered")),
)
