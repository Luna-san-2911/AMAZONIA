"""install_software: Install a normalized software recipe on Home."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...effects import require


CONTRACT = {"recipe": "normalized software_plan recipe; Home only"}


def summary(p, record):
    import json
    rows = []
    recipe = p["recipe"]
    rows += [f"Backend: {recipe['backend']}",
             f"Walltime limit: {recipe['timeout']} seconds",
             "Target: new isolated Home software environment",
             "Sources: " + (", ".join(recipe["packages"]) if recipe["backend"] == "conda" else recipe["image"])]
    for test in recipe["tests"]:
        rows.append("    Smoke test: " + json.dumps(test))
    rows.append("Third-party installation executes code; site policy and trust must be reviewed.")
    return rows


def preflight(home, store, p):
    from ...software import normalize

    require(normalize, p["recipe"])


def dispatch(home, store, action, p):
    from ...software import install

    return install(store, p["recipe"])


def prepare(home, store, parameters, session):
    from ...software import normalize

    return {"recipe": normalize(parameters["recipe"])}


def assess(params, result):
    from ...outcomes import software_record

    return software_record(result)


ACTION = ActionDef(
    name="install_software",
    effect_class="local-exec",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=preflight,
    dispatch=dispatch,
    summary=summary,
    params=Params(required=("recipe",)),
    assess=assess,
    prepare=prepare,
)
