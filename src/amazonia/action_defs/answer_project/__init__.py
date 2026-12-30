"""answer_project: Answer an open question of an authorized research project on its Remote."""

from __future__ import annotations

from ...action_defs.definition import ActionDef, Params, ANY_TURN, Untracked
from ...storage import PreconditionFailed
from ...action_defs.shared_preflight import host_known


CONTRACT = {
    "host": "registered Remote ID",
    "project": "authorized research project ID",
    "question": "open question ID (q-...) from project status",
    "answer": "the researcher's own answer, 1-4000 characters; unblocks that question, never widens "
    "the grant",
}


def summary(p, record):
    import json
    rows = []
    rows += [f"Remote/project: {p['host']} / {p['project']}",
             f"Open question: {p['question']}",
             "Researcher answer (in full): " + json.dumps(p["answer"], ensure_ascii=False),
             "Drafted by the assistant; approving makes it your answer.",
             "Unblocks only this question. The approved grant, its fingerprint and scope are unchanged."]
    return rows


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
    summary=summary,
    params=Params(required=("host", "project", "question", "answer")),
    prepare=prepare,
    memory=Untracked("the Remote project records its own answers"),
)
