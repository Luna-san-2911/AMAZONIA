"""Native migration proof for old Home checkpoints generated through the loopback provider."""
from __future__ import annotations

import copy
import io
import json
import os
import subprocess
import sys
import tarfile
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from pathlib import Path

import pytest

from amazonia import egin_runtime, home_migration, providers
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import DefinitionChanged, EginSession, verified_binary
from amazonia.route_context import session_settings
from amazonia.storage import checksum, digest
from r38.conftest import home, remote  # noqa: F401 - Home fixtures
from r38.native_state import verified_native_binary

REPO = Path(__file__).resolve().parents[2]
ROOT = Path(__file__).with_name("fixtures") / "r41_checkpoints"
FAMILIES = ("generic", "nemotron")
CASES = [(family, outcome) for family in FAMILIES for outcome in ("settled", "paused")]
R41_SPECS = "0403add18ed35e0d07e0ffd3b5f760eb6937af24f94a84ea5d30c858ec2f8014"
PROMPTS = {"generic": "f1f49e574d2c6c6cb3832e58c2f208d341fd2155ca95a32c945fb0f3bd900f69",
           "nemotron": "d2824d797b4cbc24f4298afa22b3ce9e161968efa70624157da22a62d30b4754"}


def seed(store, family, outcome, root):
    data = json.loads((root / f"{family}.json").read_text(encoding="utf-8"))
    for category, rows in data["records"].items():
        for key, row in rows.items():
            store.put(category, key, copy.deepcopy(row))
    label = f"r41-{family}-{outcome}"
    meta = data["sessions"][label]
    return label, meta["egin_id"], meta["selection"]


def current_identity(home, selection, binary, key):
    from amazonia.egin_runtime import EGIN_REVISION, definition_settings
    state = home.store.get("egin_sessions", key)
    settings, _ = session_settings(home.store, selection, state, definition_settings(selection))
    return [EGIN_REVISION, checksum(binary), selection, settings]


@pytest.fixture(scope="module")
def native_fixture_root(tmp_path_factory):
    with pytest.MonkeyPatch.context() as monkeypatch:
        _, sha = verified_native_binary(monkeypatch)
    saved_sha = json.loads((ROOT / "generic.json").read_text(encoding="utf-8"))["binary_sha256"]
    if sha == saved_sha:
        return ROOT
    # Fresh builds and other platforms have different binary digests in their bindings.
    base = tmp_path_factory.mktemp("previous-home")
    archive = subprocess.check_output(["git", "archive", "ee5b06b", "src/amazonia"], cwd=REPO)
    with tarfile.open(fileobj=io.BytesIO(archive)) as files:
        files.extractall(base, filter="data")
    output = base / "checkpoints"
    generator = ROOT.parent / "generate_r41_checkpoints.py"
    subprocess.run([sys.executable, str(generator), str(output)], cwd=base,
                   env={**os.environ, "PYTHONPATH": str(base / "src")}, check=True)
    return output


@pytest.fixture
def native_transport(home, monkeypatch):
    binary, sha = verified_native_binary(monkeypatch)
    home.store.put("runtime", "egin", {"path": str(binary), "revision": egin_runtime.EGIN_REVISION,
                                        "sha256": sha})
    monkeypatch.setattr(providers, "LOCAL_URL", "http://localhost:11434")
    monkeypatch.setattr(egin_runtime, "LOCAL_URL", "http://localhost:11434")
    replies = deque()

    class Provider(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            reply = replies.popleft()
            if isinstance(reply, tuple):
                name, args = reply
                message = {"role": "assistant", "tool_calls": [{"index": 0, "id": "call-fixture", "type": "function",
                           "function": {"name": name, "arguments": json.dumps(args)}}]}
                finish = "tool_calls"
            else:
                message, finish = {"role": "assistant", "content": reply}, "stop"
            chunks = [{"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                       "model": request.get("model", "fixture"), "choices": [{"index": 0, "delta": message,
                       "finish_reason": None}]}, {"id": "fixture", "object": "chat.completion.chunk", "created": 1,
                       "model": request.get("model", "fixture"), "choices": [{"index": 0, "delta": {},
                       "finish_reason": finish}]}]
            data = ("".join("data: " + json.dumps(chunk) + "\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer(("127.0.0.1", 11434), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(replies=replies)
    server.shutdown()
    thread.join(timeout=2)


def agent(home, key, selection):
    return EginSession(home.store, key, selection, "", create_tools(home, Actions(home), "fixture"),
                       local_session=True)


def test_real_r41_fixtures_cover_both_families_and_states():
    specs = json.loads((ROOT / "home_specs.json").read_text(encoding="utf-8"))
    row = next(row for row in home_migration.DEFINITIONS if row.release == "R41")
    assert specs == home_migration.frozen_specs(row.specs)
    for family in FAMILIES:
        data = json.loads((ROOT / f"{family}.json").read_text(encoding="utf-8"))
        assert data["commit"] == "ee5b06b"
        assert data["binary_sha256"] == json.loads(
            (ROOT / "generic.json").read_text(encoding="utf-8"))["binary_sha256"]
        assert data["generated_by"].endswith("loopback provider")
        assert {row["outcome"] for row in data["sessions"].values()} == {"settled", "paused"}
        assert {row["prompt_sha256"] for row in data["sessions"].values()} == {PROMPTS[family]}
        for label, meta in data["sessions"].items():
            checkpoint = data["records"]["egin_sessions"][meta["egin_id"]]
            assert checkpoint["status"] == ("done" if meta["outcome"] == "settled" else "running")
            assert checkpoint["inflight"] is False


@pytest.mark.parametrize("family,outcome", CASES)
def test_each_real_r41_checkpoint_migrates_and_runs_on_native_egin(
        home, family, outcome, native_fixture_root, native_transport):
    _label, key, selection = seed(home.store, family, outcome, native_fixture_root)
    binary, _sha = verified_binary(home.store)
    before = home.store.get("egin_sessions", key)
    row = home_migration.previous_definition(before, current_identity(home, selection, binary, key))
    assert row is not None and row.release == "R41"
    native_transport.replies.append("R42 native follow-up reply")
    current = agent(home, key, selection)
    result = (current.turn("Follow up on the same thread.", max_steps=2) if outcome == "settled"
              else current.turn(None, max_steps=2, renew_exhausted=True))
    assert result["text"] == "R42 native follow-up reply"
    after = home.store.get("egin_sessions", key)
    assert after["previous_definition"]["release"] == "R41"
    assert after["previous_definition"]["binding"] == before["binding"] != after["binding"]
    assert after["previous_definition"]["system_message"] == before["messages"][0]
    assert after["messages"][1:len(before["messages"])] == before["messages"][1:]
    assert digest(Capabilities(create_tools(home, Actions(home), "fixture")).specs) != R41_SPECS


@pytest.mark.parametrize("family", FAMILIES)
def test_in_flight_r41_checkpoint_is_refused_and_preserved(home, family, native_fixture_root, native_transport):
    _label, key, selection = seed(home.store, family, "paused", native_fixture_root)
    binary, _sha = verified_binary(home.store)
    paused = home.store.get("egin_sessions", key)
    assert home_migration.previous_definition(paused, current_identity(home, selection, binary, key))
    state = home.store.get("egin_sessions", key)
    state["inflight"] = {"step": 1}
    home.store.put("egin_sessions", key, state)
    path = home.store.path("egin_sessions", key)
    before = path.read_bytes()
    with pytest.raises(DefinitionChanged):
        agent(home, key, selection).turn(None, max_steps=2, renew_exhausted=True)
    assert path.read_bytes() == before
