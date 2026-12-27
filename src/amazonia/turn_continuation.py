"""One operator-invoked continuation slice over a saved local Home turn."""
import copy

from .actions import Actions
from .core_tools import create_tools
from .egin_runtime import EginSession, TurnBudgetExhausted
from .project_context import record_active_project_after_turn
from .session_registry import open_interactive
from .storage import Blocked, digest, ident
from .tool_errors import ToolError


def _refuse_remote(host):
    raise ToolError("TERMINAL_REQUIRED", "Remote reads need the interactive terminal; a continuation "
                    "slice reads only Home state. Omit host, or ask in chat.")


def slice_view(home):
    """The Home a slice's capabilities and actions see: it cannot contact a Remote.

    A slice may call every replay-safe read, and software_context's host inventory is a
    Remote RPC over SSH, which an unattended slice must not make. The shallow copy shares
    the store, vault and identity with `home`, which slices already used. It gets its own
    SSH session manager with no open session, so even a direct SSH request fails closed and
    closing it never closes the operator's sessions.
    """
    from .ssh_sessions import SSHSessions
    view = copy.copy(home)
    view.remote_factory = _refuse_remote
    view.ssh_sessions = SSHSessions(home.store)
    return view


def resume(home, session, *, steps, seconds, expected_checkpoint=None):
    session = ident(session)
    if type(steps) is not int or not 1 <= steps <= 60 or type(seconds) is not int or not 1 <= seconds <= 600:
        raise ValueError("Use 1-60 steps and 1-600 seconds per continuation")
    record = home.store.get("interactive_sessions", session, {})
    if record.get("session") != session:
        raise Blocked("Choose an existing Home conversation")
    model = record["model"]
    with open_interactive(home.store, session, model) as checkpoint:
        state = home.store.get("egin_sessions", checkpoint, {})
        if expected_checkpoint and digest([checkpoint, model, state]) != expected_checkpoint:
            raise Blocked("Queued checkpoint changed before continuation")
        if state.get("status") != "running" or state.get("inflight"):
            raise Blocked("No safely suspended turn. Inspect the conversation in the interactive terminal.")
        home.active_model = model
        view = slice_view(home)
        agent = EginSession(home.store, checkpoint, model, "", create_tools(view, Actions(view), session),
                            local_session=True)
        try:
            reply = agent.turn(None, max_steps=steps, timeout=seconds, resume_slice=True)
        except TurnBudgetExhausted:
            result = {"status": "paused", "session": session}
            if expected_checkpoint:
                saved = home.store.get("egin_sessions", checkpoint)
                if saved.get("inflight") or saved.get("status") != "running":
                    raise Blocked("Continuation left an uncertain checkpoint")
                result["checkpoint"] = digest([checkpoint, model, saved])
            return result
        result = {"status": "completed", "session": session, "text": reply["text"],
                  "task_phase": reply["task"]["phase"]}
        try:
            record_active_project_after_turn(home.store, session, reply["turn_events"])
        except (Blocked, OSError, ValueError, TypeError):
            result["warning"] = "Project focus needs reconciliation"
        return result
