"""A model endpoint that refuses calls reaches the user as one typed, scrubbed message.

The fake runner answers like Egin does after it gives up on a call: an `error` event
`model call failed: <status> <phrase>: <body>` and a result with status `error`. The native tests at
the end do the same through the pinned Egin binary and a loopback server, and are skipped unless
AMAZONIA_EGIN_TEST_STATE names an installed Egin state directory. No model call leaves the machine.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from amazonia import cli, egin_runtime
from amazonia import auto_continue
from amazonia.events import check_order, validate
from amazonia.process import Result
from amazonia.provider_errors import ProviderRefused, refusal, scrub
from amazonia.storage import Blocked, Store
from r38.conftest import binary  # noqa: F401 - placeholder Egin binary
from r38.native_state import verified_native_binary
from r40.e2e.harness import MODEL, Native

SESSION = "provider"
SECRET = "x7!"
BUDGET = {"error": {"message": "Budget has been exceeded! Current cost: 5.0, Max budget: 5.0",
                    "type": "budget_exceeded", "code": "422"}}
PHRASES = {401: "Unauthorized", 404: "Not Found", 422: "Unprocessable Entity", 429: "Too Many Requests",
           500: "Internal Server Error"}


def failure(status, body):
    """The stdout of an Egin step that gave up on a model call."""
    text = body if isinstance(body, str) else json.dumps(body)
    error = {"type": "error", "message": f"model call failed: {status} {PHRASES[status]}: {text}"}
    result = {"messages": [{"role": "system", "content": "s"}], "events": [error], "status": "error",
              "stats": {}}
    return Result(0, json.dumps({"event": error}) + "\n" + json.dumps({"result": result}) + "\n", "")


class Runner:
    def __init__(self, status, body=BUDGET):
        self.calls, self.reply = 0, failure(status, body)

    def __call__(self, argv, **kwargs):
        self.calls += 1
        return self.reply


def agent(store, runner, **options):
    def ping(note: str) -> str:
        """Fixture capability."""
        return "pong"

    return egin_runtime.EginSession(store, SESSION, MODEL, "", [ping], runner=runner, local_session=True, **options)


# -- the message -------------------------------------------------------------------------------------

@pytest.mark.parametrize("status, words", [
    (422, ("HTTP 422", "Budget has been exceeded", "budget_exceeded", "budget or quota", "raise it")),
    (401, ("HTTP 401", "credential", "rejected")),
    (429, ("HTTP 429", "rate limiting", "wait")),
    (500, ("HTTP 500", "failing on its side", "later")),
    (404, ("HTTP 404", "selected model")),
])
def test_each_status_says_what_the_provider_did_and_what_to_do(status, words):
    body = BUDGET if status == 422 else {"error": {"message": "refused by fixture"}}
    refused = refusal(failure(status, body))
    assert isinstance(refused, ProviderRefused) and isinstance(refused, Blocked)
    text = str(refused)
    assert text.startswith("The model provider refused the call: HTTP ")
    assert all(word in text for word in words), text
    assert "checkpoint is preserved" in text and "resume-turn" in text
    assert refused.http_status == status and len(text) < 450
    assert refused.as_dict() == {"http_status": status, "reason": refused.reason,
                                 "message": text, "advice": refused.advice}


def test_auto_continuation_preserves_the_typed_provider_refusal():
    refused = refusal(failure(422, BUDGET))
    events = []

    class Bus:
        def emit(self, kind, **fields):
            events.append({"type": kind, **fields})

    def turn():
        raise refused

    reply, reason, used = auto_continue.run(turn, SimpleNamespace(slices=2, hours=1), bus=Bus())
    assert reply is None and reason == "blocked" and used == 1
    assert reason.provider_error is refused
    assert reason.provider_error.as_dict()["http_status"] == 422
    assert auto_continue.stop_text(reason, None, MODEL, SimpleNamespace(slices=2, hours=1)) == str(refused)
    error, = [event for event in events if event["type"] == "error"]
    assert error["http_status"] == 422 and str(refused) in error["message"]


def test_auto_continuation_keeps_generic_tool_refusal_generic():
    def turn():
        raise Blocked("tool refused")

    _, reason, _ = auto_continue.run(turn, SimpleNamespace(slices=2, hours=1))
    assert reason == "blocked" and reason.provider_error is None
    assert "A tool was refused" in auto_continue.stop_text(reason, None, MODEL,
                                                            SimpleNamespace(slices=2, hours=1))


def test_the_reason_never_carries_a_key_a_long_token_or_a_header():
    body = {"error": {"message": f"Incorrect API key provided: {SECRET}. See sk-abcdefghijklmnopqrstuvwxyz0123456789 "
                                 "and Authorization: Bearer abcdefghijklmnopqrstuvwxyzABCDEF"}}
    text = str(refusal(failure(401, body), secrets=[SECRET]))
    assert SECRET not in text and "abcdefghijklmnop" not in text
    assert "Authorization" not in text and "Bearer" not in text
    assert scrub("Rejected x7!", ("x7!",)) == "Rejected [redacted]"
    assert scrub("Unsupported Content-Type: application/json") == ""
    assert scrub("Unexpected X-Request-Id: abc") == ""
    assert scrub("x" * 400, ()) == "[redacted]"
    assert scrub("word " * 400, ()).endswith("…") and len(scrub("word " * 400, ())) <= 120
    assert "\n" not in scrub("line one\nline two\x1b[31m", ())


def test_a_text_body_and_an_unreadable_body_still_give_the_status():
    assert "gateway down" not in str(refusal(failure(500, "<html>gateway down</html>")))
    text = str(refusal(failure(500, "")))
    assert "HTTP 500" in text and "HTTP 500," not in text


def test_output_without_a_model_call_failure_is_not_a_refusal():
    assert refusal(Result(1, "", "")) is None
    assert refusal(Result(0, json.dumps({"event": {"type": "error", "message": "tool crashed"}}) + "\n", "")) is None


# -- through the step loop ---------------------------------------------------------------------------

@pytest.mark.parametrize("status, calls", [(422, 1), (401, 1), (404, 1), (429, 2), (500, 2)])
def test_a_client_error_is_not_retried_and_a_server_error_once(tmp_path, binary, status, calls):
    store, runner = Store(tmp_path / "state"), Runner(status)
    with pytest.raises(ProviderRefused) as caught:
        agent(store, runner).turn("Check", timeout=30, max_steps=4)
    assert runner.calls == calls and caught.value.http_status == status
    assert caught.value.retryable == (status in (429, 500))


def test_a_refusal_with_no_effect_releases_the_checkpoint(tmp_path, binary):
    store = Store(tmp_path / "state")
    session = agent(store, Runner(422))
    with pytest.raises(ProviderRefused, match="send your request again"):
        session.turn("Check", timeout=30, max_steps=4)
    state = store.get("egin_sessions", SESSION)
    assert state["status"] == "idle" and not state["inflight"] and state["pending_message"] is None
    assert state["last_recovery"] == {"reason": "native_error", "read_only_dispatches": 0}
    assert not list(store.items("tool_receipts"))
    with pytest.raises(ProviderRefused, match="HTTP 401"):
        agent(store, Runner(401)).turn("Another question", timeout=30, max_steps=4)


def dispatch_change(env):
    request = urllib.request.Request(
        env["AMAZONIA_EGIN_BRIDGE_URL"],
        headers={"Authorization": "Bearer " + env["AMAZONIA_EGIN_BRIDGE_TOKEN"]},
        data=json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                         "params": {"name": "change"}}).encode(),
    )
    with urllib.request.urlopen(request, timeout=3) as reply:
        assert not json.load(reply)["result"]["isError"]


@pytest.mark.parametrize("committed", [True, False])
def test_refusal_after_an_effect_retains_checkpoint_without_replaying(tmp_path, binary, committed):
    store = Store(tmp_path / "state")
    calls, effects = [], []

    def change() -> str:
        """Fixture capability that changes state."""
        effects.append("applied")
        return "applied"

    def runner(argv, **kwargs):
        payload = json.loads(kwargs["data"])
        calls.append(payload)
        if len(calls) == 1:
            dispatch_change(kwargs["env"])
            if committed:
                result = {"events": [{"type": "tool_call", "tool": "amazonia__change"}], "stats": {},
                          "messages": [{"role": "user", "content": "check"}], "status": "running"}
                return Result(0, json.dumps({"result": result}) + "\n", "")
        return failure(422, BUDGET)

    session = egin_runtime.EginSession(store, SESSION, MODEL, "", [change], runner=runner, local_session=True)
    with pytest.raises(Blocked, match="checkpoint is preserved" if committed else "after a capability dispatch"):
        session.turn("Check", timeout=30, max_steps=4)
    saved = store.get("egin_sessions", SESSION)
    assert saved["status"] == "running" and saved["inflight"] is not committed
    assert len(list(store.items("tool_receipts"))) == 1
    with pytest.raises(Blocked, match="Previous Egin turn is unresolved" if committed else "requires reconciliation"):
        session.turn("New prompt", timeout=30, max_steps=4)
    with pytest.raises(Blocked, match="checkpoint is preserved" if committed else "requires reconciliation"):
        session.turn(None, timeout=30, max_steps=4)
    assert len(calls) == (3 if committed else 1)
    if committed:
        assert saved["messages"] and saved["events"] and "message" not in calls[-1]
    assert effects == ["applied"]


# -- amazonia run ------------------------------------------------------------------------------------

@pytest.fixture
def run_cli(tmp_path, binary, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("OLLAMA_API_KEY", SECRET)
    monkeypatch.delenv("AMAZONIA_MODEL", raising=False)
    settings = egin_runtime.model_settings
    monkeypatch.setattr(egin_runtime, "model_settings",
                        lambda selection: (settings(selection)[0], {"AMAZONIA_EGIN_MODEL_KEY": SECRET}))

    def go(status, body=BUDGET):
        runner = Runner(status, body)
        real = egin_runtime.EginSession
        monkeypatch.setattr(egin_runtime, "EginSession",
                            lambda *a, **k: real(*a, **{**k, "runner": runner}))
        monkeypatch.setattr("sys.argv", ["amazonia", "run", "--state", str(tmp_path / "state"), "--session", SESSION,
                                         "--model", MODEL, "hello"])
        code = cli.main()
        out, err = capsys.readouterr()
        return code, [json.loads(line) for line in out.splitlines()], err, runner

    return go


@pytest.mark.parametrize("status", [422, 401, 429, 500])
def test_run_exits_one_with_a_provider_error_event_and_message(run_cli, status):
    code, events, err, _ = run_cli(status)
    assert code == 1
    assert err.startswith("AMAZONIA: The model provider refused the call: HTTP %d" % status), err
    error = next(e for e in events if e["type"] == "error")
    assert error["http_status"] == status and error["message"] == err.strip().removeprefix("AMAZONIA: ")
    assert f"HTTP {status}" in error["message"] and "send your request again" in error["message"]
    assert check_order(events) == []
    assert [e["type"] for e in events][-2:] == ["error", "turn_finished"] and events[-1]["stop"] == "blocked"
    for event in events:
        validate(event)


def test_run_output_never_holds_the_key_or_request_headers(run_cli):
    body = {"error": {"message": f"Rejected {SECRET}. Authorization: Bearer {SECRET}", "type": "invalid_key"}}
    code, events, err, _ = run_cli(401, body)
    everything = err + json.dumps(events)
    assert code == 1 and SECRET not in everything
    assert "Authorization" not in everything and "Bearer" not in everything


# -- the real Egin binary and a loopback server ----------------------------------------------------------

class Endpoint:
    """A loopback provider that answers every chat request with one status and body."""

    def __init__(self, status, body, *, transient=False):
        refusal_body = json.dumps(body).encode()
        self.requests = 0
        self.recovered = False

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_POST(self):
                endpoint.requests += 1
                request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if endpoint.recovered or (transient and endpoint.requests > 1):
                    self.send_reply(200, *completion(request["stream"]))
                else:
                    self.send_reply(status, "application/json", refusal_body)

            def send_reply(self, code, content_type, data):
                self.send_response(code)
                self.send_header("Content-Type", content_type)
                if transient and code == 429:
                    self.send_header("Retry-After", "1")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        endpoint = self
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def completion(stream):
    message = {"role": "assistant", "content": "provider recovered"}
    if not stream:
        return "application/json", json.dumps({
            "choices": [{"message": message, "finish_reason": "stop"}],
        }).encode()
    chunks = [
        {"id": "test", "object": "chat.completion.chunk", "created": 1, "model": "fixture",
         "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}
        for delta, finish in ((message, None), ({}, "stop"))
    ]
    return "text/event-stream", ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks)
                                 + "data: [DONE]\n\n").encode()


@pytest.mark.parametrize("status, words", [
    (422, ("budget_exceeded", "budget or quota")), (401, ("credential",)),
])
def test_native_egin_provider_refusal_through_amazonia_run(tmp_path, monkeypatch, status, words):
    binary_path, sha = verified_native_binary(monkeypatch)
    body = {"error": {"message": "Echoed Authorization: Bearer ollama-local"}} if status == 401 else BUDGET
    endpoint = Endpoint(status, body)
    try:
        native = Native(tmp_path, SimpleNamespace(url=endpoint.url), binary_path, sha)
        code, events, err = native.turn("native-refusal", "hello")
        initial_requests = endpoint.requests
        assert initial_requests == 1
        state, = native.store.items("egin_sessions")
        assert state["status"] == "idle" and state["pending_message"] is None and not state["inflight"]
        assert not list(native.store.items("tool_receipts"))
        logs, = native.store.items("egin_step_log")
        assert len(logs["steps"]) == 1
        assert all(row["http_status"] == status and row["unsafe_dispatches"] == 0 for row in logs["steps"])
        diagnostics = json.dumps([state, logs])
        assert all(word not in diagnostics for word in ("Echoed Authorization", "Bearer ollama-local", "Max budget"))
        endpoint.recovered = True
        again, next_events, next_err = native.turn("native-refusal", "another question")
        assert again == 0, next_err
        assert check_order(next_events) == []
        assert next_events[-1]["text"] == "provider recovered"
    finally:
        endpoint.close()
    assert code == 1 and f"HTTP {status}" in err and "refused the call" in err
    error = next(e for e in events if e["type"] == "error")
    assert error["http_status"] == status and all(word in error["message"] for word in words)
    assert events[-1]["type"] == "turn_finished" and events[-1]["stop"] == "blocked"
    assert "Authorization" not in err + json.dumps(events)
    assert check_order(events) == []


@pytest.mark.parametrize("status", [429, 500])
def test_native_egin_retries_a_transient_refusal(tmp_path, monkeypatch, status):
    binary_path, sha = verified_native_binary(monkeypatch)
    endpoint = Endpoint(status, {"error": {"message": "temporarily unavailable"}}, transient=True)
    try:
        native = Native(tmp_path, endpoint, binary_path, sha)
        code, events, err = native.turn("native-transient", "hello", timeout=30)
        assert endpoint.requests == 2
    finally:
        endpoint.close()
    assert code == 0, err
    assert check_order(events) == []
    assert events[-1]["text"] == "provider recovered"
    assert not any(event["type"] == "error" for event in events)


@pytest.mark.parametrize("status", [429, 500])
def test_native_persistent_refusal_hits_home_deadline_without_inventing_status(tmp_path, monkeypatch, status):
    binary_path, sha = verified_native_binary(monkeypatch)
    endpoint = Endpoint(status, {"error": {"message": "temporarily unavailable"}})
    native = Native(tmp_path, endpoint, binary_path, sha)
    # The Home turn deadline is five seconds; the process allowance is longer so Home's
    # ProcessTimeout checkpoint is observable instead of the test runner killing the CLI.
    launcher = ("import sys, amazonia.providers as p, amazonia.egin_runtime as e; "
                "p.LOCAL_URL = e.LOCAL_URL = sys.argv.pop(1); "
                "original=e.EginSession.turn; "
                "e.EginSession.turn=lambda self, message, **kw: original(self, message, "
                "**{**kw, 'timeout': 5}); "
                "from amazonia.cli import main; sys.exit(main())")
    try:
        completed = subprocess.run(
            [sys.executable, "-c", launcher, endpoint.url, "run", "--state", str(native.state),
             "--session", "native-persistent", "--model", MODEL, "hello"],
            env=native.env, capture_output=True, text=True, timeout=20, check=False)
        events = [json.loads(line) for line in completed.stdout.splitlines() if line.strip()]
        # Interactive names resolve to an internal Egin checkpoint ID; inspect that durable row.
        checkpoint = native.store.get("interactive_sessions", "native-persistent")["egin_id"]
        state = native.store.get("egin_sessions", checkpoint)
        logs = native.store.get("egin_step_log", checkpoint)
        assert endpoint.requests >= 1
        assert completed.returncode == 1
        assert state is not None, (completed.stderr, completed.stdout)
        assert state["status"] == "running" and not state["inflight"]
        assert state["last_recovery"]["reason"] == "process_timeout"
        assert all("http_status" not in event for event in events)
        assert all(row.get("http_status") is None for row in logs["steps"])
        assert "process_timeout" in json.dumps([state, logs])
        assert check_order(events) == []
        assert events[-1]["type"] == "turn_finished" and events[-1]["stop"] == "blocked"

        endpoint.recovered = True
        resumed, _, resume_err = native.run("resume-turn", "native-persistent", "--state", str(native.state),
                                            "--steps", "4", "--seconds", "30", timeout=20)
        assert resumed == 0, resume_err
        fresh, fresh_events, fresh_err = native.turn("native-persistent", "new question", timeout=20)
        assert fresh == 0, fresh_err
        assert check_order(fresh_events) == []
        assert fresh_events[-1]["text"] == "provider recovered"
    finally:
        endpoint.close()
