"""Home is the single headquarters; cluster is a subordinate staged installation.

These tests execute the actual bounded SSH payload receiver locally without
connecting to an institution's login node or launching a real Slurm job.
"""
import base64
import hashlib
import json
import shlex
import sys
from functools import partial
from pathlib import Path, PurePosixPath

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


def _fake_runtime_dependency(tmp_path, monkeypatch):
    from amazonia import bootstrap_package as package

    path = tmp_path / package.PACKAGING_WHEEL
    path.write_bytes(b"Synthetic dependency wheel for transport tests.")
    sha256 = checksum(path)
    monkeypatch.setattr(package, "PACKAGING_SHA256", sha256)
    monkeypatch.setattr(package, "runtime_dependency", lambda store, revision: {
        "revision": revision, "name": path.name, "path": str(path),
        "sha256": sha256, "size_bytes": path.stat().st_size,
    })
    return sha256


def _transport(argv, *, receiver_root=None, **kwargs):
    assert argv[0] == "ssh"
    assert "StrictHostKeyChecking=yes" in argv
    remote_command = shlex.split(argv[-1])
    if remote_command[:2] == ["python3", "-c"]:
        remote_root = remote_command[3]
        if receiver_root is not None:
            remote_command[3] = str(receiver_root)
        result = run([sys.executable, "-c", *remote_command[2:]],
                     data=kwargs["data"], timeout=15, limit=10_000)
        if receiver_root is None or result.code:
            return result
        receipt = json.loads(result.stdout)
        relative = Path(receipt["path"]).relative_to(receiver_root)
        receipt["path"] = str(PurePosixPath(remote_root, *relative.parts))
        return Result(result.code, json.dumps(receipt), result.stderr)
    if remote_command[0] == "sbatch":
        return Result(0, "12345;testcluster\n", "")
    raise AssertionError("Unexpected SSH operation")


def test_verified_ssh_staging_retries_same_wheel_idempotently(tmp_path):
    bundle = _bundle(tmp_path)
    host = Host("hpc", "hpc-alias", "/test/remote", bundle["revision"],
                headquarters_id="home-primary")
    receiver_root = tmp_path / "remote"
    remote = Remote(host, runner=partial(_transport, receiver_root=receiver_root))
    first = remote.stage_bundle(bundle)
    second = remote.stage_bundle(bundle)
    assert first == second
    assert first["path"] == str(PurePosixPath(host.root, staged_relative_path(bundle)))
    staged = receiver_root / staged_relative_path(bundle)
    assert staged.is_file()
    assert staged.read_bytes() == Path(bundle["path"]).read_bytes()
    assert first["sha256"] == bundle["sha256"]
    staged.write_bytes(b"corrupted")
    with pytest.raises(Blocked, match="unconfirmed"):
        remote.stage_bundle(bundle)
    assert staged.read_bytes() == b"corrupted"


def test_staging_rejects_symlink_and_unauthorized_revision(tmp_path, monkeypatch):
    bundle = _bundle(tmp_path)
    host = Host("hpc", "alias", "/test/remote", bundle["revision"])
    remote = Remote(host, runner=_transport)
    with pytest.raises(Blocked, match="revision"):
        remote.stage_bundle({**bundle, "revision": "b" * 40})
    symlink = tmp_path / "link.whl"
    try:
        symlink.symlink_to(bundle["path"])
    except OSError as exc:
        if getattr(exc, "winerror", None) != 1314:
            raise
        is_symlink = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == symlink or is_symlink(path))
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
    dependency_sha = _fake_runtime_dependency(tmp_path, monkeypatch)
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
    assert Stub.stages == [(first_id, bundle["sha256"]), (first_id, dependency_sha)]
    assert registered["staged_dependency"]["sha256"] == dependency_sha
    assert len(Stub.launches) == 1
    with pytest.raises(Blocked, match="approval differs"):
        home.register_host(host, roots=["/other"], resources=resources, policy=policy)


def test_ambiguous_bootstrap_never_resubmits(tmp_path, monkeypatch):
    import amazonia.bootstrap_package as package
    bundle = _bundle(tmp_path)
    _fake_runtime_dependency(tmp_path, monkeypatch)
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


@pytest.mark.parametrize("registered_status", ["bootstrap_submitted", "ready"])
def test_home_requires_discovery_after_remote_configuration(tmp_path, registered_status):
    class Backend:
        profile_observed_at = None

        def request(self, name):
            assert name == "status"
            return {"campaigns": [], "profile_observed_at": self.profile_observed_at}

        def bootstrap_status(self, job_id):
            return {"state": "FAILED", "job_id": job_id, "exit_code": "1:0"}

    backend = Backend()
    home = Home(tmp_path / "state", tmp_path / "vault", remote_factory=lambda host: backend)
    host = Host("remote", "ssh-alias", "/root/remote", "a" * 40)
    home.store.put("hosts", host.id, {"host": host.__dict__, "status": registered_status,
                                      "bootstrap_job_id": "551"})
    view, = home.hosts(ssh_alias="ssh-alias")
    assert not view["reachable"]
    assert view["installation"] == "bootstrap_failed"
    assert "discovery has not completed" in view["error"]
    assert home.store.get("hosts", host.id)["status"] == registered_status

    backend.profile_observed_at = 1
    view, = home.hosts(ssh_alias="ssh-alias")
    assert view["reachable"]
    assert view["installation"] == "ready"
    assert home.store.get("hosts", host.id)["status"] == "ready"


@pytest.mark.parametrize("available", [True, False])
def test_projects_cli_authenticates_and_reports_refresh_errors(tmp_path, monkeypatch, capsys, available):
    from dataclasses import asdict

    from amazonia import PROTOCOL, __version__, cli
    from amazonia.ssh_sessions import SSHProfile, SSHSessions

    state, vault = tmp_path / "state", tmp_path / "vault"
    home = Home(state, vault)
    host = Host("remote", "alias", "/test/remote", "a" * 40)
    home.store.put("hosts", host.id, {"host": asdict(host), "status": "ready"})
    profile = SSHProfile("alias", "host.invalid", "test", str(tmp_path / "unused-key"), "key")
    home.store.put("ssh_profiles", "alias", asdict(profile))
    for project in ("one", "two"):
        home.store.put("autonomous_home_projects", project, {"id": project, "host": host.id,
                       "status": "authorized", "fingerprint": "b" * 64})
        home.store.put("autonomous_home_status", project, {"status": "cached"})
    attempts = []

    def connect(self, alias):
        attempts.append(alias)
        if not available:
            raise Blocked("Fixture SSH timed out")

    def request(self, alias, argv, data, **kwargs):
        assert attempts == [alias]
        operation = json.loads(data)["operation"]
        result = {"status": "running"} if operation == "project_status" else []
        return Result(0, json.dumps({"ok": True, "protocol": PROTOCOL, "version": __version__,
                                     "revision": host.revision, "state_schema": 1, "result": result}), "")

    monkeypatch.setattr(SSHSessions, "connect", connect)
    monkeypatch.setattr(SSHSessions, "request", request)
    monkeypatch.setattr("amazonia.installation.vault_path", lambda _: vault)
    monkeypatch.setattr(sys, "argv", ["amazonia", "projects", "--refresh", "--state", str(state)])
    assert cli.main() == int(not available)
    assert attempts == ["alias"]
    rows = json.loads(capsys.readouterr().out)
    assert all(row["last_remote"]["status"] == ("running" if available else "cached") for row in rows)
    assert [row.get("refresh_error") for row in rows] == [None if available else "Fixture SSH timed out"] * 2


def test_admission_lock_waits_for_live_owner_and_preserves_abandoned_intent(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from amazonia.storage import Store

    store = Store(tmp_path / "state")
    held, release = Event(), Event()

    def owner():
        with store.transaction("host-job-capacity"):
            held.set()
            assert release.wait(2)

    def contender():
        with store.transaction("host-job-capacity", wait=1):
            return True

    with ThreadPoolExecutor(max_workers=2) as pool:
        owning = pool.submit(owner)
        assert held.wait(2)
        waiting = pool.submit(contender)
        with pytest.raises(TimeoutError):
            waiting.result(timeout=0.1)
        release.set()
        assert waiting.result(timeout=2)
        owning.result(timeout=2)

    abandoned = store.root / "locks" / "host-job-capacity"
    abandoned.mkdir()
    with pytest.raises(Blocked, match="unreconciled lock"):
        with store.transaction("host-job-capacity", wait=0.05):
            pytest.fail("abandoned admission lock was reclaimed")
    assert abandoned.is_dir()


def test_concurrent_bootstrap_has_one_submission_owner(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    staged, release = Event(), Event()
    submitted = []
    bundle = _bundle(tmp_path)
    _fake_runtime_dependency(tmp_path, monkeypatch)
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
