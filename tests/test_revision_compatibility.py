"""Pinned Home–Remote revisions and store-schema compatibility tests."""
import json
import pytest
from conftest import remote_path

from amazonia import __version__, PROTOCOL
from amazonia.remote import Host, Remote, configure
from amazonia.process import Result
from amazonia.storage import Blocked, Store


def test_remote_requires_matching_git_revision_and_schema():
    expected = "a" * 40
    host = Host("cluster", "existing-ssh-alias", "/remote/amazonia", expected)
    reply = {"protocol": PROTOCOL, "version": __version__,
             "revision": expected, "state_schema": 1,
             "ok": True, "result": {"status": "ready"}}

    def make_runner(response):
        def execute(argv, **kwargs):
            return Result(0, json.dumps(response), "")
        return execute

    assert Remote(host, runner=make_runner(reply)).request("status") == {"status": "ready"}
    with pytest.raises(Blocked, match="pinned Git revision mismatch"):
        Remote(host, runner=make_runner({**reply, "revision": "b" * 40})).request("status")
    with pytest.raises(Blocked, match="state schema"):
        Remote(host, runner=make_runner({**reply, "state_schema": 2})).request("status")
    with pytest.raises(Blocked, match="version or protocol"):
        Remote(host, runner=make_runner({**reply, "version": "old"})).request("status")
    with pytest.raises(Blocked, match="pinned Git revision mismatch"):
        Remote(host, runner=make_runner({k:v for k,v in reply.items()
                                          if k != "revision"})).request("status")


def test_remote_configuration_binds_revision_to_python_runtime(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    root = tmp_path / "science"
    root.mkdir()
    pinned = "c" * 40
    monkeypatch.setenv("SLURM_JOB_ID", "12345")
    settings = {
        "id": "site", "revision": pinned, "roots": [remote_path(root)],
        "python": remote_path(tmp_path / "install" / "revisions" / pinned / ".venv/bin/python"),
        "policy": {"partitions": {}}}
    result = configure(store, settings)
    assert result["state_schema"] == 1
    assert store.get("host", "state_schema")["installed_revision"] == pinned
    assert configure(store, settings)["configured"] == "site"
    with pytest.raises(Blocked, match="pinned installation revision"):
        configure(Store(tmp_path / "new-state"), {**settings,
                  "python": remote_path(tmp_path / "wrong/bin/python")})
    with pytest.raises(Blocked, match="migration"):
        configure(store, {**settings, "revision": "d" * 40,
                          "python": settings["python"].replace(pinned, "d"*40)})


def test_unknown_state_schema_is_rejected(tmp_path, monkeypatch):
    store = Store(tmp_path / "state")
    root = tmp_path / "science"
    root.mkdir()
    pinned = "a" * 40
    monkeypatch.setenv("SLURM_JOB_ID", "12345")
    settings = {
        "id": "site", "revision": pinned, "roots": [remote_path(root)],
        "python": remote_path(tmp_path / "install" / "revisions" / pinned / ".venv/bin/python"),
        "policy": {}}
    store.put("host", "state_schema", {"version": 999})
    with pytest.raises(Blocked, match="Unknown remote storage schema"):
        configure(store, settings)



def test_runtime_rejects_unknown_or_changed_schema_even_with_valid_config(runtime):
    from amazonia.remote import config_for
    store, scheduler, config, root = runtime
    assert config_for(store)["revision"] == "a" * 40
    store.put("host", "state_schema", {"version": 42,
                                       "installed_revision": "a"*40})
    with pytest.raises(Blocked, match="state schema"):
        config_for(store)
    store.put("host", "state_schema", {"version": 1,
                                       "installed_revision": "b"*40})
    with pytest.raises(Blocked, match="state schema"):
        config_for(store)
