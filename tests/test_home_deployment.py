"""Home is the single headquarters; cluster is a subordinate staged installation.

These tests execute the actual bounded SSH payload receiver locally without
connecting to an institution's login node or launching a real Slurm job.
"""
import base64
import hashlib
import json
import shlex
import sys
from pathlib import Path

import pytest

from amazonia.bootstrap_package import RECEIVE_CODE, staged_relative_path
from amazonia.home import Home
from amazonia.models import Resources
from amazonia.process import Result, run
from amazonia.remote import Host, Remote
from amazonia.storage import Blocked, checksum


def _bundle(tmp_path, revision="a" * 40):
    name = "amazonia_research-0.1.0a1-py3-none-any.whl"
    path = tmp_path / name
    path.write_bytes(b"Fake release wheel for the transport test only.")
    return {"revision": revision, "path": str(path), "name": name,
            "sha256": checksum(path), "size_bytes": path.stat().st_size}


def _transport(argv, **kwargs):
    assert argv[0] == "ssh"
    assert "StrictHostKeyChecking=yes" in argv
    remote_command = shlex.split(argv[-1])
    if remote_command[:2] == ["python3", "-c"]:
        receipt = run([sys.executable, "-c", *remote_command[2:]],
                      data=kwargs["data"], timeout=15, limit=10_000)
        return receipt
    if remote_command[0] == "sbatch":
        return Result(0, "12345;testcluster\n", "")
    raise AssertionError("Unexpected SSH operation")


def test_verified_ssh_staging_retries_same_wheel_idempotently(tmp_path):
    bundle = _bundle(tmp_path)
    host = Host("hpc", "hpc-alias", str(tmp_path / "remote"), bundle["revision"],
                headquarters_id="home-primary")
    remote = Remote(host, runner=_transport)
    first = remote.stage_bundle(bundle)
    second = remote.stage_bundle(bundle)
    assert first == second
    staged = Path(first["path"])
    assert staged.is_file()
    assert staged.read_bytes() == Path(bundle["path"]).read_bytes()
    assert first["sha256"] == bundle["sha256"]
    staged.write_bytes(b"corrupted")
    with pytest.raises(Blocked, match="unconfirmed"):
        remote.stage_bundle(bundle)
    assert staged.read_bytes() == b"corrupted"


def test_staging_rejects_symlink_and_unauthorized_revision(tmp_path):
    bundle = _bundle(tmp_path)
    host = Host("hpc", "alias", str(tmp_path / "remote"), bundle["revision"])
    remote = Remote(host, runner=_transport)
    with pytest.raises(Blocked, match="revision"):
        remote.stage_bundle({**bundle, "revision": "b" * 40})
    symlink = tmp_path / "link.whl"
    symlink.symlink_to(bundle["path"])
    with pytest.raises(Blocked, match="symlink"):
        remote.stage_bundle({**bundle, "path": str(symlink)})


def test_receive_code_rejects_corrupted_payload_without_partial_publication(tmp_path):
    bundle = _bundle(tmp_path)
    root = tmp_path / "install"
    relative = staged_relative_path(bundle)
    encoded = base64.b64encode(b"BAD" * 20).decode("ascii")
    result = run([sys.executable, "-c", RECEIVE_CODE, str(root), relative,
                  bundle["sha256"], str(bundle["size_bytes"])],
                 data=encoded, timeout=10)
    assert result.code != 0
    assert not (root / relative).exists()


def test_home_registers_exactly_one_subordinate_remote_base(tmp_path, monkeypatch):
    import amazonia.bootstrap_package as package
    revision = "c" * 40
    bundle = _bundle(tmp_path, revision)
    monkeypatch.setattr(package, "build_bundle",
                        lambda store, sha, **kw: bundle if sha == revision else None)

    class Stub:
        stages = []
        launches = []
        def __init__(self, host):
            self.host = host
        def stage_bundle(self, item):
            self.stages.append((self.host.headquarters_id, item["sha256"]))
            return {"path": str(Path(self.host.root) / staged_relative_path(item)),
                    "sha256": item["sha256"], "size_bytes": item["size_bytes"]}
        def bootstrap(self, **kwargs):
            self.launches.append((self.host.headquarters_id, kwargs))
            return "99101"

    root = tmp_path / "home"
    home = Home(root, tmp_path / "vault", remote_factory=Stub)
    first_id = home.headquarters["id"]
    home2 = Home(root, tmp_path / "vault", remote_factory=Stub)
    assert home2.headquarters["id"] == first_id
    host = Host("hipergator", "trusted-ssh", "/blue/test/amazonia", revision)
    resources = Resources("cpu", 1, 1000, 10, account="munoz", qos="normal")
    policy = {"partitions": {"cpu": {"cpus": 2, "memory_mb": 2048,
               "minutes": 60, "accounts": ["munoz"], "qos": ["normal"]}}}
    registered = home.register_host(host, roots=["/blue/test"], resources=resources,
                                    policy=policy)
    assert registered["status"] == "bootstrap_submitted"
    assert registered["host"]["headquarters_id"] == first_id
    assert registered["bundle"]["sha256"] == bundle["sha256"]
    assert registered["bootstrap_job_id"] == "99101"
    again = home.register_host(host, roots=["/blue/test"], resources=resources,
                               policy=policy)
    assert again == registered
    assert len(Stub.stages) == 1
    assert len(Stub.launches) == 1
    with pytest.raises(Blocked, match="approval differs"):
        home.register_host(host, roots=["/other"], resources=resources, policy=policy)


def test_ambiguous_bootstrap_never_resubmits(tmp_path, monkeypatch):
    import amazonia.bootstrap_package as package
    bundle = _bundle(tmp_path)
    monkeypatch.setattr(package, "build_bundle", lambda store, sha, **kw: bundle)
    class Uncertain:
        def __init__(self, host):
            self.host = host
        def stage_bundle(self, _):
            return {"sha256": bundle["sha256"]}
        def bootstrap(self, **kw):
            raise Blocked("SSH disconnected after possible sbatch")
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=Uncertain)
    host = Host("cluster", "ssh-alias", "/authorized/installation", "a" * 40)
    resources = Resources("cpu", 1, 100, 5)
    policy = {"partitions": {"cpu": {"cpus": 1, "memory_mb": 100,
               "minutes": 5, "accounts": [""], "qos": [""]}}}
    with pytest.raises(Blocked, match="disconnected"):
        home.register_host(host, roots=["/science"], resources=resources, policy=policy)
    assert home.store.get("hosts", "cluster")["status"] == "bootstrap_uncertain"
    with pytest.raises(Blocked, match="reconcile"):
        home.register_host(host, roots=["/science"], resources=resources, policy=policy)


def test_headquarters_response_must_match_home_identity(tmp_path):
    revision = "a" * 40
    host = Host("site", "ssh-alias", "/verified/base", revision,
                headquarters_id="home-123")
    from amazonia import PROTOCOL, __version__
    reply = {"protocol": PROTOCOL, "version": __version__, "revision": revision,
             "state_schema": 1, "headquarters_id": "home-other", "ok": True,
             "result": {"campaigns": []}}
    runner = lambda argv, **kwargs: Result(0, json.dumps(reply), "")
    with pytest.raises(Blocked, match="another Home headquarters"):
        Remote(host, runner=runner).request("status")



def test_hpc_install_status_distinguishes_failure_and_accounting_gap():
    host = Host("site", "alias", "/root/site", "a" * 40)
    responses = iter([Result(0, "778|FAILED|1:0\n", ""),
                      Result(0, "778|COMPLETED|0:0\n", ""),
                      Result(0, "", "")])
    remote = Remote(host, runner=lambda *a, **k: next(responses))
    assert remote.bootstrap_status("778")["state"] == "FAILED"
    assert remote.bootstrap_status("778")["success"] is True
    assert remote.bootstrap_status("778")["state"] == "UNKNOWN"
    with pytest.raises(Blocked):
        remote.bootstrap_status("--gres=invalid")


def test_headquarters_install_status_does_not_claim_ready_from_completed_sbatch(tmp_path):
    class Backend:
        def __init__(self, host):
            self.host = host
        def request(self, name, **kwargs):
            raise Blocked("Remote Python not configured")
        def bootstrap_status(self, job_id):
            return {"state": "COMPLETED", "success": True,
                    "job_id": job_id, "exit_code": "0:0"}
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=Backend)
    host = Host("remote", "ssh-alias", "/root/remote", "a" * 40,
                headquarters_id=home.headquarters["id"])
    home.store.put("hosts", "remote", {"host": host.__dict__,
                    "status": "bootstrap_submitted", "bootstrap_job_id": "551"})
    view = home.hosts()[0]
    assert not view["reachable"]
    assert view["installation"] == "bootstrap_completed_unverified"
    assert home.store.get("hosts", "remote")["status"] == "bootstrap_submitted"


def test_concurrent_bootstrap_has_one_submission_owner(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    staged, release = Event(), Event()
    submitted = []
    bundle = _bundle(tmp_path)
    monkeypatch.setattr("amazonia.bootstrap_package.build_bundle", lambda *args: bundle)

    class Connection:
        def stage_bundle(self, item):
            staged.set()
            assert release.wait(5)
            return {"sha256": item["sha256"]}
        def bootstrap(self, **kwargs):
            submitted.append(1)
            return "100"

    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=lambda host: Connection())
    host = Host("farm", "farm", "/remote", bundle["revision"])
    def register():
        return home.register_host(host, roots=["/work"], resources=Resources("cpu", 1, 1000, 10),
                                  policy={})
    with ThreadPoolExecutor() as pool:
        owner = pool.submit(register)
        assert staged.wait(5)
        try:
            with pytest.raises(Blocked, match="Busy"):
                register()
        finally:
            release.set()
        assert owner.result()["bootstrap_job_id"] == "100"
    assert register()["bootstrap_job_id"] == "100"
    assert submitted == [1]
