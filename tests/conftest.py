"""Deterministic mock environment; no SLURM or external services required."""
import sys
import time
from pathlib import Path
import pytest

from amazonia.storage import Store
from amazonia.models import Resources, Step, Campaign
from amazonia.slurm import JobStatus


def remote_path(path):
    """A POSIX contract path rooted on the temporary fixture's drive."""
    return "/" + "/".join(path.resolve().parts[1:])


class FakeScheduler:
    def __init__(self):
        self.jobs = {}
        self.serial = 1000
        self.calls = []

    def validate(self, resources, profile, policy):
        assert resources.partition == "cpu"
        assert "cpu" in policy["partitions"]

    def submit(self, *, name, resources, cwd, script, log, profile, policy,
               dependency=None):
        self.serial += 1
        jid = str(self.serial)
        self.jobs[jid] = {"name": name, "resources": resources, "cwd": Path(cwd),
                          "state": JobStatus("PENDING"), "dependency": dependency}
        self.calls.append(("submit", jid))
        return jid

    def status(self, jid):
        return self.jobs[jid]["state"]

    def find_submission(self, name, since):
        hits = [jid for jid, j in self.jobs.items() if j["name"] == name]
        if len(hits) > 1:
            raise RuntimeError("Ambiguous scheduler name")
        return hits[0] if hits else None

    def finish(self, jid, status="COMPLETED", code="0:0", text="validated-data"):
        self.jobs[jid]["state"] = JobStatus(status, code, "fake-sacct")
        if status == "COMPLETED":
            (self.jobs[jid]["cwd"] / "result.txt").write_text(text)

    def cancel(self, jid):
        self.jobs[jid]["state"] = JobStatus("CANCELLED", "0:15", "fake-sacct")


@pytest.fixture
def runtime(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    store = Store(tmp_path / "state")
    scheduler = FakeScheduler()
    config = {"id": "testhost", "revision": "a" * 40, "roots": [str(root)],
              "python": sys.executable,
              "policy": {"max_active_steps": 8, "partitions": {"cpu": {"cpus": 8, "memory_mb": 32768,
                          "minutes": 120, "gpus": 0, "accounts": [""],
                          "qos": [""]}}}}
    profile = {"observed_at": time.time(),
               "scheduler": {"observed_at": time.time(), "nodes": [
                   {"partition": "cpu", "cpus": 8, "memory_mb": 32768,
                    "minutes": 120, "gpus": 0}]}}
    store.put("host", "profile", profile)
    store.put("host", "config", config)
    store.put("host", "state_schema", {"version": 1,
                                      "installed_revision": config["revision"]})
    return store, scheduler, config, root


@pytest.fixture
def campaign_factory(runtime):
    store, scheduler, config, root = runtime
    def build(name="sample", depends=None, max_attempts=1, memory_cap=None,
              cpu_budget=2000, outputs=None, workspace=None):
        step = Step(id="prepare", argv=["python3", "-c", "print('sample')"],
                    resources=Resources("cpu", 1, 100, 10), depends=[],
                    outputs=["result.txt"] if outputs is None else outputs,
                    max_attempts=max_attempts, max_memory_mb=memory_cap)
        return Campaign(id=name, objective="Test approved objective", project="example",
                        host="testhost", workspace=remote_path(root / name) if workspace is None else workspace,
                        controller=Resources("cpu", 1, 100, 10), steps=[step],
                        max_cpu_minutes=cpu_budget, depends_on=depends or [])
    return build


@pytest.fixture
def mock_provider():
    """A scripted loopback OpenAI stream for native Egin integration tests.

    A reply is final text, a (tool, args) call, a list of calls, an int HTTP
    error status, or a float number of seconds to stall before a 503. Set
    ``usage`` to an OpenAI usage object to report it on every streamed reply, and
    ``finish`` to override the finish_reason of every streamed reply (e.g. "length").
    ``paths`` keeps (method, path) of every request, chat completions included.
    """
    import json
    from collections import deque
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from types import SimpleNamespace

    replies, requests, answers = deque(), [], {}
    # GET /v1/models answers ``models``: a JSON value, an int HTTP status, a str redirect
    # target or raw bytes. ``model_requests`` keeps (path, Authorization header) per GET.
    mock = SimpleNamespace(url=None, replies=replies, requests=requests, answers=answers, usage=None,
                           models=None, model_requests=[], finish=None, paths=[])

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            mock.paths.append(("GET", self.path))
            mock.model_requests.append((self.path, self.headers.get("Authorization")))
            reply = mock.models
            if self.path != "/v1/models" or reply is None or isinstance(reply, int):
                self.send_error(reply if isinstance(reply, int) else 404)
                return
            if isinstance(reply, str):
                self.send_response(302)
                self.send_header("Location", reply)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = reply if isinstance(reply, bytes) else json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            mock.paths.append(("POST", self.path))
            if self.path != "/v1/chat/completions":
                self.send_error(400)
                return
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(request)
            if answers:
                prompt = next(message["content"] for message in reversed(request["messages"])
                              if message["role"] == "user")
                reply = answers.get(prompt)
            else:
                reply = replies.popleft() if replies else None
            if reply is None:
                self.send_error(400)
                return
            if isinstance(reply, float):
                # A stalled provider: hold the request, then fail it.
                time.sleep(reply)
                reply = 503
            if isinstance(reply, int):
                data = b'{"error": {"message": "fixture provider error"}}'
                try:
                    self.send_response(reply)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass
                return
            if isinstance(reply, (tuple, list)):
                # One (name, args) call or a list of them; str args are sent verbatim.
                calls = [reply] if isinstance(reply, tuple) else reply
                deltas = []
                for index, (name, args) in enumerate(calls):
                    raw = args if isinstance(args, str) else json.dumps(args)
                    chunks = [raw[pos:pos + 7] for pos in range(0, len(raw), 7)] or [""]
                    for part, chunk in enumerate(chunks):
                        function = {"arguments": chunk}
                        call = {"index": index, "function": function}
                        if part == 0:
                            call.update(id=f"call-{len(requests)}" + (f"-{index}" if index else ""),
                                        type="function")
                            function["name"] = name
                        deltas.append({"role": "assistant" if not deltas else None,
                                       "tool_calls": [call]})
                # Keep the role only on the first frame; JSON null is ignored by Egin's stream parser.
                delta = {"role": "assistant", "tool_calls": [{
                    "index": index, "id": f"call-{len(requests)}" + (f"-{index}" if index else ""),
                    "type": "function", "function": {"name": name,
                        "arguments": args if isinstance(args, str) else json.dumps(args)}}
                    for index, (name, args) in enumerate(calls)]}
                finish = "tool_calls"
            else:
                delta, finish = {"role": "assistant", "content": reply}, "stop"
            if request.get("stream") is False:
                data = json.dumps({"choices": [{"message": delta, "finish_reason": finish}],
                                   "usage": {"prompt_tokens": 10, "completion_tokens": 5}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            finish = mock.finish or finish
            parts = deltas if isinstance(reply, (tuple, list)) else [delta]
            chunks = [{"id": "mock", "object": "chat.completion.chunk", "created": 1,
                       "model": "fixture", "choices": [{"index": 0, "delta": part, "finish_reason": None}]}
                      for part in parts]
            chunks.append({"id": "mock", "object": "chat.completion.chunk", "created": 1,
                           "model": "fixture", "choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
            if mock.usage is not None:
                chunks[-1]["usage"] = mock.usage
            data = ("".join("data: " + json.dumps(c) + "\n\n" for c in chunks) + "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            mock.url = f"http://127.0.0.1:{server.server_port}"
            yield mock
        finally:
            server.shutdown()
            thread.join(timeout=2)
