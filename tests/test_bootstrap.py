"""Remote bootstrap cannot exceed explicitly approved site resources."""
import pytest

from amazonia.remote import Remote, Host
from amazonia.models import Resources
from amazonia.process import Result
from amazonia.storage import Blocked


def test_bootstrap_requires_approved_resource_partition_and_account():
    host = Host("cluster", "sshconfig", "/remote/amazonia", "a"*40)
    calls = []
    def runner(argv, **kwargs):
        calls.append((argv, kwargs))
        return Result(0, "12345;cluster", "")
    remote = Remote(host, runner=runner)
    policy = {"partitions": {"cpu": {
        "cpus": 2, "memory_mb": 4000, "minutes": 30,
        "accounts": ["account"], "qos": ["normal"]}}}
    base = Resources("cpu", 1, 1000, 10, account="account", qos="normal")
    bundle = {"revision": "a" * 40, "name": "amazonia_research-0.1.0a1-py3-none-any.whl",
              "sha256": "b" * 64, "size_bytes": 1000}
    result = remote.bootstrap(resources=base, roots=["/science/blueberry"],
                              policy=policy, bundle=bundle)
    assert "git clone" not in calls[0][1]["data"]
    assert "pip install --no-index --no-deps" in calls[0][1]["data"]
    assert "sha256sum -c -" in calls[0][1]["data"]
    assert result == "12345"
    assert len(calls) == 1
    with pytest.raises(Blocked, match="approved cpus"):
        remote.bootstrap(resources=Resources("cpu", 3, 1000, 10,
                         account="account", qos="normal"),
                         roots=["/science/blueberry"], policy=policy, bundle=bundle)
    with pytest.raises(Blocked, match="not authorized"):
        remote.bootstrap(resources=Resources("cpu", 1, 1000, 10,
                         account="wrong", qos="normal"),
                         roots=["/science/blueberry"], policy=policy, bundle=bundle)
    with pytest.raises(Blocked, match="partition"):
        remote.bootstrap(resources=Resources("unknown", 1, 1000, 10,
                         account="account", qos="normal"),
                         roots=["/science/blueberry"], policy=policy, bundle=bundle)
    assert len(calls) == 1
