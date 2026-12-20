"""Probe persistent Egin in a disposable loopback fixture with a mock model."""
from base64 import b64decode
import json
import os
from pathlib import Path
import socket
import subprocess
from time import monotonic, sleep
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from amazonia.egin_bridge import Capabilities, bridge
from amazonia.egin_runtime import _agent_folder, model_settings, verified_binary
from amazonia.storage import Store


def test_verified_native_server_reuses_a_process_and_streams_mock_events(tmp_path, monkeypatch, mock_provider):
    source = os.environ.get("AMAZONIA_EGIN_TEST_STATE")
    if not source:
        pytest.skip("Set AMAZONIA_EGIN_TEST_STATE to the installed Egin state directory")
    binary, _ = verified_binary(Store(Path(source)))
    monkeypatch.setattr("amazonia.egin_runtime.LOCAL_URL", mock_provider.url)
    settings, credentials = model_settings("ollama-local:fixture")
    settings["vision"] = True
    calls = []

    def probe() -> str:
        """Read the synthetic probe result."""
        calls.append("called")
        return "fixture-probe-evidence"

    directory = tmp_path / "native"
    directory.mkdir()
    _agent_folder(directory, settings, "Use the supplied local fixture tools.")
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    token = "synthetic-local-server-fixture"

    def send(path, data=None, mime="application/json", authorized=True):
        headers = {"Content-Type": mime}
        if authorized:
            headers["Authorization"] = "Bearer " + token
        body = data if isinstance(data, bytes) or data is None else json.dumps(data).encode()
        return urlopen(Request(base + path, data=body, headers=headers), timeout=4)

    def wait_done(session, text):
        deadline = monotonic() + 12
        while monotonic() < deadline:
            with send("/sessions/" + session) as remote:
                state = json.load(remote)
            if state.get("status") == "done" and text in json.dumps(state):
                return
            sleep(0.1)
        pytest.fail("Resident Egin did not complete the scripted turn: " + str(state)[:900])

    mock_provider.replies.extend([("amazonia__probe", {}), "fixture turn one done", "fixture turn two done"])
    allow = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR"}
    env = {key: value for key, value in os.environ.items() if key.upper() in allow}
    with bridge(Capabilities([probe])) as (url, bridge_key), (tmp_path / "serve.log").open("w+") as log:
        env.update(credentials, EGIN_TOKEN=token, AMAZONIA_EGIN_BRIDGE_URL=url,
                   AMAZONIA_EGIN_BRIDGE_TOKEN=bridge_key)
        process = subprocess.Popen([str(binary), "serve", str(directory), "--port", str(port)],
                                   stdout=log, stderr=log, env=env)
        try:
            deadline = monotonic() + 10
            while monotonic() < deadline:
                try:
                    with send("/sessions") as response:
                        assert response.status == 200
                    break
                except URLError as exc:
                    if isinstance(exc, HTTPError) or process.poll() is not None:
                        raise
                    sleep(0.1)
            else:
                pytest.fail("Resident Egin did not start on loopback")
            with pytest.raises(HTTPError) as forbidden:
                send("/sessions", authorized=False)
            assert forbidden.value.code in (401, 403)
            with send("/sessions", {}) as response:
                session = json.load(response)["id"]
            # Only this explicitly attached synthetic image reaches the mock model.
            fixture = b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/Z1sAAAAASUVORK5CYII=")
            with send(f"/sessions/{session}/files?name=fixture.png", fixture, "image/png") as response:
                uploaded = json.load(response)
                assert uploaded["size"] == len(fixture)
            try:
                with send(f"/sessions/{session}/messages", {"message": "Run the allowed probe", "files": [uploaded]}):
                    pass
            except HTTPError as exc:
                pytest.fail("Resident Egin rejected its uploaded fixture: " + exc.read(500).decode(errors="replace"))
            wait_done(session, "fixture turn one done")
            with send(f"/sessions/{session}/messages", {"message": "Continue the same conversation"}):
                pass
            wait_done(session, "fixture turn two done")
            with send(f"/sessions/{session}/events") as stream:
                assert stream.headers["Content-Type"].startswith("text/event-stream")
                for _ in range(80):
                    line = stream.readline()
                    if b"fixture turn one done" in line:
                        break
                else:
                    pytest.fail("Resident Egin stream did not replay the first turn's completion")
            assert process.poll() is None and calls == ["called"]
            assert len(mock_provider.requests) == 3
            assert "data:image/png;base64," in json.dumps(mock_provider.requests[0]["messages"])
        finally:
            process.terminate()
            process.wait(timeout=10)
