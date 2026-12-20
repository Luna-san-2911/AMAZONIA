"""One time-bounded, interactive Docker client per approved exploration turn."""
import json
import queue
import subprocess
import threading
import time

from .storage import Blocked, write_json


def lsp_frame(message):
    """Encode one JSON-RPC request or notification for a stdio language server."""
    if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
            or not isinstance(message.get("method"), str)):
        raise ValueError("Expected a JSON-RPC language server request")
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body


class Diagnostic:
    def __init__(self):
        self.running = None
        self.stop = threading.Event()
        self.input = queue.Queue(maxsize=8)
        self.data = bytearray()
        self.lock = threading.Lock()
        self.status = "idle"
        self.code = None

    def start(self, launch, path, argv, seconds):
        if self.running is not None:
            raise Blocked("Only one interactive process per turn")
        self.status = "starting"
        self.deadline = time.monotonic() + seconds
        write_json(path, {"status": self.status, "argv": argv, "timeout_seconds": seconds})

        def work():
            try:
                launch(self._execute)
            except Exception as exc:
                self.status = "unconfirmed"
                self.error = type(exc).__name__
            finally:
                write_json(path, {"status": self.status, "argv": argv, "exit_code": self.code,
                                  "bytes": len(self.data), "error": getattr(self, "error", None)})
        self.running = threading.Thread(target=work, daemon=True)
        self.running.start()
        return self.read(0)

    def _execute(self, command, *, timeout, limit, env):
        if self.stop.is_set() or time.monotonic() >= self.deadline:
            self.status = "cancelled"
            return
        with subprocess.Popen(command, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, bufsize=0) as proc:
            self.status = "running"

            def output():
                while chunk := proc.stdout.read(4096):
                    with self.lock:
                        if len(self.data) + len(chunk) > limit:
                            self.status = "output_limit"
                            self.stop.set()
                            return
                        self.data.extend(chunk)

            def send():
                try:
                    while proc.poll() is None:
                        try:
                            item = self.input.get(timeout=.1)
                        except queue.Empty:
                            continue
                        if item is None:
                            proc.stdin.close()
                            return
                        while item:
                            item = item[proc.stdin.write(item):]
                except (ValueError, OSError):
                    return

            threads = [threading.Thread(target=fn, daemon=True) for fn in (output, send)]
            for thread in threads:
                thread.start()
            try:
                while proc.poll() is None:
                    if self.stop.wait(.05) or time.monotonic() >= self.deadline:
                        if self.status == "running":
                            self.status = "cancelled" if self.stop.is_set() else "timeout"
                        proc.kill()
                        break
            finally:
                if proc.poll() is None:
                    proc.kill()
                self.code = proc.wait()
                for thread in threads:
                    thread.join(timeout=2)
            if self.status == "running":
                self.status = "exited"

    def read(self, offset):
        with self.lock:
            if type(offset) is not int or not 0 <= offset <= len(self.data):
                raise ValueError("Use the previous byte offset")
            data = self.data[offset:offset + 8000]
        return {"status": self.status, "exit_code": self.code, "output": data.decode("utf8", "replace"),
                "next_offset": offset + len(data), "diagnostic_only": True}

    def control(self, operation, offset, text="", message=None):
        if operation == "cancel":
            self.close()
        elif operation != "poll":
            if self.status != "running":
                raise Blocked("Poll for a running process before writing")
            data = lsp_frame(message) if operation == "lsp" else text.encode("utf8")
            if len(data) > 16_384 or self.input.full():
                raise Blocked("Diagnostic input limit reached")
            self.input.put_nowait(None if operation == "eof" else data)
        return self.read(offset)

    def close(self):
        if self.running:
            self.stop.set()
            self.running.join(timeout=40)
            if self.running.is_alive() or self.status == "unconfirmed":
                raise Blocked("Check diagnostic container cleanup before continuing")
