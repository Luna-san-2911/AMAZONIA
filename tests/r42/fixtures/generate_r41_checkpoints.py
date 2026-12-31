"""Generate real R41 checkpoints with native Egin and the loopback test provider."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from amazonia import egin_runtime, providers
from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities
from amazonia.egin_runtime import EginSession, TurnBudgetExhausted, verified_binary
from amazonia.home import Home
from amazonia.model_profiles import FAMILIES, family_of
from amazonia.session_registry import open_interactive
from amazonia.storage import Store

COMMIT = "ee5b06b"
OUT = Path(sys.argv[1])
ROUTES = {"generic": "ollama-local:fixture"}
for pattern, family in FAMILIES:
    ROUTES[family] = "ollama-local:" + pattern + "-fixture"
for family, selection in ROUTES.items():
    assert family_of(selection) == family

source = Store(Path(os.environ["AMAZONIA_EGIN_TEST_STATE"]))
binary, binary_sha = verified_binary(source)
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
# Keep the local endpoint stable so the R41 binding can be reproduced by migration tests.
providers.LOCAL_URL = egin_runtime.LOCAL_URL = "http://localhost:11434"
root = Path(tempfile.mkdtemp(prefix="r42-native-fixture-"))
home = Home(root / "state", root / "vault", remote_factory=lambda host: None)
home.store.put("runtime", "egin", source.get("runtime", "egin"))
files = {}
try:
    for family, selection in ROUTES.items():
        sessions = {}
        for outcome in ("settled", "paused"):
            name = f"r41-{family}-{outcome}"
            with open_interactive(home.store, name, selection) as key:
                session = EginSession(home.store, key, selection, "",
                                      create_tools(home, Actions(home), name), local_session=True)
                if outcome == "settled":
                    replies.append("Fixture reply from the loopback provider.")
                    result = session.turn("Fixture request: summarize my projects", max_steps=2)
                    assert result["text"] == "Fixture reply from the loopback provider."
                else:
                    replies.append(("amazonia__inspect_status", {"scope": "overview"}))
                    try:
                        session.turn("Fixture request: summarize my projects", max_steps=1)
                    except TurnBudgetExhausted:
                        pass
                    else:
                        raise AssertionError("paused run did not exhaust its one-step budget")
            checkpoint = home.store.get("egin_sessions", key)
            expected = ("done", False) if outcome == "settled" else ("running", False)
            assert (checkpoint["status"], checkpoint["inflight"]) == expected
            prompt = session.instructions.replace("\r\n", "\n").rstrip("\n") + "\n"
            sessions[name] = {"selection": selection, "outcome": outcome, "egin_id": key,
                              "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest()}
        keep = {record["egin_id"] for record in sessions.values()}
        records = {}
        for category in ("interactive_sessions", "egin_sessions", "egin_effect_intents", "egin_step_log",
                         "tool_receipts", "proposals"):
            folder = home.store.root / category
            if folder.is_dir():
                rows = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))}
                records[category] = {key: value for key, value in rows.items()
                                    if key in keep or value.get("egin_id") in keep}
        for row in records.get("interactive_sessions", {}).values():
            row["local_pid"] = None
        for row in records.get("egin_sessions", {}).values():
            row["messages"][0]["content"] = row["messages"][0]["content"].replace(
                row["messages"][0]["content"].split("# Environment\n", 1)[1].split("\n", 1)[0],
                "Working directory: /workspace. Commands and relative paths run there.")
        files[family] = {"family": family, "sessions": sessions, "records": records}
    specs = Capabilities(create_tools(home, Actions(home), "fixture")).specs
finally:
    home.ssh_sessions.close()
    shutil.rmtree(root, ignore_errors=True)
    server.shutdown()
    thread.join(timeout=2)

OUT.mkdir(parents=True, exist_ok=True)
for family, data in files.items():
    data = {"generated_by": "open_interactive + native EginSession.turn at ee5b06b (R41), loopback provider",
            "release": "R41", "commit": COMMIT, "binary_sha256": binary_sha, **data}
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True)
    assert str(root) not in payload and str(Path.home()) not in payload
    (OUT / f"{family}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
(OUT / "home_specs.json").write_text(json.dumps(specs, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
                                     encoding="utf-8")
print(json.dumps({family: {name: info["prompt_sha256"][:12] for name, info in data["sessions"].items()}
                  for family, data in files.items()}, sort_keys=True))
