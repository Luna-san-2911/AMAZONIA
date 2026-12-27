"""The researcher's answer to a project's open scientific question (R38 P5.3).

A project owner asks with request_scientific_decision and stops in `waiting_science`.
The answer arrives only through the authenticated Home RPC after a trusted terminal
approval. It targets one open question by ID, is stored as a researcher event the owner
sees as untrusted researcher text, and unblocks that question only: the approved grant,
its fingerprint and every approved campaign stay exactly as they were.
"""
from __future__ import annotations

import re
import time
import unicodedata

from .project_authorization import TERMINAL, open_question
from .project_events import _record_event
from .project_owners import _load, launch_project
from .storage import Blocked, Store, digest

ANSWER_LIMIT = 4000
QUESTION_ID = re.compile(r"q-[0-9a-f]{20}")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
AUTHORITY = ("Researcher answer to one question; the approved grant, its fingerprint and its "
             "scope are unchanged. A method or scope change still needs a new grant.")


def clean_answer(text) -> str:
    """Bounded single researcher answer; refuses terminal control characters."""
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > ANSWER_LIMIT:
        raise ValueError(f"Provide a researcher answer of 1-{ANSWER_LIMIT} characters")
    if _CONTROL.search(text) or any(unicodedata.category(c) in {"Cf", "Zl", "Zp"} for c in text):
        raise ValueError("The researcher answer contains control or invisible formatting characters")
    return text.strip()


def check_question_id(value) -> str:
    if not isinstance(value, str) or not QUESTION_ID.fullmatch(value):
        raise ValueError("Give the open question ID from project status (q-...)")
    return value


def prepare(home, parameters: dict) -> dict:
    """Home-side proposal check; the Remote decides whether the question is still open."""
    from .storage import ident
    if set(parameters) != {"host", "project", "question", "answer"}:
        raise ValueError("Specify the Remote host, project, open question ID and answer")
    home.host(ident(parameters["host"]))
    return {"host": parameters["host"], "project": ident(parameters["project"]),
            "question": check_question_id(parameters["question"]),
            "answer": clean_answer(parameters["answer"])}


def answer(store: Store, project: str, question: str, text, *, scheduler=None) -> dict:
    """Record the answer, publish it as an event, then unblock the owner.

    The answer record is written first. A retry after an interruption completes the same
    answer; a different answer to an answered question is refused.
    """
    question, text = check_question_id(question), clean_answer(text)
    grant = _load(store, project)
    lock = "autonomous-project-" + digest(grant.id)[:24]
    with store.transaction(lock):
        row = store.get("autonomous_projects", grant.id)
        if row["status"] in TERMINAL:
            raise Blocked("The project is finished; it has no open question to answer")
        existing = store.get("researcher_answers", question)
        current = open_question(row)
        if (existing and existing["text"] == text and not existing.get("superseded")
                and row.get("answered") == question):
            # Retry after the flip: the same answer, the same result; launch is idempotent.
            return _result(store, grant, question, scheduler)
        if existing and not (current and current["id"] == question and existing["text"] == text
                             and not existing.get("superseded")):
            raise Blocked("This question is already answered")
        if not current or current["id"] != question:
            raise Blocked("No open question with this ID; check project status")
        record = existing or {"question": question, "project": grant.id,
                              "question_text": current["text"], "text": text,
                              "by": "researcher", "drafted_by": "model",
                              "approved_by": "researcher", "via": "trusted Home terminal approval",
                              "answered_at": time.time()}
        store.put("researcher_answers", question, record)
    generation = row.get("resume_generation", 0) + 1
    _record_event(store, grant, "researcher_answered", {
        "question": question, "from": "researcher", "generation": generation,
        "answer": {"untrusted_researcher_text": record["text"]}, "authority": AUTHORITY})
    with store.transaction(lock):
        row = store.get("autonomous_projects", grant.id)
        current = open_question(row)
        if current and current["id"] == question:
            row.update(status="authorized", decision="", resume_generation=generation,
                       answered=question, updated_at=time.time())
            row.pop("plan_review_at", None)
            row.pop("reason", None)
            store.put("autonomous_projects", grant.id, row)
    return _result(store, grant, question, scheduler)


def _result(store, grant, question, scheduler):
    return {"id": grant.id, "question": question, "status": "answered",
            "controller": launch_project(store, grant.id, scheduler=scheduler)}


def supersede(store: Store, row: dict) -> None:
    """Resume ends the open question; an answer that never unblocked it is superseded."""
    current = open_question(row)
    record = current and store.get("researcher_answers", current["id"])
    if record and not record.get("superseded"):
        store.put("researcher_answers", current["id"], {**record, "superseded": "resume"})
