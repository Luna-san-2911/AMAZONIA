"""register_remote_project: Register a Git repository on a Remote as a project."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, Always, Memory
from ...action_defs.shared_memory import project_scope
from ...request_words import asks_to_register
from ...action_defs.shared_preflight import host_known
from ...action_defs.shared_outcome import repository


CONTRACT = {"host": "registered host ID", "project": "id", "directory": "authorized remote Git root"}


def dispatch(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    return remote.request("register_project", project=p["project"], directory=p["directory"])


ACTION = ActionDef(
    name="register_remote_project",
    effect_class="project-setup",
    never_auto=None,
    grant_condition=Always("the user's own message must ask for the registration"),
    requested_by=asks_to_register,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "project", "directory")),
    assess=repository,
    memory=Memory(scope=project_scope("register_remote_project"), event=("project", "registered")),
)
