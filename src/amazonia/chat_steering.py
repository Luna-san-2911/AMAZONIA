"""Hub messages reviewed at the trusted terminal before they can reach the model."""
from __future__ import annotations


def _steering_review(store, session, terminal):
    """Review each new Hub message once at a safe Home turn boundary."""
    from .hub import take_steering
    seen = store.get("hub_steering", session, {}).get("id")

    def review(last_id):
        nonlocal seen
        queued = store.get("hub_steering", session, {})
        if not queued.get("pending") or queued["id"] in {last_id, seen}:
            return None
        seen = queued["id"]
        terminal.line("New Hub message", style="bold green")
        terminal.line(queued["text"])
        if input("Include this message in the current turn? [y/N] ").strip().lower() != "y":
            terminal.line("Message kept in /hub-inbox.")
            return None
        return queued["id"], queued["text"], lambda: take_steering(store, session, queued["id"])

    return review


def _hub_inbox(home, session, egin_session, terminal):
    """Return the reviewed queued message and its id, or None when nothing is sent."""
    from .hub import take_steering
    queued = home.store.get("hub_steering", session, {})
    if not queued.get("pending"):
        terminal.line("No Hub message is waiting.", style="dim")
        return None
    checkpoint = home.store.get("egin_sessions", egin_session, {})
    if checkpoint.get("last_steering_id") == queued["id"]:
        take_steering(home.store, session, queued["id"])
        terminal.line("This message already reached the saved turn. Use /work for its status.")
        return None
    terminal.line("Queued Hub message", style="bold green")
    terminal.line(queued["text"])
    if input("Send this message to the agent? [y/N] ").strip().lower() != "y":
        return None
    # Dequeued content enters the model path directly, never the
    # terminal command, SSH, or approval parser.
    return queued["text"], queued["id"]
