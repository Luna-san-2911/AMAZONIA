"""Shared offline fixtures for the R38 Stage A replay corpus.

No SSH, SLURM, network or model calls: the Home uses a scripted fake Remote,
Egin steps use a fake runner with a placeholder binary, and every capability
call goes through the real ``egin_bridge.rpc`` surface.
"""
import json

import pytest

from amazonia.actions import Actions
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import Capabilities, rpc
from amazonia.home import Home
from amazonia.storage import checksum

HOST = {"id": "host-1", "ssh_alias": "host-1", "root": "/srv/amazonia", "revision": "a" * 40}


class FakeRemote:
    """Scripted Remote: each operation returns a value or raises an exception."""

    def __init__(self):
        self.replies, self.requests = {}, []

    def request(self, operation, **arguments):
        self.requests.append((operation, arguments))
        reply = self.replies.get(operation, {"operation": operation, **arguments})
        if isinstance(reply, BaseException):
            raise reply
        return reply


def pin_clock(monkeypatch, store, proposal, offset=3600):
    """Pin the F1.5 expiry clock to `offset` seconds after `proposal` was made."""
    from amazonia import proposal_expiry
    made = store.get("proposals", proposal)["created_at"]
    monkeypatch.setattr(proposal_expiry, "clock", lambda: made + offset)


@pytest.fixture
def remote():
    return FakeRemote()


@pytest.fixture
def home(tmp_path, remote):
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=lambda host: remote)
    home.store.put("hosts", "host-1", {"host": HOST})
    yield home
    home.ssh_sessions.close()


@pytest.fixture
def core_call(home):
    """Call one Home capability through the MCP RPC surface; return (is_error, payload)."""
    caps = Capabilities(create_tools(home, Actions(home), "replay"))
    return lambda name, arguments: call(caps, name, arguments)


@pytest.fixture
def rpc_call():
    """Call any Capabilities object through the MCP RPC surface."""
    return call


def call(caps, name, arguments):
    reply = rpc(caps, {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                       "params": {"name": name, "arguments": arguments}})["result"]
    payload = json.loads(reply["content"][0]["text"])
    return reply["isError"], payload["error"] if reply["isError"] else payload


@pytest.fixture
def binary(tmp_path, monkeypatch):
    """A placeholder Egin binary: the fake runner never executes it."""
    path = tmp_path / "egin"
    path.write_text("test-only binary placeholder")
    monkeypatch.setenv("AMAZONIA_EGIN_BIN", str(path))
    monkeypatch.setenv("AMAZONIA_EGIN_SHA256", checksum(path))
    return path
