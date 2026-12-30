"""ACP session/update rendering: maps engine events to client notifications."""
from __future__ import annotations

from collections import deque

from .acp_protocol import text_content as _text_content, tool_kind, tool_title
from .events import WARNING_TEXT


class RenderMixin:
    """Notification mapping for `AcpServer`; relies on its `update` transport method."""

    def message(self, sess, text):
        self.update(sess, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})

    def _render(self, sess, event):
        """Map one engine event to session/update notifications; never raises into a turn."""
        kind = event["type"]
        if kind == "assistant_text":
            sess.streamed.add(event["text"])
            self.message(sess, event["text"])
        elif kind == "tool_started":
            sess.counter += 1
            call_id = f"call-{sess.counter}"
            sess.open_calls.setdefault(event["name"], deque()).append(call_id)
            self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": call_id,
                               "title": tool_title(event["name"], event["arguments"]),
                               "kind": tool_kind(event["name"]), "status": "in_progress",
                               "rawInput": event["arguments"]})
        elif kind == "tool_finished":
            pending = sess.open_calls.get(event["name"])
            ok = event["ok"]
            if pending:
                self.update(sess, {"sessionUpdate": "tool_call_update", "toolCallId": pending.popleft(),
                                   "status": "completed" if ok else "failed",
                                   "content": _text_content(event["excerpt"])})
            else:  # refused before dispatch: it never started, so report it as one failed call
                sess.counter += 1
                self.update(sess, {"sessionUpdate": "tool_call", "toolCallId": f"call-{sess.counter}",
                                   "title": tool_title(event["name"], {}), "kind": tool_kind(event["name"]),
                                   "status": "failed", "content": _text_content(event["excerpt"])})
        elif kind == "compacted":
            self.update(sess, {"sessionUpdate": "agent_thought_chunk",
                               "content": {"type": "text", "text": "Context compacted to stay within the model window."}})
        elif kind == "turn_finished":
            if event["text"] and event["text"] not in sess.streamed:
                self.message(sess, event["text"])
            notes = [WARNING_TEXT[code] for code in event.get("warnings", ()) if code in WARNING_TEXT]
            if notes:
                self.message(sess, "Note: " + " ".join(notes))
        # model_waiting, step_committed, context, proposal, approval_result, error: no client noise.

