"""R38 Stage A guards: redaction, transport faults, call budgets and the phase 1 binding.

These hold on main and must keep holding through every phase 1 task. They are plain
tests (no xfail): a failure means a change broke an invariant, not that a task landed.
"""
import json
import sys
import threading

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, replay_safe_read
from amazonia.egin_runtime import EginSession
from amazonia.process import checked
from amazonia.storage import Blocked, Store, digest
from amazonia.task_runtime import task_state

SECRET, HOSTPORT, PATH = "sk-fixture-secret", "host-1.example:22", "/home/someone/private-root"


def stderr_failure():
    script = f"import sys; sys.stderr.write('ssh: connect to {HOSTPORT} refused; key {PATH}/id'); sys.exit(255)"
    checked([sys.executable, "-c", script])


def wrapped_os_error():
    try:
        open(PATH + "/data.csv")
    except OSError as exc:
        raise Blocked(str(exc)) from exc


def body_type_error():
    raise TypeError(f"unsupported value {SECRET!r} for {HOSTPORT} at {PATH}")


@pytest.mark.parametrize("raise_it", [
    lambda: open(PATH + "/data.csv"),
    lambda: int(SECRET),
    lambda: {}[SECRET],
    stderr_failure,
    wrapped_os_error,
    body_type_error,
], ids=["os-error-path", "value-error-value", "key-error-key", "blocked-process-stderr",
        "blocked-str-wrapper", "body-type-error"])
def test_exception_text_never_reaches_the_model(rpc_call, raise_it):
    def fixture_read() -> str:
        """Fail inside library or helper code."""
        raise_it()

    failed, error = rpc_call(Capabilities([fixture_read]), "fixture_read", {})
    text = json.dumps(error)
    assert failed and not any(leak in text for leak in (SECRET, HOSTPORT, "someone", "private-root")), text


@pytest.mark.parametrize("exc", [TimeoutError("timed out reading host-1:22"),
                                 ConnectionResetError("connection to host-1:22 reset by peer")],
                         ids=["timeout", "ssh-drop"])
def test_transport_fault_maps_to_interrupted(core_call, remote, exc):
    remote.replies["campaign"] = exc
    failed, error = core_call("inspect_status", {"host": "host-1", "campaign": "campaign-1",
                                                 "scope": "campaign"})
    assert failed and error["code"] == "TRANSPORT_INTERRUPTED" and error["retryable"] is False
    assert "inspect_status" in error["suggested_tools"] and "action_history" in error["suggested_tools"]
    assert "host-1:22" not in json.dumps(error)


def test_parallel_calls_respect_the_64_call_cap(rpc_call):
    def ping() -> str:
        """Return a constant."""
        return "pong"

    caps, outcomes = Capabilities([ping]), []
    workers = [threading.Thread(target=lambda: outcomes.append(rpc_call(caps, "ping", {})[0]))
               for _ in range(80)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()
    assert outcomes.count(False) == 64 and outcomes.count(True) == 16
    assert caps.dispatch_counts == (64, 64)


def test_same_failing_call_twice_reports_no_progress(rpc_call):
    attempts = []

    def read_public(filename: str) -> str:
        """Read a public file."""
        attempts.append(filename)
        raise ValueError("Read only public files with a bounded page")

    @replay_safe_read
    def action_schema() -> dict:
        """Schema."""
        return {}

    caps = Capabilities([read_public, action_schema])
    caps.task = task_state("fixture", constraints={}, criteria=["reply"])
    codes = [rpc_call(caps, "read_public", {"filename": "description"})[1]["code"] for _ in range(3)]
    assert codes[2] == "NO_PROGRESS" and len(attempts) == 2
    error = rpc_call(caps, "read_public", {"filename": "description"})[1]
    assert "action_schema" in error["suggested_tools"]
    assert rpc_call(caps, "read_public", {"filename": "description.txt"})[1]["code"] != "NO_PROGRESS"


# Computed on main 61a2ebf (src/ is identical at r38/reliability 2a81799).
HOME_SPECS_SHA256 = "fc5ab395e2541a5ab1aa2e17e1d76a53a20a1094c8af7a56faf54737b020c1ab"
HOME_INSTRUCTIONS_SHA256 = "e0a6212c017a39d68e86a31e7453d16942a9db26a7438772679405226a21ae77"
BINDING = ("Phase 1 must be binding-safe (R38 plan rule 2): the Egin binding digest covers the "
           "tool specs and instructions, so changing them strands every saved checkpoint. "
           "Move the change to phase 3 with a migration tested on R37 checkpoints.")


def test_phase_one_keeps_the_home_binding_inputs(home):
    specs = Capabilities(create_tools(home, Actions(home), "binding")).specs
    assert digest(specs) == HOME_SPECS_SHA256, BINDING
    agent = EginSession(Store(home.store.root / "binding"), "binding", "ollama-local:fixture", "", [])
    assert digest(agent.instructions) == HOME_INSTRUCTIONS_SHA256, BINDING
