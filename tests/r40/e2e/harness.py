"""Run the real `amazonia` CLI as a subprocess against the pinned Egin binary and the loopback provider.

Why a launcher: the local route's URL is a module constant, so the subprocess patches it to the
mock's address before calling `cli.main`. Nothing under src/ changes and no model call leaves the
machine. The Egin binary is the one `amazonia install` filled in AMAZONIA_EGIN_TEST_STATE.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from amazonia.storage import Store

MODEL = "ollama-local:fixture"
SRC = str(Path(__file__).resolve().parents[3] / "src")
LAUNCHER = ("import sys, amazonia.providers as p, amazonia.egin_runtime as e; "
            "p.LOCAL_URL = e.LOCAL_URL = sys.argv.pop(1); "
            "from amazonia.cli import main; sys.exit(main())")


class Native:
    """One isolated state directory plus the environment every subprocess shares."""

    def __init__(self, tmp_path, mock, binary, sha):
        self.state, self.mock = tmp_path / "state", mock
        self.store = Store(self.state)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("AMAZONIA_")}
        self.env.update(PYTHONPATH=SRC, AMAZONIA_EGIN_BIN=str(binary), AMAZONIA_EGIN_SHA256=sha,
                        HOME=str(tmp_path / "home"), NO_COLOR="1",
                        # ACP keeps a prompt open while a floor proposal waits for `amazonia approve`
                        # (R40 W4-1); a 1 s wait lets the floor scenario end with the proposal pending.
                        AMAZONIA_ACP_APPROVAL_WAIT="1")
        (tmp_path / "home").mkdir(exist_ok=True)

    def argv(self, *args):
        return [sys.executable, "-c", LAUNCHER, self.mock.url, *args]

    def run(self, *args, stdin=None, timeout=180):
        """Run `amazonia <args>` to completion: (exit code, stdout, stderr)."""
        done = subprocess.run(self.argv(*args), input=stdin, env=self.env, capture_output=True,
                              text=True, timeout=timeout)
        return done.returncode, done.stdout, done.stderr

    def turn(self, session, prompt, *extra, timeout=180):
        """`amazonia run --events jsonl`: (exit code, parsed events, stderr)."""
        code, out, err = self.run("run", "--state", str(self.state), "--session", session,
                                  "--model", MODEL, *extra, prompt, timeout=timeout)
        return code, [json.loads(line) for line in out.splitlines() if line.strip()], err

    def set_context(self, tokens, reply_tokens=None):
        limit = {"tokens": tokens}
        if reply_tokens:
            limit["reply_tokens"] = reply_tokens
        self.store.put("runtime", "context_limits", {MODEL: limit})


def call(name, **arguments):
    """A scripted model reply: one tool call of the Home surface."""
    return ("amazonia__" + name, arguments)


class AcpProcess:
    """`amazonia acp` over pipes, driven by a scripted JSON-RPC client."""

    def __init__(self, native):
        self.proc = subprocess.Popen(native.argv("acp", "--state", str(native.state), "--model", MODEL),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                     env=native.env, text=True, bufsize=1)
        self.messages, self.cond, self.ids = [], threading.Condition(), iter(range(1, 10**6))
        threading.Thread(target=self._read, daemon=True).start()
        self.errors = []
        threading.Thread(target=lambda: self.errors.extend(self.proc.stderr), daemon=True).start()

    def _read(self):
        for line in self.proc.stdout:
            with self.cond:
                self.messages.append(json.loads(line))
                self.cond.notify_all()

    def send(self, message):
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", **message}) + "\n")
        self.proc.stdin.flush()

    def call(self, method, params, answer=None, timeout=120):
        """Send a request, answer server requests with `answer(message) -> result`, return the response."""
        rid, seen, deadline = next(self.ids), 0, time.time() + timeout
        self.send({"id": rid, "method": method, "params": params})
        while True:
            with self.cond:
                while seen >= len(self.messages):
                    if not self.cond.wait(timeout=max(0.1, deadline - time.time())) and time.time() > deadline:
                        raise TimeoutError(f"no answer to {method}; stderr: {''.join(self.errors)[-800:]}")
                message = self.messages[seen]
            seen += 1
            if message.get("id") == rid and "method" not in message:
                return message
            if "method" in message and "id" in message:
                result = (answer or (lambda m: {"outcome": {"outcome": "cancelled"}}))(message)
                self.send({"id": message["id"], "result": result})

    def updates(self):
        return [m["params"]["update"] for m in self.messages if m.get("method") == "session/update"]

    def requests(self):
        return [m for m in self.messages if "method" in m and "id" in m]

    def session(self):
        self.call("initialize", {"protocolVersion": 1})
        return self.call("session/new", {"cwd": str(Path.cwd()), "mcpServers": []})["result"]["sessionId"]

    def prompt(self, sid, text, **kw):
        return self.call("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": text}]}, **kw)

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
