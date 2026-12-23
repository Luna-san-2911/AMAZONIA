"""One operator-invoked continuation slice over a saved local Home turn."""
from .actions import Actions
from .core_tools import create_tools
from .egin_runtime import EginSession, TurnBudgetExhausted
from .project_context import record_active_project_after_turn
from .session_registry import open_interactive
from .storage import Blocked, digest, ident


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
        actions = Actions(home)
        home.active_model = model
        agent = EginSession(home.store, checkpoint, model, "", create_tools(home, actions, session),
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
