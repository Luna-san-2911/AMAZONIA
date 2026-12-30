"""Handlers that serve several actions; each action folder imports the ones it uses."""

from __future__ import annotations

from pathlib import Path

from ..storage import Blocked


def campaign_directive(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    if action == "accept_campaign":
        return remote.request("accept", id=p["id"], fingerprint=p["fingerprint"], evidence=p["evidence"])
    return remote.request("resume" if action == "resume_campaign" else "pause", id=p["id"])


def project_directive(home, store, action, p):
    remote = home.remote_factory(home.host(p["host"]))
    if action == "answer_project":
        from ..remote_transport import RemoteCheckFailed

        try:
            return remote.request(
                "project_directive",
                project=p["project"],
                directive="answer",
                question=p["question"],
                answer=p["answer"],
            )
        except RemoteCheckFailed as exc:
            # An older Remote refuses the directive before any effect.
            if exc.reason == "rpc_rejected" and "Unsupported project directive" in str(exc):
                raise Blocked("The Remote is too old for answers; upgrade it") from exc
            raise
    return remote.request(
        "project_directive",
        project=p["project"],
        directive="pause" if action == "pause_project" else "resume",
    )


def evidence_import(home, store, action, p):
    from ..provenance import import_evidence

    return import_evidence(
        store, Path(p["path"]), source="entire" if action.startswith("import_entire") else "langsmith-engine"
    )


def investigate(home, store, action, p):
    from ..investigations import run_investigation

    return run_investigation(store, p)
