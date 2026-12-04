"""Keep the simplified architecture import-compatible and model-tool bounded."""
import importlib.util

import pytest

from amazonia.storage import Blocked
from amazonia.home import Home
from amazonia.actions import Actions, ACTIONS
from amazonia.core_tools import create_tools
from amazonia.egin_bridge import MAX_TOOLS
from amazonia.action_contracts import describe_action
from amazonia.remote import Host, Remote, absolute_posix, ssh
from amazonia.remote_transport import (
    Host as TransportHost, Remote as TransportRemote,
    absolute_posix as transport_absolute_posix, ssh as transport_ssh,
)


def test_remote_public_api_survives_transport_split():
    assert Host is TransportHost
    assert Remote is TransportRemote
    assert ssh is transport_ssh
    assert absolute_posix is transport_absolute_posix


def test_retired_static_agent_routers_are_not_shipped():
    # Core's LLM now decides delegation; old hand-coded selectors were unused.
    assert importlib.util.find_spec("amazonia.routing") is None
    assert importlib.util.find_spec("amazonia.improvement") is None


def test_action_help_extraction_preserves_eight_tools(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    exposed = {tool.__name__: tool for tool in create_tools(home, actions, "clean")}
    assert len(exposed) == 8
    assert "action_schema" in exposed
    assert set(exposed).isdisjoint({"dispatch_action", "_dispatch", "execute"})
    assert len(exposed) <= MAX_TOOLS
    assert exposed["action_schema"]() == describe_action()
    for operation in ACTIONS:
        assert exposed["action_schema"](operation) == describe_action(operation)
    with pytest.raises(ValueError, match="Unknown action"):
        describe_action("unapproved")


def test_dispatch_remains_behind_human_approval(tmp_path):
    home = Home(tmp_path / "home", tmp_path / "vault")
    actions = Actions(home)
    rec = actions.propose("remember", {"project": "coffee", "text": "test"}, "session")
    assert rec["status"] == "pending"
    assert home.store.items("knowledge_outbox") == []
    with pytest.raises(Blocked):
        actions.execute(rec["id"], "session", "wrong fingerprint")
    assert actions.pending("session")[0]["id"] == rec["id"]

def test_only_egin_worker_runtime_is_packaged():
    import amazonia.code as code
    import amazonia.providers as providers
    from pathlib import Path
    assert not hasattr(code, "pi_worker")
    assert not hasattr(providers, "make_model")
    assert not (Path(code.__file__).parent / "pi_managed.mjs").exists()
