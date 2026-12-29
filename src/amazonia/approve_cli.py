"""`amazonia approve`: approve a pending proposal from a trusted terminal, outside its session.

An ACP or `run` process owns its session's interactive lock and cannot show a floor-class
proposal to the owner. This command shows the same exact record and fingerprint as the chat,
asks the same [y/N], and runs the action once through the shared engine with the receipt
marked `terminal-cli`. It never takes the session's lock and never runs a model turn: the
owning process sees the executed proposal later.
"""
from __future__ import annotations

import sys

from .storage import Blocked, ident


def _stdin_is_tty():
    return sys.stdin is not None and sys.stdin.isatty()


def _open_home(args):
    from .home import Home
    from .installation import vault_path
    return Home(args.state, vault_path(args.state))


def pending_rows(home):
    """Pending, unexpired proposals of every session: id, session, action, class, who can approve."""
    from .action_effects import effect_class
    from .chat_engine import awaiting
    from .proposal_expiry import live
    rows = [rec for rec in home.store.items("proposals") if rec.get("status") == "pending"]
    return [{"id": rec["id"], "session": rec.get("session", ""), "action": rec.get("action"),
             "class": effect_class(rec.get("action")) or "unknown",
             "approver": awaiting(home, rec.get("session", ""), rec)}
            for rec in sorted(live(home.store, rows), key=lambda r: r.get("created_at") or 0)]


def _list(home, out):
    rows = pending_rows(home)
    if not rows:
        print("No pending proposals.", file=out)
        return 0
    for row in rows:
        print(f"{row['id']}  session={row['session']}  {row['action']}  class={row['class']}  "
              f"approver={row['approver']}", file=out)
    return 0


def _terminal():
    from .chat_terminal import ChatTerminal
    return ChatTerminal(plain=True)


def approve_command(args, home=None, out=None):
    """Run `amazonia approve`; return the exit code. Raises Blocked for refusals."""
    out = out or sys.stdout
    own = home is None
    if not args.list and not _stdin_is_tty():
        raise Blocked("amazonia approve needs a trusted terminal: stdin is not a TTY. "
                      "Run it yourself in a terminal; nothing can approve for you.")
    home = home or _open_home(args)
    try:
        if args.list:
            return _list(home, out)
        if not args.proposal:
            raise Blocked("Give the proposal ID, or use --list to see pending proposals.")
        return _approve(args, home)
    finally:
        if own:
            home.ssh_sessions.close()


def _approve(args, home):
    from .actions import Actions
    from .chat_approvals import _execute, review_and_confirm
    selection = ident(args.proposal)
    rec = home.store.get("proposals", selection)
    if not rec:
        raise Blocked("Unknown proposal. Use amazonia approve --list.")
    session = args.session or rec["session"]
    actions = Actions(home)
    terminal = _terminal()
    reviewed = review_and_confirm(selection, home, session, actions, terminal)
    if reviewed is None:
        return 1
    rec, _ = reviewed
    follow_up = _execute(rec, selection, session, actions, terminal, via="terminal-cli")
    if follow_up is None:
        return 1
    terminal.line(f"Approved in this terminal. Session {session} sees it when its process next looks; "
                  "no model turn ran here.", style="dim")
    return 0
