"""One `/resume` for every kind of unfinished work in this chat; the old commands are aliases.

`/resume` with no argument finds the candidates by store reads only, using the rules in
`resume_rules` that the resuming functions apply themselves:

1. an unfinished SSH check (blocked or running): `verify_ssh(resume=True)`
2. the model turn, unfinished or interrupted before any recorded effect: `agent.turn(None)`
3. approved coding tasks at a safe worker checkpoint: `Actions.resume_code`
4. approved investigations that have not settled: `Actions.resume_investigation`

That is also the order of precedence wherever the operator does not choose: the numbered
list and the banner's hint put an SSH check before the turn, as `/resume` always did.
Coding tasks follow, then investigations, each the most recently started first.

A single SSH check or turn is named in one line and run, as before. Several candidates are
listed by number; in a terminal the operator types a number or `none`, and any other answer
resumes nothing. Without a terminal the list is shown and nothing runs. An approved coding
task or investigation never runs from a bare `/resume` without the operator naming it: it
needs `/resume <id>`, or a y/N confirmation in a terminal that names the ID and warns that
resuming may repeat an effect already recorded as uncertain.

Nothing is written before that choice. The chosen item still goes through its own function,
which checks again, so a record that changed in the meantime is refused there. A saved turn
that this release cannot run (session_status: saved under another definition and not
migratable, or in flight under an old one) is not offered: it is listed with the
`amazonia sessions --archive` hint, since `agent.turn` would refuse it before any step. A turn
step that may have acted is never offered. It is listed with `/work` and the way out of a changed binding, next to a stopped
turn and every proposal still executing or needing reconciliation that cannot resume.
Displayed record values pass through `clean`, one printable line each.

`/resume <id>` takes a proposal ID and passes it to `resume_code` or `resume_investigation`,
whose refusals are shown unchanged. It also takes the SSH alias or turn ID from the list.
Aliases, unchanged: `/resume-turn`, `/resume-code <id>`, `/resume-investigation <id>`.
"""
from __future__ import annotations

import sys

from . import resume_rules as rules
from .banner_text import clean, state_flag
from .chat_banner import checkpoint_key, stopped
from .chat_display import _acknowledge_behavior, _display_turn, render
from .readable_outputs import when
from .session_registry import predecessor_proposals, uncertain_predecessors
from .storage import Blocked, ident
from .verification import describe_ssh_verification, verify_ssh

KINDS = {"ssh": "SSH check", "turn": "model turn", "code": "coding task", "investigation": "investigation",
         "code_task": "coding task", **dict.fromkeys(rules.INVESTIGATIONS, "investigation")}
ORDER = ("ssh", "turn", "code", "investigation")  # precedence; see the module docstring
DIRECT = frozenset({"ssh", "turn"})  # run without a confirmation when they are the only candidate
SHOWN = 10  # reconciliation rows listed before "and N more"


def _check_ssh(home, session, alias, terminal, *, resume=False):
    def progress(stage, alias):
        if stage == "connection":
            terminal.line(f"Connecting to SSH profile {alias}...", style="dim")
        else:
            terminal.line("SSH authenticated. Checking pinned Remote readiness...", style="dim")

    receipt = verify_ssh(home, session, alias, resume=resume, progress=progress)
    for line in describe_ssh_verification(receipt):
        terminal.line(line)


def _modified(store, category, key):
    try:
        return store.path(category, key).stat().st_mtime
    except (OSError, ValueError):
        return None


def _age(value):
    shown = when(value)
    return shown[1] if shown else "age unknown"


def _proposal(store, rec):
    """(kind, state) when the resume function would continue this proposal, else (None, why)."""
    try:
        if not rules.intact(rec):
            return None, "changed since approval"
        if rules.code_interrupted(rec):
            checkpoint = rules.code_checkpoint(store, rec)
            if checkpoint and (seconds := rules.walltime_exhausted(store, rec)) is not None:
                return None, f"used all of its approved walltime ({seconds} s)"
            if checkpoint:
                return "code", f"{rec['status']}, checkpoint {checkpoint}"
            return None, "no safe coding checkpoint"
        if rules.investigation_accepted(rec) and not rules.investigation_settled(rec):
            batch = rec.get("result", {}).get("status")
            return "investigation", rec["status"] + (f", batch {batch}" if batch else "")
    except (KeyError, TypeError, AttributeError, ValueError):
        return None, "unreadable record"
    return None, None


def _unresolved(rec, detail):
    """The reconciliation text for a proposal that is not offered, or None when it is settled."""
    status = rec.get("status")
    if status == "needs_reconciliation":
        return "needs reconciliation" + (f", {detail}" if detail else "")
    if status == "executing":
        return "executing: may still be running or was interrupted" + (f"; {detail}" if detail else "")
    return None


def _predecessors(store, session, attention):
    """An archived chat under this name whose last step may have had an effect."""
    from .archive_text import reconcile_hint
    from .session_status import ARCHIVE
    for archive_id in uncertain_predecessors(store, session):
        entry = store.get(ARCHIVE, archive_id) or {"archive_id": archive_id}
        attention.append({"kind": "turn", "id": archive_id, "command": None, "state": (
            f"archived chat {archive_id}: its last step may have had an effect. To reconcile it, "
            + reconcile_hint(entry, session))})


def _when(rec):
    value = rec.get("started_at") or rec.get("created_at")
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else 0.0


def _cannot_run(store, session, key):
    """The migration status of a saved turn this release refuses before any step, else None."""
    from .session_status import CURRENT_IN_FLIGHT, RUNNABLE, context, migration_status
    model = (store.get("interactive_sessions", session) or {}).get("model")
    if not isinstance(model, str):
        return None
    try:
        found = migration_status(store, model, key, context(store))
    except (Blocked, OSError, ValueError, KeyError, TypeError):
        return None
    return None if found in RUNNABLE | CURRENT_IN_FLIGHT | {"unverifiable"} else found


def _turn(store, session, egin_session, found, attention):
    key = checkpoint_key(store, session, egin_session)
    state, kind = rules.checkpoint_turn(store, key)
    status = _cannot_run(store, session, key) if kind in rules.RESUMABLE_TURN | {"uncertain"} else None
    if status:
        from .session_status import next_step
        hint = f"saved under a definition this release cannot run ({status}): " + next_step(status, session)
    if status and kind in rules.RESUMABLE_TURN:
        # agent.turn would refuse it before any step (DefinitionChanged), so it is not offered.
        attention.append({"kind": "turn", "id": key, "command": None, "state": hint})
    elif kind in rules.RESUMABLE_TURN:
        found.append({"kind": "turn", "id": key, "at": _modified(store, "egin_sessions", key),
                      "state": "unfinished" if kind == "unfinished" else "interrupted before any recorded effect"})
    elif kind == "uncertain":
        attention.append({"kind": "turn", "id": key, "command": "/work", "state": (
            "last step may have had an effect; do not retry. If the Egin binding changed, use the pinned "
            f"version or start a new chat with amazonia chat --new-session{state_flag(store)}"
            + (". This turn was " + hint if status else ""))})
    elif kind == "stopped":
        attention.append({"kind": "turn", "id": key, "command": None, "state": stopped(store, state)})
    elif kind == "blocked":
        attention.append({"kind": "turn", "id": key, "command": "/work",
                          "state": "last turn blocked by a failed tool"})


def survey(store, session, egin_session=None):
    """(candidates, needs attention) for this chat, in precedence order. Reads only."""
    found, attention = [], []
    saved = store.get("ssh_verification", ident(session))
    if rules.ssh_unfinished(saved):
        stage = f" at {saved['stage']}" if saved.get("stage") else ""
        found.append({"kind": "ssh", "id": saved.get("alias"), "state": saved["status"] + stage,
                      "at": saved.get("observed_at")})
    _turn(store, session, egin_session, found, attention)
    _predecessors(store, session, attention)
    rows = [rec for rec in store.items("proposals") if isinstance(rec, dict) and rec.get("session") == session]
    rows.sort(key=_when, reverse=True)
    archived = predecessor_proposals(store, session)
    for rec in rows:
        kind, detail = _proposal(store, rec)
        if rec.get("id") in archived and (kind or _unresolved(rec, detail)):
            # Never resumed from this chat: it belongs to an archived chat under the name.
            attention.append({"kind": rec.get("action"), "id": rec.get("id"), "command": f"/work {rec.get('id')}",
                              "state": f"from archived chat {archived[rec['id']]}: "
                                       + (_unresolved(rec, detail) or f"{rec.get('status')}, {detail}")})
        elif kind:
            found.append({"kind": kind, "id": rec["id"], "state": detail, "status": rec["status"],
                          "at": rec.get("started_at")})
        elif text := _unresolved(rec, detail):
            if rec.get("action") == "code_task":
                text += f"; settle it with amazonia code-task accept|abandon {rec.get('id')}"
            attention.append({"kind": rec.get("action"), "id": rec.get("id"),
                              "command": f"/work {rec.get('id')}", "state": text})
    found.sort(key=lambda row: ORDER.index(row["kind"]))  # stable: newest first within a kind
    return found, attention


def candidates(store, session, egin_session=None):
    return survey(store, session, egin_session)[0]


def _text(value, limit):
    """One printable line; the banner's '  |  ' separators survive the folding."""
    return "  |  ".join(clean(part, limit) for part in str(value).split("  |  "))


def _label(row):
    return f"{KINDS.get(row['kind']) or clean(row['kind'], 24)} {clean(row['id'], 60)}"


def _summary(row):
    return f"{_label(row)}  |  {clean(row['state'], 100)}  |  {_age(row['at'])}"


def _show_attention(terminal, attention):
    if not attention:
        return
    terminal.line("Needs attention, not resumable here (never retried automatically):", style="yellow")
    for row in attention[:SHOWN]:
        command = f"  |  {clean(row['command'], 60)}" if row["command"] else ""
        terminal.line(f"  {_label(row)}: {_text(row['state'], 240)}{command}")
    if len(attention) > SHOWN:
        terminal.line(f"  and {len(attention) - SHOWN} more  |  /work")


def _interactive():
    try:
        return bool(sys.stdin and sys.stdin.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def _ask(prompt):
    try:
        return input(prompt).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return ""


def _choose(terminal, found):
    terminal.line("Resumable work in this session:", style="bold green")
    for number, row in enumerate(found, 1):
        terminal.line(f"  {number}. {KINDS[row['kind']]:<14} {clean(row['id'], 60)}  |  "
                      f"{clean(row['state'], 100)}  |  {_age(row['at'])}")
    if not _interactive():
        terminal.line("Nothing resumed: not an interactive terminal. Type /resume <id> with an ID above.",
                      style="dim")
        return None
    answer = _ask(f"Resume which? Type 1-{len(found)} or none: ")
    if answer.isdigit() and 1 <= int(answer) <= len(found):
        return found[int(answer) - 1]
    terminal.line("Nothing resumed." if answer in {"", "none"}
                  else f"Nothing resumed: type a number from 1 to {len(found)} or none.", style="dim")
    return None


def _confirm(terminal, row):
    """An approved proposal resumes from a bare /resume only after a y in a terminal."""
    key = clean(row["id"], 60)
    if not _interactive():
        terminal.line(f"Nothing resumed: an approved {KINDS[row['kind']]} resumes only with "
                      f"/resume {key} or a confirmation in an interactive terminal.", style="dim")
        return None
    warning = (f"Its last attempt is recorded as {clean(row['status'], 30)}; resuming may repeat an effect "
               "that is already recorded as uncertain (/work " + key + " shows it). "
               if row["status"] in rules.CODE_INTERRUPTED else "")
    if _ask(f"Resume {_label(row)}? {warning}Type y to resume [y/N]: ") in {"y", "yes"}:
        return row
    terminal.line("Nothing resumed.", style="dim")
    return None


def _run(row, home, session, terminal, actions, agent):
    if row["kind"] == "ssh":
        _check_ssh(home, session, row["id"], terminal, resume=True)
    elif row["kind"] == "turn":
        _resume_turn(home, session, terminal, actions, agent)
    elif row["kind"] == "code":
        _resume_code(row["id"], session, terminal, actions)
    else:
        _resume_investigation(row["id"], session, terminal, actions)


def _resume_turn(home, session, terminal, actions, agent):
    from .note_session import resumed_receipt
    with terminal.activity("Loading the turn checkpoint") as progress:
        reply = agent.turn(None, renew_exhausted=True, progress=progress)
    _acknowledge_behavior(home, session, resumed_receipt(home.store, getattr(agent, "session", None)))
    _display_turn(home, session, reply, getattr(agent, "_memory_receipt", None), actions, terminal)


def _resume_code(key, session, terminal, actions):
    from .egin_runtime import TurnBudgetExhausted
    try:
        with terminal.activity("Recovering approved code verification"):
            result = actions.resume_code(key, session)
    except TurnBudgetExhausted:
        terminal.line(f"/resume {clean(key, 60)} grants one more bounded slice. To stop instead, run "
                      f"amazonia code-task accept|abandon {clean(key, 60)} in a terminal.", style="dim")
        raise
    terminal.json(render(result))


def _resume_investigation(key, session, terminal, actions):
    with terminal.activity("Resuming approved investigations"):
        result = actions.resume_investigation(key, session)
    terminal.json(render(result))


def _select(home, session, egin_session, terminal, actions, agent):
    found, attention = survey(home.store, session, egin_session)
    _show_attention(terminal, attention)
    if not found:
        terminal.line("Nothing to resume in this session.")
        return
    if len(found) == 1 and found[0]["kind"] in DIRECT:
        row = found[0]
        terminal.line(f"Resuming {_label(row)} ({clean(row['state'], 100)}, {_age(row['at'])}).")
    elif len(found) == 1:
        terminal.line("Resumable: " + _summary(found[0]))
        row = _confirm(terminal, found[0])
    else:
        row = _choose(terminal, found)
        if row and row["kind"] not in DIRECT:
            row = _confirm(terminal, row)
    if row:
        _run(row, home, session, terminal, actions, agent)


def _by_id(key, home, session, egin_session, terminal, actions, agent):
    try:
        ident(key)
    except ValueError:
        terminal.line(f"Nothing to resume with id {clean(key, 60)}. /resume lists what can be resumed.")
        return
    if home.store.get("proposals", key) is not None:
        # An explicit proposal ID is the operator's choice; its resume function decides.
        rec = actions.get(key, session)  # unknown in this conversation or changed: refused here
        if rec["action"] == "code_task":
            _resume_code(key, session, terminal, actions)
        elif rec["action"] in rules.INVESTIGATIONS:
            _resume_investigation(key, session, terminal, actions)
        else:
            shown = clean(key, 96)
            terminal.line(f"{clean(rec['action'], 40)} {shown} cannot be resumed; only coding tasks and "
                          f"investigations resume. /work {shown} shows it.")
        return
    found, attention = survey(home.store, session, egin_session)
    row = next((row for row in found if row["id"] == key), None)
    if row:
        terminal.line(f"Resuming {_label(row)} ({clean(row['state'], 100)}, {_age(row['at'])}).")
        _run(row, home, session, terminal, actions, agent)
        return
    note = [row for row in attention if row["id"] == key]
    if note:
        _show_attention(terminal, note)
        return
    terminal.line(f"Nothing to resume with id {clean(key, 96)}. /resume lists what can be resumed.")


def command(user, home, session, egin_session, terminal, actions, agent):
    """Handle /resume and its aliases; False for any other input."""
    if user == "/resume":
        _select(home, session, egin_session, terminal, actions, agent)
    elif user == "/resume-turn":
        _resume_turn(home, session, terminal, actions, agent)
    elif user.startswith("/resume-code "):
        _resume_code(user.split(maxsplit=1)[1], session, terminal, actions)
    elif user.startswith("/resume-investigation "):
        _resume_investigation(user.split(maxsplit=1)[1], session, terminal, actions)
    elif user.startswith("/resume "):
        _by_id(user.split(maxsplit=1)[1], home, session, egin_session, terminal, actions, agent)
    else:
        return False
    return True
