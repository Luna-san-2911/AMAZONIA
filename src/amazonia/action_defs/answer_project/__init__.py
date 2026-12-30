"""answer_project: Answer an open question of an authorized research project on its Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN
from ...storage import PreconditionFailed
from ...action_defs.shared_preflight import host_known


CONTRACT = {
    "host": "registered Remote ID",
    "project": "authorized research project ID",
    "question": "open question ID (q-...) from project status",
    "answer": "the researcher's own answer, 1-4000 characters; unblocks that question, never widens "
    "the grant",
}


def prepare(home, store, parameters, session):
    from ...project_answers import prepare as prepare_answer

    return prepare_answer(home, parameters)


def dispatch(home, store, action, p):
    from ...remote_transport import RemoteCheckFailed

    remote = home.remote_factory(home.host(p["host"]))
    try:
        return remote.request(
            "project_directive", project=p["project"], directive="answer",
            question=p["question"], answer=p["answer"],
        )
    except RemoteCheckFailed as exc:
        # An older Remote refuses the directive before any effect.
        if exc.reason == "rpc_rejected" and "Unsupported project directive" in str(exc):
            raise PreconditionFailed("The Remote is too old for answers; upgrade it") from exc
        raise


ACTION = ActionDef(
    name="answer_project",
    effect_class="cluster",
    never_auto=None,
    requested_by=ANY_TURN,
    contract=CONTRACT,
    preflight=host_known,
    dispatch=dispatch,
    params=Params(required=("host", "project", "question", "answer")),
    prepare=prepare,
)
