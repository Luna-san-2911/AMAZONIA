"""R39 F2.2: per-class grants, the generalisation of the local inspection grant.

A grant lets a fresh proposal in a granted, non-floor effect class (action_effects) run right
after `propose`, through `Actions.execute` with the same fingerprint and receipt as a terminal
y/N. Inside execute's approvals transaction, after the F1.5 expiry check, the grant is checked
again (`_gate`) and `approved_under: {grant, digest}` is written with pending -> executing.
A refusal there leaves the proposal pending with no `approved_under`: it waits for a y/N.

- Only the trusted terminal writes grants: `amazonia autonomy grant --class ...` (`cli`).
  Chat `/auto` and `/mode` only explain the command (`EXPLAIN`); the model never grants.
- Records live in the Home store collection `action_grants`, one per grant: classes, a
  session binding (one AMAZONIA session or every session), creation time, expiry (default 30
  days, at most 90), the effect-table digest and a record digest. The digest detects damage
  or a hand edit; it is not a signature: the state directory is the trust boundary. A grant
  made under another effect table (action_effects.table_digest) is stale and not honoured.
- Never auto-run: floor classes, unknown actions and action_effects.NEVER_AUTO, even from a
  hand-edited record. grant_conditions adds execution-time checks (free model route, offline
  test sandbox, and for `egress-query` (F2.3) a conservative check of every outgoing query).
- F2.3 taint: once an egress-query action has run in a user turn (user_turn.tainted, its own record), nothing
  auto-runs in that session until the next user message; proposals wait for a y/N.
- `project-setup`: only register_project and register_remote_project can auto-run, and only
  after the F1.4 request gate at propose.
- At most user_turn.AUTO_RUNS_PER_TURN auto-runs per user turn per session; only
  user_turn.CAP_EXEMPT (inspect_local) is not counted (F3.4).
- Home only. Remotes have no proposals; nothing here is sent by `Home.sync` or any Remote
  request, and the grant collection is not part of any export.
- Legacy `/mode inspect` records (autonomy.local_inspection_grant) are honoured until they
  expire, as a `read` grant restricted to `inspect_local` in their session; /mode inspect
  no longer writes one.
"""
from __future__ import annotations

import secrets
import time

from . import autonomy
from .action_effects import CLASSES, FLOOR, NEVER_AUTO, effect_class, is_floor, table_digest
from .storage import Blocked, digest
from .tool_errors import ToolError

COLLECTION = "action_grants"
DEFAULT_DAYS, MAX_DAYS = 30, 90
NOT_YET: dict[str, str] = {}  # F2.3 lifted the egress-query refusal; kept for future deferrals
def never_automatic() -> str:
    """One line shared by /auto (EXPLAIN) and inspect_status overview."""
    return ("Never automatic, even with a grant: floor classes (" + ", ".join(sorted(FLOOR))
            + ") and " + ", ".join(sorted(NEVER_AUTO)) + ".")


EXPLAIN = ["Full-auto runs proposals in the classes you grant without a y/N; the floor "
           "(cluster, cost, self-change, publish-credentials, local-exec) always asks.",
           "Grants are made only in your own terminal, never in chat:",
           "  amazonia autonomy grant --class read --session <id> [--days N]",
           "  amazonia autonomy grant --class read --all-sessions",
           "egress-query runs a literature or repository search only if the query has no project"
           " name, path, file name, sample ID, email or long code (at most 300 characters); a"
           " query with `/` or accented letters needs a y/N, and a project folder named after a topic"
           " (e.g. cell-atlas) blocks searches on that topic; after"
           " a search, nothing more runs automatically until your next message.",
           never_automatic(),
           "  amazonia autonomy show  |  amazonia autonomy revoke --class <c>"]


class GrantRefused(Exception):
    """A terminal grant request that cannot be installed; the message says why."""


def _digest(record):
    return digest(["class_grant", record.get("classes"), record.get("session"),
                   record.get("all_sessions"), record.get("granted_at"), record.get("expires_at"),
                   record.get("table")])


def _valid(record):
    return (isinstance(record, dict) and record.get("mode") == "class_grant"
            and isinstance(record.get("classes"), list)
            and isinstance(record.get("expires_at"), (int, float))
            and record.get("digest") == _digest(record))


def classes_of(text: str) -> list[str]:
    """Parse --class a,b; refuse floor, deferred and unknown classes with a clear message."""
    wanted = sorted({part.strip() for part in (text or "").split(",") if part.strip()})
    if not wanted:
        raise GrantRefused("Name at least one class with --class")
    for cls in wanted:
        if cls in FLOOR:
            raise GrantRefused(f"{cls} is a floor class and always asks; it cannot be granted")
        if cls in NOT_YET:
            raise GrantRefused(NOT_YET[cls])
        if cls not in CLASSES:
            raise GrantRefused(f"Unknown class {cls}; see amazonia actions --effects")
    return wanted


def grant(store, classes: list[str], *, session: str = "", all_sessions: bool = False,
          days: int = DEFAULT_DAYS, now=None) -> dict:
    """Terminal-only: install one grant. Exactly one of session and all_sessions."""
    classes = classes_of(",".join(classes))
    if bool(session) == bool(all_sessions):
        raise GrantRefused("Give exactly one of --session <id> or --all-sessions")
    if type(days) is not int or not 1 <= days <= MAX_DAYS:
        raise GrantRefused(f"--days must be a whole number from 1 to {MAX_DAYS}")
    granted = time.time() if now is None else now
    record = {"mode": "class_grant", "id": "g-" + secrets.token_hex(8), "classes": classes,
              "session": "" if all_sessions else session, "all_sessions": bool(all_sessions),
              "granted_at": granted, "expires_at": granted + days * 86_400, "table": table_digest()}
    record["digest"] = _digest(record)
    store.put(COLLECTION, record["id"], record)
    return record


def revoke(store, classes: list[str] | None = None) -> dict:
    """Terminal-only: revoke every grant naming one of `classes` (all grants if None)."""
    gone, removed = [], set()
    for record in store.items(COLLECTION):
        if not isinstance(record, dict) or record.get("mode") != "class_grant" or not record.get("id"):
            continue
        named = set(record.get("classes") or ())
        if classes is None or named & set(classes):
            store.put(COLLECTION, record["id"], {"mode": "revoked", "id": record["id"]})
            gone.append(record["id"])
            removed |= named
    return {"revoked": gone, "classes": sorted(removed)}


def known_session(store, session) -> bool:
    try:
        from .user_turn import has_turn
        return bool(store.get("interactive_sessions", session)) or has_turn(store, session)
    except Exception:  # noqa: BLE001 - an unusable name is not a known session
        return False


def _current(record, moment) -> bool:
    return _valid(record) and moment < record["expires_at"]


def active(store, now=None) -> list[dict]:
    """Valid, unexpired grants made under the current effect table (fail closed)."""
    moment = time.time() if now is None else now
    return [r for r in store.items(COLLECTION) if _current(r, moment) and r.get("table") == table_digest()]


def stale(store, now=None) -> list[dict]:
    """Valid, unexpired grants made under another effect table: not honoured."""
    moment = time.time() if now is None else now
    return [r for r in store.items(COLLECTION) if _current(r, moment) and r.get("table") != table_digest()]


def find(store, action, session, parameters=None, home=None, now=None):
    """(grant label, digest) that approves `action` with `parameters` in `session` now, or None."""
    if not session or not isinstance(action, str) or action in NEVER_AUTO:
        return None
    from .user_turn import tainted
    if tainted(store, session):  # F2.3: fetched text this turn; any doubt asks
        return None
    if action == "inspect_local":
        try:  # looked up on the module at call time, so tests may replace it
            legacy = autonomy.local_inspection_grant(store)
        except Blocked:
            legacy = None
        if legacy and legacy.get("session") == session:
            return "local_inspection", legacy["digest"]
    cls = effect_class(action)
    if is_floor(action) or cls in NOT_YET or cls in FLOOR:
        return None
    from .grant_conditions import holds
    for record in active(store, now):
        if cls in record["classes"] and (record["all_sessions"] or record["session"] == session):
            return ("class:" + cls, record["digest"]) if holds(home, store, action, parameters or {}) else None
    return None


class NotGranted(ToolError):
    """The grant no longer holds at execute: the proposal stays pending for a y/N."""


def _gate(actions, session):
    def check(rec):
        from .user_turn import take_auto_run
        found = find(actions.store, rec.get("action"), session, rec.get("parameters"), actions.home)
        if not found or not take_auto_run(actions.store, session, rec.get("action") or ""):
            raise NotGranted("OPERATION_BLOCKED", "No grant applies now; the proposal waits for "
                             "the terminal approval.", retryable=False)
        return {"grant": found[0], "digest": found[1]}
    return check


def auto_approve(actions, rec, session):
    """Run a fresh proposal at once under a matching grant; else None. Home only.

    The grant is re-checked and `approved_under` written inside execute's transaction. Only
    the finish stage's failures are caught: they leave a receipt. A refusal before that
    (no grant, expired proposal, limit reached) means not run.
    """
    if not find(actions.store, rec.get("action"), session, rec.get("parameters"), actions.home):
        return None
    try:
        actions.execute(rec["id"], session, rec["fingerprint"], approved_under=_gate(actions, session))
    except NotGranted:
        return None
    except Exception:  # noqa: BLE001 - a gate refusal leaves it pending; anything else has a receipt
        if actions.get(rec["id"], session).get("status") == "pending":
            return None
    return actions.receipt(rec["id"], session)


PENDING = "Proposed only. Wait for the terminal approval."


def pending_note(actions, rec, session) -> str:
    """F3.4: the propose message for a proposal left pending: why a grant did not run it,
    and any identical pending proposal, so the model does not propose it again."""
    from .user_turn import AUTO_RUNS_PER_TURN, CAP_EXEMPT, auto_runs_left, tainted
    note = PENDING
    if (rec.get("action") not in CAP_EXEMPT and not tainted(actions.store, session)
            and auto_runs_left(actions.store, session) == 0
            and find(actions.store, rec.get("action"), session, rec.get("parameters"), actions.home)):
        note = (f"A grant covers this action, but this user turn already used its {AUTO_RUNS_PER_TURN} "
                "automatic runs, so it waits for the terminal approval. Continue with the results "
                "you have, or tell the user what is pending.")
    same = sorted(r["id"] for r in actions.pending(session)
                  if r["id"] != rec["id"] and r.get("fingerprint") == rec["fingerprint"])
    if same:
        note += (" It is identical to pending proposal " + ", ".join(same)
                 + ": do not propose it again.")
    return note


def show(store, now=None) -> list[dict]:
    rows = [(r, "active") for r in active(store, now)] + [
        (r, "stale: made under another effect table, not honoured; grant again") for r in stale(store, now)]
    return [{"classes": r["classes"], "session": "all" if r["all_sessions"] else r["session"],
             "granted_at": r["granted_at"], "expires_at": r["expires_at"], "digest": r["digest"],
             "state": state} for r, state in rows]


def banner(store, session, now=None) -> list[str]:
    """`<classes> until <date>` for the grants that apply to this chat session."""
    rows = []
    for r in active(store, now):
        if r["all_sessions"] or r["session"] == session:
            until = time.strftime("%Y-%m-%d", time.localtime(r["expires_at"]))
            rows.append(", ".join(r["classes"]) + " until " + until
                        + (" (all sessions)" if r["all_sessions"] else ""))
    return rows


def cli(args, store) -> int:
    """`amazonia autonomy grant|revoke --class ...`; prints the status with the active grants.

    Without --class, cli.py changes workspace autonomy exactly as before this module."""
    import json
    changed = None
    try:
        if args.classes and args.operation == "grant":
            changed = grant(store, classes_of(args.classes), session=args.session or "",
                            all_sessions=args.all_sessions, days=args.days)
            if args.session and not known_session(store, args.session):
                changed = {**changed, "warning": f"Session {args.session} is not a known chat session; "
                           "the grant applies only if a chat with that exact name runs"}
        elif args.classes and args.operation == "revoke":
            changed = revoke(store, classes_of_any(args.classes))
    except GrantRefused as exc:
        print("Refused: " + str(exc))
        return 2
    shown = {**autonomy.status(store), "action_grants": show(store)}
    print(json.dumps({**shown, "changed": changed} if changed else shown, indent=2))
    return 0


def classes_of_any(text):
    """Revoke accepts any class name, floor included, so old or damaged grants can be removed."""
    names = sorted({part.strip() for part in (text or "").split(",") if part.strip()})
    return names or None

