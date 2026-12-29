"""Capability calls that outlast Egin's MCP client.

Egin (pinned revision) gives one bridge call 120 s in total, keep-alive bytes included, and
then tells the model the call timed out while the action still runs. So the bridge answers
a still-running call early with a placeholder, the step ends, AMAZONIA waits for the call,
and puts its real result where the placeholder was before the next model call. Nothing runs
on beyond the turn, and no tool, schema or binding changes.
"""
from __future__ import annotations

import json
import os
import threading
import time
import traceback
import uuid

# agent.toml tool_output_max: Egin never sees the swapped-in result, so bound it here.
TOOL_OUTPUT_MAX = 20_000
MAX_LOG = 1_000_000


def log_traceback(path, exc):
    """Append a traceback to the local state log; a chat user never sees one."""
    if path is None or exc is None:
        return
    try:
        mode = "w" if os.path.exists(path) and os.path.getsize(path) > MAX_LOG else "a"
        with open(path, mode, encoding="utf-8", errors="replace") as log:
            log.write(time.strftime("--- %Y-%m-%dT%H:%M:%S\n"))
            traceback.print_exception(exc, file=log)
    except OSError:
        pass


def _shown(response):
    """The tool message Egin would have built from this JSON-RPC response."""
    result = response["result"]
    text = ("error: " if result["isError"] else "") + result["content"][0]["text"]
    if len(text) > TOOL_OUTPUT_MAX:
        text = text[:TOOL_OUTPUT_MAX] + "\n[output truncated; read the receipt with action_history]"
    return text


def _replace(value, old, new):
    if isinstance(value, str):
        return value.replace(old, new)
    if isinstance(value, list):
        return [_replace(item, old, new) for item in value]
    if isinstance(value, dict):
        return {key: _replace(item, old, new) for key, item in value.items()}
    return value


class DeferredCalls:
    """The calls of one capability session that were answered before they finished."""

    def __init__(self):
        self._pending = []

    def answer(self, run, envelope, deadline, log_path):
        """Return `run()`, or a placeholder once `deadline` seconds pass."""
        outcome = {}

        def work():
            try:
                outcome["response"] = run()
            except BaseException as exc:
                outcome["error"] = exc
                log_traceback(log_path, exc)

        # Not a daemon: an interrupted chat still lets the action record its receipt.
        worker = threading.Thread(target=work)
        worker.start()
        worker.join(deadline)
        if worker.is_alive():
            text = json.dumps({"status": "still_running", "ref": uuid.uuid4().hex,
                               "message": "The call is still running and has not failed. Do not repeat it; "
                                          "read action_history before proposing it again."})
            self._pending.append((worker, outcome, text, time.monotonic()))
            return {**envelope, "result": {"content": [{"type": "text", "text": text}], "isError": False}}
        if "error" in outcome:
            raise outcome["error"]
        return outcome["response"]

    def wait(self):
        """Join the calls answered early and forget them; returns them.

        A step that stopped never takes its placeholders, so they must not reach a later one.
        """
        pending, self._pending = self._pending, []
        for worker, *_ in pending:
            worker.join()
        return pending

    def apply(self, result):
        """Wait, then swap each placeholder in a step result for the real result.

        Returns the seconds spent waiting after the first early answer.
        """
        pending = self.wait()
        if not pending:
            return 0.0
        waited = time.monotonic() - pending[0][3]
        for _, outcome, placeholder, _ in pending:
            # A call that raised has no response; the placeholder sends the model to the receipts.
            if outcome.get("response"):
                real = _shown(outcome["response"])
                for key in ("messages", "events"):
                    result[key] = _replace(result[key], placeholder, real)
        return waited
